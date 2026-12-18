//! Oracle through the beta `oracledb` crate (ADR 0002), within ADR 0010's cap.
//!
//! The crate's pool (26.0.0-beta.6) has a minimum, a maximum and an
//! increment, and nothing else: no idle timeout and no wait timeout. Its
//! connections stay open until the pool closes, and `acquire()` on a full pool
//! blocks its thread until one is free. Its API is blocking, so every call
//! runs on tokio's blocking threads. Around it:
//! - **semaphores** in front of `acquire()`: the cap less one for requests,
//!   and one for the job (ADR 0010: a service with a job takes one more for
//!   it). A request waits for a permit at most `request_wait`, then gets 503;
//!   `acquire()` itself never waits on a full pool.
//! - **an idle reaper:** when no permit has been out for `idle`, the whole
//!   pool is closed, and the next call opens a new one.
//! - **retries** on a refused connection, for 3 s with backoff, except for a
//!   sign-in waiting won't fix (ADR 0002).

use std::{
    sync::{
        Arc, Mutex,
        atomic::{AtomicU64, Ordering},
    },
    time::{Duration, Instant},
};

use oracledb::{Connection, Pool, PoolConfig, ToDbValue};
use tokio::sync::{Semaphore, watch};

use crate::contract::{NewPlace, Place, PlaceName, Quake, QuakeId, QuakeQuery};
use crate::time::rfc3339;

pub struct Settings {
    pub dsn: String,
    pub user: String,
    pub password: String,
    pub schema: String,
    pub cap: usize,
    pub idle: Duration,
    pub request_wait: Duration,
}

#[derive(Clone)]
pub struct Db(Arc<Inner>);

struct Inner {
    s: Settings,
    pool: Mutex<Option<Arc<Pool>>>,
    requests: Semaphore,
    job: Semaphore,
    request_permits: usize,
    last_used: Mutex<Instant>,
    pub pools_opened: AtomicU64,
}

#[derive(Debug)]
pub enum DbError {
    /// Every request permit stayed out past the wait.
    Busy,
    /// No connection, after the retries.
    Unavailable(String),
    /// Another instance's job holds the feed's row (ORA-00054).
    Locked,
    Query(String),
}

impl std::fmt::Display for DbError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            DbError::Busy => write!(f, "every connection is busy"),
            DbError::Unavailable(e) => write!(f, "no connection: {e}"),
            DbError::Locked => write!(f, "the feed's row is locked"),
            DbError::Query(e) => write!(f, "{e}"),
        }
    }
}

/// Errors waiting won't fix: a wrong password, a locked or expired account.
const NO_RETRY: [usize; 3] = [1017, 28000, 28001];

pub struct FeedState {
    pub checked_ms: Option<i64>,
    pub generated_ms: Option<i64>,
    pub last_modified: Option<String>,
}

/// One feature, as the job writes it.
pub struct Row {
    pub id: String,
    pub time_ms: i64,
    pub updated_ms: i64,
    pub mag: Option<f64>,
    pub mag_type: Option<String>,
    pub place: Option<String>,
    pub lon: f64,
    pub lat: f64,
    pub depth_km: f64,
    pub url: String,
}

pub struct Written {
    pub merged: u64,
    pub deleted: u64,
    pub ms: u128,
}

impl Db {
    pub fn new(s: Settings) -> Db {
        let request_permits = if s.cap > 1 { s.cap - 1 } else { 1 };
        Db(Arc::new(Inner {
            requests: Semaphore::new(request_permits),
            job: Semaphore::new(1),
            request_permits,
            pool: Mutex::new(None),
            last_used: Mutex::new(Instant::now()),
            pools_opened: AtomicU64::new(0),
            s,
        }))
    }

    fn pool(&self) -> Result<Arc<Pool>, DbError> {
        let mut held = self.0.pool.lock().expect("not poisoned");
        if let Some(p) = held.as_ref() {
            return Ok(p.clone());
        }
        let cfg = PoolConfig::default()
            .set_credentials(&self.0.s.user, &self.0.s.password)
            .set_connect_string(&self.0.s.dsn)
            .map_err(|e| DbError::Unavailable(e.to_string()))?
            .set_min_connections(0)
            .set_max_connections(self.0.s.cap)
            .set_connection_increment(1);
        let p =
            Arc::new(oracledb::create_pool(cfg).map_err(|e| DbError::Unavailable(e.to_string()))?);
        self.0.pools_opened.fetch_add(1, Ordering::Relaxed);
        tracing::info!(cap = self.0.s.cap, "opened a pool");
        *held = Some(p.clone());
        Ok(p)
    }

