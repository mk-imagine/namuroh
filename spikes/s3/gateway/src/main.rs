//! S3 gateway. Throwaway.
//!
//! - `/login` starts Keycloak's authorization code flow with PKCE, a state and
//!   a nonce (`?idp=standin` skips straight to an outside provider).
//! - `/callback` exchanges the code, checks the ID token, and starts a session
//!   in Redis behind an httpOnly cookie.
//! - `/{service}/...` forwards GETs to a service with a bearer token: the
//!   user's own access token (`TOKEN_MODE=shared`), or one exchanged for that
//!   service alone (`TOKEN_MODE=exchange`).
//! - `/logout` ends the gateway's session and Keycloak's.
//!
//! The gateway never checks access tokens for services; each service does.

use std::{
    collections::HashMap,
    fmt::Display,
    sync::{Arc, Mutex, RwLock},
    time::{Duration, Instant, SystemTime, UNIX_EPOCH},
};

use axum::{
    Router,
    extract::{Path, Query, RawQuery, State},
    http::{HeaderMap, HeaderValue, StatusCode, header},
    response::{IntoResponse, Redirect, Response},
    routing::{get, post},
};
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use openidconnect::{
    AuthorizationCode, ClaimsVerificationError, ClientId, ClientSecret, CsrfToken, EndpointMaybeSet,
    EndpointNotSet, EndpointSet, IssuerUrl, Nonce, OAuth2TokenResponse, PkceCodeChallenge,
    PkceCodeVerifier, RedirectUrl, RefreshToken, TokenResponse,
    core::{CoreAuthenticationFlow, CoreClient, CoreIdToken, CoreProviderMetadata},
};
use rand::RngCore;
use redis::AsyncCommands;
use serde::{Deserialize, Serialize};

/// The client `from_provider_metadata` returns: authorization endpoint set,
/// token and user info endpoints set if the metadata has them.
type OidcClient =
    CoreClient<EndpointSet, EndpointNotSet, EndpointNotSet, EndpointNotSet, EndpointMaybeSet, EndpointMaybeSet>;

const COOKIE: &str = "namuroh_session";
const SESSION_TTL: u64 = 1800; // Keycloak's default SSO session idle time
const LOGIN_TTL: u64 = 600;
const EARLY: u64 = 30; // replace a token this many seconds before it expires

#[derive(Clone, Copy, PartialEq, Debug)]
enum TokenMode {
    Shared,
    Exchange,
}

struct Config {
    issuer: String,
    public_url: String,
    client_id: String,
    client_secret: String,
}

struct App {
    cfg: Config,
    /// Holds the issuer's keys from discovery; replaced when they rotate.
    oidc: RwLock<Arc<OidcClient>>,
    last_rediscovery: Mutex<Option<Instant>>,
    min_rediscovery: Duration,
    http: reqwest::Client,     // to Keycloak; never follows redirects
    upstream: reqwest::Client, // to services
    redis: redis::aio::ConnectionManager,
    token_url: String,
    logout_url: String,
    services: HashMap<String, (String, String)>, // name -> (base URL, audience)
    mode: TokenMode,
    secure_cookie: bool,
}

#[derive(Serialize, Deserialize)]
struct PendingLogin {
    verifier: String,
    nonce: String,
    return_to: String,
}

#[derive(Serialize, Deserialize, Clone)]
struct Token {
    value: String,
    exp: u64,
}

#[derive(Serialize, Deserialize)]
struct Session {
    access: Token,
    refresh: Option<String>,
    #[serde(default)]
    per_service: HashMap<String, Token>,
}

fn now() -> u64 {
    SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_secs()
}

fn random_id() -> String {
    let mut bytes = [0u8; 32];
    rand::rngs::OsRng.fill_bytes(&mut bytes);
    URL_SAFE_NO_PAD.encode(bytes)
}

fn fail(status: StatusCode, msg: impl Display) -> Response {
    eprintln!("{status}: {msg}");
    (status, msg.to_string()).into_response()
}

