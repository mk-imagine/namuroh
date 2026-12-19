//! Request checks against the contract itself (ADR 0008, rules 4 and 5). A
//! query is checked against `contract.json`, compiled once at start, before
//! serde gives it a generated type. typify's types check string lengths and
//! patterns, but not number ranges (the quakes spike: 17 of its conformance
//! checks failed on the types alone), so the schema is the check and the
//! types are the shape.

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
}