    /// Runs `f` on a pooled connection, on a blocking thread, under a permit.
    async fn run<T, F>(&self, for_job: bool, f: F) -> Result<T, DbError>
    where
        T: Send + 'static,
        F: FnOnce(&Connection, &str) -> Result<T, DbError> + Send + 'static,
    {
        let _permit = if for_job {
            self.0.job.acquire().await.expect("never closed")
        } else {
            tokio::time::timeout(self.0.s.request_wait, self.0.requests.acquire())
                .await
                .map_err(|_| DbError::Busy)?
                .expect("never closed")
        };
        let pool = self.pool()?;
        let schema = self.0.s.schema.clone();
        let out = tokio::task::spawn_blocking(move || {
            let conn = acquire(&pool)?;
            f(&conn, &schema)
        })
        .await
        .map_err(|e| DbError::Query(e.to_string()))?;
        *self.0.last_used.lock().expect("not poisoned") = Instant::now();
        out
    }

    /// The reaper: closes the pool once nothing has used it for `idle`.
    pub async fn reap(self, mut stop: watch::Receiver<bool>) {
        let idle = self.0.s.idle;
        if idle.is_zero() {
            return;
        }
        let tick = (idle / 4).max(Duration::from_secs(1));
        loop {
            tokio::select! {
                _ = tokio::time::sleep(tick) => {}
                _ = stop.wait_for(|s| *s) => return,
            }
            let quiet = self.0.requests.available_permits() == self.0.request_permits
                && self.0.job.available_permits() == 1;
            let since = self.0.last_used.lock().expect("not poisoned").elapsed();
            if quiet && since >= idle {
                let taken = self.0.pool.lock().expect("not poisoned").take();
                if let Some(p) = taken {
                    let open = p.open_count().unwrap_or(0);
                    // Dropping the last handle closes the pool and its sessions.
                    let _ = tokio::task::spawn_blocking(move || drop(p)).await;
                    tracing::info!(
                        closed = open,
                        idle_s = since.as_secs(),
                        "closed the idle pool"
                    );
                }
            }
        }
    }

    pub async fn close(&self) {
        let taken = self.0.pool.lock().expect("not poisoned").take();
        if let Some(p) = taken {
            let _ = tokio::task::spawn_blocking(move || drop(p)).await;
        }
    }

    pub fn pools_opened(&self) -> u64 {
        self.0.pools_opened.load(Ordering::Relaxed)
    }

    pub fn open_count(&self) -> usize {
        self.0
            .pool
            .lock()
            .expect("not poisoned")
            .as_ref()
            .and_then(|p| p.open_count().ok())
            .unwrap_or(0)
    }

    // ---- reads

    pub async fn quakes(&self, q: QuakeQuery) -> Result<(Vec<Quake>, FeedState), DbError> {
        self.run(false, move |c, s| {
            let mut sql = format!(
                "select id, time_ms, updated_ms, mag, mag_type, place, lon, lat, depth_km, url from {s}.quakes where 1 = 1"
            );
            let mut params: Vec<Box<dyn ToDbValue>> = vec![];
            let mut bind = |sql: &mut String, clause: &str, v: f64| {
                params.push(Box::new(v));
                sql.push_str(&clause.replace('?', &format!(":{}", params.len())));
            };
            if let Some(m) = q.min_magnitude {
                bind(&mut sql, " and mag >= ?", m);
            }
            if let Some(v) = q.min_latitude {
                bind(&mut sql, " and lat >= ?", v);
            }
            if let Some(v) = q.max_latitude {
                bind(&mut sql, " and lat <= ?", v);
            }
            match (q.min_longitude, q.max_longitude) {
                (Some(a), Some(b)) if a > b => {
                    // Across the antimeridian.
                    bind(&mut sql, " and (lon >= ?", a);
                    bind(&mut sql, " or lon <= ?)", b);
                }
                (a, b) => {
                    if let Some(a) = a {
                        bind(&mut sql, " and lon >= ?", a);
                    }
                    if let Some(b) = b {
                        bind(&mut sql, " and lon <= ?", b);
                    }
                }
            }
            let limit = q.limit.map_or(100, |n| n.get() as i64);
            params.push(Box::new(limit));
            sql.push_str(&format!(
                " order by time_ms desc fetch first :{} rows only",
                params.len()
            ));
            let refs: Vec<&dyn ToDbValue> = params.iter().map(|b| b.as_ref()).collect();
            let mut out = vec![];
            for row in c.query(&sql, &refs).map_err(q_err)? {
                let row = row.map_err(q_err)?;
                let id: String = row.get(0).map_err(q_err)?;
                let time_ms: i64 = row.get(1).map_err(q_err)?;
                let updated_ms: i64 = row.get(2).map_err(q_err)?;
                out.push(Quake {
                    id: QuakeId::try_from(id).map_err(|e| DbError::Query(e.to_string()))?,
                    time: rfc3339(time_ms),
                    updated: rfc3339(updated_ms),
                    magnitude: row.get(3).map_err(q_err)?,
                    magnitude_type: row.get(4).map_err(q_err)?,
                    place: row.get(5).map_err(q_err)?,
                    longitude: row.get(6).map_err(q_err)?,
                    latitude: row.get(7).map_err(q_err)?,
                    depth_km: row.get(8).map_err(q_err)?,
                    url: row.get(9).map_err(q_err)?,
                });
            }
            Ok((out, feed_state(c, s)?))
        })
        .await
    }

