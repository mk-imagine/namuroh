package platform_test

import (
	"bytes"
	"context"
	"crypto/rand"
	"crypto/rsa"
	"crypto/x509"
	"encoding/base64"
	"encoding/json"
	"encoding/pem"
	"log/slog"
	"math/big"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/golang-jwt/jwt/v5"

	"github.com/mk-imagine/namuroh/services/whoami/internal/platform"
)

const (
	issuer   = "https://sso.example.test/realms/namuroh"
	audience = "whoami"
	group    = "whoami"
	uid      = "2b1f6a4e-8c3d-4f5a-9b7e-0d1c2e3f4a5b"
)

// Keys are slow to generate, so the tests share three.
var keys = func() []*rsa.PrivateKey {
	out := make([]*rsa.PrivateKey, 3)
	for i := range out {
		k, err := rsa.GenerateKey(rand.Reader, 2048)
		if err != nil {
			panic(err)
		}
		out[i] = k
	}
	return out
}()

// testIssuer publishes a JWK set and counts how often it is fetched. Its keys
// carry no "alg", so the checker's own RS256 allow-list is what refuses other
// algorithms. (Keycloak publishes "alg", which keyfunc also compares.)
type testIssuer struct {
	srv     *httptest.Server
	mu      sync.Mutex
	keys    map[string]*rsa.PublicKey
	fetches atomic.Int32
}

func newIssuer(t *testing.T) *testIssuer {
	is := &testIssuer{keys: map[string]*rsa.PublicKey{"k1": &keys[0].PublicKey}}
	is.srv = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		is.fetches.Add(1)
		is.mu.Lock()
		defer is.mu.Unlock()
		set := []map[string]string{}
		for kid, k := range is.keys {
			set = append(set, map[string]string{
				"kty": "RSA", "use": "sig", "kid": kid,
				"n": base64.RawURLEncoding.EncodeToString(k.N.Bytes()),
				"e": base64.RawURLEncoding.EncodeToString(big.NewInt(int64(k.E)).Bytes()),
			})
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{"keys": set})
	}))
	t.Cleanup(is.srv.Close)
	return is
}

func (is *testIssuer) publish(kid string, k *rsa.PublicKey) {
	is.mu.Lock()
	defer is.mu.Unlock()
	is.keys[kid] = k
}

// checker starts a Checker against the issuer, logging into the returned
// buffer, behind a handler that answers with the request's user.
func checker(t *testing.T, is *testIssuer, refresh time.Duration) (http.Handler, *bytes.Buffer) {
	t.Helper()
	var logs bytes.Buffer
	ctx, cancel := context.WithCancel(context.Background())
	t.Cleanup(cancel)
	c, err := platform.NewChecker(ctx, platform.Config{
		Issuer: issuer, KeysURL: is.srv.URL, Audience: audience, Group: group,
		RefreshInterval: refresh,
		Logger:          slog.New(slog.NewTextHandler(&logs, nil)),
	})
	if err != nil {
		t.Fatal(err)
	}
	return c.Require(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		u, ok := platform.UserFrom(r.Context())
		if !ok {
			t.Error("no user on the context")
		}
		platform.WriteJSON(w, http.StatusOK, u)
	})), &logs
}

// good returns claims that pass every check; tests change one at a time.
func good() jwt.MapClaims {
	return jwt.MapClaims{
		"iss": issuer, "aud": audience, "exp": time.Now().Add(5 * time.Minute).Unix(),
		"namuroh_uid": uid, "groups": []string{"other", group},
		"sub": "someone-else", "email": "ignored@example.test",
	}
}

func sign(t *testing.T, key *rsa.PrivateKey, kid string, c jwt.MapClaims) string {
	t.Helper()
	tok := jwt.NewWithClaims(jwt.SigningMethodRS256, c)
	tok.Header["kid"] = kid
	s, err := tok.SignedString(key)
	if err != nil {
		t.Fatal(err)
	}
	return s
}

func call(h http.Handler, authorization string) *httptest.ResponseRecorder {
	r := httptest.NewRequest(http.MethodGet, "/me", nil)
	if authorization != "" {
		r.Header.Set("Authorization", authorization)
	}
	w := httptest.NewRecorder()
	h.ServeHTTP(w, r)
	return w
}

func with(c jwt.MapClaims, k string, v any) jwt.MapClaims {
	if v == nil {
		delete(c, k)
	} else {
		c[k] = v
	}
	return c
}

