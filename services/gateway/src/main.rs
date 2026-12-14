//! namuroh's gateway (ADR 0006): the only part of the platform that runs the
//! full browser sign-in. It keeps sessions in Redis, never gives tokens to the
//! browser, and forwards each request with a token for its service alone.
//! Services check that token themselves (ADR 0007).
//!
//! `gateway healthcheck` asks a running gateway on this machine for
//! `/healthz`, for container health checks (the image has no shell).

mod config;
mod oidc;
mod refresh;
mod store;
mod web;

use std::{sync::Arc, time::Duration};

use tokio::io::{AsyncReadExt, AsyncWriteExt};

const LISTEN: &str = "0.0.0.0:8000";

#[tokio::main]
async fn main() {
    if std::env::args().nth(1).as_deref() == Some("healthcheck") {
        std::process::exit(if healthcheck().await { 0 } else { 1 });
    }
    tracing_subscriber::fmt()
        .json()
        .with_env_filter(
            tracing_subscriber::EnvFilter::try_from_default_env().unwrap_or_else(|_| "info".into()),
        )
        .init();
    if let Err(e) = run().await {
        tracing::error!(error = %e, "the gateway stopped");
        std::process::exit(1);
    }
}

async fn run() -> Result<(), String> {
    let cfg = config::Config::from_env()?;
    let extra_ca = extra_ca()?;
    let with_ca = |b: reqwest::ClientBuilder| match &extra_ca {
        Some(ca) => b.add_root_certificate(ca.clone()),
        None => b,
    };
    let http = with_ca(reqwest::ClientBuilder::new())
        .redirect(reqwest::redirect::Policy::none())
        .timeout(Duration::from_secs(10))
        .build()
        .map_err(|e| e.to_string())?;
    let upstream = with_ca(reqwest::ClientBuilder::new())
        .redirect(reqwest::redirect::Policy::none())
        .connect_timeout(Duration::from_secs(5))
        .build()
        .map_err(|e| e.to_string())?;
    let store = store::Store::connect(&cfg.redis_url)
        .await
        .map_err(|e| format!("Redis: {e}"))?;
    let issuer = oidc::Issuer::discover(cfg.clone(), http).await;
    tracing::info!(issuer = %cfg.issuer, public_url = %cfg.public_url, services = cfg.services.len(), "gateway ready");

    let app = Arc::new(web::App {
        cfg,
        issuer,
        store,
        upstream,
    });
    let listener = tokio::net::TcpListener::bind(LISTEN)
        .await
        .map_err(|e| e.to_string())?;
    axum::serve(listener, web::router(app))
        .with_graceful_shutdown(shutdown())
        .await
        .map_err(|e| e.to_string())
}

/// EXTRA_CA_FILE: one more CA to trust, in PEM, beside the usual roots. The
/// local stack sets it to Caddy's own CA, since Let's Encrypt can't issue
/// certificates for its names; production leaves it unset.
fn extra_ca() -> Result<Option<reqwest::Certificate>, String> {
    let Ok(path) = std::env::var("EXTRA_CA_FILE") else {
        return Ok(None);
    };
    let pem = std::fs::read(&path).map_err(|e| format!("EXTRA_CA_FILE {path}: {e}"))?;
    let ca =
        reqwest::Certificate::from_pem(&pem).map_err(|e| format!("EXTRA_CA_FILE {path}: {e}"))?;
    tracing::info!(path = %path, "trusting an extra CA");
    Ok(Some(ca))
}

/// SIGTERM (a container stop) or SIGINT: finish what's in flight, then stop.
async fn shutdown() {
    let mut term = tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate())
        .expect("a SIGTERM handler");
    tokio::select! {
        _ = term.recv() => {}
        _ = tokio::signal::ctrl_c() => {}
    }
    tracing::info!("stopping");
}

/// GET /healthz on this machine; true on 200.
async fn healthcheck() -> bool {
    let attempt = async {
        let mut s = tokio::net::TcpStream::connect("127.0.0.1:8000")
            .await
            .ok()?;
        s.write_all(b"GET /healthz HTTP/1.0\r\nHost: localhost\r\n\r\n")
            .await
            .ok()?;
        let mut buf = [0u8; 32];
        let n = s.read(&mut buf).await.ok()?;
        Some(buf[..n].starts_with(b"HTTP/1.0 200") || buf[..n].starts_with(b"HTTP/1.1 200"))
    };
    tokio::time::timeout(Duration::from_secs(3), attempt)
        .await
        .ok()
        .flatten()
        .unwrap_or(false)
}
