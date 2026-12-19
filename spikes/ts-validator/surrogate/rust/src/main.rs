fn main() {
    // What a Rust reader gets from the bytes Oracle holds for "a\ud800b",
    // as node-oracledb wrote them (61 ef bf bd 62).
    let stored = vec![0x61, 0xef, 0xbf, 0xbd, 0x62];
    println!("from the stored bytes: {:?}", String::from_utf8(stored));
    // And serde_json on the escape itself.
    println!("serde_json on \"a\\ud800b\": {:?}", serde_json::from_str::<String>(r#""a\ud800b""#));
}
