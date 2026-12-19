//! The service's settings, from its environment (README, "Configuration").
//! Nothing here names USGS: the feed's address is configuration alone, so
//! the local stack, CI and the tests fetch a stand-in, and only production's
//! compose file names the real one (ADR 0021).

use std::time::Duration;

use crate::db;

pub struct Config {
    pub db: db::Settings,
    pub feed_url: String,
    /// The job's interval (ADR 0021: 15 minutes for USGS).
    pub every: Duration,
    /// Rows older than this many days are deleted after each good fetch.
    pub keep_days: i64,
}

/// Never more often than USGS's own cache window, `max-age=60` (ADR 0021).
const MIN_EVERY: Duration = Duration::from_secs(60);

impl Config {
    /// From the process's environment.
    pub fn from_env() -> Result<Config, String> {
        Config::from(|name| std::env::var(name).ok())
    }

    /// From any lookup, for tests.
    pub fn from(get: impl Fn(&str) -> Option<String>) -> Result<Config, String> {
        let need = |name: &str| {
            get(name)
                .filter(|v| !v.is_empty())
                .ok_or(format!("{name} must be set"))
        };
        let secs = |name: &str, default: u64| -> Result<Duration, String> {
            match get(name) {
                None => Ok(Duration::from_secs(default)),
                Some(v) => v
                    .parse::<f64>()
                    .ok()
                    .filter(|s| s.is_finite() && *s >= 0.0)
                    .map(Duration::from_secs_f64)
                    .ok_or(format!("{name} must be a number of seconds, not {v:?}")),
            }
        };
        let password = match (get("DB_PASSWORD"), get("DB_PASSWORD_FILE")) {
            (Some(_), Some(_)) => {
                return Err("set DB_PASSWORD or DB_PASSWORD_FILE, not both".into());
            }
            (Some(p), None) => p,
            (None, Some(path)) => std::fs::read_to_string(&path)
                .map_err(|e| format!("DB_PASSWORD_FILE {path}: {e}"))?
                .trim_end_matches(['\n', '\r'])
                .to_string(),
            (None, None) => return Err("DB_PASSWORD or DB_PASSWORD_FILE must be set".into()),
        };
        let schema = get("DB_SCHEMA").unwrap_or_else(|| "svc_quakes".into());
        if !is_name(&schema) {
            return Err(format!("DB_SCHEMA {schema:?} isn't a schema name"));
        }
        let cap = match get("DB_POOL_MAX") {
            None => 3,
            Some(v) => v
                .parse::<usize>()
                .map_err(|_| format!("DB_POOL_MAX must be a whole number, not {v:?}"))?,
        };
        if cap < 2 {
            return Err(format!(
                "DB_POOL_MAX must be at least 2: one session for requests, one for the job (ADR 0010), not {cap}"
            ));
        }
        let feed_url = need("FEED_URL")?;
        if !(feed_url.starts_with("https://") || feed_url.starts_with("http://")) {
            return Err(format!("FEED_URL {feed_url:?} isn't an http(s) URL"));
        }
        let every = secs("FEED_EVERY", 900)?;
        if every < MIN_EVERY {
            return Err(format!(
                "FEED_EVERY must be at least {} s, the source's cache window (ADR 0021)",
                MIN_EVERY.as_secs()
            ));
        }
        let keep_days = match get("KEEP_DAYS") {
            None => 30,
            Some(v) => v.parse::<i64>().ok().filter(|d| *d >= 1).ok_or(format!(
                "KEEP_DAYS must be a whole number of days, 1 or more, not {v:?}"
            ))?,
        };
        Ok(Config {
            db: db::Settings {
                dsn: need("DB_DSN")?,
                user: need("DB_USER")?,
                password,
                schema,
                cap,
                // 0 turns the reaper off, for the mutation check only: the
                // crate's own pool never closes idle sessions (ADR 0010).
                idle: secs("DB_IDLE_TIMEOUT", 60)?,
                request_wait: secs("DB_REQUEST_WAIT", 5)?,
            },
            feed_url,
            every,
            keep_days,
        })
    }
}

/// A plain unquoted Oracle name: it's written into SQL, never bound.
fn is_name(s: &str) -> bool {
    let mut c = s.chars();
    c.next().is_some_and(|f| f.is_ascii_lowercase())
        && c.all(|ch| ch.is_ascii_lowercase() || ch.is_ascii_digit() || ch == '_')
        && s.len() <= 128
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::HashMap;

    fn with(pairs: &[(&str, &str)]) -> Result<Config, String> {
        let base: HashMap<String, String> = [
            ("DB_DSN", "(description=...)"),
            ("DB_USER", "svc_quakes_app"),
            ("DB_PASSWORD", "pw"),
            ("FEED_URL", "http://quakes-feed:9100/2.5_day.geojson"),
        ]
        .into_iter()
        .chain(pairs.iter().copied())
        .map(|(k, v)| (k.to_string(), v.to_string()))
        .collect();
        Config::from(|k| base.get(k).cloned())
    }

    #[test]
    fn defaults() {
        let c = with(&[]).unwrap();
        assert_eq!(c.db.cap, 3);
        assert_eq!(c.db.schema, "svc_quakes");
        assert_eq!(c.db.idle, Duration::from_secs(60));
        assert_eq!(c.db.request_wait, Duration::from_secs(5));
        assert_eq!(c.every, Duration::from_secs(900));
        assert_eq!(c.keep_days, 30);
    }

    #[test]
    fn the_feed_url_is_required_and_has_no_default() {
        let base: HashMap<&str, &str> =
            [("DB_DSN", "d"), ("DB_USER", "u"), ("DB_PASSWORD", "p")].into();
        let e = Config::from(|k| base.get(k).map(|v| v.to_string()))
            .err()
            .unwrap();
        assert!(e.contains("FEED_URL"), "{e}");
        assert!(with(&[("FEED_URL", "ftp://x")]).is_err());
    }

    #[test]
    fn refuses_bad_settings() {
        for bad in [
            ("FEED_EVERY", "59"),
            ("FEED_EVERY", "soon"),
            ("DB_POOL_MAX", "1"),
            ("DB_POOL_MAX", "x"),
            ("KEEP_DAYS", "0"),
            ("DB_SCHEMA", "svc_quakes; drop table x"),
            ("DB_SCHEMA", "SVC_QUAKES"),
            ("DB_PASSWORD_FILE", "/nonexistent"),
        ] {
            assert!(with(&[bad]).is_err(), "{bad:?}");
        }
    }
}
