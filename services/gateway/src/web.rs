//! The gateway's routes (ADR 0006).
//!
//! - `GET /login`: starts sign-in (authorization code flow with PKCE).
//! - `GET /callback`: finishes it, and starts a session behind a cookie. A
//!   sign-in it no longer knows starts again at `/login` (#155).
//! - `POST /logout`: ends the session here and at Keycloak.
//! - `POST /backchannel-logout`: Keycloak ending a session elsewhere (#29).
//! - `/{service}/{path}`, any method: forwarded with a token for that service
//!   alone. Methods that change things need an `Origin` equal to the
//!   gateway's own (#31).
//! - `GET /healthz`: 200 while Redis answers.

use std::{sync::Arc, time::Duration};

use axum::{
    Router,
    body::Body,
    extract::{Form, Path, Query, Request, State},
    http::{HeaderMap, HeaderValue, Method, StatusCode, header},
    response::{IntoResponse, Redirect, Response},
    routing::{any, get, post},
};
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use futures_util::TryStreamExt;
use rand::RngCore;
use serde::Deserialize;
use tower_http::limit::RequestBodyLimitLayer;

use crate::{
    config::{Config, Service},
    oidc::{Issuer, RefreshError, now},
    refresh::{self, EARLY, NoSession, Refresher, Sessions},
    store::{self, PendingLogin, SESSION_TTL, Session, Store, Token},
};

/// The largest request body forwarded to a service.
const MAX_BODY: usize = 10 << 20;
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
        .route("/{svc}/{*rest}", any(forward))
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

/// Forwards a request to a service, with a token for that service alone and
/// nothing else from the browser: no cookies, no other headers (ADR 0006).
/// `Content-Type` and `Accept` go along so bodies keep their meaning (#31).
/// Bodies stream both ways.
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
    let sign_in = || {
        if parts.method == Method::GET || parts.method == Method::HEAD {
            let here = format!("/{svc}/{rest}{query}");
            let return_to: String = url::form_urlencoded::byte_serialize(here.as_bytes()).collect();
            Redirect::to(&format!("/login?return_to={return_to}")).into_response()
        } else {
            error(StatusCode::UNAUTHORIZED, "not signed in")
        }
    };
    let Some(id) = session_id(&parts.headers, cookie_name(&app)) else {
        return sign_in();
    };
    let unavailable = || {
        error(
            StatusCode::SERVICE_UNAVAILABLE,
            "sign-in is unavailable; try again shortly",
        )
    };
    let session = match app.current(&id).await {
        Ok(s) => s,
        Err(NoSession::SignIn) => return sign_in(),
        Err(NoSession::Unavailable) => return unavailable(),
    };
    let token = match app.service_token(&id, &session, service).await {
        Ok(t) => t,
        Err(NoSession::SignIn) => return sign_in(),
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
    for name in [header::CONTENT_TYPE, header::ACCEPT] {
        if let Some(v) = parts.headers.get(&name) {
            upstream = upstream.header(name, v.clone());
        }
    }
    if !matches!(parts.method, Method::GET | Method::HEAD | Method::OPTIONS) {
        upstream = upstream.body(reqwest::Body::wrap_stream(body.into_data_stream()));
    }
    let resp = match upstream.send().await {
        Ok(r) => r,
        Err(e) => {
            tracing::warn!(service = %svc, error = %e, "the service didn't answer");
            return error(StatusCode::BAD_GATEWAY, "the service didn't answer");
        }
    };
    let status = StatusCode::from_u16(resp.status().as_u16()).unwrap_or(StatusCode::BAD_GATEWAY);
    let mut out = Response::builder().status(status);
    for name in [header::CONTENT_TYPE, header::CACHE_CONTROL] {
        if let Some(v) = resp.headers().get(&name) {
            out = out.header(name, v.clone());
        }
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
        assert_eq!(local_path("/whoami/me?x=1"), "/whoami/me?x=1");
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
            return_to: "/whoami/me".into(),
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
}
