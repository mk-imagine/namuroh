//! The gateway's routes (ADR 0006).
//!
//! - `GET /login`: starts sign-in (authorization code flow with PKCE).
//! - `GET /callback`: finishes it, and starts a session behind a cookie. A
//!   sign-in it no longer knows starts again at `/login` (#155).
//! - `POST /logout`: ends the session here and at Keycloak.
//! - `POST /backchannel-logout`: Keycloak ending a session elsewhere (#29).
//! - `/api/{service}/{path}`, any method: forwarded with a token for that
//!   service alone (ADR 0018). Methods that change things need an `Origin`
//!   equal to the gateway's own (#31).
//! - `GET /api/session`: the signed-in user's `namuroh_uid` and groups, for
//!   the app (ADR 0018).
//! - `GET /healthz`: 200 while Redis answers.
//!
//! Signed out, everything under `/api/` gets 401 with the error shape, never
//! a redirect: a `fetch` that followed one would end at Keycloak's origin and
//! fail without a status. The app sends the browser to `/login` itself.
//!
//! The exception is a service's public reads (`PUBLIC_READS`): a GET or HEAD
//! whose path, once normalized, matches one is forwarded with no token and no
//! session, signed in or not, so its answer never depends on who asks.

use std::{sync::Arc, time::Duration};

use axum::{
    Router,
    body::Body,
    extract::{Form, Path, Query, Request, State},
    http::{HeaderMap, HeaderValue, Method, StatusCode, header},
    response::{IntoResponse, Json, Redirect, Response},
    routing::{any, get, post},
};
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use futures_util::TryStreamExt;
use rand::RngCore;
use serde::{Deserialize, Serialize};
use tower_http::limit::RequestBodyLimitLayer;

use crate::{
    config::{Config, Service},
    oidc::{Issuer, RefreshError, now, unchecked_claims},
    refresh::{self, EARLY, NoSession, Refresher, Sessions},
    store::{self, PendingLogin, SESSION_TTL, Session, Store, Token},
};

/// The largest request body forwarded to a service.
const MAX_BODY: usize = 10 << 20;
// Never the smaller limit: the pages service's own (2 MiB, its MAX_BODY)
// holds any valid page, 200,000 characters of Markdown (ADR 0020), so a
// valid page must never meet the gateway's 413 first.
const _: () = assert!(MAX_BODY >= 2 << 20);
/// How long a request waits for another request's refresh of its session.
const REFRESH_WAIT: Duration = Duration::from_secs(8);

pub struct App {
    pub cfg: Config,
    pub issuer: Issuer,
    pub store: Store,
    /// To services; never follows redirects.
    pub upstream: reqwest::Client,
}

pub fn router(app: Arc<App>) -> Router {
    Router::new()
        .route("/healthz", get(healthz))
        .route("/login", get(login))
        .route("/callback", get(callback))
        .route("/logout", post(logout))
        .route("/backchannel-logout", post(backchannel_logout))
        .route("/api/session", get(session))
        .route("/api/{svc}/{*rest}", any(forward))
        .fallback(not_found)
        .layer(RequestBodyLimitLayer::new(MAX_BODY))
        .with_state(app)
}

fn error(status: StatusCode, message: &str) -> Response {
    (
        status,
        [(header::CONTENT_TYPE, "application/json")],
        serde_json::json!({ "error": message }).to_string(),
    )
        .into_response()
}

/// Signed out, or the session ended: 401 under `/api/`, never a redirect
/// (ADR 0018).
fn not_signed_in() -> Response {
    error(StatusCode::UNAUTHORIZED, "not signed in")
}

fn unavailable() -> Response {
    error(
        StatusCode::SERVICE_UNAVAILABLE,
        "sign-in is unavailable; try again shortly",
    )
}

async fn not_found() -> Response {
    error(StatusCode::NOT_FOUND, "not found")
}

fn cookie_name(app: &App) -> &'static str {
    // __Host- binds the cookie to this host and path / over HTTPS.
    if app.cfg.secure() {
        "__Host-namuroh_session"
    } else {
        "namuroh_session"
    }
}

fn set_cookie(app: &App, value: &str, max_age: u64) -> HeaderValue {
    let secure = if app.cfg.secure() { "; Secure" } else { "" };
    HeaderValue::from_str(&format!(
        "{}={value}; HttpOnly; SameSite=Lax; Path=/; Max-Age={max_age}{secure}",
        cookie_name(app)
    ))
    .expect("a cookie of URL-safe characters")
}