fn session_id(headers: &HeaderMap) -> Option<String> {
    let prefix = format!("{COOKIE}=");
    headers
        .get_all(header::COOKIE)
        .iter()
        .filter_map(|v| v.to_str().ok())
        .flat_map(|v| v.split(';'))
        .find_map(|c| c.trim().strip_prefix(prefix.as_str()).map(str::to_string))
        .filter(|id| !id.is_empty())
}

fn cookie(app: &App, value: &str, max_age: u64) -> HeaderValue {
    let secure = if app.secure_cookie { "; Secure" } else { "" };
    HeaderValue::from_str(&format!("{COOKIE}={value}; HttpOnly; SameSite=Lax; Path=/; Max-Age={max_age}{secure}"))
        .unwrap()
}

/// Only a path on this site, so `return_to` can't send the browser elsewhere.
fn local_path(p: &str) -> String {
    if p.starts_with('/') && !p.starts_with("//") && !p.contains('\\') { p.to_string() } else { "/".into() }
}

async fn discover(cfg: &Config, http: &reqwest::Client) -> Result<OidcClient, String> {
    let issuer = IssuerUrl::new(cfg.issuer.clone()).map_err(|e| e.to_string())?;
    let metadata = CoreProviderMetadata::discover_async(issuer, http).await.map_err(|e| e.to_string())?;
    let redirect = RedirectUrl::new(format!("{}/callback", cfg.public_url)).map_err(|e| e.to_string())?;
    Ok(CoreClient::from_provider_metadata(
        metadata,
        ClientId::new(cfg.client_id.clone()),
        Some(ClientSecret::new(cfg.client_secret.clone())),
    )
    .set_redirect_uri(redirect))
}

impl App {
    fn client(&self) -> Arc<OidcClient> {
        self.oidc.read().unwrap().clone()
    }

    /// Checks the ID token. On a signature failure, such as a key ID it
    /// doesn't know yet, it fetches the issuer's keys again (at most once per
    /// `min_rediscovery`) and checks once more.
    async fn verify_id_token(&self, id_token: &CoreIdToken, nonce: &Nonce) -> Result<(), String> {
        let client = self.client();
        let verifier = client.id_token_verifier();
        match id_token.claims(&verifier, nonce) {
            Ok(_) => return Ok(()),
            Err(ClaimsVerificationError::SignatureVerification(e)) => {
                eprintln!("ID token signature: {e}; fetching the issuer's keys again")
            }
            Err(e) => return Err(e.to_string()),
        }
        {
            let mut last = self.last_rediscovery.lock().unwrap();
            if last.is_some_and(|t| t.elapsed() < self.min_rediscovery) {
                return Err("ID token signature failed, and the keys were fetched too recently".into());
            }
            *last = Some(Instant::now());
        }
        let fresh = discover(&self.cfg, &self.http).await?;
        let verifier = fresh.id_token_verifier();
        let result = id_token.claims(&verifier, nonce).map(|_| ()).map_err(|e| e.to_string());
        drop(verifier);
        *self.oidc.write().unwrap() = Arc::new(fresh);
        result
    }

    async fn load(&self, id: &str) -> Result<Option<Session>, Response> {
        let mut r = self.redis.clone();
        let raw: Option<String> =
            r.get(format!("session:{id}")).await.map_err(|e| fail(StatusCode::BAD_GATEWAY, e))?;
        Ok(raw.and_then(|raw| serde_json::from_str(&raw).ok()))
    }

    async fn save(&self, id: &str, s: &Session) -> Result<(), Response> {
        let mut r = self.redis.clone();
        r.set_ex::<_, _, ()>(format!("session:{id}"), serde_json::to_string(s).unwrap(), SESSION_TTL)
            .await
            .map_err(|e| fail(StatusCode::BAD_GATEWAY, e))
    }

    async fn refresh(&self, s: &Session) -> Option<(Token, Option<String>)> {
        let rt = s.refresh.as_ref()?;
        let client = self.client();
        let rt = RefreshToken::new(rt.clone());
        let request = client.exchange_refresh_token(&rt).ok()?;
        match request.request_async(&self.http).await {
            Ok(t) => Some((
                Token {
                    value: t.access_token().secret().clone(),
                    exp: now() + t.expires_in().map_or(60, |d| d.as_secs()),
                },
                t.refresh_token().map(|x| x.secret().clone()),
            )),
            Err(e) => {
                eprintln!("refresh failed: {e}");
                None
            }
        }
    }

