//! Keeping a session's tokens current, one refresh at a time (#32).
//!
//! Keycloak rotates refresh tokens: each works once. So when several requests
//! for one session find its access token about to expire, exactly one may
//! refresh; the others wait for that refresh and read its result. The lock is
//! a Redis key in production (`lock:{id}`, `SET NX PX`); the logic is here,
//! apart from Redis and Keycloak, so the tests can race it against a fake
//! issuer that rotates its tokens as Keycloak does.

use std::time::Duration;

use crate::{
    oidc::{RefreshError, now},
    store::{Session, Token},
};

/// Replace a token this long before it expires (ADR 0006).
pub const EARLY: u64 = 30;

/// Why a request has no usable session.
#[derive(Debug, PartialEq)]
pub enum NoSession {
    /// Not signed in, or signed out: sign in again.
    SignIn,
    /// Redis or the issuer is unavailable: try later.
    Unavailable,
}

/// What the refresh needs from the session store.
pub(crate) trait Sessions {
    async fn session(&self, id: &str) -> Result<Option<Session>, String>;
    async fn put_session(&self, id: &str, s: &Session) -> Result<(), String>;
    /// Takes the session's refresh lock if no one holds it.
    async fn lock(&self, id: &str) -> Result<bool, String>;
    async fn unlock(&self, id: &str) -> Result<(), String>;
    /// Ends the session: its refresh token was refused.
    async fn end(&self, id: &str) -> Result<(), String>;
}

/// What the refresh needs from the issuer.
pub(crate) trait Refresher {
    /// A new access token and the new refresh token.
    async fn refresh(&self, refresh: &str) -> Result<(Token, String), RefreshError>;
}

/// The session's current tokens, refreshed first when the access token is
/// within `EARLY` of expiry. Waits up to `wait` for another request's refresh.
pub(crate) async fn current<S: Sessions, R: Refresher>(
    store: &S,
    issuer: &R,
    id: &str,
    wait: Duration,
) -> Result<Session, NoSession> {
    let deadline = tokio::time::Instant::now() + wait;
    loop {
        let s = match store.session(id).await {
            Ok(Some(s)) => s,
            Ok(None) => return Err(NoSession::SignIn),
            Err(e) => {
                tracing::error!(error = %e, "reading a session");
                return Err(NoSession::Unavailable);
            }
        };
        if s.access.exp > now() + EARLY {
            return Ok(s);
        }
        match store.lock(id).await {
            Ok(true) => return refresh_locked(store, issuer, id, s).await,
            Ok(false) => {}
            Err(e) => {
                tracing::error!(error = %e, "taking a refresh lock");
                return Err(NoSession::Unavailable);
            }
        }
        if tokio::time::Instant::now() >= deadline {
            tracing::warn!("waited too long for another request's refresh");
            return Err(NoSession::Unavailable);
        }
        tokio::time::sleep(Duration::from_millis(100)).await;
    }
}

