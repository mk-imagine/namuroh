//! Quake watch, reduced to Stage 3's unknowns (throwaway). An axum service with
//! a contract (`contract/`), ADR 0007's token checks, Oracle's beta `oracledb`
//! crate behind a pool with an idle reaper, and a scheduled fetch of USGS's
//! feed inside the service. Not the real service.

mod check;
mod contract;
mod db;
mod fetch;
mod job;
mod time;
mod token;
mod web;

use std::{sync::Arc, time::Duration};

use tokio::sync::watch;

fn env(name: &str, default: &str) -> String {
    std::env::var(name).unwrap_or_else(|_| default.to_string())
}

fn secs(name: &str, default: u64) -> Duration {
    Duration::from_secs_f64(
        env(name, &default.to_string())
            .parse::<f64>()
            .unwrap_or_else(|_| panic!("{name} must be a number of seconds")),
    )
}

#[tokio::main]
async fn main() {
    tracing_subscriber::fmt()
        .json()
        .with_env_filter(
            tracing_subscriber::EnvFilter::try_from_default_env().unwrap_or_else(|_| "info".into()),
        )
        .init();

    let password = match std::env::var("DB_PASSWORD_FILE") {
        Ok(path) => std::fs::read_to_string(&path)
            .unwrap_or_else(|e| panic!("DB_PASSWORD_FILE {path}: {e}"))
            .trim_end_matches('\n')
            .to_string(),
        Err(_) => env("DB_PASSWORD", ""),
    };
    let cap: usize = env("DB_POOL_MAX", "3").parse().expect("DB_POOL_MAX");
    let db = db::Db::new(db::Settings {
        dsn: env("DB_DSN", ""),
        user: env("DB_USER", ""),
        password,
        schema: env("DB_SCHEMA", "svc_quakes"),
        cap,
        // 0 turns the reaper off: the crate's own pool never closes idle
        // connections (ADR 0010, #12).
        idle: secs("DB_IDLE_TIMEOUT", 60),
        request_wait: secs("DB_REQUEST_WAIT", 5),
    });

    let http = reqwest::Client::builder()
        .user_agent(env(
            "USER_AGENT",
            "namuroh-quakewatch/0.1 (+https://namuroh.com)",
        ))
        .connect_timeout(Duration::from_secs(5))
        .timeout(Duration::from_secs(30))
        .redirect(reqwest::redirect::Policy::none())
        .build()
        .expect("an HTTP client");

    let keys = token::Keys::new(
        http.clone(),
        env("TOKEN_KEYS_URL", ""),
        secs("TOKEN_KEYS_REFRESH", 900),
        secs("TOKEN_UNKNOWN_KID_EVERY", 60),
    );
    let checker = token::Checker::new(
        keys.clone(),
        env("TOKEN_ISSUER", ""),
        env("TOKEN_AUDIENCE", "quakes"),
        env("TOKEN_GROUP", "quakes"),
    );

    let (stop_tx, stop_rx) = watch::channel(false);
    let keys_task = tokio::spawn(keys.clone().run(stop_rx.clone()));
    let reaper = tokio::spawn(db.clone().reap(stop_rx.clone()));

    let fetcher = fetch::Fetcher::new(
        http,
        env(
            "FEED_URL",
            "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/2.5_day.geojson",
        ),
    );
    let job = job::Job {
        db: db.clone(),
        fetcher,
        every: secs("JOB_EVERY", 900),
        keep_days: env("KEEP_DAYS", "30").parse().expect("KEEP_DAYS"),
    };
    let job_task = tokio::spawn(job.run(stop_rx.clone()));

    let app = Arc::new(web::App {
        db: db.clone(),
        checker,
        contract: check::Contract::load(),
    });
    let listener = tokio::net::TcpListener::bind("0.0.0.0:8080")
        .await
        .expect("listen on 8080");
    tracing::info!(cap, "quakes spike ready");

    let mut rx = stop_rx.clone();
    tokio::spawn(async move {
        signal().await;
        let _ = stop_tx.send(true);
    });
    axum::serve(listener, web::router(app))
        .with_graceful_shutdown(async move {
            let _ = rx.wait_for(|s| *s).await;
        })
        .await
        .expect("serve");

    // The job finishes a write it has started; a fetch in flight is dropped.
    let t = std::time::Instant::now();
    if tokio::time::timeout(Duration::from_secs(8), job_task)
        .await
        .is_err()
    {
        tracing::warn!("the job didn't stop within 8 s");
    }
    keys_task.abort();
    let _ = reaper.await;
    db.close().await;
    tracing::info!(
        ms = t.elapsed().as_millis() as u64,
        "stopped: the server, then the job and the pool"
    );
}

/// SIGTERM (a container stop) or SIGINT.
async fn signal() {
    let mut term = tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate())
        .expect("a SIGTERM handler");
    tokio::select! {
        _ = term.recv() => {}
        _ = tokio::signal::ctrl_c() => {}
    }
    tracing::info!("stopping");
}
