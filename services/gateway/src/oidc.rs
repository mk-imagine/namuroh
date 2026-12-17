//! Talking to the issuer (ADR 0006): discovery, the code exchange and the ID
//! token check, refreshes, token exchange per service, sign-out, and the
//! back-channel logout token's check (#29).

use std::{
    collections::HashSet,
    sync::{Arc, Mutex, RwLock},
    time::{Duration, Instant, SystemTime, UNIX_EPOCH},
};

use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use jsonwebtoken::{Algorithm, DecodingKey, Validation, jwk::JwkSet};
use openidconnect::{
    AuthorizationCode, ClaimsVerificationError, ClientId, ClientSecret, CsrfToken,
    EndpointMaybeSet, EndpointNotSet, EndpointSet, IssuerUrl, Nonce, OAuth2TokenResponse,
    PkceCodeChallenge, PkceCodeVerifier, RedirectUrl, RefreshToken, RequestTokenError,
    TokenResponse,
    core::{CoreAuthenticationFlow, CoreClient, CoreErrorResponseType, CoreProviderMetadata},
};
use serde::Deserialize;

use crate::{config::Config, store::Token};

type OidcClient = CoreClient<
    EndpointSet,
    EndpointNotSet,
    EndpointNotSet,
    EndpointNotSet,
    EndpointMaybeSet,
    EndpointMaybeSet,
>;

pub const BACKCHANNEL_EVENT: &str = "http://schemas.openid.net/event/backchannel-logout";

pub fn now() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .expect("the clock is after 1970")
        .as_secs()
}

/// Why a refresh failed: the refresh token is no good, so the session is over,
/// or the issuer couldn't be asked, so the session may still be fine.
#[derive(Debug)]
pub enum RefreshError {
    Rejected(String),
    Unavailable(String),
}

pub struct SignedIn {
    pub access: Token,
    pub refresh: String,
    pub sid: Option<String>,
}

pub struct Issuer {
    cfg: Config,
    http: reqwest::Client,
    /// The client from discovery, with the issuer's keys; replaced when the
    /// keys rotate.
    client: RwLock<Arc<OidcClient>>,
    /// The issuer's keys for back-channel logout tokens.
    jwks: RwLock<Arc<JwkSet>>,
    last_key_fetch: Mutex<Option<Instant>>,
    token_url: String,
    logout_url: String,
    jwks_url: String,
}

#[derive(Deserialize)]
struct Discovery {
    token_endpoint: String,
    end_session_endpoint: String,
    jwks_uri: String,
}

impl Issuer {
    /// Discovers the issuer, waiting while it starts.
    pub async fn discover(cfg: Config, http: reqwest::Client) -> Issuer {
        loop {
            match Self::try_discover(&cfg, &http).await {
                Ok((client, doc, jwks)) => {
                    return Issuer {
                        cfg,
                        http,
                        client: RwLock::new(Arc::new(client)),
                        jwks: RwLock::new(Arc::new(jwks)),
                        last_key_fetch: Mutex::new(None),
                        token_url: doc.token_endpoint,
                        logout_url: doc.end_session_endpoint,
                        jwks_url: doc.jwks_uri,
                    };
                }
                Err(e) => {
                    tracing::warn!(error = %e, "waiting for the issuer");
                    tokio::time::sleep(Duration::from_secs(3)).await;
                }
            }
        }
    }

    async fn try_discover(
        cfg: &Config,
        http: &reqwest::Client,
    ) -> Result<(OidcClient, Discovery, JwkSet), String> {
        let client = Self::client(cfg, http).await?;
        // The core metadata type has no end_session_endpoint; read the document too.
        let doc: Discovery = get_json(
            http,
            &format!("{}/.well-known/openid-configuration", cfg.issuer),
        )
        .await?;
        let jwks: JwkSet = get_json(http, &doc.jwks_uri).await?;
        Ok((client, doc, jwks))
    }

    async fn client(cfg: &Config, http: &reqwest::Client) -> Result<OidcClient, String> {
        let issuer = IssuerUrl::new(cfg.issuer.clone()).map_err(|e| e.to_string())?;
        let metadata = CoreProviderMetadata::discover_async(issuer, http)
            .await
            .map_err(|e| e.to_string())?;
        let redirect =
            RedirectUrl::new(format!("{}/callback", cfg.public_url)).map_err(|e| e.to_string())?;
        Ok(CoreClient::from_provider_metadata(
            metadata,
            ClientId::new(cfg.client_id.clone()),
            Some(ClientSecret::new(cfg.client_secret.clone())),
        )
        .set_redirect_uri(redirect))
    }

    fn current(&self) -> Arc<OidcClient> {
        self.client.read().expect("not poisoned").clone()
    }