async fn refresh_locked<S: Sessions, R: Refresher>(
    store: &S,
    issuer: &R,
    id: &str,
    s: Session,
) -> Result<Session, NoSession> {
    let result = match issuer.refresh(&s.refresh).await {
        Ok((access, refresh)) => {
            let fresh = Session {
                access,
                refresh,
                sid: s.sid,
            };
            match store.put_session(id, &fresh).await {
                Ok(()) => {
                    tracing::info!("refreshed a session");
                    Ok(fresh)
                }
                Err(e) => {
                    tracing::error!(error = %e, "saving a refreshed session");
                    Err(NoSession::Unavailable)
                }
            }
        }
        Err(RefreshError::Rejected(e)) => {
            tracing::info!(error = %e, "refresh refused; the session ends");
            let _ = store.end(id).await;
            Err(NoSession::SignIn)
        }
        Err(RefreshError::Unavailable(e)) => {
            tracing::warn!(error = %e, "refresh failed");
            Err(NoSession::Unavailable)
        }
    };
    let _ = store.unlock(id).await;
    result
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::{
        collections::{HashMap, HashSet},
        sync::{
            Arc, Mutex,
            atomic::{AtomicUsize, Ordering},
        },
    };

    /// Sessions in memory, with a lock that works like `SET NX`, or, with
    /// `broken_lock`, one that every caller gets.
    #[derive(Default)]
    struct Memory {
        sessions: Mutex<HashMap<String, Session>>,
        locks: Mutex<HashSet<String>>,
        broken_lock: bool,
    }

    impl Sessions for Memory {
        async fn session(&self, id: &str) -> Result<Option<Session>, String> {
            Ok(self.sessions.lock().unwrap().get(id).cloned())
        }
        async fn put_session(&self, id: &str, s: &Session) -> Result<(), String> {
            self.sessions.lock().unwrap().insert(id.into(), s.clone());
            Ok(())
        }
        async fn lock(&self, id: &str) -> Result<bool, String> {
            Ok(self.broken_lock || self.locks.lock().unwrap().insert(id.into()))
        }
        async fn unlock(&self, id: &str) -> Result<(), String> {
            self.locks.lock().unwrap().remove(id);
            Ok(())
        }
        async fn end(&self, id: &str) -> Result<(), String> {
            self.sessions.lock().unwrap().remove(id);
            Ok(())
        }
    }

    /// An issuer that rotates refresh tokens as Keycloak does with revocation
    /// on: each works once, and a refresh takes a while.
    struct Rotating {
        valid: Mutex<String>,
        refreshes: AtomicUsize,
    }

    impl Refresher for Rotating {
        async fn refresh(&self, refresh: &str) -> Result<(Token, String), RefreshError> {
            tokio::time::sleep(Duration::from_millis(50)).await;
            let mut valid = self.valid.lock().unwrap();
            if *valid != refresh {
                return Err(RefreshError::Rejected(
                    "invalid_grant: token already used".into(),
                ));
            }
            let n = self.refreshes.fetch_add(1, Ordering::SeqCst) + 1;
            *valid = format!("refresh-{n}");
            Ok((
                Token {
                    value: format!("access-{n}"),
                    exp: now() + 300,
                },
                valid.clone(),
            ))
        }
    }

    fn expiring() -> Session {
        Session {
            access: Token {
                value: "access-0".into(),
                exp: now() + 5,
            },
            refresh: "refresh-0".into(),
            sid: None,
        }
    }

    async fn race(store: Arc<Memory>, issuer: Arc<Rotating>) -> Vec<Result<Session, NoSession>> {
        store.put_session("s", &expiring()).await.unwrap();
        let tasks: Vec<_> = (0..20)
            .map(|_| {
                let (store, issuer) = (store.clone(), issuer.clone());
                tokio::spawn(async move {
                    current(&*store, &*issuer, "s", Duration::from_secs(5)).await
                })
            })
            .collect();
        let mut out = Vec::new();
        for t in tasks {
            out.push(t.await.unwrap());
        }
        out
    }

    #[tokio::test(flavor = "multi_thread", worker_threads = 4)]
    async fn twenty_at_once_refresh_once() {
        let issuer = Arc::new(Rotating {
            valid: Mutex::new("refresh-0".into()),
            refreshes: AtomicUsize::new(0),
        });
        let results = race(Arc::new(Memory::default()), issuer.clone()).await;
        assert_eq!(
            issuer.refreshes.load(Ordering::SeqCst),
            1,
            "one refresh for twenty requests"
        );
        for r in results {
            assert_eq!(r.unwrap().access.value, "access-1");
        }
    }

    /// The control: the same race without the lock ends the session, as it
    /// would with Keycloak. Shows the test above can fail.
    #[tokio::test(flavor = "multi_thread", worker_threads = 4)]
    async fn without_the_lock_the_session_ends() {
        let issuer = Arc::new(Rotating {
            valid: Mutex::new("refresh-0".into()),
            refreshes: AtomicUsize::new(0),
        });
        let store = Arc::new(Memory {
            broken_lock: true,
            ..Memory::default()
        });
        let results = race(store, issuer).await;
        assert!(
            results.contains(&Err(NoSession::SignIn)),
            "no request lost its session"
        );
    }

    #[tokio::test]
    async fn a_fresh_token_needs_no_refresh() {
        let issuer = Rotating {
            valid: Mutex::new("refresh-0".into()),
            refreshes: AtomicUsize::new(0),
        };
        let store = Memory::default();
        let mut s = expiring();
        s.access.exp = now() + 300;
        store.put_session("s", &s).await.unwrap();
        assert_eq!(
            current(&store, &issuer, "s", Duration::from_secs(1))
                .await
                .unwrap(),
            s
        );
        assert_eq!(issuer.refreshes.load(Ordering::SeqCst), 0);
        assert_eq!(
            current(&store, &issuer, "gone", Duration::from_secs(1)).await,
            Err(NoSession::SignIn)
        );
    }

    #[tokio::test]
    async fn a_refused_refresh_ends_the_session() {
        let issuer = Rotating {
            valid: Mutex::new("another".into()),
            refreshes: AtomicUsize::new(0),
        };
        let store = Memory::default();
        store.put_session("s", &expiring()).await.unwrap();
        assert_eq!(
            current(&store, &issuer, "s", Duration::from_secs(1)).await,
            Err(NoSession::SignIn)
        );
        assert!(
            store.session("s").await.unwrap().is_none(),
            "the session is gone"
        );
        assert!(
            store.locks.lock().unwrap().is_empty(),
            "the lock is released"
        );
    }
}