pub fn session_id(headers: &HeaderMap, name: &str) -> Option<String> {
    let prefix = format!("{name}=");
    headers
        .get_all(header::COOKIE)
        .iter()
        .filter_map(|v| v.to_str().ok())
        .flat_map(|v| v.split(';'))
        .find_map(|c| c.trim().strip_prefix(prefix.as_str()).map(str::to_string))
        .filter(|id| {
            id.len() == 43
                && id
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_')
        })
}

/// 256 random bits, URL-safe: a new session ID at every sign-in.
fn random_id() -> String {
    let mut bytes = [0u8; 32];
    rand::rngs::OsRng.fill_bytes(&mut bytes);
    URL_SAFE_NO_PAD.encode(bytes)
}

/// Only a path on this site, so `return_to` can't send the browser elsewhere.
pub fn local_path(p: &str) -> String {
    let ok = p.starts_with('/')
        && !p.starts_with("//")
        && !p.contains('\\')
        && !p.chars().any(char::is_control);
    if ok { p.to_string() } else { "/".into() }
}

/// Methods that change things need `Origin` equal to the gateway's own
/// (#31). SameSite=Lax already keeps the cookie off cross-site POSTs; this is
/// the second layer, and also refuses requests that send no `Origin`.
pub fn origin_ok(method: &Method, headers: &HeaderMap, public_origin: &str) -> bool {
    if matches!(*method, Method::GET | Method::HEAD | Method::OPTIONS) {
        return true;
    }
    headers.get(header::ORIGIN).and_then(|v| v.to_str().ok()) == Some(public_origin)
}

async fn healthz(State(app): State<Arc<App>>) -> Response {
    match app.store.ping().await {
        Ok(()) => (StatusCode::OK, "ok").into_response(),
        Err(e) => {
            tracing::warn!(error = %e, "Redis doesn't answer");
            error(StatusCode::SERVICE_UNAVAILABLE, "Redis doesn't answer")
        }
    }
}

#[derive(Deserialize)]
struct LoginParams {
    return_to: Option<String>,
    idp: Option<String>,
}

async fn login(State(app): State<Arc<App>>, Query(p): Query<LoginParams>) -> Response {
    // An outside provider's alias, for a "Sign in with ..." button.
    let idp = p.idp.filter(|i| {
        !i.is_empty() && i.len() <= 64 && i.chars().all(|c| c.is_ascii_alphanumeric() || c == '-')
    });
    let (url, verifier, state, nonce) = app.issuer.authorize(idp.as_deref());
    let pending = PendingLogin {
        verifier,
        nonce,
        return_to: local_path(p.return_to.as_deref().unwrap_or("/")),
    };
    if let Err(e) = app.store.put_login(&state, &pending).await {
        tracing::error!(error = %e, "Redis: saving a sign-in");
        return error(StatusCode::SERVICE_UNAVAILABLE, "sign-in is unavailable");
    }
    Redirect::to(&url).into_response()
}

#[derive(Deserialize)]
struct CallbackParams {
    code: Option<String>,
    state: Option<String>,
    error: Option<String>,
    error_description: Option<String>,
}

/// Starts the sign-in again (#155). `return_to` was kept with the state, so
/// it's lost: the new sign-in returns to `/`. With a Keycloak session, the
/// new sign-in finishes without a form; without one, it stops at the form,
/// so a restart can't repeat on its own.
fn restart_sign_in() -> Response {
    Redirect::to("/login").into_response()
}

/// Keycloak's answer when its sign-in form is submitted after its own record
/// of that sign-in has ended while its session exists, as when the same form
/// is submitted twice: `already_logged_in`, which it sends to the client as
/// this pair (#155). A new sign-in finishes at once, on that session.
fn authentication_expired(error: &str, description: Option<&str>) -> bool {
    error == "temporarily_unavailable" && description == Some("authentication_expired")
}

