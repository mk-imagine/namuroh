//! Oracle through the beta `oracledb` crate (ADR 0002), within ADR 0010's cap.
//!
//! The crate's pool (26.0.0-beta.7) has a minimum, a maximum and an
//! increment, and nothing else: no idle timeout and no wait timeout. Its
//! sessions stay open until the pool closes, and `acquire()` on a full pool
//! blocks its thread until one is free. Its API is blocking, so every call
//! runs on tokio's blocking threads. Around it (ADR 0010, Rust's row):
//! - **permits** in front of `acquire()`: the cap less one for requests, and
//!   one for the job. A request waits for one at most `request_wait`, then
//!   gets 503; `acquire()` itself never waits on a full pool. Goes when
//!   `oracle/rust-oracledb#118` gives `acquire()` a wait timeout.
//! - **an idle reaper:** once nothing has used the pool for `idle`, it takes
//!   every permit, so nothing can start meanwhile, and closes the whole pool;
//!   the next call opens a new one. Goes when `oracle/rust-oracledb#72` gives
//!   the pool an idle timeout.
//! - **retries** on a refused session, for about 3 s with backoff, except for
//!   a sign-in waiting won't fix (ADR 0002).
//!
//! Every statement binds its values, each with its own number. Only the
//! schema's name, checked at start, is written into SQL.

use std::{
    sync::{
        Arc, Mutex,
        atomic::{AtomicU64, Ordering},
    },
    time::{Duration, Instant},
};

use oracledb::{Connection, Pool, PoolConfig, ToDbValue};
use tokio::sync::{OwnedSemaphorePermit, Semaphore, watch};

use crate::contract::{Cursor, Quake, QuakeId, QuakeMagnitudeType, QuakePlace, QuakeUrl};
use crate::fetch::Feed;
use crate::time::{now_ms, rfc3339};

pub struct Settings {
    pub dsn: String,
    pub user: String,
    pub password: String,
    pub schema: String,
    pub cap: usize,
    pub idle: Duration,
    pub request_wait: Duration,
}

/// The one source this slice reads: USGS's day feed (svc_quakes/004).
pub const SOURCE: &str = "usgs";

#[derive(Clone)]
pub struct Db(Arc<Inner>);

struct Inner {
    s: Settings,
    pool: Mutex<Option<Arc<Pool>>>,
    permits: Permits,
    pools_opened: AtomicU64,
}

#[derive(Debug)]
pub enum DbError {
    /// Every request permit stayed out past the wait.
    Busy,
    /// No session, after the retries.
    Unavailable(String),
    /// Another instance's job holds the feed's row (ORA-00054).
    Locked,
    Query(String),
}

impl std::fmt::Display for DbError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            DbError::Busy => write!(f, "every session is busy"),
            DbError::Unavailable(e) => write!(f, "no session: {e}"),
            DbError::Locked => write!(f, "the feed's row is locked"),
            DbError::Query(e) => write!(f, "{e}"),
        }
    }
}

/// Errors waiting won't fix: a wrong password, a locked or expired account,
/// no CREATE SESSION.
const NO_RETRY: [usize; 4] = [1017, 28000, 28001, 1045];

/// The feed's state row (svc_quakes/003).
#[derive(Clone, Debug, Default, PartialEq)]
pub struct FeedState {
    pub checked_ms: Option<i64>,
    pub fetched_ms: Option<i64>,
    pub generated_ms: Option<i64>,
    pub last_modified: Option<String>,
    pub etag: Option<String>,
    pub failures: i64,
    pub invalid: i64,
    pub last_error: Option<String>,
}

/// What a good fetch changed.
#[derive(Debug)]
pub struct Written {
    pub merged: u64,
    pub deleted: u64,
    pub ms: u128,
}

/// GET /quakes's filters, as the service reads them from the contract's
/// QuakeQuery.
#[derive(Clone, Debug, Default)]
pub struct Filter {
    pub min_magnitude: Option<f64>,
    pub min_latitude: Option<f64>,
    pub max_latitude: Option<f64>,
    pub min_longitude: Option<f64>,
    pub max_longitude: Option<f64>,
    pub since_ms: Option<i64>,
    pub until_ms: Option<i64>,
    /// Rows after this (time, id), newest first.
    pub after: Option<(i64, String)>,
    pub limit: u64,
}

