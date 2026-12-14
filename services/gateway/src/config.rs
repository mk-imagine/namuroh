//! The gateway's configuration, from the environment (ADR 0006): the issuer,
//! its own public URL, its client, Redis, and the map of services.

use std::{collections::HashMap, time::Duration};

#[derive(Clone, Debug, PartialEq)]
pub struct Service {
    pub name: String,
    pub audience: String,
    /// The service's base URL inside the network, with no trailing slash.
    pub url: String,
}

#[derive(Clone, Debug)]
pub struct Config {
    /// The realm's URL: every token's `iss`.
    pub issuer: String,
    /// Where browsers reach the gateway, with no trailing slash.
    pub public_url: String,
    /// `scheme://host[:port]` of `public_url`: what `Origin` must equal.
    pub public_origin: String,
    pub client_id: String,
    pub client_secret: String,
    /// `redis://user:password@host:port`, the password from
    /// `REDIS_PASSWORD(_FILE)` when that's given.
    pub redis_url: String,
    pub services: HashMap<String, Service>,
    /// The least time between two fetches of the issuer's keys for a key ID
    /// it doesn't know (ADR 0006: at most once a minute).
    pub min_key_refresh: Duration,
}

impl Config {
    pub fn from_env() -> Result<Config, String> {
        let var = |k: &str| std::env::var(k).map_err(|_| format!("{k} is not set"));
        let public_url = var("PUBLIC_URL")?.trim_end_matches('/').to_string();
        let min_key_refresh = match std::env::var("KEY_REFRESH_MIN_SECONDS") {
            Ok(v) => Duration::from_secs(
                v.parse()
                    .map_err(|_| format!("KEY_REFRESH_MIN_SECONDS {v:?}"))?,
            ),
            Err(_) => Duration::from_secs(60),
        };
        Ok(Config {
            issuer: var("ISSUER")?.trim_end_matches('/').to_string(),
            public_origin: origin(&public_url)?,
            public_url,
            client_id: var("CLIENT_ID")?,
            client_secret: secret("CLIENT_SECRET")?
                .ok_or("CLIENT_SECRET or CLIENT_SECRET_FILE is not set")?,
            redis_url: redis_url(&var("REDIS_URL")?, secret("REDIS_PASSWORD")?)?,
            services: parse_services(&var("SERVICES")?)?,
            min_key_refresh,
        })
    }

    /// Whether the session cookie is marked Secure: only over HTTPS.
    pub fn secure(&self) -> bool {
        self.public_url.starts_with("https://")
    }
}

/// A secret the way every service takes one (ADR 0013): from the file
/// `NAME_FILE` names, as production hands secrets over, or else from `NAME`.
/// One trailing newline is dropped. Both set, or an empty file, is an error;
/// neither set is `None`.
pub fn secret(name: &str) -> Result<Option<String>, String> {
    secret_from(name, |k| std::env::var(k).ok())
}

fn secret_from(name: &str, get: impl Fn(&str) -> Option<String>) -> Result<Option<String>, String> {
    let file_var = format!("{name}_FILE");
    match (get(name), get(&file_var)) {
        (Some(_), Some(_)) => Err(format!("both {name} and {file_var} are set")),
        (value, None) => Ok(value),
        (None, Some(path)) => {
            let text =
                std::fs::read_to_string(&path).map_err(|e| format!("{file_var} {path}: {e}"))?;
            let text = text.strip_suffix('\n').unwrap_or(&text);
            let text = text.strip_suffix('\r').unwrap_or(text);
            if text.is_empty() {
                return Err(format!("{file_var} {path} is empty"));
            }
            Ok(Some(text.to_string()))
        }
    }
}

/// `REDIS_URL`, with `password` put in when given, so the password needn't
/// sit in the URL. Errors never repeat the URL, which may hold a password.
pub fn redis_url(url: &str, password: Option<String>) -> Result<String, String> {
    let Some(password) = password else {
        return Ok(url.to_string());
    };
    let mut u = url::Url::parse(url).map_err(|e| format!("REDIS_URL: {e}"))?;
    if u.password().is_some() {
        return Err("REDIS_URL holds a password, and REDIS_PASSWORD is set too".to_string());
    }
    u.set_password(Some(&password))
        .map_err(|_| "REDIS_URL can't take a password".to_string())?;
    Ok(u.to_string())
}

/// `scheme://host[:port]` of a URL, as browsers send it in `Origin`.
pub fn origin(url: &str) -> Result<String, String> {
    let u = url::Url::parse(url).map_err(|e| format!("PUBLIC_URL {url:?}: {e}"))?;
    match u.origin() {
        url::Origin::Tuple(..) => Ok(u.origin().ascii_serialization()),
        url::Origin::Opaque(_) => Err(format!("PUBLIC_URL {url:?} has no origin")),
    }
}