    /// Whether the keys may be fetched again now: at most once per
    /// `min_key_refresh` (ADR 0006, ADR 0007).
    fn may_fetch_keys(&self) -> bool {
        let mut last = self.last_key_fetch.lock().expect("not poisoned");
        if last.is_some_and(|t| t.elapsed() < self.cfg.min_key_refresh) {
            return false;
        }
        *last = Some(Instant::now());
        true
    }

    /// The URL to send the browser to, with the PKCE verifier, the state and
    /// the nonce to keep. `idp` skips straight to an outside provider.
    pub fn authorize(&self, idp: Option<&str>) -> (String, String, String, String) {
        let (challenge, verifier) = PkceCodeChallenge::new_random_sha256();
        let client = self.current();
        let mut request = client
            .authorize_url(
                CoreAuthenticationFlow::AuthorizationCode,
                CsrfToken::new_random,
                Nonce::new_random,
            )
            .set_pkce_challenge(challenge);
        if let Some(idp) = idp {
            request = request.add_extra_param("kc_idp_hint", idp.to_string());
        }
        let (url, state, nonce) = request.url();
        (
            url.to_string(),
            verifier.secret().clone(),
            state.secret().clone(),
            nonce.secret().clone(),
        )
    }

    /// Exchanges the code, checks the ID token, and returns the session's
    /// tokens. On a signature failure, such as a key ID it doesn't know, it
    /// fetches the issuer's keys again (rate-limited) and checks once more.
    pub async fn finish_sign_in(
        &self,
        code: String,
        verifier: String,
        nonce: String,
    ) -> Result<SignedIn, String> {
        let client = self.current();
        let tokens = client
            .exchange_code(AuthorizationCode::new(code))
            .map_err(|e| e.to_string())?
            .set_pkce_verifier(PkceCodeVerifier::new(verifier))
            .request_async(&self.http)
            .await
            .map_err(|e| format!("code exchange: {e}"))?;
        let id_token = tokens.id_token().ok_or("no ID token")?;
        let nonce = Nonce::new(nonce);
        match id_token.claims(&client.id_token_verifier(), &nonce) {
            Ok(_) => {}
            Err(ClaimsVerificationError::SignatureVerification(e)) => {
                tracing::info!(error = %e, "ID token signature; fetching the issuer's keys again");
                if !self.may_fetch_keys() {
                    return Err(
                        "ID token signature failed, and the keys were fetched too recently".into(),
                    );
                }
                let fresh = Self::client(&self.cfg, &self.http).await?;
                id_token
                    .claims(&fresh.id_token_verifier(), &nonce)
                    .map_err(|e| format!("ID token: {e}"))?;
                *self.client.write().expect("not poisoned") = Arc::new(fresh);
            }
            Err(e) => return Err(format!("ID token: {e}")),
        }
        let refresh = tokens
            .refresh_token()
            .ok_or("no refresh token")?
            .secret()
            .clone();
        Ok(SignedIn {
            access: Token {
                value: tokens.access_token().secret().clone(),
                exp: now() + tokens.expires_in().map_or(60, |d| d.as_secs()),
            },
            refresh,
            // The ID token was checked above; this only reads its sid.
            sid: claim_str(&id_token.to_string(), "sid"),
        })
    }

    /// A new access token, and the new refresh token: with rotation on (#32)
    /// the old one is no longer valid.
    pub async fn refresh(&self, refresh: &str) -> Result<(Token, String), RefreshError> {
        let client = self.current();
        let rt = RefreshToken::new(refresh.to_string());
        let request = client
            .exchange_refresh_token(&rt)
            .map_err(|e| RefreshError::Unavailable(e.to_string()))?;
        match request.request_async(&self.http).await {
            Ok(t) => Ok((
                Token {
                    value: t.access_token().secret().clone(),
                    exp: now() + t.expires_in().map_or(60, |d| d.as_secs()),
                },
                t.refresh_token()
                    .map_or_else(|| refresh.to_string(), |r| r.secret().clone()),
            )),
            Err(RequestTokenError::ServerResponse(e))
                if *e.error() == CoreErrorResponseType::InvalidGrant =>
            {
                Err(RefreshError::Rejected(e.to_string()))
            }
            Err(e) => Err(RefreshError::Unavailable(e.to_string())),
        }
    }

