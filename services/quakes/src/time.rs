//! Times as milliseconds since the epoch, as USGS sends them and the schema
//! stores them, written as RFC 3339 in UTC. ADR 0008 keeps Rust's generated
//! types on `String` for date-times.

pub fn now_ms() -> i64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .expect("after 1970")
        .as_millis() as i64
}

/// 1797631883794 -> "2026-12-18T22:11:23.794Z".
pub fn rfc3339(ms: i64) -> String {
    let secs = ms.div_euclid(1000);
    let milli = ms.rem_euclid(1000);
    let days = secs.div_euclid(86_400);
    let sod = secs.rem_euclid(86_400);
    let (y, m, d) = civil(days);
    format!(
        "{y:04}-{m:02}-{d:02}T{:02}:{:02}:{:02}.{milli:03}Z",
        sod / 3600,
        sod % 3600 / 60,
        sod % 60
    )
}

/// An RFC 3339 date-time, as the contract's `format: date-time` allows, to
/// milliseconds since the epoch; `None` when it isn't one.
pub fn parse_ms(s: &str) -> Option<i64> {
    s.parse::<jiff::Timestamp>()
        .ok()
        .map(|t| t.as_millisecond())
}

/// Days since 1970-01-01 to a date (Howard Hinnant's civil_from_days).
fn civil(z: i64) -> (i64, i64, i64) {
    let z = z + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z.rem_euclid(146_097);
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    (yoe + era * 400 + i64::from(m <= 2), m, d)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn formats() {
        assert_eq!(rfc3339(0), "1970-01-01T00:00:00.000Z");
        assert_eq!(rfc3339(1797631883794), "2026-12-18T22:11:23.794Z");
        assert_eq!(rfc3339(951_782_400_000), "2000-02-29T00:00:00.000Z");
    }

    #[test]
    fn parses() {
        assert_eq!(parse_ms("2026-12-18T22:11:23.794Z"), Some(1797631883794));
        assert_eq!(
            parse_ms("2026-12-18T14:11:23.794-08:00"),
            Some(1797631883794)
        );
        assert_eq!(parse_ms("1970-01-01T00:00:00Z"), Some(0));
        assert_eq!(parse_ms("yesterday"), None);
        assert_eq!(parse_ms("2026-12-18"), None);
        for ms in [0, 1797631883794, 951_782_400_000] {
            assert_eq!(parse_ms(&rfc3339(ms)), Some(ms));
        }
    }
}
