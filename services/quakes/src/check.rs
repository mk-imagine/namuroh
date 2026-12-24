//! Request checks against the contract itself (ADR 0008, rules 4 and 5). A
//! query is checked against `contract.json`, compiled once at start, before
//! serde gives it a generated type. typify's types check string lengths and
//! patterns, but not number ranges (the quakes spike: 17 of its conformance
//! checks failed on the types alone), so the schema is the check and the
//! types are the shape. A query's numbers and integers are read by JSON's
//! grammar, as TypeScript and Python read them, and an integer as JSON
//! Schema counts one, so `limit=5.0` is 5 and `min_magnitude=+5` is refused
//! (ADR 0008, rule 4, revised 2026-12-23).

use std::collections::{BTreeMap, HashSet};

use jsonschema::Validator;
use serde::de::DeserializeOwned;
use serde_json::{Map, Value};

const CONTRACT: &str = include_str!("../contract/contract.json");

/// The shapes a request carries, each checked before it's typed.
const CHECKED: [&str; 1] = ["QuakeQuery"];

pub struct Contract {
    defs: Value,
    validators: BTreeMap<&'static str, Validator>,
}

impl Default for Contract {
    fn default() -> Self {
        Contract::load()
    }
}

impl Contract {
    pub fn load() -> Contract {
        let root: Value = serde_json::from_str(CONTRACT).expect("contract.json is JSON");
        let defs = root["$defs"].clone();
        let validators = CHECKED
            .into_iter()
            .map(|name| {
                let schema = serde_json::json!({
                    "$schema": "https://json-schema.org/draft/2020-12/schema",
                    "$defs": defs,
                    "$ref": format!("#/$defs/{name}"),
                });
                let v = jsonschema::draft202012::options()
                    .should_validate_formats(true)
                    .build(&schema)
                    .unwrap_or_else(|e| panic!("contract.json {name}: {e}"));
                (name, v)
            })
            .collect();
        Contract { defs, validators }
    }

    fn validate(&self, name: &str, value: &Value) -> Result<(), String> {
        match self.validators[name].iter_errors(value).next() {
            None => Ok(()),
            Some(e) => {
                let path = e.instance_path().to_string();
                Err(if path.is_empty() {
                    e.to_string()
                } else {
                    format!("{}: {e}", path.trim_start_matches('/'))
                })
            }
        }
    }

    /// A property's schema, following one local `$ref` into `$defs`.
    fn property<'a>(&'a self, prop: &'a Value) -> &'a Value {
        match prop["$ref"]
            .as_str()
            .and_then(|r| r.strip_prefix("#/$defs/"))
        {
            Some(name) => &self.defs[name],
            None => prop,
        }
    }

    /// A query string: each parameter `name` declares, read as the type its
    /// schema gives, then the whole object checked against `name` and typed.
    /// Parameters it doesn't declare are ignored, as unknown fields are; one
    /// given twice is refused.
    pub fn query<T: DeserializeOwned>(&self, name: &str, raw: Option<&str>) -> Result<T, String> {
        let props = &self.defs[name]["properties"];
        let mut seen = HashSet::new();
        let mut obj = Map::new();
        for (k, v) in form_urlencoded::parse(raw.unwrap_or("").as_bytes()) {
            let Some(prop) = props.get(k.as_ref()) else {
                continue;
            };
            if !seen.insert(k.to_string()) {
                return Err(format!("{k} is given twice"));
            }
            let value = match self.property(prop)["type"].as_str() {
                Some("number") => number(&v).ok_or_else(|| format!("{k} must be a number"))?,
                Some("integer") => integer(&v).ok_or_else(|| format!("{k} must be an integer"))?,
                Some("boolean") => match v.as_ref() {
                    "true" => Value::Bool(true),
                    "false" => Value::Bool(false),
                    _ => return Err(format!("{k} must be true or false")),
                },
                _ => Value::String(v.to_string()),
            };
            obj.insert(k.to_string(), value);
        }
        let value = Value::Object(obj);
        self.validate(name, &value)?;
        serde_json::from_value(value).map_err(|e| format!("the query: {e}"))
    }
}

