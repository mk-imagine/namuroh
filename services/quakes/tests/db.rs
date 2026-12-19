//! The database tests, against a throwaway Oracle Free with the repository's
//! migrations applied (test-db.sh), as svc_quakes_app, with exactly the
//! grants and profile production gives it. Each is #[ignore]d, so `cargo
//! test` without a database skips them; test-db.sh runs them one at a time
//! (`--ignored --test-threads=1`). Feeds come from stubs in this process,
//! never USGS. ADMIN_USER (SYSTEM) resets the tables and counts sessions.
//!
//! Environment: DB_DSN, DB_USER, DB_PASSWORD, DB_SCHEMA, ADMIN_USER,
//! ADMIN_PASSWORD.

use std::{
    sync::{
        Arc, Mutex,
        atomic::{AtomicU32, Ordering},
    },
    time::{Duration, Instant},
};

use axum::{
    http::{HeaderMap, StatusCode, header},
    response::IntoResponse,
};
use quakes::{
    db::{Db, DbError, Filter, Settings},
    fetch::Fetcher,
    job::{Job, Ran},
    status::Status,
    time::now_ms,
};

const SAMPLE: &str = include_str!("../testdata/2.5_day.sample.json");

fn env(name: &str) -> String {
    std::env::var(name).unwrap_or_else(|_| panic!("{name} must be set (test-db.sh sets it)"))
}

fn settings(cap: usize, idle: Duration, wait: Duration) -> Settings {
    Settings {
        dsn: env("DB_DSN"),
        user: env("DB_USER"),
        password: env("DB_PASSWORD"),
        schema: env("DB_SCHEMA"),
        cap,
        idle,
        request_wait: wait,
    }
}

fn db() -> Db {
    Db::new(settings(3, Duration::from_secs(60), Duration::from_secs(5)))
}

fn connect(user: &str, password: &str) -> oracledb::Connection {
    let cfg = oracledb::Config::default()
        .set_credentials(user, password)
        .set_connect_string(&env("DB_DSN"))
        .unwrap();
    oracledb::connect(cfg).unwrap()
}

fn admin() -> oracledb::Connection {
    connect(&env("ADMIN_USER"), &env("ADMIN_PASSWORD"))
}

fn runtime() -> oracledb::Connection {
    connect(&env("DB_USER"), &env("DB_PASSWORD"))
}

fn count(c: &oracledb::Connection, sql: &str) -> i64 {
    c.query_row(sql, &[]).unwrap().get(0).unwrap()
}

/// Empty tables and a feed never fetched, as the migrations leave them.
fn reset() {
    let a = admin();
    a.execute("delete from svc_quakes.quakes", &[]).unwrap();
    a.execute(
        "update svc_quakes.feed_state set checked_ms = null, fetched_ms = null, generated_ms = null, \
         last_modified = null, etag = null, failures = 0, invalid = 0, last_error = null",
        &[],
    )
    .unwrap();
    a.commit().unwrap();
}

fn sessions() -> i64 {
    count(
        &admin(),
        "select count(*) from v$session where username = 'SVC_QUAKES_APP'",
    )
}

fn state() -> (Option<i64>, i64, i64, Option<String>, Option<String>) {
    let r = admin()
        .query_row(
            "select checked_ms, failures, invalid, last_error, last_modified from svc_quakes.feed_state",
            &[],
        )
        .unwrap();
    (
        r.get(0).unwrap(),
        r.get(1).unwrap(),
        r.get(2).unwrap(),
        r.get(3).unwrap(),
        r.get(4).unwrap(),
    )
}

fn rows() -> i64 {
    count(&admin(), "select count(*) from svc_quakes.quakes")
}

