//! S4's Rust caller: exchanges the contract's types with the Go service.
//! `contract` is generated from contract/contract.json at build time.
mod contract;

use contract::{Heartbeat, HeartbeatAck, Manifest, Status};

fn report(ok: bool, what: &str) -> bool {
    println!("{} rust: {what}", if ok { "PASS" } else { "FAIL" });
    ok
}

fn get_manifest(base: &str) -> Result<Manifest, String> {
    let mut resp = ureq::get(format!("{base}/manifest")).call().map_err(|e| format!("GET /manifest: {e}"))?;
    resp.body_mut().read_json::<Manifest>().map_err(|e| format!("decode Manifest: {e}"))
}

fn post_heartbeat(base: &str, hb: &Heartbeat) -> Result<HeartbeatAck, String> {
    let mut resp = ureq::post(format!("{base}/heartbeat")).send_json(hb).map_err(|e| format!("POST /heartbeat: {e}"))?;
    resp.body_mut().read_json::<HeartbeatAck>().map_err(|e| format!("decode HeartbeatAck: {e}"))
}

fn main() {
    let base = std::env::var("SVC_URL").unwrap_or_else(|_| "http://svc-go:8000".to_string());
    let mut ok = match get_manifest(&base) {
        Ok(m) => report(
            m.version.get() >= 1,
            &format!("GET /manifest decoded as Manifest: id {}, version {}, {} permission(s)", m.id, m.version, m.permissions.len()),
        ),
        Err(e) => report(false, &e),
    };
    let heartbeat = Heartbeat {
        service_id: "caller-rust".to_string(),
        instance_id: "6f1c2a3e-8a7b-4c5d-9e0f-1a2b3c4d5e6f".to_string(),
        base_url: "http://caller-rust:8000".to_string(),
        health_path: "/healthz".to_string(),
        data_paths: vec!["/posts".to_string()],
        status: Status::Ready,
        load: Some(0.25),
        // A plain String now: without chrono, the caller formats the time itself.
        sent_at: "2026-12-10T12:00:00Z".to_string(),
    };
    ok &= match post_heartbeat(&base, &heartbeat) {
        Ok(ack) => report(
            ack.accepted && ack.service_id == heartbeat.service_id && ack.ttl_seconds.get() >= 1,
            &format!("POST /heartbeat answered with a HeartbeatAck: accepted {}, ttl {} s", ack.accepted, ack.ttl_seconds),
        ),
        Err(e) => report(false, &e),
    };
    std::process::exit(if ok { 0 } else { 1 });
}