/// The started sign-in that `state` names, or the answer when there's none.
/// A state the gateway doesn't know (expired after `LOGIN_TTL`, already used,
/// or never issued) starts the sign-in again: Keycloak's form outlives the
/// state, so a slow sign-in, or one from an old tab, lands here (#155).
fn pending_login(
    taken: store::Result<Option<PendingLogin>>,
) -> std::result::Result<PendingLogin, Response> {
    match taken {
        Ok(Some(p)) => Ok(p),
        Ok(None) => {
            tracing::info!("unknown or used sign-in; starting again");
            Err(restart_sign_in())
        }
        Err(e) => {
            tracing::error!(error = %e, "Redis: taking a sign-in");
            Err(error(
                StatusCode::SERVICE_UNAVAILABLE,
                "sign-in is unavailable",
            ))
        }
    }
}

async fn callback(State(app): State<Arc<App>>, Query(p): Query<CallbackParams>) -> Response {
    if let Some(e) = p.error {
        if authentication_expired(&e, p.error_description.as_deref()) {
            tracing::info!("sign-in expired at the issuer; starting again");
            return restart_sign_in();
        }
        tracing::info!(error = %e, "sign-in refused by the issuer");
        return error(StatusCode::UNAUTHORIZED, "sign-in failed");
    }
    let (Some(code), Some(state)) = (p.code, p.state) else {
        return error(StatusCode::BAD_REQUEST, "missing code or state");
    };
    let pending = match pending_login(app.store.take_login(&state).await) {
        Ok(p) => p,
        Err(resp) => return resp,
    };
    let signed_in = match app
        .issuer
        .finish_sign_in(code, pending.verifier, pending.nonce)
        .await
    {
        Ok(s) => s,
        Err(e) => {
            tracing::warn!(error = %e, "sign-in failed");
            return error(StatusCode::BAD_GATEWAY, "sign-in failed");
        }
    };
    let session = Session {
        access: signed_in.access,
        refresh: signed_in.refresh,
        sid: signed_in.sid,
    };
    let id = random_id();
    if let Err(e) = app.store.put_session(&id, &session).await {
        tracing::error!(error = %e, "Redis: saving a session");
        return error(StatusCode::SERVICE_UNAVAILABLE, "sign-in is unavailable");
    }
    tracing::info!("signed in");
    let mut resp = Redirect::to(&pending.return_to).into_response();
    resp.headers_mut()
        .insert(header::SET_COOKIE, set_cookie(&app, &id, SESSION_TTL));
    resp
}

async fn logout(State(app): State<Arc<App>>, method: Method, headers: HeaderMap) -> Response {
    if !origin_ok(&method, &headers, &app.cfg.public_origin) {
        return error(StatusCode::FORBIDDEN, "cross-site request refused");
    }
    if let Some(id) = session_id(&headers, cookie_name(&app)) {
        let session = app.store.session(&id).await.ok().flatten();
        if let Err(e) = app
            .store
            .delete_session(&id, app.cfg.services.keys().map(String::as_str))
            .await
        {
            tracing::error!(error = %e, "Redis: deleting a session");
            return error(StatusCode::SERVICE_UNAVAILABLE, "sign-out is unavailable");
        }
        if let Some(s) = session {
            app.issuer.end_session(&s.refresh).await;
        }
        tracing::info!("signed out");
    }
    let mut resp = (
        StatusCode::OK,
        [(header::CONTENT_TYPE, "application/json")],
        r#"{"signed_out":true}"#,
    )
        .into_response();
    resp.headers_mut()
        .insert(header::SET_COOKIE, set_cookie(&app, "", 0));
    resp
}

#[derive(Deserialize)]
struct BackchannelForm {
    logout_token: String,
}

/// Keycloak ending a session elsewhere (an admin action, a sign-out in another
/// client): every gateway session started under it ends (#29).
async fn backchannel_logout(
    State(app): State<Arc<App>>,
    Form(f): Form<BackchannelForm>,
) -> Response {
    let sid = match app.issuer.logout_sid(&f.logout_token).await {
        Ok(sid) => sid,
        Err(e) => {
            tracing::warn!(error = %e, "back-channel logout refused");
            return error(StatusCode::BAD_REQUEST, "invalid logout token");
        }
    };
    let ids = match app.store.sessions_of(&sid).await {
        Ok(ids) => ids,
        Err(e) => {
            tracing::error!(error = %e, "Redis: reading a Keycloak session's sessions");
            return error(StatusCode::SERVICE_UNAVAILABLE, "unavailable");
        }
    };
    for id in &ids {
        if let Err(e) = app
            .store
            .delete_session(id, app.cfg.services.keys().map(String::as_str))
            .await
        {
            tracing::error!(error = %e, "Redis: deleting a session");
            return error(StatusCode::SERVICE_UNAVAILABLE, "unavailable");
        }
    }
    let _ = app.store.forget_sid(&sid).await;
    tracing::info!(sessions = ids.len(), "back-channel logout");
    (StatusCode::OK, [(header::CACHE_CONTROL, "no-store")]).into_response()
}