/// A page of quakes, with the state they were read beside.
pub struct Page {
    pub quakes: Vec<Quake>,
    pub next: Option<Cursor>,
    pub state: FeedState,
}

/// A cursor, `<time_ms>.<id>`, as the contract's Cursor pattern has it.
pub fn cursor_of(time_ms: i64, id: &str) -> String {
    format!("{time_ms}.{id}")
}

/// The (time, id) a cursor names; `None` for one that doesn't parse.
pub fn parse_cursor(c: &str) -> Option<(i64, String)> {
    let (t, id) = c.split_once('.')?;
    Some((t.parse().ok()?, id.to_string()))
}

/// The two semaphores in front of the pool, and when it was last used.
struct Permits {
    requests: Arc<Semaphore>,
    job: Arc<Semaphore>,
    request_permits: u32,
    request_wait: Duration,
    last_used: Mutex<Instant>,
}

/// Held while a call uses the pool; marks the pool used when dropped.
struct Permit<'a> {
    _permit: OwnedSemaphorePermit,
    permits: &'a Permits,
}

impl Drop for Permit<'_> {
    fn drop(&mut self) {
        *self.permits.last_used.lock().expect("not poisoned") = Instant::now();
    }
}

impl Permits {
    fn new(cap: usize, request_wait: Duration) -> Permits {
        let request_permits = (cap.max(2) - 1) as u32;
        Permits {
            requests: Arc::new(Semaphore::new(request_permits as usize)),
            job: Arc::new(Semaphore::new(1)),
            request_permits,
            request_wait,
            last_used: Mutex::new(Instant::now()),
        }
    }

    /// A request's permit, waiting at most `request_wait`.
    async fn request(&self) -> Result<Permit<'_>, DbError> {
        let p = tokio::time::timeout(self.request_wait, self.requests.clone().acquire_owned())
            .await
            .map_err(|_| DbError::Busy)?
            .expect("never closed");
        Ok(Permit {
            _permit: p,
            permits: self,
        })
    }

    /// The job's permit: one, its own, so the job never waits behind
    /// requests and requests never lose theirs to it.
    async fn job(&self) -> Permit<'_> {
        Permit {
            _permit: self
                .job
                .clone()
                .acquire_owned()
                .await
                .expect("never closed"),
            permits: self,
        }
    }

    /// Every permit, if none is out and the pool has been quiet for `idle`:
    /// the reaper's, so nothing starts while it closes the pool.
    fn all_if_idle(&self, idle: Duration) -> Option<(OwnedSemaphorePermit, OwnedSemaphorePermit)> {
        if self.last_used.lock().expect("not poisoned").elapsed() < idle {
            return None;
        }
        let r = self
            .requests
            .clone()
            .try_acquire_many_owned(self.request_permits)
            .ok()?;
        let j = self.job.clone().try_acquire_owned().ok()?;
        Some((r, j))
    }

    fn idle_for(&self) -> Duration {
        self.last_used.lock().expect("not poisoned").elapsed()
    }
}

impl Db {
    pub fn new(s: Settings) -> Db {
        Db(Arc::new(Inner {
            permits: Permits::new(s.cap, s.request_wait),
            pool: Mutex::new(None),
            pools_opened: AtomicU64::new(0),
            s,
        }))
    }

    /// The open pool, or a new one. Opens no session: its minimum is 0.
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

    /// Runs `f` on a pooled session, on a blocking thread, under a request's
    /// permit: 503's `Busy` if none frees within `request_wait`. A failed `f`
    /// is rolled back, so no session goes back to the pool mid-transaction.
    pub async fn with_request<T, F>(&self, f: F) -> Result<T, DbError>
    where
        T: Send + 'static,
        F: FnOnce(&Connection, &str) -> Result<T, DbError> + Send + 'static,
    {
        let _permit = self.0.permits.request().await?;
        self.on_session(f).await
    }

    /// As `with_request`, under the job's own permit, which never times out.
    pub async fn with_job<T, F>(&self, f: F) -> Result<T, DbError>
    where
        T: Send + 'static,
        F: FnOnce(&Connection, &str) -> Result<T, DbError> + Send + 'static,
    {
        let _permit = self.0.permits.job().await;
        self.on_session(f).await
    }