    /// Standard token exchange (RFC 8693): a token for one service's audience only.
    async fn exchange(&self, subject: &str, audience: &str) -> Result<Token, Response> {
        #[derive(Deserialize)]
        struct Exchanged {
            access_token: String,
            expires_in: u64,
        }
        let started = Instant::now();
        let resp = self
            .http
            .post(&self.token_url)
            .form(&[
                ("grant_type", "urn:ietf:params:oauth:grant-type:token-exchange"),
                ("subject_token", subject),
                ("subject_token_type", "urn:ietf:params:oauth:token-type:access_token"),
                ("requested_token_type", "urn:ietf:params:oauth:token-type:access_token"),
                ("audience", audience),
                ("client_id", self.cfg.client_id.as_str()),
                ("client_secret", self.cfg.client_secret.as_str()),
            ])
            .send()
            .await
            .map_err(|e| fail(StatusCode::BAD_GATEWAY, e))?;
        let status = resp.status();
        if !status.is_success() {
            let body = resp.text().await.unwrap_or_default();
            return Err(fail(StatusCode::BAD_GATEWAY, format!("token exchange for {audience}: {status} {body}")));
        }
        let e: Exchanged = resp.json().await.map_err(|e| fail(StatusCode::BAD_GATEWAY, e))?;
        eprintln!("exchanged a token for {audience} in {} ms", started.elapsed().as_millis());
        Ok(Token { value: e.access_token, exp: now() + e.expires_in })
    }
}

#[derive(Deserialize)]
struct LoginParams {
    return_to: Option<String>,
    idp: Option<String>,
}

async fn login(State(app): State<Arc<App>>, Query(p): Query<LoginParams>) -> Response {
    let (challenge, verifier) = PkceCodeChallenge::new_random_sha256();
    let client = app.client();
    let mut request = client
        .authorize_url(CoreAuthenticationFlow::AuthorizationCode, CsrfToken::new_random, Nonce::new_random)
        .set_pkce_challenge(challenge);
    if let Some(idp) = p.idp.filter(|i| !i.is_empty() && i.chars().all(|c| c.is_ascii_alphanumeric() || c == '-')) {
        request = request.add_extra_param("kc_idp_hint", idp); // e.g. a "Sign in with LinkedIn" button
    }
    let (url, state, nonce) = request.url();
    let pending = PendingLogin {
        verifier: verifier.secret().clone(),
        nonce: nonce.secret().clone(),
        return_to: local_path(p.return_to.as_deref().unwrap_or("/")),
    };
    let mut r = app.redis.clone();
    if let Err(e) = r
        .set_ex::<_, _, ()>(format!("login:{}", state.secret()), serde_json::to_string(&pending).unwrap(), LOGIN_TTL)
        .await
    {
        return fail(StatusCode::BAD_GATEWAY, e);
    }
    Redirect::to(url.as_str()).into_response()
}

#[derive(Deserialize)]
struct CallbackParams {
    code: Option<String>,
    state: Option<String>,
    error: Option<String>,
}