/// A query value read by JSON's number grammar (RFC 8259, section 6), as
/// TypeScript and Python read one (ADR 0008, rule 4, revised 2026-12-23).
/// Never what JSON doesn't write, though `parse::<f64>()` takes some of it:
/// `+5`, `05`, `5.`, `.5`, `NaN`, `inf`, `0x10`; nor a number past a double
/// (`1e400`). serde_json's parser is that grammar, but it skips the
/// whitespace around a value, which a number has none of.
fn json_number(v: &str) -> Option<serde_json::Number> {
    if v.bytes().any(|b| b.is_ascii_whitespace()) {
        return None;
    }
    serde_json::from_str(v).ok()
}

/// A query value read as a JSON Schema number: a JSON number, as a double,
/// so `5`, `5.0` and `5e0` are all 5.0. With `float_roundtrip` (rule 5),
/// serde_json's double is the nearest, the one `parse::<f64>()` gave before.
fn number(v: &str) -> Option<Value> {
    json_number(v)?
        .as_f64()
        .and_then(serde_json::Number::from_f64)
        .map(Value::Number)
}

/// A query value read as a JSON Schema integer: a JSON number whose fraction
/// is zero, so `5`, `5.0` and `5e0` are all 5, as they are to Ajv and
/// jsonschema-rs (ADR 0008, revised 2026-12-22). Never `5.5`. An integer
/// past i64 stays a number, for the schema's bounds to refuse.
fn integer(v: &str) -> Option<Value> {
    let n = json_number(v)?;
    if n.is_i64() || n.is_u64() {
        return Some(Value::Number(n));
    }
    let f = n.as_f64()?;
    if f.fract() != 0.0 {
        return None;
    }
    // 2^63: every integral double from -2^63 up to it is an i64 exactly.
    const I64_END: f64 = 9_223_372_036_854_775_808.0;
    Some(if (-I64_END..I64_END).contains(&f) {
        Value::from(f as i64)
    } else {
        Value::Number(n)
    })
}

#[cfg(test)]
mod tests {
    use super::Contract;
    use crate::contract::QuakeQuery;

    #[test]
    fn queries() {
        let c = Contract::load();
        let q: QuakeQuery = c
            .query(
                "QuakeQuery",
                Some("min_magnitude=4.5&limit=10&since=2026-12-01T00%3A00%3A00Z&cursor=1797631883794.us7000u76d&other=x"),
            )
            .unwrap();
        assert_eq!(q.min_magnitude, Some(4.5));
        assert_eq!(q.limit.map(|n| n.get()), Some(10));
        assert_eq!(q.since.as_deref(), Some("2026-12-01T00:00:00Z"));
        assert_eq!(
            q.cursor.as_ref().map(|c| c.as_str()),
            Some("1797631883794.us7000u76d")
        );
        let none: QuakeQuery = c.query("QuakeQuery", None).unwrap();
        assert_eq!(none.limit, None);
        // Inclusive bounds.
        for ok in [
            "min_magnitude=-2",
            "min_magnitude=10",
            "limit=500",
            "min_longitude=180",
        ] {
            assert!(
                c.query::<QuakeQuery>("QuakeQuery", Some(ok)).is_ok(),
                "{ok}"
            );
        }
    }

    #[test]
    fn refused_queries() {
        let c = Contract::load();
        for bad in [
            "min_magnitude=big",
            "min_magnitude=NaN",
            "min_magnitude=inf",
            "min_magnitude=11",
            // The nearest double past the bound: with serde_json's default
            // float parsing, 10.000000000000002 would still be checked as
            // read, but 0.9999999999999999-style values round to the bound.
            "min_magnitude=10.000000000000002",
            "min_magnitude=-2.0000000000000004",
            "limit=1.5",
            "limit=0",
            "limit=501",
            "min_latitude=-90.5",
            "max_longitude=180.00000000000003",
            "since=yesterday",
            "since=2026-12-01",
            "until=2026-13-01T00%3A00%3A00Z",
            "cursor=nope",
            "cursor=12.a%20b",
            "limit=1&limit=2",
        ] {
            assert!(
                c.query::<QuakeQuery>("QuakeQuery", Some(bad)).is_err(),
                "{bad}"
            );
        }
    }

    /// An integral number is an integer however JSON writes it, a zero
    /// fraction or an exponent included (ADR 0008, revised 2026-12-22).
    #[test]
    fn integers_with_a_fraction_or_an_exponent() {
        let c = Contract::load();
        for (raw, want) in [
            ("limit=5.0", 5),
            ("limit=100.0", 100),
            ("limit=5.000", 5),
            ("limit=1.0", 1),
            ("limit=500.0", 500),
            ("limit=1e1", 10),
            ("limit=1E1", 10),
            ("limit=1.5e1", 15),
            ("limit=1e%2B2", 100),
            ("limit=5000e-1", 500),
        ] {
            let q: QuakeQuery = c
                .query("QuakeQuery", Some(raw))
                .unwrap_or_else(|e| panic!("{raw}: {e}"));
            assert_eq!(q.limit.map(|n| n.get()), Some(want), "{raw}");
        }
    }

