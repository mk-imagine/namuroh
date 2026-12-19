//! The outbound fetch (#196's rules): a timeout on each attempt (connect 5 s,
//! all of it 30 s, set on the client), at most 3 attempts with backoff and
//! jitter, only on a network error, a 5xx or a 429, honoring `Retry-After`;
//! an honest user agent naming no person (set on the client); a conditional
//! request (`If-Modified-Since`), where a 304 is a success; and the feed
//! checked against `feed.schema.json` before anything is written.

use std::time::Duration;

use jsonschema::Validator;
use rand::Rng;
use reqwest::{StatusCode, header};
use serde_json::Value;

use crate::db::Row;

const SCHEMA: &str = include_str!("../feed.schema.json");
const MAX_BYTES: usize = 5 << 20;
const ATTEMPTS: u32 = 3;
/// A Retry-After longer than this ends the run; the next run tries again.
const MAX_RETRY_AFTER: Duration = Duration::from_secs(60);

pub struct Fetcher {
    http: reqwest::Client,
    url: String,
    schema: Validator,
    backoff: Duration,
}

pub enum Outcome {
    NotModified,
    Feed {
        rows: Vec<Row>,
        generated_ms: i64,
        last_modified: Option<String>,
    },
}

#[derive(Debug)]
pub struct Failure {
    pub attempts: u32,
    pub why: String,
}

impl Fetcher {
    pub fn new(http: reqwest::Client, url: String) -> Fetcher {
        let schema: Value = serde_json::from_str(SCHEMA).expect("feed.schema.json is JSON");
        let schema = jsonschema::draft202012::new(&schema).expect("feed.schema.json is a schema");
        Fetcher {
            http,
            url,
            schema,
            backoff: Duration::from_secs(2),
        }
    }

    /// One run: up to 3 attempts. A refusal that waiting won't fix (another
    /// 4xx, a feed that breaks the schema) isn't retried.
    pub async fn fetch(&self, if_modified_since: Option<&str>) -> Result<Outcome, Failure> {
        let mut attempt = 0;
        loop {
            attempt += 1;
            let mut req = self
                .http
                .get(&self.url)
                .header(header::ACCEPT, "application/geo+json, application/json");
            if let Some(ims) = if_modified_since {
                req = req.header(header::IF_MODIFIED_SINCE, ims);
            }
            let (why, retry_after) = match req.send().await {
                Ok(r) if r.status() == StatusCode::NOT_MODIFIED => return Ok(Outcome::NotModified),
                Ok(r) if r.status() == StatusCode::OK => {
                    let last_modified = r
                        .headers()
                        .get(header::LAST_MODIFIED)
                        .and_then(|v| v.to_str().ok())
                        .map(str::to_string);
                    match r.bytes().await {
                        Ok(b) => {
                            return self.parse(&b, last_modified).map_err(|why| Failure {
                                attempts: attempt,
                                why,
                            });
                        }
                        Err(e) => (format!("reading the body: {e}"), None),
                    }
                }
                Ok(r) => {
                    let s = r.status();
                    if !(s.is_server_error() || s == StatusCode::TOO_MANY_REQUESTS) {
                        return Err(Failure {
                            attempts: attempt,
                            why: format!("status {s}"),
                        });
                    }
                    let ra = r
                        .headers()
                        .get(header::RETRY_AFTER)
                        .and_then(|v| v.to_str().ok())
                        .and_then(|v| v.trim().parse::<u64>().ok())
                        .map(Duration::from_secs);
                    (format!("status {s}"), ra)
                }
                Err(e) => (format!("{e}"), None),
            };
            if attempt >= ATTEMPTS {
                return Err(Failure {
                    attempts: attempt,
                    why,
                });
            }
            let wait = match retry_after {
                Some(ra) if ra > MAX_RETRY_AFTER => {
                    return Err(Failure {
                        attempts: attempt,
                        why: format!("{why}, Retry-After {}s", ra.as_secs()),
                    });
                }
                Some(ra) => ra,
                None => {
                    let base = self.backoff * 2u32.pow(attempt - 1);
                    base.mul_f64(rand::thread_rng().gen_range(0.5..1.5))
                }
            };
            tracing::info!(attempt, why = %why, wait_ms = wait.as_millis() as u64, "fetch failed; retrying");
            tokio::time::sleep(wait).await;
        }
    }

