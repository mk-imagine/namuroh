// S3 hello service in Go (services A and C). Throwaway.
//
// It trusts nothing from the gateway: every request needs a bearer token that
// passes the per-service checklist below, against the issuer's published keys.
package main

import (
	"context"
	"encoding/json"
	"log"
	"net/http"
	"os"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/MicahParks/jwkset"
	"github.com/MicahParks/keyfunc/v3"
	"github.com/golang-jwt/jwt/v5"
	"golang.org/x/time/rate"
)

type claims struct {
	NamurohUID string   `json:"namuroh_uid"`
	Groups     []string `json:"groups"`
	jwt.RegisteredClaims
}

var uuidPattern = regexp.MustCompile(`^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$`)

func env(name string) string {
	v := os.Getenv(name)
	if v == "" {
		log.Fatalf("%s is not set", name)
	}
	return v
}

func seconds(name string, fallback int) time.Duration {
	if v := os.Getenv(name); v != "" {
		n, err := strconv.Atoi(v)
		if err != nil {
			log.Fatalf("%s: %v", name, err)
		}
		return time.Duration(n) * time.Second
	}
	return time.Duration(fallback) * time.Second
}

func reply(w http.ResponseWriter, status int, body any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(body)
}

func main() {
	name := env("SERVICE_NAME")
	issuer := env("ISSUER")
	jwksURL := env("JWKS_URL")
	audience := env("AUDIENCE")
	group := env("REQUIRED_GROUP")
	leeway := seconds("LEEWAY_SECONDS", 5)
	ctx := context.Background()

	// Keys: refreshed on a timer, and on an unknown key ID at most once per
	// JWKS_MIN_REFRESH_SECONDS, so junk key IDs can't flood the issuer. A
	// request that would have to wait longer than 2 s for the limiter fails.
	storage, err := jwkset.NewStorageFromHTTP(jwksURL, jwkset.HTTPClientStorageOptions{
		Ctx:                       ctx,
		NoErrorReturnFirstHTTPReq: true, // the issuer may start after us
		RefreshInterval:           seconds("JWKS_REFRESH_SECONDS", 900),
		RefreshErrorHandler: func(ctx context.Context, err error) {
			log.Printf("refreshing keys: %v", err)
		},
	})
	if err != nil {
		log.Fatal(err)
	}
	keys, err := jwkset.NewHTTPClient(jwkset.HTTPClientOptions{
		HTTPURLs:          map[string]jwkset.Storage{jwksURL: storage},
		RateLimitWaitMax:  2 * time.Second,
		RefreshUnknownKID: rate.NewLimiter(rate.Every(seconds("JWKS_MIN_REFRESH_SECONDS", 60)), 1),
	})
	if err != nil {
		log.Fatal(err)
	}
	kf, err := keyfunc.New(keyfunc.Options{Ctx: ctx, Storage: keys})
	if err != nil {
		log.Fatal(err)
	}

	// The checklist: RS256 only (no "none", no HMAC), this issuer, this
	// service's audience, an expiry (with a small leeway), then namuroh_uid
	// and the group.
	parser := jwt.NewParser(
		jwt.WithValidMethods([]string{"RS256"}),
		jwt.WithIssuer(issuer),
		jwt.WithAudience(audience),
		jwt.WithExpirationRequired(),
		jwt.WithLeeway(leeway),
	)

	mux := http.NewServeMux()
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, r *http.Request) {
		reply(w, http.StatusOK, map[string]string{"status": "ok"})
	})
	mux.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
		raw, ok := strings.CutPrefix(r.Header.Get("Authorization"), "Bearer ")
		if !ok {
			reply(w, http.StatusUnauthorized, map[string]string{"error": "no bearer token"})
			return
		}
		var c claims
		if _, err := parser.ParseWithClaims(raw, &c, kf.Keyfunc); err != nil {
			reply(w, http.StatusUnauthorized, map[string]string{"error": err.Error()})
			return
		}
		if !uuidPattern.MatchString(c.NamurohUID) {
			reply(w, http.StatusUnauthorized, map[string]string{"error": "no namuroh_uid"})
			return
		}
		if !slices.Contains(c.Groups, group) {
			reply(w, http.StatusForbidden, map[string]string{"error": "not in group " + group})
			return
		}
		reply(w, http.StatusOK, map[string]any{
			"service": name, "path": r.URL.Path, "namuroh_uid": c.NamurohUID,
			"groups": c.Groups, "aud": c.Audience,
		})
	})
	log.Printf("%s listening on :8000 (issuer %s, audience %s, group %s)", name, issuer, audience, group)
	log.Fatal(http.ListenAndServe(":8000", mux))
}