/// The sample with its times moved on so its newest quake is now; with
/// `n` features, the sample's repeated under new IDs.
fn sample(n: usize, generation: i64) -> String {
    let mut d: serde_json::Value = serde_json::from_str(SAMPLE).unwrap();
    let base = d["features"].as_array().unwrap().clone();
    let shift = now_ms() - d["metadata"]["generated"].as_i64().unwrap();
    let feats: Vec<serde_json::Value> = (0..n)
        .map(|i| {
            let mut f = base[i % base.len()].clone();
            if n > base.len() {
                f["id"] = format!("{}x{i}", f["id"].as_str().unwrap()).into();
            }
            for k in ["time", "updated"] {
                let t = f["properties"][k].as_i64().unwrap();
                f["properties"][k] = (t + shift).into();
            }
            f["properties"]["updated"] =
                (f["properties"]["updated"].as_i64().unwrap() + generation).into();
            f
        })
        .collect();
    d["metadata"]["generated"] = now_ms().into();
    d["metadata"]["count"] = feats.len().into();
    d["features"] = feats.into();
    d.to_string()
}

type Plan = Arc<Mutex<Vec<(u16, String)>>>;

/// A feed answering from its plan, the first entry taken each time and the
/// last one repeated; it records each request's headers.
async fn stub(
    plan: Vec<(u16, String)>,
) -> (String, Plan, Arc<Mutex<Vec<HeaderMap>>>, Arc<AtomicU32>) {
    let plan: Plan = Arc::new(Mutex::new(plan));
    let seen = Arc::new(Mutex::new(vec![]));
    let hits = Arc::new(AtomicU32::new(0));
    let (p, s, h) = (plan.clone(), seen.clone(), hits.clone());
    let app = axum::Router::new().route(
        "/feed",
        axum::routing::get(move |headers: HeaderMap| {
            let (p, s, h) = (p.clone(), s.clone(), h.clone());
            async move {
                h.fetch_add(1, Ordering::SeqCst);
                s.lock().unwrap().push(headers);
                let (status, body) = {
                    let mut p = p.lock().unwrap();
                    if p.len() > 1 {
                        p.remove(0)
                    } else {
                        p[0].clone()
                    }
                };
                let mut r = (StatusCode::from_u16(status).unwrap(), body).into_response();
                r.headers_mut().insert(
                    header::LAST_MODIFIED,
                    "Sat, 19 Dec 2026 08:00:00 GMT".parse().unwrap(),
                );
                r
            }
        }),
    );
    let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let url = format!("http://{}/feed", l.local_addr().unwrap());
    tokio::spawn(async move { axum::serve(l, app).await.unwrap() });
    (url, plan, seen, hits)
}

fn job(db: &Db, url: String, every: Duration) -> Job<Db> {
    Job {
        store: db.clone(),
        fetcher: Fetcher::new(quakes::fetch::client(), url).with_backoff(Duration::from_millis(20)),
        every,
        keep_days: 30,
        status: Arc::new(Status::new()),
    }
}

fn page(limit: u64) -> Filter {
    Filter {
        limit,
        ..Filter::default()
    }
}

// ---- grants

