//! The outbound fetch, under ADR 0021's rules. Each attempt connects within
//! 5 s and finishes within 30 s (set on the client, with the user agent);
//! sends `If-Modified-Since` and `If-None-Match` from the last good fetch,
//! where a 304 is a success; accepts gzip; and reads at most 5 MiB. A run
//! makes at most 3 attempts, retrying only a network error, a timeout, a 5xx
//! or a 429, after 2 s then 4 s (each times a random 0.5 to 1.5), or after
//! `Retry-After` in seconds up to 60 s; a longer one ends the run. Any other
//! status ends the run at once, and so does a body that fails validation:
//! the body is checked against `feed.schema.json` before anything is built
//! from it, and refused whole.

use std::time::Duration;

use jsonschema::Validator;
use reqwest::{StatusCode, header};
use serde_json::Value;

const SCHEMA: &str = include_str!("../feed.schema.json");
/// ADR 0021's size cap for USGS's day feed (about 36 KB; 5.6 KB gzipped),
/// counted after decompression.
pub const MAX_BYTES: usize = 5 << 20;
const ATTEMPTS: u32 = 3;
/// A Retry-After longer than this ends the run; the next run tries again.
const MAX_RETRY_AFTER: Duration = Duration::from_secs(60);

/// `namuroh-<service>/<version> (+https://namuroh.com)`, naming no person.
pub const USER_AGENT: &str = concat!(
    "namuroh-quakes/",
    env!("CARGO_PKG_VERSION"),
    " (+https://namuroh.com)"
);

/// The HTTP client every fetch uses: its timeouts and user agent apply to
/// every request it makes, and it follows no redirect (a 3xx ends the run).
pub fn client() -> reqwest::Client {
    reqwest::Client::builder()
        .user_agent(USER_AGENT)
        .connect_timeout(Duration::from_secs(5))
        .timeout(Duration::from_secs(30))
        .redirect(reqwest::redirect::Policy::none())
        .build()
        .expect("an HTTP client")
}

pub struct Fetcher {
    http: reqwest::Client,
    url: String,
    schema: Validator,
    backoff: Duration,
}

/// One feature, as the job writes it.
#[derive(Clone, Debug, PartialEq)]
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

/// A good fetch's contents, validated.
#[derive(Clone, Debug)]
pub struct Feed {
    pub rows: Vec<Row>,
    pub generated_ms: i64,
    pub last_modified: Option<String>,
    pub etag: Option<String>,
}

#[derive(Debug)]
pub enum Outcome {
    /// 304: the data is confirmed current.
    NotModified,
    Feed(Feed),
}

#[derive(Debug)]
pub struct Failure {
    pub attempts: u32,
    pub why: String,
    /// The body failed validation (not JSON, too large, or against the
    /// feed's schema): the source changed its format, which waiting won't
    /// fix. The alarm counts these in a row (ADR 0021).
    pub invalid: bool,
}

/// What the last good fetch said, for the next conditional request.
#[derive(Clone, Debug, Default)]
pub struct Conditions {
    pub last_modified: Option<String>,
    pub etag: Option<String>,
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

    /// The first retry's wait before jitter, 2 s; shorter for tests.
    pub fn with_backoff(mut self, backoff: Duration) -> Fetcher {
        self.backoff = backoff;
        self
    }