func TestChecklist(t *testing.T) {
	is := newIssuer(t)
	h, logs := checker(t, is, 0)
	k1 := keys[0]

	// The four forgeries of S3 and ADR 0007.
	otherKey := sign(t, keys[1], "k1", good())
	none, _ := jwt.NewWithClaims(jwt.SigningMethodNone, good()).SignedString(jwt.UnsafeAllowNoneSignatureType)
	pub, _ := x509.MarshalPKIXPublicKey(&k1.PublicKey)
	hmacTok := jwt.NewWithClaims(jwt.SigningMethodHS256, good())
	hmacTok.Header["kid"] = "k1"
	hmac, _ := hmacTok.SignedString(pem.EncodeToMemory(&pem.Block{Type: "PUBLIC KEY", Bytes: pub}))
	parts := strings.Split(sign(t, k1, "k1", good()), ".")
	changed, _ := json.Marshal(with(good(), "groups", []string{group, "admin"}))
	tampered := parts[0] + "." + base64.RawURLEncoding.EncodeToString(changed) + "." + parts[2]
	// The real key, but an algorithm other than RS256 (item 2).
	other := func(m jwt.SigningMethod) string {
		tok := jwt.NewWithClaims(m, good())
		tok.Header["kid"] = "k1"
		s, err := tok.SignedString(k1)
		if err != nil {
			t.Fatal(err)
		}
		return s
	}

	cases := []struct {
		name, auth string
		status     int
	}{
		{"a good token", "Bearer " + sign(t, k1, "k1", good()), 200},
		{"the scheme in lowercase (RFC 7235)", "bearer " + sign(t, k1, "k1", good()), 200},
		{"an audience array holding this service's", "Bearer " + sign(t, k1, "k1", with(good(), "aud", []string{"other", audience})), 200},
		{"expired, within the leeway", "Bearer " + sign(t, k1, "k1", with(good(), "exp", time.Now().Add(-2*time.Second).Unix())), 200},
		{"no Authorization header", "", 401},
		{"another scheme", "Basic " + base64.StdEncoding.EncodeToString([]byte("a:b")), 401},
		{"Bearer with no token", "Bearer ", 401},
		{"forged: another key under the real key ID", "Bearer " + otherKey, 401},
		{"forged: alg none", "Bearer " + none, 401},
		{"forged: HS256 keyed with the public key", "Bearer " + hmac, 401},
		{"forged: a changed payload", "Bearer " + tampered, 401},
		{"the real key, but RS512", "Bearer " + other(jwt.SigningMethodRS512), 401},
		{"the real key, but PS256", "Bearer " + other(jwt.SigningMethodPS256), 401},
		{"expired, past the leeway", "Bearer " + sign(t, k1, "k1", with(good(), "exp", time.Now().Add(-time.Minute).Unix())), 401},
		{"no expiry", "Bearer " + sign(t, k1, "k1", with(good(), "exp", nil)), 401},
		{"another issuer", "Bearer " + sign(t, k1, "k1", with(good(), "iss", "https://evil.example.test/")), 401},
		{"another service's token", "Bearer " + sign(t, k1, "k1", with(good(), "aud", "svc-other")), 401},
		{"an audience array without this service's", "Bearer " + sign(t, k1, "k1", with(good(), "aud", []string{"svc-a", "svc-b"})), 401},
		{"no namuroh_uid", "Bearer " + sign(t, k1, "k1", with(good(), "namuroh_uid", nil)), 401},
		{"a namuroh_uid that isn't a UUID", "Bearer " + sign(t, k1, "k1", with(good(), "namuroh_uid", "alice")), 401},
		{"a namuroh_uid in uppercase", "Bearer " + sign(t, k1, "k1", with(good(), "namuroh_uid", strings.ToUpper(uid))), 401},
		{"not in this service's group", "Bearer " + sign(t, k1, "k1", with(good(), "groups", []string{"other"})), 403},
		{"no groups", "Bearer " + sign(t, k1, "k1", with(good(), "groups", nil)), 403},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			w := call(h, tc.auth)
			if w.Code != tc.status {
				t.Fatalf("status %d, want %d: %s", w.Code, tc.status, w.Body)
			}
			if w.Header().Get("Content-Type") != "application/json" {
				t.Errorf("Content-Type %q", w.Header().Get("Content-Type"))
			}
			var body map[string]any
			if err := json.Unmarshal(w.Body.Bytes(), &body); err != nil {
				t.Fatal(err)
			}
			switch tc.status {
			case 200:
				if body["UID"] != uid {
					t.Errorf("user %v", body)
				}
			default:
				if msg, _ := body["error"].(string); msg == "" || len(body) != 1 {
					t.Errorf("not the error shape: %s", w.Body)
				}
				if tc.status == 401 && w.Header().Get("WWW-Authenticate") != "Bearer" {
					t.Errorf("WWW-Authenticate %q", w.Header().Get("WWW-Authenticate"))
				}
			}
		})
	}

	// Item 12: every refusal is logged with its reason, never the token.
	for _, tc := range cases {
		if token, ok := strings.CutPrefix(tc.auth, "Bearer "); ok && len(token) > 20 && strings.Contains(logs.String(), token) {
			t.Errorf("the log holds the token of %q", tc.name)
		}
	}
	if n := strings.Count(logs.String(), "refused a request"); n != 19 {
		t.Errorf("%d refusals logged, want 19", n)
	}
	if !strings.Contains(logs.String(), "not in group whoami") {
		t.Errorf("no reason logged for the 403")
	}
}