#[test]
#[ignore = "needs Oracle Free: test-db.sh"]
fn the_runtime_user_has_object_grants_on_what_it_uses_and_nothing_else() {
    let a = admin();
    let grants: Vec<String> = a
        .query(
            "select table_name || ' ' || privilege from dba_tab_privs where grantee = 'SVC_QUAKES_APP' order by 1",
            &[],
        )
        .unwrap()
        .map(|r| r.unwrap().get::<String>(0).unwrap())
        .collect();
    assert_eq!(
        grants,
        [
            "FEED_STATE SELECT",
            "FEED_STATE UPDATE",
            "QUAKES DELETE",
            "QUAKES INSERT",
            "QUAKES SELECT",
            "QUAKES UPDATE"
        ]
    );
    assert_eq!(
        count(
            &a,
            "select count(*) from dba_schema_privs where grantee = 'SVC_QUAKES_APP'"
        ),
        0,
        "a schema privilege reaches the migration history and every later table (#224)"
    );
    let sys: Vec<String> = a
        .query(
            "select privilege from dba_sys_privs where grantee = 'SVC_QUAKES_APP'",
            &[],
        )
        .unwrap()
        .map(|r| r.unwrap().get::<String>(0).unwrap())
        .collect();
    assert_eq!(sys, ["CREATE SESSION"]);
    assert_eq!(
        a.query_row(
            "select profile from dba_users where username = 'SVC_QUAKES_APP'",
            &[]
        )
        .unwrap()
        .get::<String>(0)
        .unwrap(),
        "SVC_APP_3"
    );

    let c = runtime();
    for (sql, why) in [
        (
            "select count(*) from svc_quakes.schema_migrations",
            "reads the migration history",
        ),
        (
            "delete from svc_quakes.schema_migrations",
            "rewrites the migration history",
        ),
        (
            "insert into svc_quakes.feed_state (source) values ('other')",
            "adds a source",
        ),
        ("delete from svc_quakes.feed_state", "removes a source"),
        ("create table svc_quakes.x (n number)", "creates a table"),
        ("drop table svc_quakes.quakes", "drops a table"),
        (
            "select count(*) from svc_pages.pages",
            "reads another service's schema",
        ),
    ] {
        let e = c.execute(sql, &[]).err();
        assert!(e.is_some(), "the runtime user {why}: {sql}");
    }
    c.rollback().unwrap();
    assert!(
        c.query_row("select count(*) from svc_quakes.quakes", &[])
            .is_ok()
    );
}

// ---- the job against the database

#[tokio::test]
#[ignore = "needs Oracle Free: test-db.sh"]
async fn a_good_fetch_then_a_304() {
    reset();
    let (url, plan, seen, _) = stub(vec![(200, sample(50, 0)), (304, String::new())]).await;
    let db = db();
    let j = job(&db, url, Duration::from_secs(60));
    assert_eq!(
        j.once().await,
        Ran::Wrote {
            features: 50,
            merged: 50,
            deleted: 0
        }
    );
    let (checked, failures, invalid, _, lm) = state();
    assert!(checked.is_some());
    assert_eq!(
        (failures, invalid, lm.as_deref()),
        (0, 0, Some("Sat, 19 Dec 2026 08:00:00 GMT"))
    );
    assert_eq!(rows(), 50);
    assert_eq!(j.status.get().unwrap().checked_ms, checked);

    // The same feed again, unchanged: merged rows are only those USGS changed.
    plan.lock().unwrap().insert(0, (200, sample(50, 0)));
    tokio::time::sleep(Duration::from_millis(5)).await;
    assert!(matches!(j.once().await, Ran::Wrote { features: 50, .. }));

    tokio::time::sleep(Duration::from_millis(5)).await;
    assert_eq!(j.once().await, Ran::NotModified);
    let (checked2, ..) = state();
    assert!(checked2 > checked, "a 304 moves as_of on");
    assert_eq!(rows(), 50, "and changes nothing else");
    let h = seen.lock().unwrap().clone();
    assert!(h[0].get(header::IF_MODIFIED_SINCE).is_none());
    assert_eq!(
        h[2][header::IF_MODIFIED_SINCE],
        "Sat, 19 Dec 2026 08:00:00 GMT"
    );

    // As of is what reads return.
    let p = db.quakes(page(10)).await.unwrap();
    assert_eq!(p.state.checked_ms, checked2);
    assert_eq!(p.quakes.len(), 10);
}