    /// One run: up to 3 attempts.
    pub async fn fetch(&self, cond: &Conditions) -> Result<Outcome, Failure> {
        let mut attempt = 0;
        loop {
            attempt += 1;
            let mut req = self
                .http
                .get(&self.url)
                .header(header::ACCEPT, "application/geo+json, application/json");
            if let Some(v) = &cond.last_modified {
                req = req.header(header::IF_MODIFIED_SINCE, v);
            }
            if let Some(v) = &cond.etag {
                req = req.header(header::IF_NONE_MATCH, v);
            }
            let (why, retry_after) = match req.send().await {
                Ok(r) if r.status() == StatusCode::NOT_MODIFIED => return Ok(Outcome::NotModified),
                Ok(r) if r.status() == StatusCode::OK => {
                    let header = |name| {
                        r.headers()
                            .get(name)
                            .and_then(|v| v.to_str().ok())
                            .map(str::to_string)
                    };
                    let last_modified = header(header::LAST_MODIFIED);
                    let etag = header(header::ETAG);
                    match read_capped(r).await {
                        Ok(Some(body)) => {
                            return self
                                .parse(&body, last_modified, etag)
                                .map(Outcome::Feed)
                                .map_err(|why| Failure {
                                    attempts: attempt,
                                    why,
                                    invalid: true,
                                });
                        }
                        Ok(None) => {
                            return Err(Failure {
                                attempts: attempt,
                                why: format!("the feed is over {MAX_BYTES} bytes"),
                                invalid: true,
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
                            invalid: false,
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
                Err(e) => (error_chain(&e), None),
            };
            if attempt >= ATTEMPTS {
                return Err(Failure {
                    attempts: attempt,
                    why,
                    invalid: false,
                });
            }
            let wait = match retry_after {
                Some(ra) if ra > MAX_RETRY_AFTER => {
                    return Err(Failure {
                        attempts: attempt,
                        why: format!("{why}, Retry-After {}s", ra.as_secs()),
                        invalid: false,
                    });
                }
                Some(ra) => ra,
                None => {
                    let base = self.backoff * 2u32.pow(attempt - 1);
                    base.mul_f64(rand::random_range(0.5..1.5))
                }
            };
            tracing::info!(attempt, why = %why, wait_ms = wait.as_millis() as u64, "fetch failed; retrying");
            tokio::time::sleep(wait).await;
        }
    }

    /// The body, checked against the feed's schema before anything is read
    /// from it; then the rows. A body that breaks it is refused whole.
    fn parse(
        &self,
        body: &[u8],
        last_modified: Option<String>,
        etag: Option<String>,
    ) -> Result<Feed, String> {
        let v: Value =
            serde_json::from_slice(body).map_err(|e| format!("the feed isn't JSON: {e}"))?;
        if let Some(e) = self.schema.iter_errors(&v).next() {
            return Err(format!(
                "the feed breaks its schema at {}: {e}",
                e.instance_path()
            ));
        }
        let s = |f: &Value, k: &str| f["properties"][k].as_str().map(str::to_string);
        let n = |f: &Value, i: usize| f["geometry"]["coordinates"][i].as_f64().expect("checked");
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
        Ok(Feed {
            rows,
            generated_ms: v["metadata"]["generated"].as_i64().expect("checked"),
            last_modified,
            etag,
        })
    }
}

/// The body, decompressed, up to MAX_BYTES; `None` past it, read no further.
async fn read_capped(mut r: reqwest::Response) -> Result<Option<Vec<u8>>, reqwest::Error> {
    let mut body = Vec::new();
    while let Some(chunk) = r.chunk().await? {
        if body.len() + chunk.len() > MAX_BYTES {
            return Ok(None);
        }
        body.extend_from_slice(&chunk);
    }
    Ok(Some(body))
}

/// reqwest's error with its causes, which say what actually failed (a
/// timeout, a refused connection, a TLS error).
fn error_chain(e: &reqwest::Error) -> String {
    let mut out = e.to_string();
    let mut source = std::error::Error::source(e);
    while let Some(s) = source {
        out.push_str(": ");
        out.push_str(&s.to_string());
        source = s.source();
    }
    out
}

#[cfg(test)]
pub mod tests {
    //! Failure handling against a local stub, never USGS.
    use super::*;
    use axum::{http::HeaderMap, response::IntoResponse};
    use std::sync::{
        Arc, Mutex,
        atomic::{AtomicU32, Ordering},
    };
    use std::time::Instant;

    pub const SAMPLE: &str = include_str!("../testdata/2.5_day.sample.json");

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
                    r.headers_mut()
                        .insert(header::ETAG, "\"v1\"".parse().unwrap());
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
            .user_agent(USER_AGENT)
            .timeout(timeout)
            .build()
            .unwrap();
        Fetcher::new(http, url).with_backoff(Duration::from_millis(50))
    }

    fn ok() -> (u16, Option<&'static str>, String) {
        (200, None, SAMPLE.to_string())
    }

    fn none() -> Conditions {
        Conditions::default()
    }

    #[tokio::test]
    async fn a_good_feed_with_its_conditions() {
        let (url, hits, seen) = stub(vec![ok()]).await;
        let cond = Conditions {
            last_modified: Some("Fri, 18 Dec 2026 22:00:00 GMT".into()),
            etag: Some("\"v0\"".into()),
        };
        let Ok(Outcome::Feed(feed)) = fetcher(url, Duration::from_secs(5)).fetch(&cond).await
        else {
            panic!("not a feed")
        };
        assert_eq!(feed.rows.len(), 50);
        assert_eq!(feed.generated_ms, 1797633720000);
        assert_eq!(
            feed.last_modified.as_deref(),
            Some("Fri, 18 Dec 2026 22:42:00 GMT")
        );
        assert_eq!(feed.etag.as_deref(), Some("\"v1\""));
        let first = &feed.rows[0];
        assert_eq!(first.id, "us7000u76d");
        assert_eq!(
            (first.lon, first.lat, first.depth_km),
            (-92.9272, 14.553, 86.06)
        );
        assert_eq!(first.mag, Some(5.0));
        assert_eq!(hits.load(Ordering::SeqCst), 1);
        let h = &seen.lock().unwrap()[0];
        assert_eq!(h["user-agent"], USER_AGENT);
        assert!(USER_AGENT.starts_with("namuroh-quakes/0."), "{USER_AGENT}");
        assert_eq!(h["if-modified-since"], "Fri, 18 Dec 2026 22:00:00 GMT");
        assert_eq!(h["if-none-match"], "\"v0\"");
        assert!(h["accept-encoding"].to_str().unwrap().contains("gzip"));
    }

    #[tokio::test]
    async fn no_conditions_on_the_first_fetch() {
        let (url, _, seen) = stub(vec![ok()]).await;
        assert!(
            fetcher(url, Duration::from_secs(5))
                .fetch(&none())
                .await
                .is_ok()
        );
        let h = &seen.lock().unwrap()[0];
        assert!(h.get("if-modified-since").is_none() && h.get("if-none-match").is_none());
    }

    #[tokio::test]
    async fn not_modified() {
        let (url, _, _) = stub(vec![(304, None, String::new())]).await;
        assert!(matches!(
            fetcher(url, Duration::from_secs(5)).fetch(&none()).await,
            Ok(Outcome::NotModified)
        ));
    }

    #[tokio::test]
    async fn three_attempts_on_5xx_then_stops() {
        let (url, hits, _) = stub(vec![(500, None, String::new())]).await;
        let e = fetcher(url, Duration::from_secs(5))
            .fetch(&none())
            .await
            .err()
            .unwrap();
        assert_eq!((e.attempts, hits.load(Ordering::SeqCst)), (3, 3));
        assert!(!e.invalid);
    }

    #[tokio::test]
    async fn a_503_then_good() {
        let (url, hits, _) = stub(vec![(503, None, String::new()), ok()]).await;
        assert!(
            fetcher(url, Duration::from_secs(5))
                .fetch(&none())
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
                .fetch(&none())
                .await
                .is_ok()
        );
        assert!(t.elapsed() >= Duration::from_secs(1));
    }

    #[tokio::test]
    async fn a_long_retry_after_ends_the_run() {
        let (url, hits, _) = stub(vec![(429, Some("3600"), String::new()), ok()]).await;
        let e = fetcher(url, Duration::from_secs(5))
            .fetch(&none())
            .await
            .err()
            .unwrap();
        assert_eq!(hits.load(Ordering::SeqCst), 1);
        assert!(e.why.contains("Retry-After 3600s"), "{}", e.why);
    }

    #[tokio::test]
    async fn other_statuses_arent_retried() {
        for status in [404, 403, 301] {
            let (url, hits, _) = stub(vec![(status, None, String::new())]).await;
            let e = fetcher(url, Duration::from_secs(5))
                .fetch(&none())
                .await
                .err()
                .unwrap();
            assert_eq!(
                (e.attempts, hits.load(Ordering::SeqCst)),
                (1, 1),
                "{status}"
            );
            assert!(!e.invalid);
        }
    }

    #[tokio::test]
    async fn a_timeout_is_retried_three_times() {
        let (url, hits, _) = stub(vec![(200, None, "SLOW".into())]).await;
        let t = Instant::now();
        let e = fetcher(url, Duration::from_millis(300))
            .fetch(&none())
            .await
            .err()
            .unwrap();
        assert_eq!((e.attempts, hits.load(Ordering::SeqCst)), (3, 3));
        assert!(t.elapsed() < Duration::from_secs(3), "{:?}", t.elapsed());
        assert!(!e.invalid);
    }

    #[tokio::test]
    async fn nothing_listening_is_a_network_error() {
        let l = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let url = format!("http://{}/feed", l.local_addr().unwrap());
        drop(l);
        let e = fetcher(url, Duration::from_secs(5))
            .fetch(&none())
            .await
            .err()
            .unwrap();
        assert_eq!(e.attempts, 3);
        assert!(!e.invalid);
    }

    /// Broken bodies, each one rule: refused whole, at once, as invalid.
    pub fn broken_feeds() -> Vec<(&'static str, String)> {
        vec![
            ("not JSON", "<html>maintenance</html>".to_string()),
            (
                "a latitude of 200",
                SAMPLE.replacen("\"coordinates\":[", "\"coordinates\":[0,200,", 1),
            ),
            ("no time", SAMPLE.replacen("\"time\":", "\"tiempo\":", 1)),
            (
                "features renamed",
                SAMPLE.replace("\"features\"", "\"items\""),
            ),
            (
                "not a point",
                SAMPLE.replacen("\"type\":\"Point\"", "\"type\":\"Polygon\"", 1),
            ),
            (
                "a bad id",
                SAMPLE.replacen("\"id\":\"us7000u76d\"", "\"id\":\"us 7000\"", 1),
            ),
            (
                "a magnitude of 12",
                SAMPLE.replacen("\"mag\":5,", "\"mag\":12,", 1),
            ),
            ("two values", format!("{SAMPLE}{{}}")),
            (
                "an event page over http",
                SAMPLE.replacen(
                    "\"url\":\"https://earthquake.usgs.gov/earthquakes/eventpage/",
                    "\"url\":\"http://earthquake.usgs.gov/earthquakes/eventpage/",
                    1,
                ),
            ),
        ]
    }

    /// The contract promises readers an https event page they may link as it
    /// is (ADR 0024); the feed's schema is what keeps that promise, so the
    /// two say the same.
    #[test]
    fn the_feed_schema_keeps_the_contracts_url_promise() {
        let feed: Value = serde_json::from_str(SCHEMA).unwrap();
        let contract: Value =
            serde_json::from_str(include_str!("../contract/contract.json")).unwrap();
        let event = &feed["properties"]["features"]["items"]["properties"]["properties"];
        let feed_url = &event["properties"]["url"];
        let quake_url = &contract["$defs"]["Quake"]["properties"]["url"];
        assert_eq!(quake_url["pattern"], "^https://");
        assert_eq!(feed_url["pattern"], quake_url["pattern"]);
        assert_eq!(feed_url["maxLength"], quake_url["maxLength"]);
        assert!(crate::contract::QuakeUrl::try_from("http://earthquake.usgs.gov/x").is_err());
    }

    #[tokio::test]
    async fn a_broken_feed_is_refused_whole_and_not_retried() {
        for (why, body) in broken_feeds() {
            let (url, hits, _) = stub(vec![(200, None, body)]).await;
            let e = fetcher(url, Duration::from_secs(5))
                .fetch(&none())
                .await
                .err()
                .unwrap();
            assert_eq!(hits.load(Ordering::SeqCst), 1, "{why}: {}", e.why);
            assert!(e.invalid, "{why}");
        }
    }

    #[tokio::test]
    async fn a_feed_past_the_cap_is_refused() {
        let big = format!("{}{}", " ".repeat(MAX_BYTES), SAMPLE);
        let (url, hits, _) = stub(vec![(200, None, big)]).await;
        let e = fetcher(url, Duration::from_secs(5))
            .fetch(&none())
            .await
            .err()
            .unwrap();
        assert_eq!(hits.load(Ordering::SeqCst), 1);
        assert!(e.invalid && e.why.contains("over"), "{}", e.why);
    }
}
