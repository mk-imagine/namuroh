//! S1 spike: a Rust service that owns schema svc_rust and reaches Oracle with
//! Oracle's pure-Rust `oracledb` driver (beta, no Instant Client).
//!
//!   GET  /health     -> 200 once the database answers, with the signed-in user
//!   POST /roundtrip  -> insert a row into SCHEMA.items and read it back
//!   GET  /isolation  -> try to read OTHER_SCHEMA.items; expect ORA-00942
//!   GET  /ddl        -> try to create a table in SCHEMA; expect ORA-01031
//!
//! Deliberately minimal: std's TcpListener, one thread, one connection. The
//! spike tests the driver, not an HTTP stack.

use std::io::{BufRead, BufReader, Write};
use std::net::{TcpListener, TcpStream};
use std::time::{SystemTime, UNIX_EPOCH};

fn env(k: &str) -> String {
    std::env::var(k).unwrap_or_else(|_| panic!("missing env {k}"))
}

fn json_str(s: &str) -> String {
    let mut out = String::from("\"");
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out.push('"');
    out
}

fn connect() -> Result<oracledb::Connection, oracledb::Error> {
    let config = oracledb::Config::default()
        .set_credentials(&env("DB_USER"), &env("DB_PASSWORD"))
        .set_connect_string(&env("DB_DSN"))?;
    oracledb::connect(config)
}

fn health(conn: &oracledb::Connection) -> Result<String, oracledb::Error> {
    let user: String = conn.query_row("select user from dual", &[])?.get(0)?;
    Ok(format!(r#"{{"ok":true,"user":{}}}"#, json_str(&user)))
}

fn roundtrip(conn: &oracledb::Connection, schema: &str) -> Result<String, oracledb::Error> {
    let nanos = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos();
    let note = format!("rust {nanos}");
    conn.execute(&format!("insert into {schema}.items (note) values (:1)"), &[&note])?;
    conn.commit()?;
    let row = conn.query_row(&format!("select id, note from {schema}.items where note = :1"), &[&note])?;
    let id: i64 = row.get(0)?;
    let got: String = row.get(1)?;
    Ok(format!(
        r#"{{"ok":{},"id":{},"note":{}}}"#,
        got == note,
        id,
        json_str(&got)
    ))
}

fn isolation(conn: &oracledb::Connection, other: &str) -> String {
    match conn.query_row(&format!("select count(*) from {other}.items"), &[]) {
        Ok(row) => {
            let n: i64 = row.get(0).unwrap_or(-1);
            format!(r#"{{"blocked":false,"rows":{n}}}"#)
        }
        Err(e) => format!(
            r#"{{"blocked":{},"error":{}}}"#,
            e.db_error_code() == Some(942),
            json_str(&e.to_string())
        ),
    }
}

/// The runtime user must not be able to change table definitions.
fn ddl(conn: &oracledb::Connection, schema: &str) -> String {
    match conn.execute(&format!("create table {schema}.ddl_probe (id number)"), &[]) {
        Ok(_) => {
            let _ = conn.execute(&format!("drop table {schema}.ddl_probe"), &[]);
            r#"{"blocked":false}"#.to_string()
        }
        Err(e) => format!(
            r#"{{"blocked":{},"error":{}}}"#,
            e.db_error_code() == Some(1031),
            json_str(&e.to_string())
        ),
    }
}

fn respond(mut s: TcpStream, code: u16, body: &str) {
    let reason = match code {
        200 => "OK",
        404 => "Not Found",
        500 => "Internal Server Error",
        _ => "Service Unavailable",
    };
    let _ = write!(
        s,
        "HTTP/1.1 {code} {reason}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
        body.len()
    );
}

fn main() {
    // The service signs in as a runtime user that owns nothing, so its own
    // tables are named through the owner's schema.
    let schema = env("SCHEMA");
    let other = env("OTHER_SCHEMA");
    let mut conn: Option<oracledb::Connection> = None;
    let listener = TcpListener::bind("0.0.0.0:8080").expect("bind");
    eprintln!("svc-rust listening on :8080");

    for stream in listener.incoming().flatten() {
        let mut line = String::new();
        if BufReader::new(&stream).read_line(&mut line).is_err() {
            continue;
        }
        let mut parts = line.split_whitespace();
        let (method, path) = (parts.next().unwrap_or(""), parts.next().unwrap_or(""));

        // Connect lazily and reconnect after a failed ping.
        if conn.as_ref().map(|c| c.ping().is_err()).unwrap_or(true) {
            conn = match connect() {
                Ok(c) => Some(c),
                Err(e) => {
                    let body = format!(r#"{{"ok":false,"error":{}}}"#, json_str(&e.to_string()));
                    respond(stream, 503, &body);
                    continue;
                }
            };
        }
        let c = conn.as_ref().unwrap();

        match (method, path) {
            ("GET", "/health") => match health(c) {
                Ok(body) => respond(stream, 200, &body),
                Err(e) => {
                    let body = format!(r#"{{"ok":false,"error":{}}}"#, json_str(&e.to_string()));
                    respond(stream, 503, &body)
                }
            },
            ("GET", "/ddl") => respond(stream, 200, &ddl(c, &schema)),
            ("POST", "/roundtrip") => match roundtrip(c, &schema) {
                Ok(body) => respond(stream, 200, &body),
                Err(e) => {
                    let body = format!(r#"{{"ok":false,"error":{}}}"#, json_str(&e.to_string()));
                    respond(stream, 500, &body)
                }
            },
            ("GET", "/isolation") => respond(stream, 200, &isolation(c, &other)),
            _ => respond(stream, 404, r#"{"error":"not found"}"#),
        }
    }
}