#[tokio::test]
#[ignore = "needs Oracle Free: test-db.sh"]
async fn a_failed_fetch_writes_nothing_and_deletes_nothing() {
    reset();
    let old = now_ms() - 40 * 86_400_000;
    let (url, plan, _, _) = stub(vec![(200, sample(50, 0))]).await;
    let db = db();
    let j = job(&db, url, Duration::from_secs(60));
    assert!(matches!(j.once().await, Ran::Wrote { .. }));
    // A row older than the 30 days kept, put in by hand.
    let a = admin();
    a.execute(
        "insert into svc_quakes.quakes (id, time_ms, updated_ms, lon, lat, depth_km, url) \
         values ('old1', :1, :2, 0, 0, 10, 'https://example.invalid/old1')",
        &[&old, &old],
    )
    .unwrap();
    a.commit().unwrap();
    let before = state();

    // A feed the schema refuses but the table would take: a Polygon.
    let polygon = sample(50, 7).replacen("\"type\":\"Point\"", "\"type\":\"Polygon\"", 1);
    *plan.lock().unwrap() = vec![(200, polygon)];
    assert_eq!(j.once().await, Ran::Failed { invalid: true });
    assert_eq!(rows(), 51, "nothing merged, and the old row is still there");
    let (checked, failures, invalid, why, _) = state();
    assert_eq!((checked, failures, invalid), (before.0, 1, 1));
    assert!(why.unwrap().contains("schema"), "last_error says why");

    // USGS down: three attempts, a failure counted, invalid as it was.
    *plan.lock().unwrap() = vec![(503, String::new())];
    assert_eq!(j.once().await, Ran::Failed { invalid: false });
    assert_eq!(rows(), 51, "a failed fetch deletes nothing");
    let (_, failures, invalid, why, _) = state();
    assert_eq!((failures, invalid), (2, 1));
    assert!(why.unwrap().contains("503"));
    let p = db.quakes(page(500)).await.unwrap();
    assert_eq!(
        p.state.checked_ms, before.0,
        "as_of stays at the last good data"
    );
    assert_eq!(p.quakes.len(), 51, "readers still get the last good data");

    // Back: the old row goes, in the same transaction as the merge.
    *plan.lock().unwrap() = vec![(200, sample(50, 9))];
    assert_eq!(
        j.once().await,
        Ran::Wrote {
            features: 50,
            merged: 50,
            deleted: 1
        }
    );
    assert_eq!(rows(), 50);
    let (_, failures, invalid, why, _) = state();
    assert_eq!((failures, invalid, why), (0, 0, None));
}

#[tokio::test]
#[ignore = "needs Oracle Free: test-db.sh"]
async fn three_invalid_runs_in_a_row_are_counted_for_the_alarm() {
    reset();
    let (url, _, _, _) = stub(vec![(200, "<html>maintenance</html>".into())]).await;
    let db = db();
    let j = job(&db, url, Duration::from_secs(60));
    for _ in 0..3 {
        assert_eq!(j.once().await, Ran::Failed { invalid: true });
    }
    let (checked, failures, invalid, ..) = state();
    assert_eq!((checked, failures, invalid), (None, 3, 3));
    let r = j.status.report().unwrap();
    assert_eq!(r["invalid"], 3);
    assert_eq!(rows(), 0);
}

#[tokio::test]
#[ignore = "needs Oracle Free: test-db.sh"]
async fn a_second_instance_skips_while_the_row_is_locked() {
    reset();
    let (url, _, _, _) = stub(vec![(200, sample(50, 0))]).await;
    let db = db();
    let j = job(&db, url, Duration::from_secs(60));
    // Another instance's write, holding the row.
    let other = runtime();
    other
        .query_row(
            "select source from svc_quakes.feed_state where source = 'usgs' for update",
            &[],
        )
        .unwrap();
    assert_eq!(j.once().await, Ran::Skipped);
    assert_eq!(rows(), 0, "it wrote nothing");
    other.rollback().unwrap();
    assert!(matches!(j.once().await, Ran::Wrote { .. }));
    assert_eq!(rows(), 50);
}

// ---- reads

