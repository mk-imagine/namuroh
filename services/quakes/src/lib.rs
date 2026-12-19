//! Quake watch (Phase 2, Stage 3), Rust's first service: USGS's earthquakes,
//! fetched by a job inside the service every 15 minutes (ADR 0021), kept 30
//! days in its own schema, and served by a public `GET /recent` (ADR 0020's
//! public reads). axum 0.8, the contract checked at runtime (ADR 0008), and
//! Oracle's beta `oracledb` crate behind a pool with semaphores and an idle
//! reaper (ADR 0002, ADR 0010). `main.rs` wires them together.

pub mod check;
pub mod config;
pub mod contract;
pub mod db;
pub mod fetch;
pub mod job;
pub mod liveness;
pub mod log;
pub mod status;
pub mod time;
pub mod web;
