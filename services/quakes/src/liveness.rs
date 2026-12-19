//! The service's own probes, apart from its API: a second listener on the
//! container's loopback alone, so no other container, and no request through
//! the gateway, reaches it, and it logs nothing (as pages' and whoami's
//! since #236: a probe every 2 s otherwise adds about 37,000 lines a day).
//! - `GET /`: 200 while the API's listener is up, for Compose's healthcheck
//!   (`quakes healthcheck`);
//! - `GET /feed`: the feed's state as the job last saw it (`status.rs`),
//!   503 until known, for `quakes feed-status`.
//!
//! Neither touches the database: a probe holds no session.

use std::{
    sync::{
        Arc,
        atomic::{AtomicBool, Ordering},
    },
    time::Duration,
};

use axum::{
    Json, Router,
    extract::State,
    http::{StatusCode, header},
    response::{IntoResponse, Response},
    routing::get,
};
use tokio::io::{AsyncReadExt, AsyncWriteExt};

use crate::status::Status;

pub const ADDR: &str = "127.0.0.1:8081";

pub struct Probe {
    pub up: AtomicBool,
    pub status: Arc<Status>,
}

pub fn router(probe: Arc<Probe>) -> Router {
    Router::new()
        .route("/", get(live))
        .route("/feed", get(feed))
        .with_state(probe)
}

async fn live(State(p): State<Arc<Probe>>) -> Response {
    let (status, body) = if p.up.load(Ordering::Relaxed) {
        (StatusCode::OK, "ok\n")
    } else {
        (StatusCode::SERVICE_UNAVAILABLE, "not listening\n")
    };
    (status, [(header::CACHE_CONTROL, "no-store")], body).into_response()
}

async fn feed(State(p): State<Arc<Probe>>) -> Response {
    match p.status.report() {
        Some(r) => ([(header::CACHE_CONTROL, "no-store")], Json(r)).into_response(),
        None => (
            StatusCode::SERVICE_UNAVAILABLE,
            "the job hasn't read the feed's state yet\n",
        )
            .into_response(),
    }
}

/// One GET to the listener, HTTP/1.0, within 3 s: the status and the body.
pub async fn ask(addr: &str, path: &str) -> Result<(u16, String), String> {
    let attempt = async {
        let mut s = tokio::net::TcpStream::connect(addr)
            .await
            .map_err(|e| format!("connecting to {addr}: {e}"))?;
        s.write_all(format!("GET {path} HTTP/1.0\r\nHost: localhost\r\n\r\n").as_bytes())
            .await
            .map_err(|e| e.to_string())?;
        let mut buf = Vec::new();
        s.read_to_end(&mut buf).await.map_err(|e| e.to_string())?;
        let text = String::from_utf8_lossy(&buf).to_string();
        let (head, body) = text.split_once("\r\n\r\n").ok_or("no answer")?;
        let status = head
            .split_whitespace()
            .nth(1)
            .and_then(|s| s.parse().ok())
            .ok_or("no status")?;
        Ok((status, body.to_string()))
    };
    tokio::time::timeout(Duration::from_secs(3), attempt)
        .await
        .map_err(|_| format!("{addr} didn't answer within 3 s"))?
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::db::FeedState;

    #[tokio::test]
    async fn answers_from_memory() {
        let probe = Arc::new(Probe {
            up: AtomicBool::new(false),
            status: Arc::new(Status::new()),
        });
        let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = l.local_addr().unwrap().to_string();
        let app = router(probe.clone());
        tokio::spawn(async move { axum::serve(l, app).await.unwrap() });
        assert_eq!(ask(&addr, "/").await.unwrap().0, 503);
        assert_eq!(ask(&addr, "/feed").await.unwrap().0, 503);
        probe.up.store(true, Ordering::Relaxed);
        probe.status.set(FeedState {
            checked_ms: Some(42),
            ..FeedState::default()
        });
        assert_eq!(ask(&addr, "/").await.unwrap(), (200, "ok\n".into()));
        let (status, body) = ask(&addr, "/feed").await.unwrap();
        assert_eq!(status, 200);
        let v: serde_json::Value = serde_json::from_str(&body).unwrap();
        assert_eq!(v["checked_ms"], 42);
        assert!(ask("127.0.0.1:1", "/").await.is_err());
    }
}
