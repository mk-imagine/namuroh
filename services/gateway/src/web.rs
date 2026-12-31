//! The gateway's routes (ADR 0006).
//!
//! - `GET /login`: starts sign-in (authorization code flow with PKCE).
//! - `GET /callback`: finishes it, and starts a session behind a cookie. A
//!   sign-in it no longer knows starts again at `/login` (#155).
//! - `POST /logout`: ends the session here and at Keycloak.
//! - `POST /backchannel-logout`: Keycloak ending a session elsewhere (#29).
//! - `/api/{service}/{path}`, any method: forwarded with a token for that
//!   service alone (ADR 0018), as the raw path and query the browser sent,
//!   never percent-decoded (#217). Methods that change things need an
//!   `Origin` equal to the gateway's own (#31).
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
//!
//! Those answers alone are compressed, as the browser accepts (#259). An
//! answer that depends on the session never is: its compressed size could
//! leak what it holds (BREACH).

use std::{convert::Infallible, sync::Arc, time::Duration};

use axum::{
    Router,
    body::Body,
    extract::{Form, Query, Request, State},
    http::{HeaderMap, HeaderValue, Method, StatusCode, Uri, header},
    response::{IntoResponse, Json, Redirect, Response},
    routing::{any, get, post},
};
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use futures_util::TryStreamExt;
use rand::RngCore;
use serde::{Deserialize, Serialize};
use tower::{Layer, ServiceExt, service_fn};
use tower_http::{compression::CompressionLayer, limit::RequestBodyLimitLayer};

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
        .route(FORWARDED, any(forward))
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

/// The route each service is forwarded under. It only picks the service: the
/// path sent on is the request's own, raw (`forwarded`).
const FORWARDED: &str = "/api/{svc}/{*rest}";

/// A request under `/api/`, split as it was sent: the service's name and the
/// raw path after `/api/{service}/`, still percent-encoded, so an encoded
/// `%2F`, `%3F` or `%23` stays one, and the raw query, with its `?`. Never
/// axum's `{*rest}`, which is percent-decoded (#217).
pub fn forwarded(uri: &Uri) -> Option<(&str, &str, String)> {
    let (svc, rest) = uri.path().strip_prefix("/api/")?.split_once('/')?;
    let query = uri.query().map(|q| format!("?{q}")).unwrap_or_default();
    Some((svc, rest, query))
}

/// The URL on `svc` that a raw path and query go to, parsed, so dot segments
/// (`..`, `%2e%2e` in any case) are resolved, as a browser would; nothing is
/// decoded or encoded again. `None` when the path resolves outside the
/// service's base, or the URL isn't one. What's checked is exactly what's
/// sent.
pub fn upstream_url(svc: &Service, rest: &str, query: &str) -> Option<url::Url> {
    let base = url::Url::parse(&svc.url).ok()?;
    let url = url::Url::parse(&format!("{}/{rest}{query}", svc.url)).ok()?;
    let within = base.path().trim_end_matches('/');
    let inside = url.path() == within || url.path().starts_with(&format!("{within}/"));
    (url.origin() == base.origin() && inside).then_some(url)
}

/// Where a request under `/api/` goes: its service's name, the service, and
/// the URL on it (`forwarded`, then `upstream_url`), or the answer when
/// there's none: 404 for no such service, 400 for a path outside it.
fn target<'a>(
    services: &'a std::collections::HashMap<String, Service>,
    uri: &'a Uri,
) -> Result<(&'a str, &'a Service, url::Url), Response> {
    let Some((svc, rest, query)) = forwarded(uri) else {
        return Err(error(StatusCode::NOT_FOUND, "not found"));
    };
    let Some(service) = services.get(svc) else {
        return Err(error(StatusCode::NOT_FOUND, "no such service"));
    };
    match upstream_url(service, rest, &query) {
        Some(url) => Ok((svc, service, url)),
        None => Err(error(StatusCode::BAD_REQUEST, "bad path")),
    }
}