/// `SERVICES`: `name=audience@url`, comma-separated, such as
/// `whoami=whoami@http://whoami:8080`. Names are lowercase words with hyphens,
/// since they're the first segment of every path the gateway forwards.
pub fn parse_services(s: &str) -> Result<HashMap<String, Service>, String> {
    let mut out = HashMap::new();
    for entry in s.split(',').map(str::trim).filter(|e| !e.is_empty()) {
        let (name, rest) = entry
            .split_once('=')
            .ok_or(format!("SERVICES {entry:?}: want name=audience@url"))?;
        let (audience, url) = rest
            .split_once('@')
            .ok_or(format!("SERVICES {entry:?}: want name=audience@url"))?;
        let valid_name = !name.is_empty()
            && name
                .chars()
                .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '-')
            && !matches!(
                name,
                "login" | "callback" | "logout" | "backchannel-logout" | "healthz"
            );
        if !valid_name {
            return Err(format!("SERVICES: {name:?} isn't a usable service name"));
        }
        if audience.is_empty() {
            return Err(format!("SERVICES: {name} has no audience"));
        }
        url::Url::parse(url).map_err(|e| format!("SERVICES: {name}'s URL {url:?}: {e}"))?;
        let svc = Service {
            name: name.into(),
            audience: audience.into(),
            url: url.trim_end_matches('/').into(),
        };
        if out.insert(name.to_string(), svc).is_some() {
            return Err(format!("SERVICES: {name} appears twice"));
        }
    }
    if out.is_empty() {
        return Err("SERVICES names no service".into());
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_file(name: &str, body: &str) -> String {
        let p = std::env::temp_dir().join(format!("gateway-{}-{name}", std::process::id()));
        std::fs::write(&p, body).unwrap();
        p.to_string_lossy().into_owned()
    }

    #[test]
    fn secrets_from_a_file_or_the_variable() {
        let with_newline = temp_file("a", "from-file\n");
        let empty = temp_file("b", "\n");
        let env = |pairs: Vec<(&'static str, String)>| {
            move |k: &str| pairs.iter().find(|(n, _)| *n == k).map(|(_, v)| v.clone())
        };
        let got = |pairs| secret_from("S", env(pairs));
        assert_eq!(got(vec![("S", "inline".into())]), Ok(Some("inline".into())));
        assert_eq!(
            got(vec![("S_FILE", with_newline.clone())]),
            Ok(Some("from-file".into()))
        );
        assert_eq!(got(vec![]), Ok(None));
        assert!(
            got(vec![("S", "x".into()), ("S_FILE", with_newline)])
                .unwrap_err()
                .contains("both")
        );
        assert!(
            got(vec![("S_FILE", empty)])
                .unwrap_err()
                .contains("is empty")
        );
        assert!(got(vec![("S_FILE", "/nonexistent/s".into())]).is_err());
    }

    #[test]
    fn redis_password_goes_into_the_url() {
        assert_eq!(
            redis_url("redis://gateway@redis:6379", Some("pw1".into())).unwrap(),
            "redis://gateway:pw1@redis:6379"
        );
        assert_eq!(
            redis_url("redis://gateway:pw@redis:6379", None).unwrap(),
            "redis://gateway:pw@redis:6379"
        );
        let err = redis_url("redis://gateway:pw@redis:6379", Some("pw1".into())).unwrap_err();
        assert!(err.contains("set too") && !err.contains("pw"), "{err}");
    }

    #[test]
    fn services_parse() {
        let s =
            parse_services("whoami=whoami@http://whoami:8080/, notes-v2=notes@http://notes:9000")
                .unwrap();
        assert_eq!(s["whoami"].url, "http://whoami:8080");
        assert_eq!(s["notes-v2"].audience, "notes");
    }

    #[test]
    fn services_refused() {
        for bad in [
            "",
            "whoami",
            "whoami=whoami",
            "Whoami=whoami@http://x",
            "login=x@http://x",
            "a=@http://x",
            "a=b@not a url",
            "a=b@http://x,a=c@http://y",
        ] {
            assert!(parse_services(bad).is_err(), "{bad:?} was accepted");
        }
    }

    #[test]
    fn origins() {
        assert_eq!(
            origin("http://gateway:8000").unwrap(),
            "http://gateway:8000"
        );
        assert_eq!(
            origin("https://namuroh.com/").unwrap(),
            "https://namuroh.com"
        );
        assert_eq!(
            origin("https://namuroh.com:443/x").unwrap(),
            "https://namuroh.com"
        );
    }
}
