//! Sign-in state, sessions and per-service tokens in Redis (ADR 0006, #30).
//!
//! Keys, each with a TTL:
//! - `login:{state}`: a sign-in in progress, taken once (GETDEL);
//! - `session:{id}`: a session's access and refresh tokens. Only a sign-in
//!   and a refresh write it, and a refresh only under `lock:{id}`, so a slow
//!   request can't write back a refresh token that was rotated away (#32);
//! - `token:{id}:{service}`: a token exchanged for one service, in a key of
//!   its own for the same reason;
//! - `sid:{keycloak sid}`: the sessions started under one Keycloak session,
//!   for back-channel logout (#29);
//! - `lock:{id}`: held while a session's tokens are refreshed.

use redis::{AsyncCommands, aio::ConnectionManager};
use serde::{Deserialize, Serialize};

/// How long a session lives without a refresh: Keycloak's default SSO idle
/// time. Each refresh extends it.
pub const SESSION_TTL: u64 = 1800;
pub const LOGIN_TTL: u64 = 600;
/// How long one refresh may hold a session's lock.
pub const LOCK_MS: u64 = 10_000;

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq)]
pub struct Token {
    pub value: String,
    /// Expiry, in seconds since the epoch.
    pub exp: u64,
}

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq)]
pub struct Session {
    pub access: Token,
    pub refresh: String,
    /// Keycloak's session ID, from the ID token's `sid`.
    pub sid: Option<String>,
}

#[derive(Serialize, Deserialize, Debug, PartialEq)]
pub struct PendingLogin {
    pub verifier: String,
    pub nonce: String,
    pub return_to: String,
}

#[derive(Clone)]
pub struct Store {
    r: ConnectionManager,
}

pub type Result<T> = std::result::Result<T, redis::RedisError>;

impl Store {
    pub async fn connect(url: &str) -> Result<Store> {
        let client = redis::Client::open(url)?;
        Ok(Store {
            r: ConnectionManager::new(client).await?,
        })
    }

    pub async fn ping(&self) -> Result<()> {
        let mut r = self.r.clone();
        redis::cmd("PING")
            .query_async::<String>(&mut r)
            .await
            .map(|_| ())
    }

    pub async fn put_login(&self, state: &str, p: &PendingLogin) -> Result<()> {
        let mut r = self.r.clone();
        r.set_ex(format!("login:{state}"), json(p), LOGIN_TTL).await
    }

    /// Takes a sign-in in progress; each state works once.
    pub async fn take_login(&self, state: &str) -> Result<Option<PendingLogin>> {
        let mut r = self.r.clone();
        let raw: Option<String> = redis::cmd("GETDEL")
            .arg(format!("login:{state}"))
            .query_async(&mut r)
            .await?;
        Ok(raw.and_then(|s| serde_json::from_str(&s).ok()))
    }

    pub async fn session(&self, id: &str) -> Result<Option<Session>> {
        let mut r = self.r.clone();
        let raw: Option<String> = r.get(format!("session:{id}")).await?;
        Ok(raw.and_then(|s| serde_json::from_str(&s).ok()))
    }

    /// Writes a session, and indexes it under its Keycloak session.
    pub async fn put_session(&self, id: &str, s: &Session) -> Result<()> {
        let mut r = self.r.clone();
        r.set_ex::<_, _, ()>(format!("session:{id}"), json(s), SESSION_TTL)
            .await?;
        if let Some(sid) = &s.sid {
            let key = format!("sid:{sid}");
            r.sadd::<_, _, ()>(&key, id).await?;
            r.expire::<_, ()>(&key, SESSION_TTL as i64).await?;
        }
        Ok(())
    }

    /// Deletes a session and its per-service tokens.
    pub async fn delete_session(
        &self,
        id: &str,
        services: impl Iterator<Item = &str>,
    ) -> Result<()> {
        let mut r = self.r.clone();
        let mut keys = vec![format!("session:{id}"), format!("lock:{id}")];
        keys.extend(services.map(|svc| format!("token:{id}:{svc}")));
        r.del(keys).await
    }

    /// The gateway sessions started under one Keycloak session.
    pub async fn sessions_of(&self, sid: &str) -> Result<Vec<String>> {
        let mut r = self.r.clone();
        r.smembers(format!("sid:{sid}")).await
    }

    pub async fn forget_sid(&self, sid: &str) -> Result<()> {
        let mut r = self.r.clone();
        r.del(format!("sid:{sid}")).await
    }

    pub async fn service_token(&self, id: &str, svc: &str) -> Result<Option<Token>> {
        let mut r = self.r.clone();
        let raw: Option<String> = r.get(format!("token:{id}:{svc}")).await?;
        Ok(raw.and_then(|s| serde_json::from_str(&s).ok()))
    }

    pub async fn put_service_token(&self, id: &str, svc: &str, t: &Token, ttl: u64) -> Result<()> {
        let mut r = self.r.clone();
        r.set_ex(format!("token:{id}:{svc}"), json(t), ttl.max(1))
            .await
    }

    /// Takes the session's refresh lock, if no one holds it.
    pub async fn lock(&self, id: &str) -> Result<bool> {
        let mut r = self.r.clone();
        let set: Option<String> = redis::cmd("SET")
            .arg(format!("lock:{id}"))
            .arg(1)
            .arg("NX")
            .arg("PX")
            .arg(LOCK_MS)
            .query_async(&mut r)
            .await?;
        Ok(set.is_some())
    }

    pub async fn unlock(&self, id: &str) -> Result<()> {
        let mut r = self.r.clone();
        r.del(format!("lock:{id}")).await
    }
}

fn json<T: Serialize>(v: &T) -> String {
    serde_json::to_string(v).expect("the gateway's own types serialize")
}