    async fn on_session<T, F>(&self, f: F) -> Result<T, DbError>
    where
        T: Send + 'static,
        F: FnOnce(&Connection, &str) -> Result<T, DbError> + Send + 'static,
    {
        let db = self.clone();
        tokio::task::spawn_blocking(move || {
            let pool = db.pool()?;
            let conn = acquire(&pool)?;
            let out = f(&conn, &db.0.s.schema);
            if out.is_err() {
                let _ = conn.rollback();
            }
            out
        })
        .await
        .map_err(|e| DbError::Query(e.to_string()))?
    }

    /// The reaper: closes the pool once nothing has used it for `idle`. An
    /// `idle` of 0 turns it off, for the mutation check alone.
    pub async fn reap(self, mut stop: watch::Receiver<bool>) {
        let idle = self.0.s.idle;
        if idle.is_zero() {
            return;
        }
        let tick = (idle / 4).max(Duration::from_millis(250));
        loop {
            tokio::select! {
                _ = tokio::time::sleep(tick) => {}
                _ = stop.wait_for(|s| *s) => return,
            }
            let Some(all) = self.0.permits.all_if_idle(idle) else {
                continue;
            };
            let taken = self.0.pool.lock().expect("not poisoned").take();
            if let Some(p) = taken {
                let open = p.open_count().unwrap_or(0);
                let since = self.0.permits.idle_for();
                // Dropping the last handle closes the pool and its sessions.
                let _ = tokio::task::spawn_blocking(move || drop(p)).await;
                tracing::info!(
                    closed = open,
                    idle_s = since.as_secs(),
                    "closed the idle pool"
                );
            }
            drop(all);
        }
    }

    /// Closes the pool and its sessions, at shutdown.
    pub async fn close(&self) {
        let taken = self.0.pool.lock().expect("not poisoned").take();
        if let Some(p) = taken {
            let _ = tokio::task::spawn_blocking(move || drop(p)).await;
        }
    }

    pub fn pools_opened(&self) -> u64 {
        self.0.pools_opened.load(Ordering::Relaxed)
    }

    /// The open pool's sessions, as it counts them; 0 with no pool.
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