/// Redis, as the refresh's session store.
struct RedisSessions<'a>(&'a App);

impl Sessions for RedisSessions<'_> {
    async fn session(&self, id: &str) -> Result<Option<Session>, String> {
        self.0
            .store
            .session(id)
            .await
            .map_err(|e| format!("Redis: {e}"))
    }
    async fn put_session(&self, id: &str, s: &Session) -> Result<(), String> {
        self.0
            .store
            .put_session(id, s)
            .await
            .map_err(|e| format!("Redis: {e}"))
    }
    async fn lock(&self, id: &str) -> Result<bool, String> {
        self.0
            .store
            .lock(id)
            .await
            .map_err(|e| format!("Redis: {e}"))
    }
    async fn unlock(&self, id: &str) -> Result<(), String> {
        self.0
            .store
            .unlock(id)
            .await
            .map_err(|e| format!("Redis: {e}"))
    }
    async fn end(&self, id: &str) -> Result<(), String> {
        let services = self.0.cfg.services.keys().map(String::as_str);
        self.0
            .store
            .delete_session(id, services)
            .await
            .map_err(|e| format!("Redis: {e}"))
    }
}

impl Refresher for Issuer {
    async fn refresh(&self, refresh: &str) -> Result<(Token, String), RefreshError> {
        Issuer::refresh(self, refresh).await
    }
}

impl App {
    /// The session's current tokens, refreshed first if need be, one refresh
    /// per session at a time (#32; `refresh.rs`).
    async fn current(&self, id: &str) -> Result<Session, NoSession> {
        refresh::current(&RedisSessions(self), &self.issuer, id, REFRESH_WAIT).await
    }

    /// A token for this service alone, cached until shortly before it expires.
    async fn service_token(
        &self,
        id: &str,
        s: &Session,
        svc: &Service,
    ) -> Result<String, NoSession> {
        match self.store.service_token(id, &svc.name).await {
            Ok(Some(t)) if t.exp > now() + EARLY => return Ok(t.value),
            Ok(_) => {}
            Err(e) => {
                tracing::error!(error = %e, "Redis: reading a service token");
                return Err(NoSession::Unavailable);
            }
        }
        let t: Token = self
            .issuer
            .exchange(&s.access.value, &svc.audience)
            .await
            .map_err(|e| {
                tracing::warn!(error = %e, "token exchange failed");
                NoSession::Unavailable
            })?;
        let ttl = t.exp.saturating_sub(now() + EARLY);
        if let Err(e) = self.store.put_service_token(id, &svc.name, &t, ttl).await {
            tracing::warn!(error = %e, "Redis: caching a service token");
        }
        Ok(t.value)
    }
}

/// `GET /api/session`'s answer (ADR 0018).
#[derive(Debug, PartialEq, Serialize)]
pub struct SessionBody {
    namuroh_uid: String,
    groups: Vec<String>,
}

/// The user's `namuroh_uid` and groups (ADR 0005), read from the session's
/// own access token without checking it again: the gateway took it from the
/// issuer's token endpoint itself, over TLS, at sign-in or a refresh, and no
/// browser ever holds it. `None` when it names no user. No `groups` claim
/// is no groups.
pub fn session_body(access: &str) -> Option<SessionBody> {
    #[derive(Deserialize)]
    struct Claims {
        namuroh_uid: Option<String>,
        #[serde(default)]
        groups: Vec<String>,
    }
    let c: Claims = unchecked_claims(access)?;
    Some(SessionBody {
        namuroh_uid: c.namuroh_uid.filter(|u| !u.is_empty())?,
        groups: c.groups,
    })
}

