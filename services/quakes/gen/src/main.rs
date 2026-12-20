//! Generates Rust types from the contract, as `cargo typify` 0.11.0 does, with
//! one change: strings with a format (uuid, date-time, date, uri) become plain
//! `String`s. `cargo typify` maps them to `uuid::Uuid` and `chrono::DateTime`,
//! which would add two runtime crates; this way the generated code needs only
//! serde and serde_json, regress for patterns, and json-serde, whose
//! `deserialize_some` refuses `null` for an optional field that isn't nullable.
use schemars::schema::{InstanceType, RootSchema, SchemaObject, SingleOrVec};
use typify::{TypeSpace, TypeSpaceImpl, TypeSpaceSettings};

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let [_, input, output] = args.as_slice() else {
        panic!("usage: quakes-gen <contract.json> <out.rs>");
    };
    let content = std::fs::read_to_string(input).expect("read the contract");
    let schema: RootSchema = serde_json::from_str(&content).expect("parse the contract as JSON Schema");

    let mut settings = TypeSpaceSettings::default();
    settings.map_typespace_settings(|typespace| typespace.with_struct_builder(false));
    for format in ["uuid", "date-time", "date", "uri"] {
        // typify matches a conversion by the whole schema, ignoring descriptions.
        let string_with_format = SchemaObject {
            instance_type: Some(SingleOrVec::Single(Box::new(InstanceType::String))),
            format: Some(format.to_string()),
            ..Default::default()
        };
        settings.with_conversion(
            string_with_format,
            "::std::string::String",
            [TypeSpaceImpl::FromStr, TypeSpaceImpl::Display, TypeSpaceImpl::Default].into_iter(),
        );
    }

    let mut type_space = TypeSpace::new(&settings);
    type_space.add_root_schema(schema).expect("convert the contract");
    let intro = "#![allow(clippy::redundant_closure_call)]
#![allow(clippy::needless_lifetimes)]
#![allow(clippy::match_single_binding)]
#![allow(clippy::clone_on_copy)]
";
    let stream = type_space.to_stream().expect("generate types");
    let contents = rustfmt_wrapper::rustfmt(format!("{intro}\n{stream}")).expect("format with rustfmt");
    std::fs::write(output, contents).expect("write the output");
}