    /// One page of quakes matching `f`, newest first, and the feed's state,
    /// read first: so `as_of` is never newer than the rows it comes with.
    pub async fn quakes(&self, f: Filter) -> Result<Page, DbError> {
        self.with_request(move |c, s| {
            let state = feed_state(c, s)?;
            let mut sql = format!(
                "select id, time_ms, updated_ms, mag, mag_type, place, lon, lat, depth_km, url \
                 from {s}.quakes where 1 = 1"
            );
            let mut params: Vec<Box<dyn ToDbValue>> = vec![];
            fn bind<V: ToDbValue + 'static>(
                sql: &mut String,
                params: &mut Vec<Box<dyn ToDbValue>>,
                clause: &str,
                v: V,
            ) {
                params.push(Box::new(v));
                sql.push_str(&clause.replace('?', &format!(":{}", params.len())));
            }
            if let Some(m) = f.min_magnitude {
                bind(&mut sql, &mut params, " and mag >= ?", m);
            }
            if let Some(v) = f.min_latitude {
                bind(&mut sql, &mut params, " and lat >= ?", v);
            }
            if let Some(v) = f.max_latitude {
                bind(&mut sql, &mut params, " and lat <= ?", v);
            }
            match (f.min_longitude, f.max_longitude) {
                (Some(a), Some(b)) if a > b => {
                    // Across the antimeridian: east of a, or west of b.
                    bind(&mut sql, &mut params, " and (lon >= ?", a);
                    bind(&mut sql, &mut params, " or lon <= ?)", b);
                }
                (a, b) => {
                    if let Some(a) = a {
                        bind(&mut sql, &mut params, " and lon >= ?", a);
                    }
                    if let Some(b) = b {
                        bind(&mut sql, &mut params, " and lon <= ?", b);
                    }
                }
            }
            if let Some(t) = f.since_ms {
                bind(&mut sql, &mut params, " and time_ms >= ?", t);
            }
            if let Some(t) = f.until_ms {
                bind(&mut sql, &mut params, " and time_ms < ?", t);
            }
            if let Some((t, id)) = f.after.clone() {
                bind(&mut sql, &mut params, " and (time_ms < ?", t);
                bind(&mut sql, &mut params, " or (time_ms = ?", t);
                bind(&mut sql, &mut params, " and id < ?))", id);
            }
            // One more than the page, to know whether another follows.
            bind(
                &mut sql,
                &mut params,
                " order by time_ms desc, id desc fetch first ? rows only",
                f.limit as i64 + 1,
            );
            let refs: Vec<&dyn ToDbValue> = params.iter().map(|b| b.as_ref()).collect();
            let mut rows = vec![];
            for row in c.query(&sql, &refs).map_err(q_err)? {
                let row = row.map_err(q_err)?;
                let id: String = row.get(0).map_err(q_err)?;
                let time_ms: i64 = row.get(1).map_err(q_err)?;
                let updated_ms: i64 = row.get(2).map_err(q_err)?;
                let mag_type: Option<String> = row.get(4).map_err(q_err)?;
                let place: Option<String> = row.get(5).map_err(q_err)?;
                let url: String = row.get(9).map_err(q_err)?;
                rows.push((
                    time_ms,
                    Quake {
                        id: QuakeId::try_from(id).map_err(shape)?,
                        time: rfc3339(time_ms),
                        updated: rfc3339(updated_ms),
                        magnitude: row.get(3).map_err(q_err)?,
                        magnitude_type: mag_type
                            .map(QuakeMagnitudeType::try_from)
                            .transpose()
                            .map_err(shape)?,
                        place: place.map(QuakePlace::try_from).transpose().map_err(shape)?,
                        longitude: row.get(6).map_err(q_err)?,
                        latitude: row.get(7).map_err(q_err)?,
                        depth_km: row.get(8).map_err(q_err)?,
                        url: QuakeUrl::try_from(url).map_err(shape)?,
                    },
                ));
            }
            let next = if rows.len() as u64 > f.limit {
                rows.truncate(f.limit as usize);
                let (t, q) = rows.last().expect("limit is at least 1");
                Some(Cursor::try_from(cursor_of(*t, &q.id)).map_err(shape)?)
            } else {
                None
            };
            Ok(Page {
                quakes: rows.into_iter().map(|(_, q)| q).collect(),
                next,
                state,
            })
        })
        .await
    }

    // ---- the job's, on its own permit

    pub async fn feed_state(&self) -> Result<FeedState, DbError> {
        self.with_job(feed_state).await
    }

    /// A good fetch, in one transaction: the feed's row locked (another
    /// instance's job skips), every feature merged by its USGS ID in one
    /// round trip, then rows older than `keep_days` deleted, then the state.
    /// Only a good fetch gets here, so only a good fetch deletes anything.
    pub async fn write_feed(
        &self,
        feed: Feed,
        keep_days: i64,
    ) -> Result<(FeedState, Written), DbError> {
        self.with_job(move |c, s| {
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
            let binds: Vec<[&dyn ToDbValue; 10]> = feed
                .rows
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
            let now = now_ms();
            let cutoff = now - keep_days * 86_400_000;
            let deleted = c
                .execute(&format!("delete from {s}.quakes where time_ms < :1"), &[&cutoff])
                .map_err(q_err)?
                .rows_affected();
            c.execute(
                &format!(
                    "update {s}.feed_state set checked_ms = :1, fetched_ms = :2, generated_ms = :3, \
                     last_modified = :4, etag = :5, failures = 0, invalid = 0, last_error = null \
                     where source = :6"
                ),
                &[&now, &now, &feed.generated_ms, &feed.last_modified, &feed.etag, &SOURCE],
            )
            .map_err(q_err)?;
            let state = feed_state(c, s)?;
            c.commit().map_err(q_err)?;
            Ok((
                state,
                Written {
                    merged,
                    deleted,
                    ms: t.elapsed().as_millis(),
                },
            ))
        })
        .await
    }

    /// A 304: the data is confirmed current, and nothing else changes.
    pub async fn touch_feed(&self) -> Result<FeedState, DbError> {
        self.with_job(|c, s| {
            lock_feed(c, s)?;
            c.execute(
                &format!(
                    "update {s}.feed_state set checked_ms = :1, failures = 0, invalid = 0, last_error = null \
                     where source = :2"
                ),
                &[&now_ms(), &SOURCE],
            )
            .map_err(q_err)?;
            let state = feed_state(c, s)?;
            c.commit().map_err(q_err)?;
            Ok(state)
        })
        .await
    }

    /// A failed run: counted, with why, and nothing else changed; the rows
    /// stay, however long the source is down.
    pub async fn fail_feed(&self, why: String, invalid: bool) -> Result<FeedState, DbError> {
        self.with_job(move |c, s| {
            lock_feed(c, s)?;
            let why: String = why.chars().take(400).collect();
            c.execute(
                &format!(
                    "update {s}.feed_state set failures = failures + 1, invalid = invalid + :1, \
                     last_error = :2 where source = :3"
                ),
                &[&i64::from(invalid), &why, &SOURCE],
            )
            .map_err(q_err)?;
            let state = feed_state(c, s)?;
            c.commit().map_err(q_err)?;
            Ok(state)
        })
        .await
    }
}