    fn parse(&self, body: &[u8], last_modified: Option<String>) -> Result<Outcome, String> {
        if body.len() > MAX_BYTES {
            return Err(format!("the feed is over {MAX_BYTES} bytes"));
        }
        let v: Value =
            serde_json::from_slice(body).map_err(|e| format!("the feed isn't JSON: {e}"))?;
        if let Some(e) = self.schema.iter_errors(&v).next() {
            return Err(format!(
                "the feed breaks its schema at {}: {e}",
                e.instance_path()
            ));
        }
        let s = |f: &Value, k: &str| f["properties"][k].as_str().map(str::to_string);
        let n = |f: &Value, i: usize| f["geometry"]["coordinates"][i].as_f64().unwrap_or(0.0);
        let rows = v["features"]
            .as_array()
            .expect("checked")
            .iter()
            .map(|f| Row {
                id: f["id"].as_str().expect("checked").to_string(),
                time_ms: f["properties"]["time"].as_i64().expect("checked"),
                updated_ms: f["properties"]["updated"].as_i64().expect("checked"),
                mag: f["properties"]["mag"].as_f64(),
                mag_type: s(f, "magType"),
                place: s(f, "place"),
                lon: n(f, 0),
                lat: n(f, 1),
                depth_km: n(f, 2),
                url: s(f, "url").expect("checked"),
            })
            .collect();
        Ok(Outcome::Feed {
            rows,
            generated_ms: v["metadata"]["generated"].as_i64().expect("checked"),
            last_modified,
        })
    }
}

#[cfg(test)]
mod tests {
    //! Failure handling against a local stub, never USGS.
    use super::*;
    use axum::{http::HeaderMap, response::IntoResponse};
    use std::sync::{
        Arc, Mutex,
        atomic::{AtomicU32, Ordering},
    };
    use std::time::Instant;

    const SAMPLE: &str = include_str!("../testdata/2.5_day.sample.json");