#[tokio::test]
#[ignore = "needs Oracle Free: test-db.sh"]
async fn filters_and_pages() {
    reset();
    let (url, _, _, _) = stub(vec![(200, sample(50, 0))]).await;
    let db = db();
    assert!(matches!(
        job(&db, url, Duration::from_secs(60)).once().await,
        Ran::Wrote { .. }
    ));
    let all = db.quakes(page(500)).await.unwrap().quakes;
    assert_eq!(all.len(), 50);
    assert!(
        all.windows(2).all(|w| w[0].time >= w[1].time),
        "newest first"
    );
    let some_without = all
        .iter()
        .any(|q| q.magnitude.is_none() || q.place.is_none());
    let _ = some_without; // the sample may or may not hold one; both read back

    let big = db
        .quakes(Filter {
            min_magnitude: Some(4.5),
            ..page(500)
        })
        .await
        .unwrap()
        .quakes;
    assert!(!big.is_empty() && big.len() < 50);
    assert!(big.iter().all(|q| q.magnitude.unwrap() >= 4.5));

    let boxed = db
        .quakes(Filter {
            min_latitude: Some(30.0),
            max_latitude: Some(45.0),
            min_longitude: Some(-130.0),
            max_longitude: Some(-110.0),
            ..page(500)
        })
        .await
        .unwrap()
        .quakes;
    assert!(!boxed.is_empty());
    assert!(
        boxed.iter().all(
            |q| (30.0..=45.0).contains(&q.latitude) && (-130.0..=-110.0).contains(&q.longitude)
        )
    );

    // Across the antimeridian: east of 170 or west of -170.
    let across = db
        .quakes(Filter {
            min_longitude: Some(170.0),
            max_longitude: Some(-170.0),
            ..page(500)
        })
        .await
        .unwrap()
        .quakes;
    let want = all
        .iter()
        .filter(|q| q.longitude >= 170.0 || q.longitude <= -170.0)
        .count();
    assert_eq!(across.len(), want);
    assert!(
        across
            .iter()
            .all(|q| q.longitude >= 170.0 || q.longitude <= -170.0)
    );

    // Time: since inclusive, until exclusive.
    let pivot = quakes::time::parse_ms(&all[10].time).unwrap();
    let since = db
        .quakes(Filter {
            since_ms: Some(pivot),
            ..page(500)
        })
        .await
        .unwrap()
        .quakes;
    let until = db
        .quakes(Filter {
            until_ms: Some(pivot),
            ..page(500)
        })
        .await
        .unwrap()
        .quakes;
    assert_eq!(since.len() + until.len(), 50);
    assert!(since.iter().any(|q| q.id == all[10].id));

    // Pages of 7 cover everything once, in order, then stop.
    let mut seen = vec![];
    let mut after = None;
    loop {
        let p = db
            .quakes(Filter {
                after: after.clone(),
                ..page(7)
            })
            .await
            .unwrap();
        assert!(p.quakes.len() <= 7);
        seen.extend(p.quakes.iter().map(|q| q.id.to_string()));
        match p.next {
            Some(c) => after = quakes::db::parse_cursor(&c),
            None => break,
        }
    }
    assert_eq!(
        seen,
        all.iter().map(|q| q.id.to_string()).collect::<Vec<_>>()
    );
    // Exactly a full last page has no next.
    assert!(db.quakes(page(50)).await.unwrap().next.is_none());
    assert!(db.quakes(page(49)).await.unwrap().next.is_some());
}

#[tokio::test]
#[ignore = "needs Oracle Free: test-db.sh"]
async fn coordinates_read_back_bit_for_bit() {
    reset();
    let mut d: serde_json::Value = serde_json::from_str(&sample(1, 0)).unwrap();
    d["features"][0]["geometry"]["coordinates"] =
        serde_json::json!([-179.99999999999997, 0.30000000000000004, -3.5]);
    d["features"][0]["properties"]["mag"] = serde_json::json!(2.0000000000000004);
    let (url, _, _, _) = stub(vec![(200, d.to_string())]).await;
    let db = db();
    assert!(matches!(
        job(&db, url, Duration::from_secs(60)).once().await,
        Ran::Wrote { .. }
    ));
    let q = &db.quakes(page(1)).await.unwrap().quakes[0];
    assert_eq!(
        (q.longitude, q.latitude, q.depth_km),
        (-179.99999999999997, 0.30000000000000004, -3.5)
    );
    assert_eq!(q.magnitude, Some(2.0000000000000004));
}