fn q_err(e: oracledb::Error) -> DbError {
    DbError::Query(e.to_string())
}

/// A row that doesn't fit the contract's shape, which the schema's checks
/// should make impossible.
fn shape(e: impl std::fmt::Display) -> DbError {
    DbError::Query(format!("a row doesn't fit the contract: {e}"))
}

fn lock_feed(c: &Connection, s: &str) -> Result<(), DbError> {
    match c.query_row(
        &format!("select source from {s}.feed_state where source = :1 for update nowait"),
        &[&SOURCE],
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
                "select checked_ms, fetched_ms, generated_ms, last_modified, etag, failures, invalid, last_error \
                 from {s}.feed_state where source = :1"
            ),
            &[&SOURCE],
        )
        .map_err(q_err)?;
    Ok(FeedState {
        checked_ms: row.get(0).map_err(q_err)?,
        fetched_ms: row.get(1).map_err(q_err)?,
        generated_ms: row.get(2).map_err(q_err)?,
        last_modified: row.get(3).map_err(q_err)?,
        etag: row.get(4).map_err(q_err)?,
        failures: row.get(5).map_err(q_err)?,
        invalid: row.get(6).map_err(q_err)?,
        last_error: row.get(7).map_err(q_err)?,
    })
}

/// `acquire()`, retried with backoff for about 3 s when the database refuses
/// a session (ORA-02391 at the cap, a listener's refusal, a reset).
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
                    tracing::warn!(error = %e, "no database session");
                    return Err(DbError::Unavailable(e.to_string()));
                }
                tracing::info!(error = %e, "database session refused; retrying");
                std::thread::sleep(wait);
                wait = (wait * 2).min(Duration::from_millis(800));
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn cursors() {
        assert_eq!(
            cursor_of(1797631883794, "us7000u76d"),
            "1797631883794.us7000u76d"
        );
        assert_eq!(
            parse_cursor("1797631883794.us7000u76d"),
            Some((1797631883794, "us7000u76d".into()))
        );
        assert_eq!(parse_cursor("x.us"), None);
        assert_eq!(parse_cursor("12"), None);
    }

    #[tokio::test]
    async fn a_request_waits_for_a_permit_then_is_busy() {
        let p = Permits::new(3, Duration::from_millis(200));
        let a = p.request().await.unwrap();
        let _b = p.request().await.unwrap();
        let t = Instant::now();
        assert!(matches!(p.request().await, Err(DbError::Busy)));
        assert!(t.elapsed() >= Duration::from_millis(200));
        // The job's permit is its own: requests at their limit don't hold it up.
        let j = tokio::time::timeout(Duration::from_millis(50), p.job()).await;
        assert!(j.is_ok());
        drop(j);
        drop(a);
        assert!(p.request().await.is_ok());
    }

    #[tokio::test]
    async fn the_reaper_takes_every_permit_only_when_idle() {
        let p = Permits::new(3, Duration::from_millis(200));
        assert!(
            p.all_if_idle(Duration::from_secs(60)).is_none(),
            "used just now"
        );
        let held = p.request().await.unwrap();
        tokio::time::sleep(Duration::from_millis(30)).await;
        assert!(
            p.all_if_idle(Duration::from_millis(10)).is_none(),
            "one is out"
        );
        drop(held);
        tokio::time::sleep(Duration::from_millis(30)).await;
        let all = p.all_if_idle(Duration::from_millis(10)).expect("idle");
        // While the reaper holds them, nothing starts.
        assert!(matches!(p.request().await, Err(DbError::Busy)));
        drop(all);
        assert!(p.request().await.is_ok());
    }
}