    type Plan = Vec<(u16, Option<&'static str>, String)>;

    /// Answers each request with the next (status, Retry-After, body) of its
    /// plan, the last one repeated; records the headers it got.
    async fn stub(plan: Plan) -> (String, Arc<AtomicU32>, Arc<Mutex<Vec<HeaderMap>>>) {
        let hits = Arc::new(AtomicU32::new(0));
        let seen = Arc::new(Mutex::new(vec![]));
        let (h, sn) = (hits.clone(), seen.clone());
        let app = axum::Router::new().route(
            "/feed",
            axum::routing::get(move |headers: HeaderMap| {
                let (h, sn, plan) = (h.clone(), sn.clone(), plan.clone());
                async move {
                    let i = h.fetch_add(1, Ordering::SeqCst) as usize;
                    sn.lock().unwrap().push(headers);
                    let (status, ra, body) = plan[i.min(plan.len() - 1)].clone();
                    if body == "SLOW" {
                        tokio::time::sleep(Duration::from_secs(5)).await;
                    }
                    let mut r = (StatusCode::from_u16(status).unwrap(), body).into_response();
                    if let Some(ra) = ra {
                        r.headers_mut()
                            .insert(header::RETRY_AFTER, ra.parse().unwrap());
                    }
                    r.headers_mut().insert(
                        header::LAST_MODIFIED,
                        "Fri, 18 Dec 2026 22:42:00 GMT".parse().unwrap(),
                    );
                    r
                }
            }),
        );
        let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let url = format!("http://{}/feed", l.local_addr().unwrap());
        tokio::spawn(async move { axum::serve(l, app).await.unwrap() });
        (url, hits, seen)
    }

    fn fetcher(url: String, timeout: Duration) -> Fetcher {
        let http = reqwest::Client::builder()
            .user_agent("namuroh-quakewatch/0.1 (+https://namuroh.com)")
            .timeout(timeout)
            .build()
            .unwrap();
        let mut f = Fetcher::new(http, url);
        f.backoff = Duration::from_millis(50);
        f
    }

    fn ok() -> (u16, Option<&'static str>, String) {
        (200, None, SAMPLE.to_string())
    }

    #[tokio::test]
    async fn a_good_feed() {
        let (url, hits, seen) = stub(vec![ok()]).await;
        let Ok(Outcome::Feed {
            rows,
            last_modified,
            ..
        }) = fetcher(url, Duration::from_secs(5))
            .fetch(Some("Fri, 18 Dec 2026 22:00:00 GMT"))
            .await
        else {
            panic!("not a feed")
        };
        assert_eq!(rows.len(), 50);
        assert_eq!(
            last_modified.as_deref(),
            Some("Fri, 18 Dec 2026 22:42:00 GMT")
        );
        assert_eq!(hits.load(Ordering::SeqCst), 1);
        let h = &seen.lock().unwrap()[0];
        assert_eq!(
            h["user-agent"],
            "namuroh-quakewatch/0.1 (+https://namuroh.com)"
        );
        assert_eq!(h["if-modified-since"], "Fri, 18 Dec 2026 22:00:00 GMT");
    }

    #[tokio::test]
    async fn not_modified() {
        let (url, _, _) = stub(vec![(304, None, String::new())]).await;
        assert!(matches!(
            fetcher(url, Duration::from_secs(5)).fetch(Some("x")).await,
            Ok(Outcome::NotModified)
        ));
    }

    #[tokio::test]
    async fn three_attempts_on_5xx_then_stops() {
        let (url, hits, _) = stub(vec![(500, None, String::new())]).await;
        let e = fetcher(url, Duration::from_secs(5))
            .fetch(None)
            .await
            .err()
            .unwrap();
        assert_eq!((e.attempts, hits.load(Ordering::SeqCst)), (3, 3));
    }

    #[tokio::test]
    async fn a_503_then_good() {
        let (url, hits, _) = stub(vec![(503, None, String::new()), ok()]).await;
        assert!(
            fetcher(url, Duration::from_secs(5))
                .fetch(None)
                .await
                .is_ok()
        );
        assert_eq!(hits.load(Ordering::SeqCst), 2);
    }

    #[tokio::test]
    async fn retry_after_is_honored() {
        let (url, _, _) = stub(vec![(429, Some("1"), String::new()), ok()]).await;
        let t = Instant::now();
        assert!(
            fetcher(url, Duration::from_secs(5))
                .fetch(None)
                .await
                .is_ok()
        );
        assert!(t.elapsed() >= Duration::from_secs(1));
    }

    #[tokio::test]
    async fn a_long_retry_after_ends_the_run() {
        let (url, hits, _) = stub(vec![(429, Some("3600"), String::new()), ok()]).await;
        assert!(
            fetcher(url, Duration::from_secs(5))
                .fetch(None)
                .await
                .is_err()
        );
        assert_eq!(hits.load(Ordering::SeqCst), 1);
    }

    #[tokio::test]
    async fn a_404_isnt_retried() {
        let (url, hits, _) = stub(vec![(404, None, String::new())]).await;
        assert_eq!(
            fetcher(url, Duration::from_secs(5))
                .fetch(None)
                .await
                .err()
                .unwrap()
                .attempts,
            1
        );
        assert_eq!(hits.load(Ordering::SeqCst), 1);
    }

    #[tokio::test]
    async fn a_timeout_is_retried_three_times() {
        let (url, hits, _) = stub(vec![(200, None, "SLOW".into())]).await;
        let t = Instant::now();
        let e = fetcher(url, Duration::from_millis(300))
            .fetch(None)
            .await
            .err()
            .unwrap();
        assert_eq!((e.attempts, hits.load(Ordering::SeqCst)), (3, 3));
        assert!(t.elapsed() < Duration::from_secs(3), "{:?}", t.elapsed());
    }

    #[tokio::test]
    async fn a_broken_feed_is_refused_whole_and_not_retried() {
        let not_json = (200, None, "<html>maintenance</html>".to_string());
        let lat = (
            200,
            None,
            SAMPLE.replacen("\"coordinates\":[", "\"coordinates\":[0,200,", 1),
        );
        let no_time = (200, None, SAMPLE.replacen("\"time\":", "\"tiempo\":", 1));
        let renamed = (200, None, SAMPLE.replace("\"features\"", "\"items\""));
        for plan in [not_json, lat, no_time, renamed] {
            let (url, hits, _) = stub(vec![plan]).await;
            let e = fetcher(url, Duration::from_secs(5))
                .fetch(None)
                .await
                .err()
                .unwrap();
            assert_eq!(hits.load(Ordering::SeqCst), 1, "{}", e.why);
        }
    }
}