    /// Standard token exchange (RFC 8693): a token for one service's audience
    /// alone (ADR 0005, ADR 0006).
    pub async fn exchange(&self, subject: &str, audience: &str) -> Result<Token, String> {
        #[derive(Deserialize)]
        struct Exchanged {
            access_token: String,
            expires_in: u64,
        }
        let resp = self
            .http
            .post(&self.token_url)
            .form(&[
                (
                    "grant_type",
                    "urn:ietf:params:oauth:grant-type:token-exchange",
                ),
                ("subject_token", subject),
                (
                    "subject_token_type",
                    "urn:ietf:params:oauth:token-type:access_token",
                ),
                (
                    "requested_token_type",
                    "urn:ietf:params:oauth:token-type:access_token",
                ),
                ("audience", audience),
                ("client_id", self.cfg.client_id.as_str()),
                ("client_secret", self.cfg.client_secret.as_str()),
            ])
            .send()
            .await
            .map_err(|e| format!("token exchange for {audience}: {e}"))?;
        let status = resp.status();
        if !status.is_success() {
            let body = resp.text().await.unwrap_or_default();
            return Err(format!("token exchange for {audience}: {status} {body}"));
        }
        let e: Exchanged = resp
            .json()
            .await
            .map_err(|e| format!("token exchange for {audience}: {e}"))?;
        Ok(Token {
            value: e.access_token,
            exp: now() + e.expires_in,
        })
    }

    /// Ends Keycloak's session, server to server, with the refresh token.
    /// Otherwise the next sign-in would pass through without a password.
    pub async fn end_session(&self, refresh: &str) {
        let form = [
            ("client_id", self.cfg.client_id.as_str()),
            ("client_secret", self.cfg.client_secret.as_str()),
            ("refresh_token", refresh),
        ];
        match self.http.post(&self.logout_url).form(&form).send().await {
            Ok(r) if r.status().is_success() => {}
            Ok(r) => tracing::warn!(status = %r.status(), "Keycloak's sign-out refused"),
            Err(e) => tracing::warn!(error = %e, "Keycloak's sign-out failed"),
        }
    }

    /// Checks a back-channel logout token (OpenID Connect Back-Channel Logout
    /// 1.0, section 2.6) and returns its `sid`: signed by the issuer with
    /// RS256, issued by it, for this client, with the logout event, with a
    /// `sid`, and without a nonce. An unknown key ID fetches the keys again,
    /// rate-limited like the ID token's.
    pub async fn logout_sid(&self, token: &str) -> Result<String, String> {
        let header =
            jsonwebtoken::decode_header(token).map_err(|e| format!("logout token: {e}"))?;
        if header.alg != Algorithm::RS256 {
            return Err(format!("logout token: algorithm {:?}", header.alg));
        }
        let kid = header.kid.ok_or("logout token: no key ID")?;
        let mut jwks = self.jwks.read().expect("not poisoned").clone();
        if jwks.find(&kid).is_none() && self.may_fetch_keys() {
            let fresh: JwkSet = get_json(&self.http, &self.jwks_url).await?;
            jwks = Arc::new(fresh);
            *self.jwks.write().expect("not poisoned") = jwks.clone();
        }
        let jwk = jwks
            .find(&kid)
            .ok_or_else(|| format!("logout token: unknown key ID {kid}"))?;
        let key =
            DecodingKey::from_jwk(jwk).map_err(|e| format!("logout token: key {kid}: {e}"))?;
        check_logout_token(token, &key, &self.cfg.issuer, &self.cfg.client_id)
    }
}

/// The logout token's checks once its key is known; apart so tests can use
/// their own key.
pub fn check_logout_token(
    token: &str,
    key: &DecodingKey,
    issuer: &str,
    client_id: &str,
) -> Result<String, String> {
    #[derive(Deserialize)]
    struct LogoutClaims {
        sid: Option<String>,
        iat: Option<u64>,
        events: Option<serde_json::Map<String, serde_json::Value>>,
        nonce: Option<serde_json::Value>,
    }
    let mut v = Validation::new(Algorithm::RS256);
    v.set_issuer(&[issuer]);
    v.set_audience(&[client_id]);
    // jsonwebtoken enforces only exp, nbf, aud, iss and sub here; iat is
    // checked below.
    v.required_spec_claims = HashSet::from(["iss".to_string(), "aud".to_string()]);
    v.leeway = 5;
    let data = jsonwebtoken::decode::<LogoutClaims>(token, key, &v)
        .map_err(|e| format!("logout token: {e}"))?;
    let c = data.claims;
    if c.iat.is_none_or(|iat| iat > now() + 60) {
        return Err("logout token: no iat, or one in the future".into());
    }
    if !c
        .events
        .as_ref()
        .is_some_and(|e| e.get(BACKCHANNEL_EVENT).is_some_and(|v| v.is_object()))
    {
        return Err("logout token: no back-channel logout event".into());
    }
    if c.nonce.is_some() {
        return Err("logout token: has a nonce".into());
    }
    c.sid
        .filter(|s| !s.is_empty())
        .ok_or_else(|| "logout token: no sid".into())
}