async fn callback(State(app): State<Arc<App>>, Query(p): Query<CallbackParams>) -> Response {
    if let Some(e) = p.error {
        return fail(StatusCode::UNAUTHORIZED, format!("sign-in failed: {e}"));
    }
    let (Some(code), Some(state)) = (p.code, p.state) else {
        return fail(StatusCode::BAD_REQUEST, "missing code or state");
    };
    // GETDEL: each state works once.
    let mut r = app.redis.clone();
    let pending: Option<String> =
        match redis::cmd("GETDEL").arg(format!("login:{state}")).query_async(&mut r).await {
            Ok(v) => v,
            Err(e) => return fail(StatusCode::BAD_GATEWAY, e),
        };
    let Some(pending) = pending.and_then(|p| serde_json::from_str::<PendingLogin>(&p).ok()) else {
        return fail(StatusCode::BAD_REQUEST, "unknown or used state");
    };
    let client = app.client();
    let request = match client.exchange_code(AuthorizationCode::new(code)) {
        Ok(r) => r,
        Err(e) => return fail(StatusCode::INTERNAL_SERVER_ERROR, e),
    };
    let tokens = match request.set_pkce_verifier(PkceCodeVerifier::new(pending.verifier)).request_async(&app.http).await {
        Ok(t) => t,
        Err(e) => return fail(StatusCode::BAD_GATEWAY, format!("code exchange: {e}")),
    };
    let Some(id_token) = tokens.id_token() else {
        return fail(StatusCode::BAD_GATEWAY, "no ID token");
    };
    if let Err(e) = app.verify_id_token(id_token, &Nonce::new(pending.nonce)).await {
        return fail(StatusCode::BAD_GATEWAY, format!("ID token: {e}"));
    }
    let session = Session {
        access: Token {
            value: tokens.access_token().secret().clone(),
            exp: now() + tokens.expires_in().map_or(60, |d| d.as_secs()),
        },
        refresh: tokens.refresh_token().map(|t| t.secret().clone()),
        per_service: HashMap::new(),
    };
    let id = random_id(); // a new ID at every sign-in
    if let Err(resp) = app.save(&id, &session).await {
        return resp;
    }
    let mut resp = Redirect::to(&pending.return_to).into_response();
    resp.headers_mut().insert(header::SET_COOKIE, cookie(&app, &id, SESSION_TTL));
    resp
}

async fn proxy(
    State(app): State<Arc<App>>,
    Path((svc, rest)): Path<(String, String)>,
    RawQuery(query): RawQuery,
    headers: HeaderMap,
) -> Response {
    let Some((base, audience)) = app.services.get(&svc) else {
        return fail(StatusCode::NOT_FOUND, "no such service");
    };
    let query = query.map(|q| format!("?{q}")).unwrap_or_default();
    let path = format!("/{svc}/{rest}{query}");
    let to_login = || {
        let return_to: String = url::form_urlencoded::byte_serialize(path.as_bytes()).collect();
        Redirect::to(&format!("/login?return_to={return_to}")).into_response()
    };
    let Some(id) = session_id(&headers) else { return to_login() };
    let mut s = match app.load(&id).await {
        Ok(Some(s)) => s,
        Ok(None) => return to_login(),
        Err(resp) => return resp,
    };
    let mut changed = false;
    if s.access.exp <= now() + EARLY {
        match app.refresh(&s).await {
            Some((access, refresh)) => {
                s.access = access;
                s.refresh = refresh.or(s.refresh);
                s.per_service.clear();
                changed = true;
            }
            None => {
                let mut r = app.redis.clone();
                let _: Result<(), _> = r.del(format!("session:{id}")).await;
                return to_login();
            }
        }
    }
    let token = match app.mode {
        TokenMode::Shared => s.access.value.clone(),
        TokenMode::Exchange => match s.per_service.get(&svc).filter(|t| t.exp > now() + EARLY) {
            Some(t) => t.value.clone(),
            None => match app.exchange(&s.access.value, audience).await {
                Ok(t) => {
                    let value = t.value.clone();
                    s.per_service.insert(svc.clone(), t);
                    changed = true;
                    value
                }
                Err(resp) => return resp,
            },
        },
    };
    if changed {
        if let Err(resp) = app.save(&id, &s).await {
            return resp;
        }
    }
    // Forward the token only: never the browser's cookies or other headers.
    let upstream = match app.upstream.get(format!("{base}/{rest}{query}")).bearer_auth(token).send().await {
        Ok(r) => r,
        Err(e) => return fail(StatusCode::BAD_GATEWAY, e),
    };
    let status = upstream.status();
    let content_type = upstream.headers().get(header::CONTENT_TYPE).cloned();
    let body = upstream.bytes().await.unwrap_or_default();
    let mut resp = (status, body).into_response();
    if let Some(ct) = content_type {
        resp.headers_mut().insert(header::CONTENT_TYPE, ct);
    }
    resp
}

