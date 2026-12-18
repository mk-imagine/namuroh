//! ADR 0007's token check, with jsonwebtoken 12 (the gateway's library, for
//! its logout tokens) for the signature and claims, and a key cache of our
//! own, as TypeScript's and Python's services have: jsonwebtoken fetches no
//! keys, and openidconnect never refreshes them (ADR 0007's table).
//!
//! Keys: fetched at start, refreshed on a timer (every 15 minutes), the old
//! ones kept when a refresh fails. On an unknown key ID, one refresh at most
//! once a minute, counted apart from the timer's, and a request waits at
//! most 2 s for it.

use std::{
    sync::{
        Arc, RwLock,
        atomic::{AtomicU64, Ordering},
    },
    time::{Duration, Instant},
};

use jsonwebtoken::{Algorithm, DecodingKey, Validation, jwk::JwkSet};
use serde::Deserialize;
use tokio::sync::{Mutex, watch};

const UNKNOWN_KID_WAIT: Duration = Duration::from_secs(2);

pub struct Keys {
    http: reqwest::Client,
    url: String,
    set: RwLock<Arc<JwkSet>>,
    every: Duration,
    unknown_every: Duration,
    last_unknown: Mutex<Option<Instant>>,
    pub fetches: AtomicU64,
}

impl Keys {
    pub fn new(
        http: reqwest::Client,
        url: String,
        every: Duration,
        unknown_every: Duration,
    ) -> Arc<Keys> {
        Arc::new(Keys {
            http,
            url,
            set: RwLock::new(Arc::new(JwkSet { keys: vec![] })),
            every,
            unknown_every,
            last_unknown: Mutex::new(None),
            fetches: AtomicU64::new(0),
        })
    }

    async fn fetch(&self, wait: Duration) -> Result<(), String> {
        self.fetches.fetch_add(1, Ordering::Relaxed);
        let get = async {
            let r = self
                .http
                .get(&self.url)
                .send()
                .await
                .map_err(|e| e.to_string())?;
            if !r.status().is_success() {
                return Err(format!("status {}", r.status()));
            }
            r.json::<JwkSet>().await.map_err(|e| e.to_string())
        };
        let set = tokio::time::timeout(wait, get)
            .await
            .map_err(|_| format!("no answer within {wait:?}"))??;
        *self.set.write().expect("not poisoned") = Arc::new(set);
        Ok(())
    }

    /// The timer: at start (every 5 s until the first success), then every
    /// `every`. A failure keeps the keys already held.
    pub async fn run(self: Arc<Self>, mut stop: watch::Receiver<bool>) {
        let mut ok = false;
        loop {
            match self.fetch(Duration::from_secs(10)).await {
                Ok(()) => ok = true,
                Err(e) => {
                    tracing::warn!(error = %e, "couldn't refresh the issuer's keys; keeping the old ones")
                }
            }
            let wait = if ok {
                self.every
            } else {
                Duration::from_secs(5)
            };
            tokio::select! {
                _ = tokio::time::sleep(wait) => {}
                _ = stop.wait_for(|s| *s) => return,
            }
        }
    }

    async fn key(&self, kid: &str) -> Result<DecodingKey, &'static str> {
        let find = |set: &JwkSet| set.find(kid).and_then(|k| DecodingKey::from_jwk(k).ok());
        if let Some(k) = find(&self.set.read().expect("not poisoned")) {
            return Ok(k);
        }
        // One refresh at a time; others wait for it, then find their key or not.
        let mut last = self.last_unknown.lock().await;
        if let Some(k) = find(&self.set.read().expect("not poisoned")) {
            return Ok(k);
        }
        if last.is_some_and(|t| t.elapsed() < self.unknown_every) {
            return Err("unknown key ID (refreshed within the last minute)");
        }
        *last = Some(Instant::now());
        if let Err(e) = self.fetch(UNKNOWN_KID_WAIT).await {
            tracing::warn!(error = %e, "couldn't refresh the issuer's keys for an unknown key ID");
        }
        find(&self.set.read().expect("not poisoned")).ok_or("unknown key ID")
    }
}

pub struct Checker {
    keys: Arc<Keys>,
    validation: Validation,
    group: String,
}

/// Why a request was refused: 401 or 403, and a reason for the log, never the token.
#[derive(Debug, PartialEq)]
pub enum Refusal {
    Unauthorized(String),
    Forbidden(String),
}

#[derive(Deserialize)]
struct Claims {
    namuroh_uid: Option<serde_json::Value>,
    groups: Option<serde_json::Value>,
}

impl Checker {
    pub fn new(keys: Arc<Keys>, issuer: String, audience: String, group: String) -> Checker {
        // Item 2: RS256 only. Items 3-5: iss, aud (a string or an array) and
        // exp required; 5 s of leeway. nbf checked when present.
        let mut v = Validation::new(Algorithm::RS256);
        v.set_issuer(&[issuer]);
        v.set_audience(&[audience]);
        v.set_required_spec_claims(&["exp", "iss", "aud"]);
        v.leeway = 5;
        v.validate_nbf = true;
        Checker {
            keys,
            validation: v,
            group,
        }
    }

