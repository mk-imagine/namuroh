//! The routes: `GET /quakes` is public (the gateway's PUBLIC_READS would
//! forward it with no token); `/places` checks a token on every method.

use std::sync::Arc;

use axum::{
    Json, Router,
    body::Bytes,
    extract::{DefaultBodyLimit, RawQuery, State},
    http::{HeaderMap, HeaderValue, StatusCode, header},
    response::{IntoResponse, Response},
    routing::get,
};

use crate::{
    check::Contract,
    contract::{self, NewPlace, Places, QuakeQuery, Quakes},
    db::{Db, DbError},
    time::rfc3339,
    token::{Checker, Refusal},
};

pub struct App {
    pub db: Db,
    pub checker: Checker,
    pub contract: Contract,
}

pub fn router(app: Arc<App>) -> Router {
    Router::new()
        .route("/quakes", get(quakes))
        .route("/places", get(places).post(add_place))
        .route("/healthz", get(health))
        .fallback(|| async { error(StatusCode::NOT_FOUND, "not found") })
        .layer(DefaultBodyLimit::max(64 * 1024))
        .with_state(app)
}

fn error(status: StatusCode, why: &str) -> Response {
    let mut r = (
        status,
        Json(contract::Error {
            error: why.to_string(),
        }),
    )
        .into_response();
    if status == StatusCode::UNAUTHORIZED {
        r.headers_mut()
            .insert(header::WWW_AUTHENTICATE, HeaderValue::from_static("Bearer"));
    }
    r
}

fn db_error(e: DbError) -> Response {
    tracing::warn!(error = %e, "database");
    match e {
        DbError::Busy | DbError::Unavailable(_) | DbError::Locked => error(
            StatusCode::SERVICE_UNAVAILABLE,
            "the database is unavailable",
        ),
        DbError::Query(_) => error(StatusCode::INTERNAL_SERVER_ERROR, "internal error"),
    }
}

async fn auth(app: &App, headers: &HeaderMap) -> Result<String, Response> {
    let h = headers
        .get(header::AUTHORIZATION)
        .and_then(|v| v.to_str().ok());
    app.checker.check(h).await.map_err(|r| match r {
        Refusal::Unauthorized(why) => {
            tracing::info!(why = %why, "refused a request");
            error(StatusCode::UNAUTHORIZED, "unauthorized")
        }
        Refusal::Forbidden(why) => {
            tracing::info!(why = %why, "refused a request");
            error(StatusCode::FORBIDDEN, "forbidden")
        }
    })
}

async fn quakes(State(app): State<Arc<App>>, RawQuery(raw): RawQuery) -> Response {
    let q: QuakeQuery = match app.contract.query("QuakeQuery", raw.as_deref()) {
        Ok(q) => q,
        Err(why) => return error(StatusCode::BAD_REQUEST, &why),
    };
    match app.db.quakes(q).await {
        Ok((quakes, state)) => {
            let mut r = Json(Quakes {
                as_of: state.checked_ms.map(rfc3339),
                source_generated: state.generated_ms.map(rfc3339),
                quakes,
            })
            .into_response();
            r.headers_mut().insert(
                header::CACHE_CONTROL,
                HeaderValue::from_static("public, max-age=60"),
            );
            r
        }
        Err(e) => db_error(e),
    }
}

async fn places(State(app): State<Arc<App>>, headers: HeaderMap) -> Response {
    let uid = match auth(&app, &headers).await {
        Ok(u) => u,
        Err(r) => return r,
    };
    match app.db.places(uid).await {
        Ok(places) => Json(Places { places }).into_response(),
        Err(e) => db_error(e),
    }
}

async fn add_place(State(app): State<Arc<App>>, headers: HeaderMap, body: Bytes) -> Response {
    let uid = match auth(&app, &headers).await {
        Ok(u) => u,
        Err(r) => return r,
    };
    let p: NewPlace = match app.contract.body("NewPlace", &body) {
        Ok(p) => p,
        Err(why) => return error(StatusCode::BAD_REQUEST, &why),
    };
    match app.db.add_place(uid, p).await {
        Ok(place) => (StatusCode::CREATED, Json(place)).into_response(),
        Err(e) => db_error(e),
    }
}

/// The pool as it sees itself, for the session counts beside v$session. No
/// database call: a health check holds no session.
async fn health(State(app): State<Arc<App>>) -> Response {
    Json(serde_json::json!({
        "pool_open": app.db.open_count(),
        "pools_opened": app.db.pools_opened(),
    }))
    .into_response()
}
