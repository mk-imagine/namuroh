package main

import (
	"bytes"
	"context"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"

	"github.com/mk-imagine/namuroh/services/whoami/internal/platform"
)

func TestHealthy(t *testing.T) {
	var up atomic.Bool
	up.Store(true)
	live := httptest.NewServer(liveness(up.Load))
	defer live.Close()
	gone := httptest.NewServer(liveness(up.Load))
	gone.Close()

	if !healthy(live.URL) {
		t.Fatal("healthy = false while the API's server listens")
	}
	up.Store(false)
	if healthy(live.URL) {
		t.Fatal("healthy = true while the API's server doesn't listen")
	}
	if healthy(gone.URL) {
		t.Fatal("healthy = true with nothing listening")
	}
}

// The probe writes no log line; a request to the API without a token is
// still logged as refused, so the healthcheck can't hide real refusals.
func TestProbeUnloggedRefusalLogged(t *testing.T) {
	var logs bytes.Buffer
	log := slog.New(slog.NewJSONHandler(&logs, nil))
	live := httptest.NewServer(liveness(func() bool { return true }))
	defer live.Close()
	for range 5 {
		if !healthy(live.URL) {
			t.Fatal("not healthy")
		}
	}
	if logs.Len() != 0 {
		t.Fatalf("a probe was logged: %s", logs.String())
	}
	keys := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		_, _ = w.Write([]byte(`{"keys":[]}`))
	}))
	defer keys.Close()
	checker, err := platform.NewChecker(context.Background(), platform.Config{
		Issuer: "https://issuer.test/realms/namuroh", KeysURL: keys.URL, Audience: "whoami", Group: "whoami", Logger: log,
	})
	if err != nil {
		t.Fatal(err)
	}
	api := httptest.NewServer(newHandler(checker.Require, nil, log))
	defer api.Close()
	resp, err := http.Get(api.URL + "/me")
	if err != nil {
		t.Fatal(err)
	}
	_ = resp.Body.Close()
	if resp.StatusCode != http.StatusUnauthorized || strings.Count(logs.String(), "refused a request") != 1 {
		t.Fatalf("GET /me without a token: %d, logs %q", resp.StatusCode, logs.String())
	}
}

func TestLivenessIsLoopbackOnly(t *testing.T) {
	if !strings.HasPrefix(livenessAddr, "127.0.0.1:") {
		t.Fatalf("livenessAddr %s is reachable beyond the container", livenessAddr)
	}
}
