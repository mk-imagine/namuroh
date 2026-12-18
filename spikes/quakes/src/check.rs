//! Request checks against the contract itself (ADR 0008; TypeScript's rule 3,
//! in Rust). Bodies and queries are checked against `contract.json`, compiled
//! at start, before serde gives them a generated type. typify's types check
//! string lengths and patterns, but not number ranges or array sizes, so the
//! schema is the check and the types are the shape.

use std::collections::{BTreeMap, HashSet};

use jsonschema::Validator;
use serde::de::DeserializeOwned;
use serde_json::{Map, Value};

const CONTRACT: &str = include_str!("../contract/contract.json");

pub struct Contract {
    defs: Value,
    validators: BTreeMap<&'static str, Validator>,
    /// SKIP_SCHEMA_CHECK=1: the mutation check, the generated types alone.
    skip: bool,
}

const CHECKED: [&str; 2] = ["NewPlace", "QuakeQuery"];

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
        let skip = std::env::var("SKIP_SCHEMA_CHECK").is_ok_and(|v| v == "1");
        Contract {
            defs,
            validators,
            skip,
        }
    }

    fn validate(&self, name: &str, value: &Value) -> Result<(), String> {
        if self.skip {
            return Ok(());
        }
        match self.validators[name].iter_errors(value).next() {
            None => Ok(()),
            Some(e) => {
                let path = e.instance_path().to_string();
                Err(if path.is_empty() {
                    e.to_string()
                } else {
                    format!("{path}: {e}")
                })
            }
        }
    }

    /// A request body: JSON, one value, not null, valid against `name`, then typed.
    pub fn body<T: DeserializeOwned>(&self, name: &str, bytes: &[u8]) -> Result<T, String> {
        if bytes.iter().all(u8::is_ascii_whitespace) {
            return Err("the body is empty".into());
        }
        // serde_json refuses trailing characters, so two values fail here.
        let value: Value =
            serde_json::from_slice(bytes).map_err(|e| format!("the body isn't JSON: {e}"))?;
        if value.is_null() {
            return Err("the body is null".into());
        }
        self.validate(name, &value)?;
        serde_json::from_value(value).map_err(|e| format!("the body: {e}"))
    }

    /// A query string: each parameter `name` declares, read as the type its
    /// schema gives, then the whole object checked against `name` and typed.
    /// Parameters it doesn't declare are ignored, as unknown fields are.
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
            let value = match prop["type"].as_str() {
                Some("number") => v
                    .parse::<f64>()
                    .ok()
                    .and_then(serde_json::Number::from_f64)
                    .map(Value::Number)
                    .ok_or_else(|| format!("{k} must be a number"))?,
                Some("integer") => v
                    .parse::<i64>()
                    .map(Value::from)
                    .map_err(|_| format!("{k} must be an integer"))?,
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

#[cfg(test)]
mod tests {
    use super::Contract;
    use crate::contract::{NewPlace, QuakeQuery};

    #[test]
    fn bodies() {
        let c = Contract::load();
        let ok = br#"{"name":"home","latitude":37.7,"longitude":-122.4,"radius_km":50,"extra":1}"#;
        assert!(c.body::<NewPlace>("NewPlace", ok).is_ok());
        for bad in [
            &b""[..],
            b"null",
            b"[]",
            b"\"text\"",
            b"{not json",
            br#"{"name":"a","latitude":1,"longitude":1,"radius_km":1}{}"#,
            br#"{"name":"a","latitude":90.000001,"longitude":1,"radius_km":1}"#,
            br#"{"name":"a","latitude":1,"longitude":1,"radius_km":0.5}"#,
            // The nearest double under 1: serde_json without float_roundtrip reads it as 1.0.
            br#"{"name":"a","latitude":1,"longitude":1,"radius_km":0.9999999999999999}"#,
            br#"{"name":"","latitude":1,"longitude":1,"radius_km":1}"#,
            br#"{"name":"a","latitude":"1","longitude":1,"radius_km":1}"#,
        ] {
            assert!(
                c.body::<NewPlace>("NewPlace", bad).is_err(),
                "{}",
                String::from_utf8_lossy(bad)
            );
        }
    }

    #[test]
    fn queries() {
        let c = Contract::load();
        let q: QuakeQuery = c
            .query("QuakeQuery", Some("min_magnitude=4.5&limit=10&other=x"))
            .unwrap();
        assert_eq!(q.min_magnitude, Some(4.5));
        assert_eq!(q.limit.map(|n| n.get()), Some(10));
        for bad in [
            "min_magnitude=big",
            "min_magnitude=NaN",
            "min_magnitude=inf",
            "min_magnitude=11",
            "limit=1.5",
            "limit=0",
            "limit=501",
            "min_latitude=-90.5",
            "limit=1&limit=2",
        ] {
            assert!(
                c.query::<QuakeQuery>("QuakeQuery", Some(bad)).is_err(),
                "{bad}"
            );
        }
    }
}