// ---- the pool (ADR 0010)

/// A request that holds its session for `secs`.
async fn hold(db: &Db, secs: f64, job: bool) -> Result<(), DbError> {
    let f = move |c: &oracledb::Connection, _: &str| {
        c.execute("begin dbms_session.sleep(:1); end;", &[&secs])
            .map(|_| ())
            .map_err(|e| DbError::Query(e.to_string()))
    };
    if job {
        db.with_job(f).await
    } else {
        db.with_request(f).await
    }
}

#[tokio::test]
#[ignore = "needs Oracle Free: test-db.sh"]
async fn no_session_at_start_and_none_once_idle() {
    let db = Db::new(settings(3, Duration::from_secs(2), Duration::from_secs(5)));
    let (stop_tx, stop_rx) = tokio::sync::watch::channel(false);
    let reaper = tokio::spawn(db.clone().reap(stop_rx));
    tokio::time::sleep(Duration::from_millis(500)).await;
    assert_eq!(sessions(), 0, "a quiet service holds no session");
    db.quakes(page(1)).await.unwrap();
    assert_eq!(sessions(), 1);
    let t = Instant::now();
    while sessions() > 0 && t.elapsed() < Duration::from_secs(10) {
        tokio::time::sleep(Duration::from_millis(250)).await;
    }
    assert_eq!(sessions(), 0, "the reaper closed the idle pool");
    println!(
        "idle sessions closed {:?} after the last use (reaper 2 s)",
        t.elapsed()
    );
    db.quakes(page(1)).await.unwrap();
    assert_eq!(db.pools_opened(), 2, "the next call opened a new pool");
    stop_tx.send(true).unwrap();
    reaper.await.unwrap();
    db.close().await;
}

#[tokio::test]
#[ignore = "needs Oracle Free: test-db.sh"]
async fn at_most_the_cap_with_the_job_its_own_and_requests_busy_past_the_wait() {
    let db = Db::new(settings(
        3,
        Duration::from_secs(60),
        Duration::from_millis(1_500),
    ));
    let mut tasks = vec![];
    for i in 0..4 {
        let db = db.clone();
        tasks.push(tokio::spawn(
            async move { (i, hold(&db, 3.0, false).await) },
        ));
    }
    let jdb = db.clone();
    let job = tokio::spawn(async move { hold(&jdb, 2.0, true).await });
    tokio::time::sleep(Duration::from_millis(1_000)).await;
    let peak = sessions();
    assert_eq!(peak, 3, "2 for requests and 1 for the job");
    let mut busy = 0;
    for t in tasks {
        match t.await.unwrap() {
            (_, Ok(())) => {}
            (_, Err(DbError::Busy)) => busy += 1,
            (i, Err(e)) => panic!("request {i}: {e}"),
        }
    }
    assert_eq!(
        busy, 2,
        "two waited past 1.5 s for a permit and got 503's Busy"
    );
    job.await.unwrap().unwrap();
    db.close().await;
}

#[tokio::test]
#[ignore = "needs Oracle Free: test-db.sh"]
async fn the_profile_refuses_a_pool_set_over_its_cap() {
    // 5: 4 request permits, over svc_app_3's 3 sessions.
    let db = Db::new(settings(
        5,
        Duration::from_secs(60),
        Duration::from_secs(10),
    ));
    let tasks: Vec<_> = (0..4)
        .map(|_| {
            let db = db.clone();
            tokio::spawn(async move { hold(&db, 5.0, false).await })
        })
        .collect();
    let mut refused = vec![];
    for t in tasks {
        if let Err(e) = t.await.unwrap() {
            refused.push(e.to_string());
        }
    }
    assert_eq!(refused.len(), 1, "{refused:?}");
    assert!(
        refused[0].contains("2391"),
        "ORA-02391, retried, then given up: {}",
        refused[0]
    );
    db.close().await;
}