/// Whether a request to `url` is one of the service's public reads, and goes
/// with no token: GET or HEAD, on a path that, already parsed and normalized
/// (`upstream_url`), matches one of its patterns, segment by segment in the
/// percent-encoded form.
pub fn is_public(svc: &Service, method: &Method, url: &url::Url) -> bool {
    if !matches!(*method, Method::GET | Method::HEAD) || svc.public_reads.is_empty() {
        return false;
    }
    let Some(segments) = url.path_segments() else {
        return false;
    };
    let segments: Vec<&str> = segments.collect();
    svc.public_reads
        .iter()
        .any(|p| p.matches(segments.iter().copied()))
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
/// session; its answer alone comes back compressed (`compressed`).
async fn forward(State(app): State<Arc<App>>, req: Request) -> Response {
    let (parts, body) = req.into_parts();
    let (svc, service, target) = match target(&app.cfg.services, &parts.uri) {
        Ok(t) => t,
        Err(resp) => return resp,
    };
    if !origin_ok(&parts.method, &parts.headers, &app.cfg.public_origin) {
        tracing::info!(method = %parts.method, "cross-site request refused");
        return error(StatusCode::FORBIDDEN, "cross-site request refused");
    }
    if is_public(service, &parts.method, &target) {
        let method = if parts.method == Method::HEAD {
            reqwest::Method::HEAD
        } else {
            reqwest::Method::GET
        };
        let mut upstream = app.upstream.request(method, target);
        if let Some(v) = parts.headers.get(header::ACCEPT) {
            upstream = upstream.header(header::ACCEPT, v.clone());
        }
        return compressed(&parts.headers, relay(svc, upstream).await).await;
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
    let mut upstream = app.upstream.request(method, target).bearer_auth(token);
    upstream = upstream.headers(allowed(&parts.headers, &TO_SERVICE));
    if !matches!(parts.method, Method::GET | Method::HEAD | Method::OPTIONS) {
        upstream = upstream.body(reqwest::Body::wrap_stream(body.into_data_stream()));
    }
    relay(svc, upstream).await
}

/// A public read's answer, compressed as the request's `Accept-Encoding`
/// asks (#259): Brotli (quality 4) or gzip, streamed, and `Vary:
/// Accept-Encoding` whether compressed or not, so a cache keeps each
/// encoding apart. Only for an answer that is the same for every caller,
/// which no attacker can learn a secret from by its size (BREACH): never for
/// one that depends on the session.
pub async fn compressed(request: &HeaderMap, answer: Response) -> Response {
    let mut req = Request::new(Body::empty());
    for v in request.get_all(header::ACCEPT_ENCODING) {
        req.headers_mut().append(header::ACCEPT_ENCODING, v.clone());
    }
    // The service the layer wraps answers its one call with `answer`.
    let mut answer = Some(answer);
    let answer = service_fn(move |_: Request| {
        let r = answer.take().expect("oneshot calls the service once");
        async move { Ok::<_, Infallible>(r) }
    });
    match CompressionLayer::new().layer(answer).oneshot(req).await {
        Ok(r) => r.map(Body::new),
        Err(never) => match never {},
    }
}

/// Sends a request to a service, and returns its status, `FROM_SERVICE`'s
/// headers and its body (streamed).
async fn relay(svc: &str, upstream: reqwest::RequestBuilder) -> Response {
    let resp = match upstream.send().await {
        Ok(r) => r,
        Err(e) => {
            // reqwest's message quotes the URL, and its query is the
            // visitor's own: their other income, say (ADR 0025). No log line
            // holds one.
            let e = e.without_url();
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
        upstream_url(svc, rest, query)
            .filter(|u| is_public(svc, &method, u))
            .map(|u| u.to_string())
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
    fn public_reads_match_what_is_sent() {
        // Encoded, a `/` is part of one segment, and is sent so: the
        // service decodes and checks the slug itself. Encoded twice, `..`
        // is no dot segment, here or at the service.
        let svc = pages("pages=/published/*");
        for (rest, sent) in [
            ("published/a%2Fb", "http://pages:8080/published/a%2Fb"),
            (
                "published/%2e%2e%2Fall",
                "http://pages:8080/published/%2e%2e%2Fall",
            ),
            (
                "published/%252e%252e",
                "http://pages:8080/published/%252e%252e",
            ),
            (
                "published/a%3Fb%23c",
                "http://pages:8080/published/a%3Fb%23c",
            ),
        ] {
            assert_eq!(public(&svc, Method::GET, rest, "").as_deref(), Some(sent));
        }
        for rest in [
            "published/%2E%2e",
            "published/%2e%2E/all",
            "published/%252e%252e/all",
            "published/a/%2e%2e/%2e%2e/all",
        ] {
            assert_eq!(public(&svc, Method::GET, rest, ""), None, "{rest:?}");
        }
    }

    fn uri(s: &str) -> Uri {
        s.parse().unwrap()
    }

    #[test]
    fn the_raw_path_and_query_are_forwarded() {
        let u = uri("/api/pages/all/a%2Fb%3Fc%23d/e?x=%2F&y=%3F%23&z");
        assert_eq!(
            forwarded(&u),
            Some(("pages", "all/a%2Fb%3Fc%23d/e", "?x=%2F&y=%3F%23&z".into()))
        );
        let svc = pages("");
        let url = upstream_url(&svc, "all/a%2Fb%3Fc%23d/e", "?x=%2F&y=%3F%23&z").unwrap();
        assert_eq!(
            url.as_str(),
            "http://pages:8080/all/a%2Fb%3Fc%23d/e?x=%2F&y=%3F%23&z"
        );
        assert_eq!(
            url.path_segments().unwrap().collect::<Vec<_>>(),
            ["all", "a%2Fb%3Fc%23d", "e"],
            "still two segments, and no query or fragment from the path"
        );
        assert_eq!(url.query(), Some("x=%2F&y=%3F%23&z"));
        assert_eq!(url.fragment(), None);
        assert_eq!(
            forwarded(&uri("/api/pages/")),
            Some(("pages", "", String::new()))
        );
        assert_eq!(forwarded(&uri("/api/pages")), None);
        assert_eq!(forwarded(&uri("/other/pages/x")), None);
        // The service's name is matched as sent, never decoded.
        let services = crate::config::parse_services("pages=pages@http://pages:8080").unwrap();
        assert_eq!(
            target(&services, &uri("/api/pa%67es/all"))
                .err()
                .map(|r| r.status()),
            Some(StatusCode::NOT_FOUND)
        );
    }

    #[test]
    fn dot_segments_never_leave_the_service() {
        // At the root, `..` stops at `/`, as a browser's would.
        let root = pages("");
        for (rest, sent) in [
            ("../../x", "http://pages:8080/x"),
            ("%2e%2e/x", "http://pages:8080/x"),
            ("a/%2E%2e/b", "http://pages:8080/b"),
            ("a/./b", "http://pages:8080/a/b"),
            ("%252e%252e/x", "http://pages:8080/%252e%252e/x"),
        ] {
            assert_eq!(
                upstream_url(&root, rest, "")
                    .map(|u| u.to_string())
                    .as_deref(),
                Some(sent),
                "{rest:?}"
            );
        }
        // Under a base with a path, never outside it.
        let mut s = crate::config::parse_services("x=x@http://x:8080/base").unwrap();
        let based = s.remove("x").unwrap();
        for rest in [
            "..",
            "../other",
            "%2e%2e/other",
            "%2E%2e/other",
            ".%2e/other",
            "a/../../other",
            "a/%2e%2e/%2e%2e/other",
            "../base2/x",
        ] {
            assert_eq!(upstream_url(&based, rest, ""), None, "{rest:?}");
        }
        for (rest, sent) in [
            ("", "http://x:8080/base/"),
            ("a/../b", "http://x:8080/base/b"),
            ("a/%2e%2e/b", "http://x:8080/base/b"),
            ("..%2Fother", "http://x:8080/base/..%2Fother"),
            ("%252e%252e/other", "http://x:8080/base/%252e%252e/other"),
            ("/a", "http://x:8080/base//a"),
        ] {
            assert_eq!(
                upstream_url(&based, rest, "")
                    .map(|u| u.to_string())
                    .as_deref(),
                Some(sent),
                "{rest:?}"
            );
        }
    }

    /// A stub service: answers each request with its request line.
    async fn stub_service() -> std::net::SocketAddr {
        use tokio::io::{AsyncReadExt, AsyncWriteExt};
        let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = l.local_addr().unwrap();
        tokio::spawn(async move {
            while let Ok((mut c, _)) = l.accept().await {
                tokio::spawn(async move {
                    let mut buf = Vec::new();
                    let mut chunk = [0u8; 1024];
                    while !buf.windows(4).any(|w| w == b"\r\n\r\n") {
                        match c.read(&mut chunk).await {
                            Ok(0) | Err(_) => return,
                            Ok(n) => buf.extend_from_slice(&chunk[..n]),
                        }
                    }
                    let text = String::from_utf8_lossy(&buf);
                    let line = text.lines().next().unwrap_or_default().to_string();
                    let resp = format!(
                        "HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{line}",
                        line.len()
                    );
                    let _ = c.write_all(resp.as_bytes()).await;
                });
            }
        });
        addr
    }

    /// Sends `target` exactly as written, as an HTTP/1.1 GET, and returns
    /// the status and the body.
    async fn raw_get(addr: std::net::SocketAddr, target: &str) -> (u16, String) {
        use tokio::io::{AsyncReadExt, AsyncWriteExt};
        let mut c = tokio::net::TcpStream::connect(addr).await.unwrap();
        c.write_all(
            format!("GET {target} HTTP/1.1\r\nHost: gateway\r\nConnection: close\r\n\r\n")
                .as_bytes(),
        )
        .await
        .unwrap();
        let mut out = String::new();
        c.read_to_string(&mut out).await.unwrap();
        let status = out[9..12].parse().unwrap();
        let body = out
            .split_once("\r\n\r\n")
            .map(|(_, b)| b)
            .unwrap_or_default();
        // Chunked, from axum: the one chunk's data.
        let body = match body.split_once("\r\n") {
            Some((len, rest)) if u16::from_str_radix(len, 16).is_ok() => {
                rest.split("\r\n").next().unwrap_or_default().to_string()
            }
            _ => body.to_string(),
        };
        (status, body)
    }

    #[tokio::test]
    async fn encoded_delimiters_reach_the_service_encoded() {
        // Through axum's own routing, on the route the gateway serves, to a
        // stub service over the network: what the service sees (#217).
        let stub = stub_service().await;
        let services =
            Arc::new(crate::config::parse_services(&format!("stub=stub@http://{stub}")).unwrap());
        async fn probe(
            State(services): State<Arc<std::collections::HashMap<String, Service>>>,
            req: Request,
        ) -> Response {
            match target(&services, req.uri()) {
                Ok((svc, _, url)) => relay(svc, reqwest::Client::new().get(url)).await,
                Err(resp) => resp,
            }
        }
        let gateway = Router::new()
            .route(FORWARDED, any(probe))
            .with_state(services);
        let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = l.local_addr().unwrap();
        tokio::spawn(async move { axum::serve(l, gateway).await });

        for (sent, seen) in [
            (
                "/api/stub/all/a%2Fb%3Fc%23d?x=%2F&y=%3F%23",
                "GET /all/a%2Fb%3Fc%23d?x=%2F&y=%3F%23 HTTP/1.1",
            ),
            ("/api/stub/a%2fb", "GET /a%2fb HTTP/1.1"),
            ("/api/stub/%252e%252e/x", "GET /%252e%252e/x HTTP/1.1"),
            ("/api/stub/a/../b", "GET /b HTTP/1.1"),
            ("/api/stub/a/%2E%2e/%2e%2e/b", "GET /b HTTP/1.1"),
            (
                "/api/stub/x?q=a%26b%3Dc&r=%25",
                "GET /x?q=a%26b%3Dc&r=%25 HTTP/1.1",
            ),
        ] {
            assert_eq!(raw_get(addr, sent).await, (200, seen.to_string()), "{sent}");
        }
    }

    /// Collects what's logged while it's the subscriber's writer.
    #[derive(Clone, Default)]
    struct Logged(Arc<std::sync::Mutex<Vec<u8>>>);

    impl std::io::Write for Logged {
        fn write(&mut self, line: &[u8]) -> std::io::Result<usize> {
            self.0.lock().unwrap().extend_from_slice(line);
            Ok(line.len())
        }
        fn flush(&mut self) -> std::io::Result<()> {
            Ok(())
        }
    }

    #[tokio::test]
    async fn a_failed_request_is_logged_without_its_query() {
        // A port that was free a moment ago, so nothing answers there.
        let addr = {
            let l = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
            l.local_addr().unwrap()
        };
        let logged = Logged::default();
        let writer = logged.clone();
        let status = {
            let _subscriber = tracing::subscriber::set_default(
                tracing_subscriber::fmt()
                    .json()
                    .with_writer(move || writer.clone())
                    .finish(),
            );
            let url = format!("http://{addr}/games/powerball/value?income=50000");
            relay("lottery", reqwest::Client::new().get(url))
                .await
                .status()
        };
        assert_eq!(status, StatusCode::BAD_GATEWAY);
        let line = String::from_utf8(logged.0.lock().unwrap().clone()).unwrap();
        assert!(
            line.contains("the service didn't answer") && line.contains("lottery"),
            "{line}"
        );
        assert!(
            !line.contains("income") && !line.contains("50000"),
            "{line}"
        );
    }

    #[tokio::test]
    async fn axum_decodes_the_rest_of_the_route() {
        // Why `forwarded` reads the URI: the route's own `{*rest}` is
        // percent-decoded, `%2F` into `/` (#217).
        async fn rest(
            axum::extract::Path((_, rest)): axum::extract::Path<(String, String)>,
        ) -> String {
            rest
        }
        let r = Router::new().route(FORWARDED, any(rest));
        let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = l.local_addr().unwrap();
        tokio::spawn(async move { axum::serve(l, r).await });
        assert_eq!(
            raw_get(addr, "/api/stub/a%2Fb%3Fc%23d").await,
            (200, "a/b?c#d".to_string())
        );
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

    /// A public read's answer, as a service sends it: JSON, a few kB.
    fn public_answer() -> (String, Response) {
        let quake = serde_json::json!({ "id": "us7000abcd", "magnitude": 4.6, "place": "south of the Fiji Islands" });
        let json = serde_json::json!({ "quakes": vec![quake; 40] }).to_string();
        let answer = (
            [(header::CONTENT_TYPE, "application/json")],
            Body::from_stream(futures_util::stream::iter([Ok::<_, std::io::Error>(
                json.clone(),
            )])),
        )
            .into_response();
        (json, answer)
    }

    #[tokio::test]
    async fn public_reads_are_compressed_as_asked() {
        use std::io::Read;
        for (accept, want) in [
            (None, None),
            (Some("identity"), None),
            (Some("zstd"), None),
            (Some("gzip"), Some("gzip")),
            (Some("br"), Some("br")),
            // A browser's: Brotli, the smaller.
            (Some("gzip, deflate, br, zstd"), Some("br")),
            (Some("br;q=0.5, gzip"), Some("gzip")),
        ] {
            let mut h = HeaderMap::new();
            if let Some(a) = accept {
                h.insert(header::ACCEPT_ENCODING, HeaderValue::from_static(a));
            }
            let (json, answer) = public_answer();
            let r = compressed(&h, answer).await;
            let encoding = r.headers().get(header::CONTENT_ENCODING).cloned();
            assert_eq!(
                encoding.as_ref().map(|v| v.to_str().unwrap()),
                want,
                "{accept:?}"
            );
            // Every answer that can be compressed says so, compressed or not.
            assert_eq!(r.headers()[header::VARY], "accept-encoding", "{accept:?}");
            assert_eq!(r.headers()[header::CONTENT_TYPE], "application/json");
            let bytes = axum::body::to_bytes(r.into_body(), 1 << 20).await.unwrap();
            let mut plain = String::new();
            match want {
                None => plain = String::from_utf8(bytes.to_vec()).unwrap(),
                Some("gzip") => {
                    flate2::read::GzDecoder::new(&bytes[..])
                        .read_to_string(&mut plain)
                        .unwrap();
                }
                Some(_) => {
                    brotli_decompressor::Decompressor::new(&bytes[..], 4096)
                        .read_to_string(&mut plain)
                        .unwrap();
                }
            }
            assert_eq!(plain, json, "{accept:?}");
            if want.is_some() {
                assert!(
                    bytes.len() * 4 < json.len(),
                    "{accept:?}: {} of {} bytes",
                    bytes.len(),
                    json.len()
                );
            }
        }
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
