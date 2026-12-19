//! Quake watch's process (`lib.rs` has the parts).
//!   quakes               the service: the API on 8080, its probes on
//!                        127.0.0.1:8081, the feed's job, the pool's reaper
//!   quakes healthcheck   exit 0 if the API is listening (Compose's check)
//!   quakes feed-status   print the data's age in hours and the runs in a row
//!                        that failed validation, `0.3 0`, for the hourly
//!                        staleness check; exit 1 while unknown
//! On SIGTERM: the API stops taking requests and finishes those in flight,
//! then the job drops a fetch in flight or finishes its write (within 8 s,
//! inside Docker's 10), then the pool closes its sessions.

use std::{
    sync::{Arc, atomic::AtomicBool, atomic::Ordering},
    time::Duration,
};

use quakes::{check, config, db, fetch, job, liveness, log, status, time, web};
use tokio::sync::watch;

#[tokio::main]
async fn main() {
    match std::env::args().nth(1).as_deref() {
        None => {}
        Some("healthcheck") => {
            let ok = matches!(liveness::ask(liveness::ADDR, "/").await, Ok((200, _)));
            std::process::exit(if ok { 0 } else { 1 });
        }
        Some("feed-status") => std::process::exit(feed_status().await),
        Some(other) => {
            eprintln!("usage: quakes [healthcheck | feed-status], not {other:?}");
            std::process::exit(2);
        }
    }
    log::init();
    if let Err(e) = run().await {
        tracing::error!(error = %e, "quake watch stopped");
        std::process::exit(1);
    }
}

async fn feed_status() -> i32 {
    let line = match liveness::ask(liveness::ADDR, "/feed").await {
        Ok((200, body)) => serde_json::from_str(&body)
            .map_err(|e| format!("/feed's answer isn't JSON: {e}"))
            .and_then(|v| status::age_line(&v, time::now_ms())),
        Ok((code, body)) => Err(format!("/feed answered {code}: {}", body.trim())),
        Err(e) => Err(e),
    };
    match line {
        Ok(l) => {
            println!("{l}");
            0
        }
        Err(e) => {
            eprintln!("quakes feed-status: {e}");
            1
        }
    }
}

async fn run() -> Result<(), String> {
    let cfg = config::Config::from_env()?;
    let (cap, every) = (cfg.db.cap, cfg.every);
    let db = db::Db::new(cfg.db);
    let status = Arc::new(status::Status::new());
    let (stop_tx, stop_rx) = watch::channel(false);

    let reaper = tokio::spawn(db.clone().reap(stop_rx.clone()));
    let job = job::Job {
        store: db.clone(),
        fetcher: fetch::Fetcher::new(fetch::client(), cfg.feed_url.clone()),
        every,
        keep_days: cfg.keep_days,
        status: status.clone(),
    };
    let job_task = tokio::spawn(job.run(stop_rx.clone()));

    let app = Arc::new(web::App {
        db: db.clone(),
        contract: check::Contract::load(),
    });
    let listener = tokio::net::TcpListener::bind("0.0.0.0:8080")
        .await
        .map_err(|e| format!("listen on 8080: {e}"))?;
    let probe = Arc::new(liveness::Probe {
        up: AtomicBool::new(false),
        status,
    });
    let probes = tokio::net::TcpListener::bind(liveness::ADDR)
        .await
        .map_err(|e| format!("listen on {}: {e}", liveness::ADDR))?;
    let probe_task = tokio::spawn({
        let router = liveness::router(probe.clone());
        async move { axum::serve(probes, router).await }
    });
    probe.up.store(true, Ordering::Relaxed);
    tracing::info!(cap, every_s = every.as_secs(), feed = %cfg.feed_url, user_agent = fetch::USER_AGENT, "quake watch listening on 8080");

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
        .map_err(|e| format!("serve: {e}"))?;
    probe.up.store(false, Ordering::Relaxed);

    let t = std::time::Instant::now();
    if tokio::time::timeout(Duration::from_secs(8), job_task)
        .await
        .is_err()
    {
        tracing::warn!("the job didn't stop within 8 s");
    }
    let _ = reaper.await;
    db.close().await;
    probe_task.abort();
    tracing::info!(
        ms = t.elapsed().as_millis() as u64,
        "stopped: the API, then the job, then the pool"
    );
    Ok(())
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