    /// Refused with the answers they had before: not an integer, or past a
    /// bound, however it is written. What JSON doesn't write is not an
    /// integer, `+5` and `05` included, which `parse::<i64>()` took.
    #[test]
    fn integers_refused_as_before() {
        let c = Contract::load();
        let why = |raw: &str| {
            c.query::<QuakeQuery>("QuakeQuery", Some(raw))
                .err()
                .unwrap_or_else(|| panic!("{raw} was accepted"))
        };
        for raw in [
            "limit=5.5",
            "limit=abc",
            "limit=",
            "limit=100.000001",
            "limit=1.5e0",
            "limit=NaN",
            "limit=Infinity",
            "limit=-Infinity",
            "limit=1e400",
            "limit=0x10",
            "limit=5_0",
            "limit=%2B5",
            "limit=05",
            "limit=5.",
            "limit=.5e1",
            "limit=5e",
            "limit=-",
            "limit=%205",
            "limit=5%20",
            "limit=%0A5",
            "limit=%225%22",
            "limit=true",
            "limit=%D9%A1",
        ] {
            assert_eq!(why(raw), "limit must be an integer", "{raw}");
        }
        // Past a bound: the schema's answer, the same for each spelling.
        assert_eq!(
            why("limit=501"),
            "limit: 501 is greater than the maximum of 500"
        );
        assert_eq!(why("limit=0"), "limit: 0 is less than the minimum of 1");
        for (raw, same) in [
            ("limit=501.0", "limit=501"),
            ("limit=5.01e2", "limit=501"),
            ("limit=0.0", "limit=0"),
            ("limit=-0", "limit=0"),
            ("limit=-0.0", "limit=0"),
        ] {
            assert_eq!(why(raw), why(same), "{raw}");
        }
        // Past i64, still a number the schema refuses.
        for raw in [
            "limit=1e20",
            "limit=99999999999999999999",
            "limit=18446744073709551615",
            "limit=-1e20",
        ] {
            let e = why(raw);
            assert!(e.contains("maximum") || e.contains("minimum"), "{raw}: {e}");
        }
    }