    /// Items 1-7. Returns the caller's namuroh_uid.
    pub async fn check(&self, authorization: Option<&str>) -> Result<String, Refusal> {
        let no = |why: &str| Refusal::Unauthorized(why.to_string());
        let header = authorization.ok_or_else(|| no("no Authorization header"))?;
        let (scheme, token) = header
            .split_once(' ')
            .ok_or_else(|| no("not a bearer token"))?;
        if !scheme.eq_ignore_ascii_case("bearer") || token.is_empty() {
            return Err(no("not a bearer token"));
        }
        let head = jsonwebtoken::decode_header(token).map_err(|e| no(&format!("header: {e}")))?;
        if head.alg != Algorithm::RS256 {
            return Err(no(&format!("algorithm {:?} isn't allowed", head.alg)));
        }
        let kid = head.kid.ok_or_else(|| no("no key ID"))?;
        let key = self.keys.key(&kid).await.map_err(no)?;
        let data = jsonwebtoken::decode::<Claims>(token, &key, &self.validation)
            .map_err(|e| no(&format!("{:?}", e.kind())))?;
        let uid = match data.claims.namuroh_uid {
            Some(serde_json::Value::String(s)) if is_uuid(&s) => s,
            _ => return Err(no("namuroh_uid isn't a lowercase UUID")),
        };
        let in_group = data
            .claims
            .groups
            .as_ref()
            .and_then(|g| g.as_array())
            .is_some_and(|g| g.iter().any(|x| x.as_str() == Some(&self.group)));
        if !in_group {
            return Err(Refusal::Forbidden("not in the service's group".into()));
        }
        Ok(uid)
    }
}

/// Item 6: a UUID in lowercase, 8-4-4-4-12.
fn is_uuid(s: &str) -> bool {
    s.len() == 36
        && s.char_indices().all(|(i, c)| match i {
            8 | 13 | 18 | 23 => c == '-',
            _ => c.is_ascii_digit() || ('a'..='f').contains(&c),
        })
}

#[cfg(test)]
mod tests {
    //! The key cache against a local key server that counts fetches, as
    //! `spikes/ts-service/check/remote-jwks.ts` checked jose's.
    use super::*;
    use jsonwebtoken::{EncodingKey, Header, jwk::Jwk};
    use std::sync::atomic::AtomicBool;

    const ISS: &str = "https://issuer.test/realms/namuroh";
    const UID: &str = "2b1f6a4e-8c3d-4f5a-9b7e-0d1c2e3f4a5b";

    fn enc(pem: &[u8]) -> EncodingKey {
        EncodingKey::from_rsa_pem(pem).unwrap()
    }

    fn jwk(kid: &str, pem: &[u8]) -> Jwk {
        let mut k = Jwk::from_encoding_key(&enc(pem), Algorithm::RS256).unwrap();
        k.common.key_id = Some(kid.into());
        k
    }

    fn sign(kid: &str, pem: &[u8], claims: serde_json::Value) -> String {
        let mut h = Header::new(Algorithm::RS256);
        h.kid = Some(kid.into());
        jsonwebtoken::encode(&h, &claims, &enc(pem)).unwrap()
    }

    fn claims() -> serde_json::Value {
        serde_json::json!({"iss": ISS, "aud": "quakes", "exp": crate::time::now_ms() / 1000 + 300,
                           "namuroh_uid": UID, "groups": ["quakes"]})
    }

    const K1: &[u8] = include_bytes!("../testdata/test-key.pem");
    const K2: &[u8] = include_bytes!("../testdata/other-key.pem");

    /// A key server: its keys, whether it answers, how slowly, and its fetch count.
    struct Server {
        keys: RwLock<Vec<Jwk>>,
        down: AtomicBool,
        slow: AtomicBool,
        hits: AtomicU64,
    }

    async fn serve(keys: Vec<Jwk>) -> (Arc<Server>, String) {
        let s = Arc::new(Server {
            keys: RwLock::new(keys),
            down: AtomicBool::new(false),
            slow: AtomicBool::new(false),
            hits: AtomicU64::new(0),
        });
        let st = s.clone();
        let app = axum::Router::new().route(
            "/keys",
            axum::routing::get(move || {
                let s = st.clone();
                async move {
                    s.hits.fetch_add(1, Ordering::SeqCst);
                    if s.slow.load(Ordering::SeqCst) {
                        tokio::time::sleep(Duration::from_secs(5)).await;
                    }
                    if s.down.load(Ordering::SeqCst) {
                        return (axum::http::StatusCode::SERVICE_UNAVAILABLE, String::new());
                    }
                    let set = JwkSet {
                        keys: s.keys.read().unwrap().clone(),
                    };
                    (
                        axum::http::StatusCode::OK,
                        serde_json::to_string(&set).unwrap(),
                    )
                }
            }),
        );
        let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let url = format!("http://{}/keys", l.local_addr().unwrap());
        tokio::spawn(async move { axum::serve(l, app).await.unwrap() });
        (s, url)
    }