async fn logout(State(app): State<Arc<App>>, headers: HeaderMap) -> Response {
    if let Some(id) = session_id(&headers) {
        let session = app.load(&id).await.ok().flatten();
        let mut r = app.redis.clone();
        let _: Result<(), _> = r.del(format!("session:{id}")).await;
        // End Keycloak's session too, server to server. Otherwise the next
        // sign-in would pass through Keycloak without a password.
        if let Some(rt) = session.and_then(|s| s.refresh) {
            let form = [
                ("client_id", app.cfg.client_id.as_str()),
                ("client_secret", app.cfg.client_secret.as_str()),
                ("refresh_token", rt.as_str()),
            ];
            match app.http.post(&app.logout_url).form(&form).send().await {
                Ok(resp) if resp.status().is_success() => {}
                Ok(resp) => eprintln!("Keycloak sign-out: {}", resp.status()),
                Err(e) => eprintln!("Keycloak sign-out: {e}"),
            }
        }
    }
    let mut resp = (StatusCode::OK, "signed out").into_response();
    resp.headers_mut().insert(header::SET_COOKIE, cookie(&app, "", 0));
    resp
}

#[tokio::main]
async fn main() {
    let env = |k: &str| std::env::var(k).unwrap_or_else(|_| panic!("{k} is not set"));
    let cfg = Config {
        issuer: env("ISSUER"),
        public_url: env("PUBLIC_URL").trim_end_matches('/').to_string(),
        client_id: env("CLIENT_ID"),
        client_secret: env("CLIENT_SECRET"),
    };
    let http = reqwest::ClientBuilder::new()
        .redirect(reqwest::redirect::Policy::none())
        .timeout(Duration::from_secs(10))
        .build()
        .unwrap();
    let upstream = reqwest::ClientBuilder::new()
        .redirect(reqwest::redirect::Policy::none())
        .timeout(Duration::from_secs(10))
        .build()
        .unwrap();

    // Keycloak may still be starting.
    let oidc = loop {
        match discover(&cfg, &http).await {
            Ok(c) => break c,
            Err(e) => {
                eprintln!("waiting for the issuer: {e}");
                tokio::time::sleep(Duration::from_secs(3)).await;
            }
        }
    };
    // The core metadata type has no end_session_endpoint; read both URLs from the document.
    let doc: serde_json::Value = http
        .get(format!("{}/.well-known/openid-configuration", cfg.issuer))
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    let token_url = doc["token_endpoint"].as_str().unwrap().to_string();
    let logout_url = doc["end_session_endpoint"].as_str().unwrap().to_string();

    // SERVICES: name=audience@url, comma-separated.
    let services = env("SERVICES")
        .split(',')
        .map(|entry| {
            let (name, rest) = entry.split_once('=').expect("SERVICES: name=audience@url");
            let (audience, url) = rest.split_once('@').expect("SERVICES: name=audience@url");
            (name.to_string(), (url.trim_end_matches('/').to_string(), audience.to_string()))
        })
        .collect();
    let mode = match std::env::var("TOKEN_MODE").as_deref() {
        Ok("exchange") => TokenMode::Exchange,
        Ok("shared") | Err(_) => TokenMode::Shared,
        Ok(other) => panic!("TOKEN_MODE: {other}"),
    };
    let min_rediscovery =
        Duration::from_secs(std::env::var("JWKS_MIN_REFRESH_SECONDS").ok().and_then(|v| v.parse().ok()).unwrap_or(60));
    let redis = redis::aio::ConnectionManager::new(redis::Client::open(env("REDIS_URL")).unwrap()).await.unwrap();
    let secure_cookie = cfg.public_url.starts_with("https://");
    eprintln!("gateway on :8000, issuer {}, token mode {mode:?}", cfg.issuer);

    let app = Arc::new(App {
        cfg,
        oidc: RwLock::new(Arc::new(oidc)),
        last_rediscovery: Mutex::new(None),
        min_rediscovery,
        http,
        upstream,
        redis,
        token_url,
        logout_url,
        services,
        mode,
        secure_cookie,
    });
    let router = Router::new()
        .route("/healthz", get(|| async { "ok" }))
        .route("/login", get(login))
        .route("/callback", get(callback))
        .route("/logout", post(logout))
        .route("/{svc}/{*rest}", get(proxy))
        .with_state(app);
    let listener = tokio::net::TcpListener::bind("0.0.0.0:8000").await.unwrap();
    axum::serve(listener, router).await.unwrap();
}