    /// A number's answers as they were when Rust's `parse::<f64>()` read it:
    /// the same since it is read by the JSON grammar (ADR 0008, rule 4,
    /// revised 2026-12-23). Not a number; past a bound, the schema's answer
    /// for the value as a double; or accepted as the same double.
    #[test]
    fn numbers_answered_as_before() {
        let c = Contract::load();
        let why = |raw: &str| {
            c.query::<QuakeQuery>("QuakeQuery", Some(raw))
                .err()
                .unwrap_or_else(|| panic!("{raw} was accepted"))
        };
        for raw in [
            "min_magnitude=big",
            "min_magnitude=",
            "min_magnitude=NaN",
            "min_magnitude=nan",
            "min_magnitude=inf",
            "min_magnitude=-inf",
            "min_magnitude=Infinity",
            "min_magnitude=-Infinity",
            "min_magnitude=1e400",
            "min_magnitude=-1e400",
            "min_magnitude=0x10",
            "min_magnitude=5_0",
            "min_magnitude=4%2C5",
            "min_magnitude=.",
            "min_magnitude=-",
            "min_magnitude=5e",
            "min_magnitude=4.5E%2B",
            // A plus unquoted is a space in a query.
            "min_magnitude=+5",
            "min_magnitude=%205",
            "min_magnitude=5%20",
            "min_magnitude=%0A5",
            "min_magnitude=%225%22",
            "min_magnitude=true",
            "min_magnitude=%D9%A1",
            "min_latitude=north",
        ] {
            let field = raw.split('=').next().unwrap();
            assert_eq!(why(raw), format!("{field} must be a number"), "{raw}");
        }
        for (raw, want) in [
            (
                "min_magnitude=11",
                "min_magnitude: 11.0 is greater than the maximum of 10",
            ),
            (
                "min_magnitude=-3",
                "min_magnitude: -3.0 is less than the minimum of -2",
            ),
            (
                "min_magnitude=1e3",
                "min_magnitude: 1000.0 is greater than the maximum of 10",
            ),
            (
                "min_magnitude=10.000000000000002",
                "min_magnitude: 10.000000000000002 is greater than the maximum of 10",
            ),
            (
                "min_magnitude=-2.0000000000000004",
                "min_magnitude: -2.0000000000000004 is less than the minimum of -2",
            ),
            (
                "min_latitude=-90.5",
                "min_latitude: -90.5 is less than the minimum of -90",
            ),
            (
                "max_latitude=90.5",
                "max_latitude: 90.5 is greater than the maximum of 90",
            ),
            (
                "min_longitude=-180.00000000000003",
                "min_longitude: -180.00000000000003 is less than the minimum of -180",
            ),
            (
                "max_longitude=180.00000000000003",
                "max_longitude: 180.00000000000003 is greater than the maximum of 180",
            ),
        ] {
            assert_eq!(why(raw), want, "{raw}");
        }
        for (raw, want) in [
            ("min_magnitude=4.5", 4.5),
            ("min_magnitude=5", 5.0),
            ("min_magnitude=5.0", 5.0),
            ("min_magnitude=5e0", 5.0),
            ("min_magnitude=5E%2B0", 5.0),
            ("min_magnitude=0.5e1", 5.0),
            ("min_magnitude=50e-1", 5.0),
            ("min_magnitude=-2", -2.0),
            ("min_magnitude=10", 10.0),
            ("min_magnitude=0", 0.0),
            ("min_magnitude=-0", -0.0),
            ("min_magnitude=-0.0", -0.0),
            ("min_magnitude=0.1", 0.1),
            ("min_magnitude=9.999999999999998", 9.999999999999998),
            ("min_magnitude=4.50000000000000000000000000001", 4.5),
            ("min_magnitude=1e-400", 0.0),
            ("min_magnitude=5e-324", 5e-324),
        ] {
            let q: QuakeQuery = c
                .query("QuakeQuery", Some(raw))
                .unwrap_or_else(|e| panic!("{raw}: {e}"));
            assert_eq!(
                q.min_magnitude.map(f64::to_bits),
                Some(f64::to_bits(want)),
                "{raw}"
            );
        }
    }

    /// What JSON doesn't write is not a number, though `parse::<f64>()` read
    /// it: refused since a number is read by the JSON grammar (ADR 0008, rule
    /// 4, revised 2026-12-23), as TypeScript and Python refuse it.
    #[test]
    fn numbers_by_the_json_grammar() {
        let c = Contract::load();
        // Each read leniently is a valid value, so only the grammar refuses it.
        let mut wrong = Vec::new();
        for raw in [
            "min_magnitude=%2B5",
            "min_magnitude=.5",
            "min_magnitude=5.",
            "min_magnitude=05",
            "min_magnitude=-.5",
            "min_magnitude=-1.",
            "min_magnitude=-01",
            "min_magnitude=%2B.5",
            "min_magnitude=%2B0",
            "min_magnitude=00",
            "min_magnitude=5.e0",
            "min_magnitude=.5e1",
            "min_magnitude=%2B5e0",
            "max_latitude=%2B45",
            "min_longitude=-0122.3",
        ] {
            let field = raw.split('=').next().unwrap();
            let want = format!("{field} must be a number");
            match c.query::<QuakeQuery>("QuakeQuery", Some(raw)) {
                Err(e) if e == want => {}
                Err(e) => wrong.push(format!("{raw}: {e}")),
                Ok(_) => wrong.push(format!("{raw}: accepted")),
            }
        }
        assert!(
            wrong.is_empty(),
            "not refused as JSON doesn't write them: {wrong:#?}"
        );
        for (raw, want) in [
            ("min_magnitude=2.5", 2.5),
            ("min_magnitude=5", 5.0),
            ("min_magnitude=5e0", 5.0),
            ("min_magnitude=0.5", 0.5),
        ] {
            let q: QuakeQuery = c
                .query("QuakeQuery", Some(raw))
                .unwrap_or_else(|e| panic!("{raw}: {e}"));
            assert_eq!(q.min_magnitude, Some(want), "{raw}");
        }
        let q: QuakeQuery = c.query("QuakeQuery", Some("min_longitude=-122.3")).unwrap();
        assert_eq!(q.min_longitude, Some(-122.3));
    }
}
