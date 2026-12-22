//! The routes. `GET /recent` (and HEAD) is public: the gateway forwards it
//! with no token (PUBLIC_READS, ADR 0020), and the service reads none. Every
//! other path answers 401, as pages' do without a valid token, so a caller
//! learns nothing about which paths exist; this slice has no token check,
//! so no token is valid yet (slice 3 adds ADR 0007's, and its routes).

use std::sync::Arc;

use axum::{
    Json, Router,
    extract::{DefaultBodyLimit, RawQuery, State},
    http::{HeaderValue, StatusCode, header},
    response::{IntoResponse, Response},
    routing::get,
};

use crate::{
    check::Contract,
    contract::{self, QuakeQuery, Quakes},
    db::{Db, DbError, Filter, parse_cursor},
    time::{parse_ms, rfc3339},
};

pub struct App {
    pub db: Db,
    pub contract: Contract,
}

/// GET /recent's page size with no `limit`.
pub const DEFAULT_LIMIT: u64 = 100;

pub fn router(app: Arc<App>) -> Router {
    Router::new()
        .route("/recent", get(recent))
        .fallback(|| async { error(StatusCode::UNAUTHORIZED, "unauthorized") })
        .layer(DefaultBodyLimit::max(16 * 1024))
        .with_state(app)
}

pub fn error(status: StatusCode, why: &str) -> Response {
    let mut r = (
        status,
        [(header::CACHE_CONTROL, "no-store")],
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

/// The contract's query, checked and typed, as the store's filter.
pub fn filter(contract: &Contract, raw: Option<&str>) -> Result<Filter, String> {
    let q: QuakeQuery = contract.query("QuakeQuery", raw)?;
    let time = |name: &str, v: &Option<String>| -> Result<Option<i64>, String> {
        v.as_deref()
            .map(|s| parse_ms(s).ok_or(format!("{name} isn't a date-time")))
            .transpose()
    };
    Ok(Filter {
        min_magnitude: q.min_magnitude,
        min_latitude: q.min_latitude,
        max_latitude: q.max_latitude,
        min_longitude: q.min_longitude,
        max_longitude: q.max_longitude,
        since_ms: time("since", &q.since)?,
        until_ms: time("until", &q.until)?,
        after: q
            .cursor
            .as_ref()
            .map(|c| parse_cursor(c).ok_or("cursor isn't a cursor".to_string()))
            .transpose()?,
        limit: q.limit.map_or(DEFAULT_LIMIT, |n| n.get()),
    })
}

async fn recent(State(app): State<Arc<App>>, RawQuery(raw): RawQuery) -> Response {
    let f = match filter(&app.contract, raw.as_deref()) {
        Ok(f) => f,
        Err(why) => return error(StatusCode::BAD_REQUEST, &why),
    };
    match app.db.quakes(f).await {
        Ok(page) => (
            // As USGS's own feed: the data changes at most every 15 minutes,
            // and no answer depends on who asks.
            [(header::CACHE_CONTROL, "public, max-age=60")],
            Json(Quakes {
                as_of: page.state.checked_ms.map(rfc3339),
                source_generated: page.state.generated_ms.map(rfc3339),
                quakes: page.quakes,
                next: page.next,
            }),
        )
            .into_response(),
        Err(e) => db_error(e),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn filters() {
        let c = Contract::load();
        let f = filter(
            &c,
            Some("min_longitude=170&max_longitude=-170&since=2026-12-18T00%3A00%3A00Z&cursor=1797631883794.us7000u76d"),
        )
        .unwrap();
        assert_eq!(
            (f.min_longitude, f.max_longitude),
            (Some(170.0), Some(-170.0))
        );
        assert_eq!(f.since_ms, Some(1797552000000));
        assert_eq!(f.after, Some((1797631883794, "us7000u76d".into())));
        assert_eq!(f.limit, DEFAULT_LIMIT);
        assert_eq!(filter(&c, Some("limit=5.0")).unwrap().limit, 5);
        assert!(filter(&c, Some("since=soon")).is_err());
    }
}
