package main

import (
	"context"
	"crypto/rand"
	"crypto/rsa"
	"encoding/base64"
	"encoding/json"
	"errors"
	"io"
	"log/slog"
	"math/big"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/golang-jwt/jwt/v5"

	"github.com/mk-imagine/namuroh/services/whoami/contract"
	"github.com/mk-imagine/namuroh/services/whoami/internal/platform"
)

const (
	testIssuer = "https://sso.example.test/realms/namuroh"
	testGroup  = "whoami"
	alice      = "2b1f6a4e-8c3d-4f5a-9b7e-0d1c2e3f4a5b"
	carol      = "7c9e2d10-4b6a-4e1f-8a3c-5d2b1e0f9a87"
)

var testKey = func() *rsa.PrivateKey {
	k, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		panic(err)
	}
	return k
}()

// memStore is the handlers' store, in memory, keyed by user.
type memStore struct {
	mu    sync.Mutex
	notes map[string][]contract.Note
	next  int
	err   error // returned by every call when set
}

func (m *memStore) ListNotes(_ context.Context, uid string) ([]contract.Note, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.err != nil {
		return nil, m.err
	}
	return m.notes[uid], nil // nil for a user with none, as a careless store might
}

func (m *memStore) CreateNote(_ context.Context, uid, text string) (contract.Note, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.err != nil {
		return contract.Note{}, m.err
	}
	m.next++
	n := contract.Note{ID: m.next, Text: text, CreatedAt: time.Date(2026, 12, 13, 0, 0, m.next, 0, time.UTC)}
	if m.notes == nil {
		m.notes = map[string][]contract.Note{}
	}
	m.notes[uid] = append([]contract.Note{n}, m.notes[uid]...)
	return n, nil
}

// server starts whoami's handler behind the real token check, with an issuer
// that publishes testKey.
func server(t *testing.T, st store) *httptest.Server {
	t.Helper()
	jwks := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		pub := testKey.PublicKey
		_ = json.NewEncoder(w).Encode(map[string]any{"keys": []map[string]string{{
			"kty": "RSA", "kid": "k1", "use": "sig",
			"n": base64.RawURLEncoding.EncodeToString(pub.N.Bytes()),
			"e": base64.RawURLEncoding.EncodeToString(big.NewInt(int64(pub.E)).Bytes()),
		}}})
	}))
	t.Cleanup(jwks.Close)
	ctx, cancel := context.WithCancel(context.Background())
	t.Cleanup(cancel)
	log := slog.New(slog.NewTextHandler(io.Discard, nil))
	checker, err := platform.NewChecker(ctx, platform.Config{
		Issuer: testIssuer, KeysURL: jwks.URL, Audience: "whoami", Group: testGroup, Logger: log,
	})
	if err != nil {
		t.Fatal(err)
	}
	srv := httptest.NewServer(newHandler(checker.Require, st, log))
	t.Cleanup(srv.Close)
	return srv
}

func token(t *testing.T, uid string, groups ...string) string {
	t.Helper()
	tok := jwt.NewWithClaims(jwt.SigningMethodRS256, jwt.MapClaims{
		"iss": testIssuer, "aud": "whoami", "exp": time.Now().Add(time.Minute).Unix(),
		"namuroh_uid": uid, "groups": groups,
	})
	tok.Header["kid"] = "k1"
	s, err := tok.SignedString(testKey)
	if err != nil {
		t.Fatal(err)
	}
	return s
}

// call sends a request and returns the status and the raw body.
func call(t *testing.T, srv *httptest.Server, method, path, tok, body string) (int, string) {
	t.Helper()
	var rd io.Reader
	if body != "" {
		rd = strings.NewReader(body)
	}
	req, err := http.NewRequest(method, srv.URL+path, rd)
	if err != nil {
		t.Fatal(err)
	}
	if tok != "" {
		req.Header.Set("Authorization", "Bearer "+tok)
	}
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	b, _ := io.ReadAll(resp.Body)
	if ct := resp.Header.Get("Content-Type"); resp.StatusCode != http.StatusMethodNotAllowed && ct != "application/json" {
		t.Errorf("%s %s: Content-Type %q", method, path, ct)
	}
	return resp.StatusCode, strings.TrimSpace(string(b))
}

func TestMe(t *testing.T) {
	srv := server(t, &memStore{})
	status, body := call(t, srv, "GET", "/me", token(t, alice, testGroup, "other"), "")
	if status != 200 {
		t.Fatalf("status %d: %s", status, body)
	}
	var me contract.Me
	if err := json.Unmarshal([]byte(body), &me); err != nil {
		t.Fatalf("not a Me: %v: %s", err, body)
	}
	if me.NamurohUID != alice || len(me.Groups) != 2 || me.Groups[0] != testGroup {
		t.Fatalf("got %+v", me)
	}
}

func TestNoNotesIsAnEmptyArray(t *testing.T) {
	srv := server(t, &memStore{})
	status, body := call(t, srv, "GET", "/notes", token(t, alice, testGroup), "")
	if status != 200 || body != `{"notes":[]}` {
		t.Fatalf("got %d %s, want 200 {\"notes\":[]}", status, body)
	}
}

