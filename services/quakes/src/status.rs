//! What the job last read or wrote of the feed's state, kept in memory for
//! the liveness listener's `/feed`, so the hourly staleness check
//! (deploy/deployer/backup-age.sh, through `quakes feed-status`) costs no
//! database session and needs no credential. It's the database's row as of
//! the job's last run: the job reads it at start and at every run, and keeps
//! what every write returns. Until the first read succeeds, it's unknown.

use std::sync::Mutex;

use serde_json::{Value, json};

use crate::{db::FeedState, time::now_ms};

pub struct Status {
    started_ms: i64,
    feed: Mutex<Option<FeedState>>,
}

impl Default for Status {
    fn default() -> Self {
        Status::new()
    }
}

impl Status {
    pub fn new() -> Status {
        Status {
            started_ms: now_ms(),
            feed: Mutex::new(None),
        }
    }

    pub fn set(&self, s: FeedState) {
        *self.feed.lock().expect("not poisoned") = Some(s);
    }

    pub fn get(&self) -> Option<FeedState> {
        self.feed.lock().expect("not poisoned").clone()
    }

    /// `/feed`'s answer: `None` while unknown.
    pub fn report(&self) -> Option<Value> {
        self.get().map(|s| {
            json!({
                "started_ms": self.started_ms,
                "checked_ms": s.checked_ms,
                "failures": s.failures,
                "invalid": s.invalid,
            })
        })
    }
}

/// `quakes feed-status`'s line from `/feed`'s answer: the data's age in
/// hours, to one decimal, then the runs in a row whose body failed
/// validation, as `0.3 0`. With no good fetch yet, the age counts from the
/// service's start, so a service that never fetches still ages into the
/// alarm, and a new one doesn't fire it in its first seconds.
pub fn age_line(report: &Value, now_ms: i64) -> Result<String, String> {
    let n = |k: &str| report.get(k).and_then(Value::as_i64);
    let since = n("checked_ms")
        .or(n("started_ms"))
        .ok_or("the answer has neither checked_ms nor started_ms")?;
    let invalid = n("invalid").ok_or("the answer has no invalid count")?;
    let hours = (now_ms - since).max(0) as f64 / 3_600_000.0;
    Ok(format!("{hours:.1} {invalid}"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn unknown_until_set() {
        let s = Status::new();
        assert!(s.report().is_none());
        s.set(FeedState {
            checked_ms: Some(1_000),
            invalid: 2,
            failures: 3,
            ..FeedState::default()
        });
        let r = s.report().unwrap();
        assert_eq!(r["checked_ms"], 1_000);
        assert_eq!(r["invalid"], 2);
        assert_eq!(r["failures"], 3);
    }

    #[test]
    fn age_lines() {
        let hour = 3_600_000;
        let r = json!({"started_ms": 0, "checked_ms": 10 * hour, "invalid": 0, "failures": 0});
        assert_eq!(age_line(&r, 10 * hour + hour * 3 / 10).unwrap(), "0.3 0");
        let never = json!({"started_ms": 0, "checked_ms": null, "invalid": 3, "failures": 3});
        assert_eq!(age_line(&never, 3 * hour).unwrap(), "3.0 3");
        assert!(age_line(&json!({}), 0).is_err());
    }
}