/// Who is signed in, so the app can show the admin area to the admin group.
/// A hint, not a guard: each service checks its own token's group (ADR 0007).
/// The session is refreshed first if need be, as for a forwarded request.
async fn session(State(app): State<Arc<App>>, headers: HeaderMap) -> Response {
    let Some(id) = session_id(&headers, cookie_name(&app)) else {
        return not_signed_in();
    };
    let s = match app.current(&id).await {
        Ok(s) => s,
        Err(NoSession::SignIn) => return not_signed_in(),
        Err(NoSession::Unavailable) => return unavailable(),
    };
    match session_body(&s.access.value) {
        Some(body) => (
            StatusCode::OK,
            [(header::CACHE_CONTROL, "no-store")],
            Json(body),
        )
            .into_response(),
        None => {
            tracing::error!("the session's access token names no user");
            error(StatusCode::BAD_GATEWAY, "the session names no user")
        }
    }
}

/// The URL a request goes to with no token, when it's one of the service's
/// public reads: GET or HEAD, on a path that, parsed and normalized (dot
/// segments, `%2e`), matches one of its patterns, segment by segment in the
/// percent-encoded form. What's matched is exactly what's sent.
pub fn public_target(svc: &Service, method: &Method, rest: &str, query: &str) -> Option<url::Url> {
    if !matches!(*method, Method::GET | Method::HEAD) || svc.public_reads.is_empty() {
        return None;
    }
    let url = url::Url::parse(&format!("{}/{rest}{query}", svc.url)).ok()?;
    let segments: Vec<&str> = url.path_segments()?.collect();
    svc.public_reads
        .iter()
        .any(|p| p.matches(segments.iter().copied()))
        .then_some(url)
}

/// The browser's headers a signed-in request takes to a service, and no
/// others (ADR 0006): `Content-Type` and `Accept`, so bodies keep their
/// meaning (#31); `If-Match` and `If-None-Match`, so a write can be
/// conditional on the version it was made from (a lost update refused, ADR
/// 0020). Never cookies, never `Authorization`.
pub const TO_SERVICE: [header::HeaderName; 4] = [
    header::CONTENT_TYPE,
    header::ACCEPT,
    header::IF_MATCH,
    header::IF_NONE_MATCH,
];

/// A service's headers that come back to the browser, and no others: the
/// body's type, its caching, and its version (`ETag`), which a later write
/// names in `If-Match`. Never `Set-Cookie`.
pub const FROM_SERVICE: [header::HeaderName; 3] =
    [header::CONTENT_TYPE, header::CACHE_CONTROL, header::ETAG];

/// The headers in `names` that `from` has, each value as sent.
pub fn allowed(from: &HeaderMap, names: &[header::HeaderName]) -> HeaderMap {
    let mut out = HeaderMap::new();
    for name in names {
        for v in from.get_all(name) {
            out.append(name.clone(), v.clone());
        }
    }
    out
}

/// Forwards a request to a service, with a token for that service alone and
/// nothing else from the browser but `TO_SERVICE`. Bodies stream both ways.
/// A public read goes with no token and only `Accept`, and never touches the
/// session.
async fn forward(
    State(app): State<Arc<App>>,
    Path((svc, rest)): Path<(String, String)>,
    req: Request,
) -> Response {
    let Some(service) = app.cfg.services.get(&svc) else {
        return error(StatusCode::NOT_FOUND, "no such service");
    };
    let (parts, body) = req.into_parts();
    if !origin_ok(&parts.method, &parts.headers, &app.cfg.public_origin) {
        tracing::info!(method = %parts.method, "cross-site request refused");
        return error(StatusCode::FORBIDDEN, "cross-site request refused");
    }
    let query = parts
        .uri
        .query()
        .map(|q| format!("?{q}"))
        .unwrap_or_default();
    if let Some(target) = public_target(service, &parts.method, &rest, &query) {
        let method = if parts.method == Method::HEAD {
            reqwest::Method::HEAD
        } else {
            reqwest::Method::GET
        };
        let mut upstream = app.upstream.request(method, target);
        if let Some(v) = parts.headers.get(header::ACCEPT) {
            upstream = upstream.header(header::ACCEPT, v.clone());
        }
        return relay(&svc, upstream).await;
    }
    let Some(id) = session_id(&parts.headers, cookie_name(&app)) else {
        return not_signed_in();
    };
    let session = match app.current(&id).await {
        Ok(s) => s,
        Err(NoSession::SignIn) => return not_signed_in(),
        Err(NoSession::Unavailable) => return unavailable(),
    };
    let token = match app.service_token(&id, &session, service).await {
        Ok(t) => t,
        Err(NoSession::SignIn) => return not_signed_in(),
        Err(NoSession::Unavailable) => return unavailable(),
    };

    let method = match reqwest::Method::from_bytes(parts.method.as_str().as_bytes()) {
        Ok(m) => m,
        Err(_) => return error(StatusCode::METHOD_NOT_ALLOWED, "method not allowed"),
    };
    let mut upstream = app
        .upstream
        .request(method, format!("{}/{rest}{query}", service.url))
        .bearer_auth(token);
    upstream = upstream.headers(allowed(&parts.headers, &TO_SERVICE));
    if !matches!(parts.method, Method::GET | Method::HEAD | Method::OPTIONS) {
        upstream = upstream.body(reqwest::Body::wrap_stream(body.into_data_stream()));
    }
    relay(&svc, upstream).await
}

