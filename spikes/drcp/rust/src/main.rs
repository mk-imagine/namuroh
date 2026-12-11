// Oracle's Rust crate over DRCP: two requests at once, then 30 one at a time, then idle with the pool open.
use std::sync::Arc;
use std::time::{Duration, Instant};

fn main() {
    let dsn = std::env::var("DB_DSN").expect("DB_DSN");
    let i = dsn.to_lowercase().find("(connect_data=").expect("no connect_data");
    let boundary = std::env::var("DRCP_BOUNDARY").ok().filter(|b| !b.is_empty()).map(|b| format!("(POOL_BOUNDARY={b})")).unwrap_or_default();
    let pooled = format!("{}(CONNECT_DATA=(SERVER=POOLED){boundary}{}", &dsn[..i], &dsn[i + "(connect_data=".len()..]);
    let cfg = oracledb::PoolConfig::default()
        .set_credentials(&std::env::var("DRCP_USER").expect("user"), &std::env::var("DRCP_PASSWORD").expect("password"))
        .set_connect_string(&pooled)
        .expect("connect string")
        .set_cclass("NAMUROH_DRCP")
        .set_min_connections(0)
        .set_max_connections(2)
        .set_connection_increment(1);
    let pool = match oracledb::create_pool(cfg) {
        Ok(p) => Arc::new(p),
        Err(e) => {
            println!("pool error: {e}");
            return;
        }
    };
    let handles: Vec<_> = (0..2)
        .map(|_| {
            let p = pool.clone();
            std::thread::spawn(move || match p.acquire() {
                Ok(c) => {
                    if let Err(e) = c.execute("begin dbms_session.sleep(1); end;", &[]) {
                        println!("burst error: {e}");
                    }
                }
                Err(e) => println!("acquire error: {e}"),
            })
        })
        .collect();
    for h in handles {
        h.join().unwrap();
    }
    let mut ts = Vec::new();
    for _ in 0..30 {
        let t = Instant::now();
        match pool.acquire() {
            Ok(c) => {
                let v: Result<i64, _> = c.query_row("select 1 from dual", &[]).and_then(|r| r.get(0));
                if let Err(e) = v {
                    println!("query error: {e}");
                    break;
                }
            }
            Err(e) => {
                println!("acquire error: {e}");
                break;
            }
        }
        ts.push(t.elapsed().as_secs_f64() * 1000.0);
    }
    if !ts.is_empty() {
        ts.sort_by(|a, b| a.partial_cmp(b).unwrap());
        println!("rust oracledb 26.0.0-beta.6: median {:.1} ms over {} requests (acquire, query, release)", ts[ts.len() / 2], ts.len());
    }
    println!("IDLE");
    std::thread::sleep(Duration::from_secs(30));
    let t = Instant::now();
    match pool.acquire().and_then(|c| c.query_row("select 1 from dual", &[]).and_then(|r| r.get::<i64>(0))) {
        Ok(_) => println!("after idle: a request succeeded in {:.1} ms", t.elapsed().as_secs_f64() * 1000.0),
        Err(e) => println!("after idle: error: {e}"),
    }
}