#[tokio::test]
#[ignore = "needs Oracle Free: test-db.sh"]
async fn a_wrong_password_isnt_retried() {
    let mut s = settings(3, Duration::from_secs(60), Duration::from_secs(5));
    s.password = "not the password".into();
    let db = Db::new(s);
    let t = Instant::now();
    let e = db.quakes(page(1)).await.err().unwrap();
    assert!(e.to_string().contains("1017"), "{e}");
    assert!(
        t.elapsed() < Duration::from_millis(2_500),
        "{:?}",
        t.elapsed()
    );
}

/// ADR 0010's measurement, as the spike made it: the job writing 500 rows
/// every 2 s beside 8 readers with no pause, sessions counted every 0.2 s.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
#[ignore = "needs Oracle Free: test-db.sh"]
async fn sessions_under_load_with_the_job_writing() {
    reset();
    let db = db();
    let (url, plan, _, _) = stub(vec![(200, sample(500, 0))]).await;
    {
        let plan = plan.clone();
        tokio::spawn(async move {
            for g in 1..=i64::MAX {
                tokio::time::sleep(Duration::from_millis(500)).await;
                *plan.lock().unwrap() = vec![(200, sample(500, g))];
            }
        });
    }
    let (stop_tx, stop_rx) = tokio::sync::watch::channel(false);
    let j = Job {
        store: db.clone(),
        fetcher: Fetcher::new(quakes::fetch::client(), url),
        every: Duration::from_secs(2),
        keep_days: 30,
        status: Arc::new(Status::new()),
    };
    let status = j.status.clone();
    let job = tokio::spawn(j.run(stop_rx.clone()));
    let load = Duration::from_secs(30);
    let start = Instant::now();
    let readers: Vec<_> = (0..8)
        .map(|i| {
            let db = db.clone();
            tokio::spawn(async move {
                let (mut ok, mut failed, mut ms) = (0u64, 0u64, vec![]);
                while start.elapsed() < load {
                    let f = match i % 4 {
                        0 => page(100),
                        1 => Filter {
                            min_magnitude: Some(4.0),
                            ..page(50)
                        },
                        2 => Filter {
                            min_longitude: Some(170.0),
                            max_longitude: Some(-170.0),
                            ..page(100)
                        },
                        _ => Filter {
                            min_latitude: Some(0.0),
                            ..page(500)
                        },
                    };
                    let t = Instant::now();
                    match db.quakes(f).await {
                        Ok(_) => ok += 1,
                        Err(e) => {
                            eprintln!("reader {i}: {e}");
                            failed += 1
                        }
                    }
                    ms.push(t.elapsed().as_secs_f64() * 1000.0);
                }
                (ok, failed, ms)
            })
        })
        .collect();
    let mut peak = 0;
    let mut samples = 0;
    while start.elapsed() < load {
        peak = peak.max(tokio::task::spawn_blocking(sessions).await.unwrap());
        samples += 1;
        tokio::time::sleep(Duration::from_millis(200)).await;
    }
    let (mut ok, mut failed, mut ms) = (0, 0, vec![]);
    for r in readers {
        let (o, f, m) = r.await.unwrap();
        ok += o;
        failed += f;
        ms.extend(m);
    }
    stop_tx.send(true).unwrap();
    job.await.unwrap();
    ms.sort_by(f64::total_cmp);
    let pct = |p: f64| ms[((ms.len() as f64 * p) as usize).min(ms.len() - 1)];
    let s = status.get().unwrap();
    println!(
        "MEASURED: peak {peak} sessions in {samples} samples over {load:?}; {ok} reads ok, {failed} failed; \
         p50 {:.1} ms, p95 {:.1} ms; job failures {}; rows {}",
        pct(0.5),
        pct(0.95),
        s.failures,
        rows()
    );
    assert!(peak <= 3, "peak {peak}: over the cap");
    assert_eq!(failed, 0);
    assert_eq!(s.failures, 0);
    assert!(rows() >= 500);
    db.close().await;
}