// Item 9: a key the service hasn't seen triggers one refresh, then unknown key
// IDs wait for the next minute, failing at once rather than holding requests.
func TestUnknownKeyRefreshIsRateLimited(t *testing.T) {
	is := newIssuer(t)
	h, _ := checker(t, is, 0)
	if w := call(h, "Bearer "+sign(t, keys[0], "k1", good())); w.Code != 200 {
		t.Fatalf("status %d", w.Code)
	}
	start := is.fetches.Load()

	// A rotation: the issuer signs with a key published after the last fetch.
	is.publish("k2", &keys[1].PublicKey)
	if w := call(h, "Bearer "+sign(t, keys[1], "k2", good())); w.Code != 200 {
		t.Fatalf("the rotated key: status %d: %s", w.Code, w.Body)
	}
	if got := is.fetches.Load() - start; got != 1 {
		t.Fatalf("%d fetches for the new key ID, want 1", got)
	}

	// Junk key IDs within the minute: refused at once, with no fetch.
	for i := range 5 {
		began := time.Now()
		w := call(h, "Bearer "+sign(t, keys[2], "junk-"+string(rune('a'+i)), good()))
		if w.Code != 401 {
			t.Fatalf("a junk key ID: status %d", w.Code)
		}
		if took := time.Since(began); took > 500*time.Millisecond {
			t.Errorf("a junk key ID held the request for %s", took)
		}
	}
	if got := is.fetches.Load() - start; got != 1 {
		t.Errorf("%d fetches after junk key IDs, want 1", got)
	}
}

// ADR 0007's rotation order: a key published as passive reaches the service by
// the routine refresh, which is counted apart from unknown key IDs, so it
// works even when they have used up their allowance.
func TestRoutineRefreshPicksUpAPublishedKey(t *testing.T) {
	is := newIssuer(t)
	h, _ := checker(t, is, 200*time.Millisecond)
	// Use up the unknown key ID allowance.
	if w := call(h, "Bearer "+sign(t, keys[2], "junk", good())); w.Code != 401 {
		t.Fatalf("status %d", w.Code)
	}
	is.publish("k2", &keys[1].PublicKey)
	time.Sleep(700 * time.Millisecond)
	if w := call(h, "Bearer "+sign(t, keys[1], "k2", good())); w.Code != 200 {
		t.Fatalf("the published key after a routine refresh: status %d: %s", w.Code, w.Body)
	}
}

func TestConfig(t *testing.T) {
	ok := platform.Config{Issuer: issuer, KeysURL: "http://keys.example.test", Audience: audience, Group: group}
	cases := []struct {
		name string
		edit func(*platform.Config)
		want string
	}{
		{"no issuer or group", func(c *platform.Config) { c.Issuer, c.Group = "", "" }, "no group, issuer configured"},
		{"leeway over 30 s", func(c *platform.Config) { c.Leeway = 31 * time.Second }, "leeway 31s"},
		{"refresh over 15 minutes", func(c *platform.Config) { c.RefreshInterval = 16 * time.Minute }, "refresh interval 16m0s"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			c := ok
			tc.edit(&c)
			_, err := platform.NewChecker(context.Background(), c)
			if err == nil || !strings.Contains(err.Error(), tc.want) {
				t.Fatalf("error %v, want one holding %q", err, tc.want)
			}
		})
	}
	t.Setenv("TOKEN_ISSUER", issuer)
	t.Setenv("TOKEN_KEYS_URL", "http://keys.example.test")
	t.Setenv("TOKEN_AUDIENCE", audience)
	t.Setenv("TOKEN_GROUP", "")
	if _, err := platform.ConfigFromEnv(); err == nil || !strings.Contains(err.Error(), "no group") {
		t.Fatalf("ConfigFromEnv without TOKEN_GROUP: %v", err)
	}
}