    pub async fn places(&self, uid: String) -> Result<Vec<Place>, DbError> {
        self.run(false, move |c, s| {
            let sql = format!(
                "select id, name, lat, lon, radius_km, to_char(created_at, 'YYYY-MM-DD\"T\"HH24:MI:SS.FF3\"Z\"') \
                 from {s}.places where owner_uid = :1 order by id desc fetch first 20 rows only"
            );
            let mut out = vec![];
            for row in c.query(&sql, &[&uid]).map_err(q_err)? {
                let row = row.map_err(q_err)?;
                let id: u64 = row.get(0).map_err(q_err)?;
                let name: String = row.get(1).map_err(q_err)?;
                out.push(Place {
                    id: id.try_into().map_err(|_| DbError::Query("id 0".into()))?,
                    name: PlaceName::try_from(name).map_err(|e| DbError::Query(e.to_string()))?,
                    latitude: row.get(2).map_err(q_err)?,
                    longitude: row.get(3).map_err(q_err)?,
                    radius_km: row.get(4).map_err(q_err)?,
                    created_at: row.get(5).map_err(q_err)?,
                });
            }
            Ok(out)
        })
        .await
    }

    pub async fn add_place(&self, uid: String, p: NewPlace) -> Result<Place, DbError> {
        self.run(false, move |c, s| {
            let sql = format!(
                "insert into {s}.places (owner_uid, name, lat, lon, radius_km) values (:1, :2, :3, :4, :5) \
                 returning id, to_char(created_at, 'YYYY-MM-DD\"T\"HH24:MI:SS.FF3\"Z\"') into :6, :7"
            );
            let name: String = p.name.to_string();
            let name_db = name.clone();
            let mut r = c
                .execute(
                    &sql,
                    &[
                        &uid,
                        &name_db,
                        &p.latitude,
                        &p.longitude,
                        &p.radius_km,
                        &0u64,
                        &" ".repeat(40),
                    ],
                )
                .map_err(q_err)?;
            c.commit().map_err(q_err)?;
            let back = r.returned_data();
            let row = back.first().ok_or_else(|| DbError::Query("nothing returned".into()))?;
            let id: u64 = row.get(0).map_err(q_err)?;
            let at: String = row.get(1).map_err(q_err)?;
            Ok(Place {
                id: id.try_into().map_err(|_| DbError::Query("id 0".into()))?,
                name: PlaceName::try_from(name).map_err(|e| DbError::Query(e.to_string()))?,
                latitude: p.latitude,
                longitude: p.longitude,
                radius_km: p.radius_km,
                created_at: at,
            })
        })
        .await
    }

    // ---- the job's writes, on the job's own permit

    pub async fn feed_state(&self) -> Result<FeedState, DbError> {
        self.run(true, feed_state).await
    }