    async fn checker(url: String) -> (Checker, Arc<Keys>) {
        let keys = Keys::new(
            reqwest::Client::new(),
            url,
            Duration::from_secs(900),
            Duration::from_secs(60),
        );
        keys.fetch(Duration::from_secs(2)).await.unwrap();
        let c = Checker::new(keys.clone(), ISS.into(), "quakes".into(), "quakes".into());
        (c, keys)
    }

    fn bearer(t: &str) -> String {
        format!("Bearer {t}")
    }

    #[tokio::test]
    async fn claims_checked() {
        let (_s, url) = serve(vec![jwk("k1", K1)]).await;
        let (c, _) = checker(url).await;
        let ok = sign("k1", K1, claims());
        assert_eq!(c.check(Some(&bearer(&ok))).await, Ok(UID.to_string()));
        assert!(c.check(Some(&format!("bearer {ok}"))).await.is_ok());
        let mut arr = claims();
        arr["aud"] = serde_json::json!(["other", "quakes"]);
        assert!(c.check(Some(&bearer(&sign("k1", K1, arr)))).await.is_ok());
        for (field, value) in [
            ("iss", serde_json::json!("https://other")),
            ("aud", serde_json::json!("other")),
            ("exp", serde_json::json!(crate::time::now_ms() / 1000 - 60)),
            ("namuroh_uid", serde_json::json!(UID.to_uppercase())),
            ("namuroh_uid", serde_json::json!("alice")),
        ] {
            let mut cl = claims();
            cl[field] = value;
            assert!(matches!(
                c.check(Some(&bearer(&sign("k1", K1, cl)))).await,
                Err(Refusal::Unauthorized(_))
            ));
        }
        for field in ["iss", "aud", "exp", "namuroh_uid"] {
            let mut cl = claims();
            cl.as_object_mut().unwrap().remove(field);
            assert!(
                matches!(
                    c.check(Some(&bearer(&sign("k1", K1, cl)))).await,
                    Err(Refusal::Unauthorized(_))
                ),
                "no {field}"
            );
        }
        let mut cl = claims();
        cl["groups"] = serde_json::json!(["other"]);
        assert!(matches!(
            c.check(Some(&bearer(&sign("k1", K1, cl)))).await,
            Err(Refusal::Forbidden(_))
        ));
        // Another key under the real key ID.
        assert!(
            c.check(Some(&bearer(&sign("k1", K2, claims()))))
                .await
                .is_err()
        );
    }

    #[tokio::test]
    async fn unknown_key_ids_are_limited() {
        let (s, url) = serve(vec![jwk("k1", K1)]).await;
        let (c, _) = checker(url).await;
        let start = s.hits.load(Ordering::SeqCst);
        for i in 0..50 {
            let t = sign(&format!("junk-{i}"), K1, claims());
            assert!(c.check(Some(&bearer(&t))).await.is_err());
        }
        assert_eq!(
            s.hits.load(Ordering::SeqCst) - start,
            1,
            "50 unknown key IDs, 1 fetch"
        );
    }

    #[tokio::test]
    async fn a_new_key_is_accepted_at_once() {
        // Published just after the last fetch: the timer's fetch doesn't
        // count against the unknown-key-ID allowance (jose's 30 s cooldown did).
        let (s, url) = serve(vec![jwk("k1", K1)]).await;
        let (c, _) = checker(url).await;
        s.keys.write().unwrap().push(jwk("k2", K2));
        let t = sign("k2", K2, claims());
        assert!(c.check(Some(&bearer(&t))).await.is_ok());
    }

    #[tokio::test]
    async fn the_issuer_down_keeps_known_keys() {
        let (s, url) = serve(vec![jwk("k1", K1)]).await;
        let (c, keys) = checker(url).await;
        s.down.store(true, Ordering::SeqCst);
        assert!(keys.fetch(Duration::from_secs(2)).await.is_err());
        let before = s.hits.load(Ordering::SeqCst);
        for _ in 0..5 {
            assert!(
                c.check(Some(&bearer(&sign("k1", K1, claims()))))
                    .await
                    .is_ok()
            );
        }
        assert_eq!(
            s.hits.load(Ordering::SeqCst),
            before,
            "no fetch per request"
        );
    }

    #[tokio::test]
    async fn a_slow_issuer_costs_at_most_2_s() {
        let (s, url) = serve(vec![jwk("k1", K1)]).await;
        let (c, _) = checker(url).await;
        s.slow.store(true, Ordering::SeqCst);
        let t0 = Instant::now();
        assert!(
            c.check(Some(&bearer(&sign("new", K2, claims()))))
                .await
                .is_err()
        );
        let took = t0.elapsed();
        assert!(took < Duration::from_millis(2300), "{took:?}");
        // The next unknown key ID within the minute fails at once.
        let t1 = Instant::now();
        assert!(
            c.check(Some(&bearer(&sign("new2", K2, claims()))))
                .await
                .is_err()
        );
        assert!(t1.elapsed() < Duration::from_millis(50));
    }
}