/// A JWT's payload, unchecked: only for a token whose signature was already
/// checked, or one the gateway took from the issuer itself.
pub fn unchecked_claims<T: serde::de::DeserializeOwned>(jwt: &str) -> Option<T> {
    let payload = jwt.split('.').nth(1)?;
    let bytes = URL_SAFE_NO_PAD.decode(payload).ok()?;
    serde_json::from_slice(&bytes).ok()
}

/// One string claim from a JWT's payload, unchecked: only for a token whose
/// signature was already checked.
fn claim_str(jwt: &str, name: &str) -> Option<String> {
    let v: serde_json::Value = unchecked_claims(jwt)?;
    v.get(name)?.as_str().map(str::to_string)
}

async fn get_json<T: serde::de::DeserializeOwned>(
    http: &reqwest::Client,
    url: &str,
) -> Result<T, String> {
    let resp = http
        .get(url)
        .send()
        .await
        .map_err(|e| format!("{url}: {e}"))?;
    if !resp.status().is_success() {
        return Err(format!("{url}: {}", resp.status()));
    }
    resp.json().await.map_err(|e| format!("{url}: {e}"))
}

#[cfg(test)]
mod tests {
    use super::*;
    use jsonwebtoken::{EncodingKey, Header};
    use serde_json::json;

    const ISS: &str = "http://keycloak:8080/realms/namuroh";
    const CLIENT: &str = "gateway";

    fn sign(claims: serde_json::Value, key_pem: &[u8], alg: Algorithm) -> String {
        let key = match alg {
            Algorithm::HS256 => {
                EncodingKey::from_secret(include_bytes!("../testdata/test-key.pub.pem")).unwrap()
            }
            _ => EncodingKey::from_rsa_pem(key_pem).unwrap(),
        };
        let mut h = Header::new(alg);
        h.kid = Some("k1".into());
        jsonwebtoken::encode(&h, &claims, &key).unwrap()
    }

    fn valid() -> serde_json::Value {
        json!({
            "iss": ISS, "aud": CLIENT, "iat": now(), "exp": now() + 60, "jti": "j1",
            "sid": "kc-session-1",
            "events": { BACKCHANNEL_EVENT: {} },
        })
    }

    fn check(claims: serde_json::Value) -> Result<String, String> {
        check_with(
            claims,
            include_bytes!("../testdata/test-key.pem"),
            Algorithm::RS256,
        )
    }

    fn check_with(
        claims: serde_json::Value,
        key_pem: &[u8],
        alg: Algorithm,
    ) -> Result<String, String> {
        let public =
            DecodingKey::from_rsa_pem(include_bytes!("../testdata/test-key.pub.pem")).unwrap();
        check_logout_token(&sign(claims, key_pem, alg), &public, ISS, CLIENT)
    }

    #[test]
    fn logout_token_accepted() {
        assert_eq!(check(valid()).unwrap(), "kc-session-1");
        let mut v = valid();
        v["aud"] = json!(["other", CLIENT]);
        assert_eq!(check(v).unwrap(), "kc-session-1", "aud as an array");
    }

    #[test]
    fn logout_token_refused() {
        let with = |k: &str, val: serde_json::Value| {
            let mut v = valid();
            v[k] = val;
            v
        };
        let without = |k: &str| {
            let mut v = valid();
            v.as_object_mut().unwrap().remove(k);
            v
        };
        let cases = [
            (
                "another issuer",
                with("iss", json!("http://evil/realms/namuroh")),
            ),
            ("another audience", with("aud", json!("whoami"))),
            ("expired", with("exp", json!(now() - 120))),
            ("no iat", without("iat")),
            ("an iat in the future", with("iat", json!(now() + 3600))),
            ("no sid", without("sid")),
            ("an empty sid", with("sid", json!(""))),
            ("no events", without("events")),
            (
                "another event",
                with("events", json!({ "http://example/other": {} })),
            ),
            (
                "the event not an object",
                with("events", json!({ BACKCHANNEL_EVENT: true })),
            ),
            ("a nonce", with("nonce", json!("n"))),
        ];
        for (name, claims) in cases {
            assert!(check(claims).is_err(), "{name} was accepted");
        }
        assert!(
            check_with(
                valid(),
                include_bytes!("../testdata/other-key.pem"),
                Algorithm::RS256
            )
            .is_err(),
            "signed by another key"
        );
        assert!(
            check_with(valid(), b"", Algorithm::HS256).is_err(),
            "HS256 keyed with the public key"
        );
    }

    #[test]
    fn claim_from_payload() {
        let payload = URL_SAFE_NO_PAD.encode(br#"{"sid":"abc","n":1}"#);
        assert_eq!(
            claim_str(&format!("h.{payload}.s"), "sid").as_deref(),
            Some("abc")
        );
        assert_eq!(claim_str(&format!("h.{payload}.s"), "n"), None);
        assert_eq!(claim_str("garbage", "sid"), None);
    }
}