func TestNotesAreEachUsersOwn(t *testing.T) {
	srv := server(t, &memStore{})
	a, c := token(t, alice, testGroup), token(t, carol, testGroup)
	for _, text := range []string{"first", "second"} {
		status, body := call(t, srv, "POST", "/notes", a, `{"text":"`+text+`"}`)
		if status != 201 {
			t.Fatalf("create: %d %s", status, body)
		}
		var n contract.Note
		if err := json.Unmarshal([]byte(body), &n); err != nil || n.Text != text {
			t.Fatalf("not the saved Note: %v: %s", err, body)
		}
	}
	_, body := call(t, srv, "GET", "/notes", a, "")
	var got contract.Notes
	if err := json.Unmarshal([]byte(body), &got); err != nil {
		t.Fatalf("not Notes: %v: %s", err, body)
	}
	if len(got.Notes) != 2 || got.Notes[0].Text != "second" {
		t.Fatalf("alice's notes, newest first: got %s", body)
	}
	if _, body := call(t, srv, "GET", "/notes", c, ""); body != `{"notes":[]}` {
		t.Fatalf("carol sees %s", body)
	}
}

func TestCreateNoteRefusesBadBodies(t *testing.T) {
	st := &memStore{}
	srv := server(t, st)
	tok := token(t, alice, testGroup)
	for name, body := range map[string]string{
		"null":            `null`,
		"empty object":    `{}`,
		"empty text":      `{"text":""}`,
		"text too long":   `{"text":"` + strings.Repeat("한", 1001) + `"}`,
		"text not str":    `{"text":5}`,
		"two values":      `{"text":"a"}{"text":"b"}`,
		"not JSON":        `text=a`,
		"array":           `[{"text":"a"}]`,
		"null text":       `{"text":null}`,
		"over a mebibyte": `{"text":"` + strings.Repeat("a", platform.MaxBody) + `"}`,
	} {
		status, resp := call(t, srv, "POST", "/notes", tok, body)
		var e contract.Error
		if status != 400 || json.Unmarshal([]byte(resp), &e) != nil || e.Error == "" {
			t.Errorf("%s: got %d %s, want 400 with an Error", name, status, resp)
		}
	}
	if len(st.notes) != 0 {
		t.Fatalf("a refused body was saved: %+v", st.notes)
	}
}

func TestCreateNoteKeepsLongMultibyteText(t *testing.T) {
	srv := server(t, &memStore{})
	text := strings.Repeat("한", 1000)
	status, body := call(t, srv, "POST", "/notes", token(t, alice, testGroup), `{"text":"`+text+`","unknown":1}`)
	if status != 201 || !strings.Contains(body, text) {
		t.Fatalf("got %d %.80s", status, body)
	}
}

func TestDatabaseErrors(t *testing.T) {
	for _, tc := range []struct {
		err    error
		status int
		public string
	}{
		{errUnavailable, 503, "the database is unavailable"},
		{errors.New("ORA-00942: secret detail"), 500, "internal error"},
	} {
		srv := server(t, &memStore{err: tc.err})
		tok := token(t, alice, testGroup)
		for _, req := range [][2]string{{"GET", ""}, {"POST", `{"text":"a"}`}} {
			status, body := call(t, srv, req[0], "/notes", tok, req[1])
			want := `{"error":"` + tc.public + `"}`
			if status != tc.status || body != want {
				t.Errorf("%s /notes with %v: got %d %s, want %d %s", req[0], tc.err, status, body, tc.status, want)
			}
		}
	}
}

func TestEveryPathNeedsAToken(t *testing.T) {
	srv := server(t, &memStore{})
	for _, req := range [][2]string{{"GET", "/me"}, {"GET", "/notes"}, {"POST", "/notes"}, {"GET", "/nothing-here"}, {"DELETE", "/notes"}} {
		if status, _ := call(t, srv, req[0], req[1], "", ""); status != 401 {
			t.Errorf("%s %s without a token: %d, want 401", req[0], req[1], status)
		}
		if status, _ := call(t, srv, req[0], req[1], token(t, alice, "other"), ""); status != 403 {
			t.Errorf("%s %s outside the group: %d, want 403", req[0], req[1], status)
		}
	}
}

func TestDBConfig(t *testing.T) {
	ok := dbConfig{DSN: "(description=(address=(protocol=tcp)(host=db)(port=1521))(connect_data=(service_name=FREEPDB1)))", User: "u", Password: "p", Schema: "svc_whoami", PoolMax: 2}
	if err := ok.validate(); err != nil {
		t.Fatal(err)
	}
	for name, mut := range map[string]func(*dbConfig){
		"no DSN":          func(c *dbConfig) { c.DSN = "" },
		"URL DSN":         func(c *dbConfig) { c.DSN = "oracle://db:1521/FREEPDB1" },
		"easy connect":    func(c *dbConfig) { c.DSN = "db:1521/FREEPDB1" },
		"no schema":       func(c *dbConfig) { c.Schema = "" },
		"quoted schema":   func(c *dbConfig) { c.Schema = `svc"; drop` },
		"uppercase":       func(c *dbConfig) { c.Schema = "SVC_WHOAMI" },
		"pool zero":       func(c *dbConfig) { c.PoolMax = 0 },
		"pool over share": func(c *dbConfig) { c.PoolMax = 23 },
	} {
		c := ok
		mut(&c)
		if c.validate() == nil {
			t.Errorf("%s: accepted", name)
		}
	}
	for dsn, tls := range map[string]bool{
		"db:1521/FREEPDB1": false,
		"(description=(address=(protocol=tcp)(port=1521)(host=db))(connect_data=(service_name=x)))":      false,
		"(description= (address=(protocol = TCPS)(port=1522)(host=adb))(connect_data=(service_name=x)))": true,
	} {
		if tcpsPattern.MatchString(dsn) != tls {
			t.Errorf("%s: TLS %v, want %v", dsn, !tls, tls)
		}
	}
}
