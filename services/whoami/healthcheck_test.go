package main

import (
	"net/http"
	"net/http/httptest"
	"testing"
)

func TestHealthy(t *testing.T) {
	answer := func(status int) *httptest.Server {
		return httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			if r.URL.Path != "/me" || r.Header.Get("Authorization") != "" {
				w.WriteHeader(http.StatusTeapot)
				return
			}
			w.WriteHeader(status)
		}))
	}
	up := answer(http.StatusUnauthorized)
	defer up.Close()
	broken := answer(http.StatusInternalServerError)
	defer broken.Close()
	gone := answer(http.StatusUnauthorized)
	gone.Close()

	for _, tc := range []struct {
		name string
		base string
		want bool
	}{
		{"401 to /me without a token: up", up.URL, true},
		{"anything else: not", broken.URL, false},
		{"nothing listening: not", gone.URL, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			if got := healthy(tc.base); got != tc.want {
				t.Fatalf("healthy(%s) = %v, want %v", tc.base, got, tc.want)
			}
		})
	}
}