    /// A good fetch, in one transaction: the feed's row locked (another
    /// instance's job skips), every feature merged by its USGS ID in one
    /// round trip, rows older than `keep_days` deleted, and the as-of time.
    pub async fn write_feed(
        &self,
        rows: Vec<Row>,
        generated_ms: i64,
        last_modified: Option<String>,
        keep_days: i64,
    ) -> Result<Written, DbError> {
        self.run(true, move |c, s| {
            let t = Instant::now();
            lock_feed(c, s)?;
            let sql = format!(
                "merge into {s}.quakes q using (select :1 id, :2 time_ms, :3 updated_ms, :4 mag, :5 mag_type, \
                 :6 place, :7 lon, :8 lat, :9 depth_km, :10 url from dual) n on (q.id = n.id) \
                 when matched then update set q.time_ms = n.time_ms, q.updated_ms = n.updated_ms, q.mag = n.mag, \
                 q.mag_type = n.mag_type, q.place = n.place, q.lon = n.lon, q.lat = n.lat, q.depth_km = n.depth_km, \
                 q.url = n.url where q.updated_ms <> n.updated_ms \
                 when not matched then insert (id, time_ms, updated_ms, mag, mag_type, place, lon, lat, depth_km, url) \
                 values (n.id, n.time_ms, n.updated_ms, n.mag, n.mag_type, n.place, n.lon, n.lat, n.depth_km, n.url)"
            );
            let binds: Vec<[&dyn ToDbValue; 10]> = rows
                .iter()
                .map(|r| {
                    [
                        &r.id as &dyn ToDbValue,
                        &r.time_ms,
                        &r.updated_ms,
                        &r.mag,
                        &r.mag_type,
                        &r.place,
                        &r.lon,
                        &r.lat,
                        &r.depth_km,
                        &r.url,
                    ]
                })
                .collect();
            let slices: Vec<&[&dyn ToDbValue]> = binds.iter().map(|b| &b[..]).collect();
            let merged = if slices.is_empty() {
                0
            } else {
                c.execute_batch(&sql, &slices[..]).map_err(q_err)?.rows_affected()
            };
            let now = crate::time::now_ms();
            let cutoff = now - keep_days * 86_400_000;
            let deleted = c
                .execute(&format!("delete from {s}.quakes where time_ms < :1"), &[&cutoff])
                .map_err(q_err)?
                .rows_affected();
            c.execute(
                &format!(
                    "update {s}.feed_state set checked_ms = :1, fetched_ms = :2, generated_ms = :3, \
                     last_modified = :4, failures = 0, last_error = null where id = 1"
                ),
                &[&now, &now, &generated_ms, &last_modified],
            )
            .map_err(q_err)?;
            c.commit().map_err(q_err)?;
            Ok(Written {
                merged,
                deleted,
                ms: t.elapsed().as_millis(),
            })
        })
        .await
    }

    /// A 304: the data is still current.
    pub async fn touch_feed(&self) -> Result<(), DbError> {
        self.run(true, |c, s| {
            lock_feed(c, s)?;
            c.execute(
                &format!("update {s}.feed_state set checked_ms = :1, failures = 0, last_error = null where id = 1"),
                &[&crate::time::now_ms()],
            )
            .map_err(q_err)?;
            c.commit().map_err(q_err)
        })
        .await
    }

    /// A failed fetch: counted, and nothing else changed.
    pub async fn fail_feed(&self, error: String) -> Result<(), DbError> {
        self.run(true, move |c, s| {
            let e: String = error.chars().take(400).collect();
            c.execute(
                &format!("update {s}.feed_state set failures = failures + 1, last_error = :1 where id = 1"),
                &[&e],
            )
            .map_err(q_err)?;
            c.commit().map_err(q_err)
        })
        .await
    }
}

fn q_err(e: oracledb::Error) -> DbError {
    DbError::Query(e.to_string())
}

fn lock_feed(c: &Connection, s: &str) -> Result<(), DbError> {
    match c.query_row(
        &format!("select id from {s}.feed_state where id = 1 for update nowait"),
        &[],
    ) {
        Ok(_) => Ok(()),
        Err(e) if e.db_error_code() == Some(54) => Err(DbError::Locked),
        Err(e) => Err(q_err(e)),
    }
}

fn feed_state(c: &Connection, s: &str) -> Result<FeedState, DbError> {
    let row = c
        .query_row(
            &format!(
                "select checked_ms, generated_ms, last_modified from {s}.feed_state where id = 1"
            ),
            &[],
        )
        .map_err(q_err)?;
    Ok(FeedState {
        checked_ms: row.get(0).map_err(q_err)?,
        generated_ms: row.get(1).map_err(q_err)?,
        last_modified: row.get(2).map_err(q_err)?,
    })
}

/// `acquire()`, retried with backoff for about 3 s when the database refuses
/// a session (ORA-02391 at the cap, a listener refusal, a reset).
fn acquire(pool: &Pool) -> Result<Connection, DbError> {
    let start = Instant::now();
    let mut wait = Duration::from_millis(100);
    loop {
        match pool.acquire() {
            Ok(c) => return Ok(c),
            Err(e) => {
                let code = e.db_error_code();
                if code.is_some_and(|c| NO_RETRY.contains(&c))
                    || start.elapsed() > Duration::from_secs(3)
                {
                    tracing::warn!(error = %e, "no database connection");
                    return Err(DbError::Unavailable(e.to_string()));
                }
                tracing::info!(error = %e, "database connection refused; retrying");
                std::thread::sleep(wait);
                wait = (wait * 2).min(Duration::from_millis(800));
            }
        }
    }
}