/// Sends a request to a service, and returns its status, `FROM_SERVICE`'s
/// headers and its body (streamed).
async fn relay(svc: &str, upstream: reqwest::RequestBuilder) -> Response {
    let resp = match upstream.send().await {
        Ok(r) => r,
        Err(e) => {
            tracing::warn!(service = %svc, error = %e, "the service didn't answer");
            return error(StatusCode::BAD_GATEWAY, "the service didn't answer");
        }
    };
    let status = StatusCode::from_u16(resp.status().as_u16()).unwrap_or(StatusCode::BAD_GATEWAY);
    let mut out = Response::builder().status(status);
    if let Some(h) = out.headers_mut() {
        h.extend(allowed(resp.headers(), &FROM_SERVICE));
    }
    let stream = resp.bytes_stream().map_err(std::io::Error::other);
    out.body(Body::from_stream(stream))
        .unwrap_or_else(|_| error(StatusCode::BAD_GATEWAY, "bad response"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn local_paths_only() {
        assert_eq!(local_path("/me?x=1"), "/me?x=1");
        for bad in [
            "https://evil.example/",
            "//evil.example/",
            "/\\evil.example",
            "evil",
            "",
            "/a\r\nb",
        ] {
            assert_eq!(local_path(bad), "/", "{bad:?}");
        }
    }

    #[test]
    fn origin_check() {
        let mut h = HeaderMap::new();
        let me = "http://gateway:8000";
        assert!(origin_ok(&Method::GET, &h, me));
        assert!(!origin_ok(&Method::POST, &h, me), "a POST without Origin");
        h.insert(
            header::ORIGIN,
            HeaderValue::from_static("http://evil.example"),
        );
        assert!(!origin_ok(&Method::POST, &h, me));
        assert!(!origin_ok(&Method::DELETE, &h, me));
        h.insert(
            header::ORIGIN,
            HeaderValue::from_static("http://gateway:8000"),
        );
        assert!(origin_ok(&Method::POST, &h, me));
        assert!(origin_ok(&Method::PATCH, &h, me));
    }

    fn pending() -> PendingLogin {
        PendingLogin {
            verifier: "v".into(),
            nonce: "n".into(),
            return_to: "/me".into(),
        }
    }

    fn location(r: &Response) -> &str {
        r.headers()[header::LOCATION].to_str().unwrap()
    }

    #[test]
    fn known_sign_in_goes_on() {
        assert_eq!(pending_login(Ok(Some(pending()))).ok(), Some(pending()));
    }

    #[test]
    fn unknown_sign_in_starts_again() {
        // An expired, used or forged state: back to /login, without the
        // return_to the state held (#155).
        let r = pending_login(Ok(None)).unwrap_err();
        assert_eq!(r.status(), StatusCode::SEE_OTHER);
        assert_eq!(location(&r), "/login");
    }

    #[test]
    fn redis_failure_is_not_a_restart() {
        let e = redis::RedisError::from((redis::ErrorKind::Io, "down"));
        let r = pending_login(Err(e)).unwrap_err();
        assert_eq!(r.status(), StatusCode::SERVICE_UNAVAILABLE);
        assert!(r.headers().get(header::LOCATION).is_none());
    }

    #[test]
    fn only_an_expired_sign_in_restarts() {
        assert!(authentication_expired(
            "temporarily_unavailable",
            Some("authentication_expired")
        ));
        for (e, d) in [
            ("temporarily_unavailable", None),
            ("temporarily_unavailable", Some("other")),
            ("access_denied", Some("authentication_expired")),
            ("login_required", None),
        ] {
            assert!(!authentication_expired(e, d), "{e} {d:?}");
        }
    }

    #[test]
    fn session_cookie() {
        let id = random_id();
        assert_eq!(id.len(), 43);
        let mut h = HeaderMap::new();
        h.insert(
            header::COOKIE,
            HeaderValue::from_str(&format!("a=b; namuroh_session={id}; c=d")).unwrap(),
        );
        assert_eq!(
            session_id(&h, "namuroh_session").as_deref(),
            Some(id.as_str())
        );
        assert_eq!(session_id(&h, "__Host-namuroh_session"), None);
        h.insert(
            header::COOKIE,
            HeaderValue::from_static("namuroh_session=short"),
        );
        assert_eq!(
            session_id(&h, "namuroh_session"),
            None,
            "an ID that isn't 256 bits"
        );
    }

    async fn body(r: Response) -> serde_json::Value {
        let bytes = axum::body::to_bytes(r.into_body(), 1 << 16).await.unwrap();
        serde_json::from_slice(&bytes).unwrap()
    }

    #[tokio::test]
    async fn signed_out_is_401_never_a_redirect() {
        // ADR 0018: a fetch that followed a redirect would end at Keycloak's
        // origin and fail without a status.
        let r = not_signed_in();
        assert_eq!(r.status(), StatusCode::UNAUTHORIZED);
        assert!(r.headers().get(header::LOCATION).is_none());
        assert_eq!(r.headers()[header::CONTENT_TYPE], "application/json");
        assert_eq!(
            body(r).await,
            serde_json::json!({ "error": "not signed in" })
        );
    }

    #[tokio::test]
    async fn unknown_paths_get_the_error_shape() {
        let r = not_found().await;
        assert_eq!(r.status(), StatusCode::NOT_FOUND);
        assert_eq!(body(r).await, serde_json::json!({ "error": "not found" }));
    }

    fn jwt(claims: serde_json::Value) -> String {
        let part = |v: &serde_json::Value| URL_SAFE_NO_PAD.encode(v.to_string());
        format!(
            "{}.{}.signature",
            part(&serde_json::json!({ "alg": "RS256" })),
            part(&claims)
        )
    }

    #[test]
    fn session_from_the_access_token() {
        let uid = "0b7c1d9e-3f42-4a8e-9c1d-2e5f6a7b8c9d";
        assert_eq!(
            session_body(&jwt(serde_json::json!({
                "namuroh_uid": uid, "groups": ["whoami", "admin"], "sub": uid, "email": "x@example.invalid",
            }))),
            Some(SessionBody {
                namuroh_uid: uid.into(),
                groups: vec!["whoami".into(), "admin".into()],
            })
        );
        // In no group: Keycloak may leave the claim out.
        assert_eq!(
            session_body(&jwt(serde_json::json!({ "namuroh_uid": uid }))),
            Some(SessionBody {
                namuroh_uid: uid.into(),
                groups: vec![]
            })
        );
        for bad in [
            jwt(serde_json::json!({ "groups": ["admin"] })),
            jwt(serde_json::json!({ "namuroh_uid": "", "groups": [] })),
            jwt(serde_json::json!({ "namuroh_uid": uid, "groups": "admin" })),
            "not a token".to_string(),
            "a.!!!.c".to_string(),
        ] {
            assert_eq!(session_body(&bad), None, "{bad}");
        }
    }

    fn pages(reads: &str) -> Service {
        let mut s = crate::config::parse_services("pages=pages@http://pages:8080").unwrap();
        crate::config::parse_public_reads(reads, &mut s).unwrap();
        s.remove("pages").unwrap()
    }

    fn public(svc: &Service, method: Method, rest: &str, query: &str) -> Option<String> {
        public_target(svc, &method, rest, query).map(|u| u.to_string())
    }

    #[test]
    fn public_reads_match() {
        let svc = pages("pages=/published/*");
        assert_eq!(
            public(&svc, Method::GET, "published/about", "").as_deref(),
            Some("http://pages:8080/published/about")
        );
        assert_eq!(
            public(&svc, Method::HEAD, "published/about", "").as_deref(),
            Some("http://pages:8080/published/about")
        );
        assert_eq!(
            public(&svc, Method::GET, "published/about", "?v=2&x=%2F").as_deref(),
            Some("http://pages:8080/published/about?v=2&x=%2F"),
            "the query goes along"
        );
    }

    #[test]
    fn public_reads_normalize_first() {
        let svc = pages("pages=/published/*");
        // A path that normalizes into a public one is matched, and sent, as
        // that path.
        assert_eq!(
            public(&svc, Method::GET, "x/../published/about", "").as_deref(),
            Some("http://pages:8080/published/about")
        );
        assert_eq!(
            public(&svc, Method::GET, "published/./about", "").as_deref(),
            Some("http://pages:8080/published/about")
        );
    }

    #[test]
    fn public_reads_never_escape_by_dot_segments() {
        // Raw, `published/..` is two segments that match `/published/*`;
        // sent, it's `/`. Only the normalized path is matched.
        let svc = pages("pages=/published/*");
        for rest in [
            "published/..",
            "published/%2e%2e",
            "published/.%2E",
            "published/../admin/x",
            "published/%2e%2e/x",
            "published/x/..",
        ] {
            assert_eq!(public(&svc, Method::GET, rest, ""), None, "{rest:?}");
        }
    }

    #[test]
    fn everything_else_is_not_public() {
        let svc = pages("pages=/published/*");
        for rest in [
            "published",
            "published/",
            "published/a/b",
            "other/about",
            "all",
            "all/about",
            "pages/about",
            "",
            "published//",
        ] {
            assert_eq!(public(&svc, Method::GET, rest, ""), None, "{rest:?}");
        }
        for m in [
            Method::POST,
            Method::PUT,
            Method::PATCH,
            Method::DELETE,
            Method::OPTIONS,
        ] {
            assert_eq!(public(&svc, m.clone(), "published/about", ""), None, "{m}");
        }
        let none = pages("");
        assert_eq!(public(&none, Method::GET, "published/about", ""), None);
    }

    #[test]
    fn only_allowed_headers_reach_a_service() {
        let mut h = HeaderMap::new();
        for (k, v) in [
            ("content-type", "application/json"),
            ("accept", "application/json"),
            ("if-match", "\"20261217000000000001\""),
            ("if-none-match", "*"),
            ("cookie", "namuroh_session=x"),
            ("authorization", "Bearer from-the-browser"),
            ("origin", "https://namuroh.test"),
            ("x-forwarded-for", "10.0.0.1"),
            ("if-modified-since", "Thu, 17 Dec 2026 00:00:00 GMT"),
        ] {
            h.insert(
                header::HeaderName::from_static(k),
                HeaderValue::from_static(v),
            );
        }
        let sent = allowed(&h, &TO_SERVICE);
        let mut names: Vec<&str> = sent.keys().map(|k| k.as_str()).collect();
        names.sort_unstable();
        assert_eq!(
            names,
            ["accept", "content-type", "if-match", "if-none-match"]
        );
        assert_eq!(sent[header::IF_MATCH], "\"20261217000000000001\"");
        assert_eq!(sent[header::IF_NONE_MATCH], "*");
    }

    #[test]
    fn only_allowed_headers_come_back() {
        let mut h = HeaderMap::new();
        for (k, v) in [
            ("content-type", "application/json"),
            ("cache-control", "no-store"),
            ("etag", "\"20261217000000000001\""),
            ("set-cookie", "namuroh_session=stolen"),
            ("www-authenticate", "Bearer"),
            ("server", "node"),
        ] {
            h.insert(
                header::HeaderName::from_static(k),
                HeaderValue::from_static(v),
            );
        }
        let back = allowed(&h, &FROM_SERVICE);
        let mut names: Vec<&str> = back.keys().map(|k| k.as_str()).collect();
        names.sort_unstable();
        assert_eq!(names, ["cache-control", "content-type", "etag"]);
        assert_eq!(back[header::ETAG], "\"20261217000000000001\"");
    }

    #[test]
    fn session_body_shape() {
        let b = SessionBody {
            namuroh_uid: "u".into(),
            groups: vec!["admin".into()],
        };
        assert_eq!(
            serde_json::to_value(&b).unwrap(),
            serde_json::json!({ "namuroh_uid": "u", "groups": ["admin"] })
        );
    }
}
