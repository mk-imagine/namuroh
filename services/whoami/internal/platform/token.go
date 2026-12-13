package platform

import (
	"context"
	"fmt"
	"log/slog"
	"net/http"
	"os"
	"regexp"
	"slices"
	"strings"
	"time"

	"github.com/MicahParks/jwkset"
	"github.com/MicahParks/keyfunc/v3"
	"github.com/golang-jwt/jwt/v5"
	"golang.org/x/time/rate"
)

// Limits from ADR 0007.
const (
	// DefaultLeeway is the clock skew allowed on a token's expiry.
	DefaultLeeway = 5 * time.Second
	// MaxLeeway is the most leeway ADR 0007 allows (item 5).
	MaxLeeway = 30 * time.Second
	// MaxRefreshInterval is the longest the issuer's keys are kept before a
	// routine refresh (item 9), and the default.
	MaxRefreshInterval = 15 * time.Minute
	// unknownKeyRefresh is how often, at most, an unknown key ID may trigger a
	// refresh of the issuer's keys (item 9). It is counted apart from the
	// routine refreshes.
	unknownKeyRefresh = time.Minute
	// unknownKeyWait is the longest a request waits for that refresh. A
	// request over the rate limit fails at once instead.
	unknownKeyWait = 2 * time.Second
	// fetchTimeout bounds each fetch of the issuer's keys.
	fetchTimeout = 10 * time.Second
)

// Config is what the token check takes from configuration (ADR 0007, item 10).
type Config struct {
	// Issuer is the value every token's iss must equal: the realm's URL.
	Issuer string
	// KeysURL is where the issuer publishes its signing keys, as a JWK set.
	KeysURL string
	// Audience is this service's audience, named after the service.
	Audience string
	// Group is this service's group, which every user it serves must be in.
	Group string
	// Leeway is the clock skew allowed on expiry: DefaultLeeway if zero, at
	// most MaxLeeway.
	Leeway time.Duration
	// RefreshInterval is how often the keys are refreshed on a timer:
	// MaxRefreshInterval if zero, and never longer.
	RefreshInterval time.Duration
	// Logger receives one line per refused request, with the reason and never
	// the token (item 12). slog.Default() if nil.
	Logger *slog.Logger
}

// ConfigFromEnv reads the four settings every Go service takes the same way:
// TOKEN_ISSUER, TOKEN_KEYS_URL, TOKEN_AUDIENCE and TOKEN_GROUP.
func ConfigFromEnv() (Config, error) {
	cfg := Config{
		Issuer:   os.Getenv("TOKEN_ISSUER"),
		KeysURL:  os.Getenv("TOKEN_KEYS_URL"),
		Audience: os.Getenv("TOKEN_AUDIENCE"),
		Group:    os.Getenv("TOKEN_GROUP"),
	}
	return cfg, cfg.validate()
}

func (c *Config) validate() error {
	var missing []string
	for name, v := range map[string]string{"issuer": c.Issuer, "keys URL": c.KeysURL, "audience": c.Audience, "group": c.Group} {
		if v == "" {
			missing = append(missing, name)
		}
	}
	if len(missing) > 0 {
		slices.Sort(missing)
		return fmt.Errorf("token check: no %s configured", strings.Join(missing, ", "))
	}
	if c.Leeway < 0 || c.Leeway > MaxLeeway {
		return fmt.Errorf("token check: leeway %s is outside 0 to %s", c.Leeway, MaxLeeway)
	}
	if c.RefreshInterval < 0 || c.RefreshInterval > MaxRefreshInterval {
		return fmt.Errorf("token check: key refresh interval %s is outside 0 to %s", c.RefreshInterval, MaxRefreshInterval)
	}
	return nil
}

// User is who a request is from, by the claims ADR 0005 allows.
type User struct {
	// UID is the token's namuroh_uid: a UUID, the one way to identify a user.
	UID string
	// Groups is the token's groups claim. It always holds this service's group.
	Groups []string
}

type userKey struct{}

// UserFrom returns the user Checker.Require put on the request's context.
func UserFrom(ctx context.Context) (User, bool) {
	u, ok := ctx.Value(userKey{}).(User)
	return u, ok
}

// Checker checks each request's bearer token by ADR 0007's checklist.
type Checker struct {
	cfg    Config
	keys   keyfunc.Keyfunc
	parser *jwt.Parser
	log    *slog.Logger
}

// NewChecker starts fetching the issuer's keys and returns the checker. It
// does not fail if the issuer is unreachable at first: an unknown key ID then
// triggers a refresh, at most once a minute.
func NewChecker(ctx context.Context, cfg Config) (*Checker, error) {
	if err := cfg.validate(); err != nil {
		return nil, err
	}
	if cfg.Leeway == 0 {
		cfg.Leeway = DefaultLeeway
	}
	if cfg.RefreshInterval == 0 {
		cfg.RefreshInterval = MaxRefreshInterval
	}
	if cfg.Logger == nil {
		cfg.Logger = slog.Default()
	}
	log := cfg.Logger
	storage, err := jwkset.NewStorageFromHTTP(cfg.KeysURL, jwkset.HTTPClientStorageOptions{
		Ctx:                       ctx,
		HTTPTimeout:               fetchTimeout,
		NoErrorReturnFirstHTTPReq: true,
		RefreshInterval:           cfg.RefreshInterval,
		RefreshErrorHandler: func(ctx context.Context, err error) {
			log.Warn("refreshing the issuer's keys failed", "error", err)
		},
	})
	if err != nil {
		return nil, fmt.Errorf("token check: %w", err)
	}
	client, err := jwkset.NewHTTPClient(jwkset.HTTPClientOptions{
		HTTPURLs:          map[string]jwkset.Storage{cfg.KeysURL: storage},
		RateLimitWaitMax:  unknownKeyWait,
		RefreshUnknownKID: rate.NewLimiter(rate.Every(unknownKeyRefresh), 1),
	})
	if err != nil {
		return nil, fmt.Errorf("token check: %w", err)
	}
	keys, err := keyfunc.New(keyfunc.Options{Ctx: ctx, Storage: client})
	if err != nil {
		return nil, fmt.Errorf("token check: %w", err)
	}
	return &Checker{
		cfg:  cfg,
		keys: keys,
		parser: jwt.NewParser(
			jwt.WithValidMethods([]string{"RS256"}), // item 2: no "none", no HMAC
			jwt.WithIssuer(cfg.Issuer),              // item 3
			jwt.WithAudience(cfg.Audience),          // item 4: a string or an array
			jwt.WithExpirationRequired(),            // item 5
			jwt.WithLeeway(cfg.Leeway),
		),
		log: log,
	}, nil
}

// claims holds the claims ADR 0005 allows, and reads no others (item 8): no
// sub, no nbf, no iat. Unknown claims are ignored.
type claims struct {
	Issuer   string           `json:"iss"`
	Audience jwt.ClaimStrings `json:"aud"`
	Expiry   *jwt.NumericDate `json:"exp"`
	UID      string           `json:"namuroh_uid"`
	Groups   []string         `json:"groups"`
}

func (c claims) GetExpirationTime() (*jwt.NumericDate, error) { return c.Expiry, nil }
func (c claims) GetIssuedAt() (*jwt.NumericDate, error)       { return nil, nil }
func (c claims) GetNotBefore() (*jwt.NumericDate, error)      { return nil, nil }
func (c claims) GetIssuer() (string, error)                   { return c.Issuer, nil }
func (c claims) GetSubject() (string, error)                  { return "", nil }
func (c claims) GetAudience() (jwt.ClaimStrings, error)       { return c.Audience, nil }

// A UUID in its canonical form, lowercase, so one user has one spelling.
var uuidPattern = regexp.MustCompile(`^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$`)

// refusal is why a request was refused: the status, what the caller is told,
// and the reason, for the log only.
type refusal struct {
	status int
	public string
	reason string
}

func (c *Checker) check(r *http.Request) (User, *refusal) {
	// Item 1: the Authorization header only, scheme Bearer (any case, RFC 7235).
	scheme, token, found := strings.Cut(r.Header.Get("Authorization"), " ")
	if !found || !strings.EqualFold(scheme, "Bearer") || token == "" {
		return User{}, &refusal{http.StatusUnauthorized, "no bearer token", "no bearer token"}
	}
	var cl claims
	if _, err := c.parser.ParseWithClaims(token, &cl, c.keys.Keyfunc); err != nil {
		return User{}, &refusal{http.StatusUnauthorized, "invalid token", err.Error()}
	}
	if !uuidPattern.MatchString(cl.UID) { // item 6
		return User{}, &refusal{http.StatusUnauthorized, "invalid token", "namuroh_uid is missing or not a UUID"}
	}
	if !slices.Contains(cl.Groups, c.cfg.Group) { // item 7
		return User{}, &refusal{http.StatusForbidden, "not allowed", "not in group " + c.cfg.Group}
	}
	return User{UID: cl.UID, Groups: cl.Groups}, nil
}

// Require lets a request through to next only with a token that passes the
// checklist, and puts its user on the request's context (UserFrom). It
// answers 401 or 403 otherwise, and logs why, never the token (item 12).
func (c *Checker) Require(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		user, no := c.check(r)
		if no != nil {
			c.log.Info("refused a request", "method", r.Method, "path", r.URL.Path, "status", no.status, "reason", no.reason)
			if no.status == http.StatusUnauthorized {
				w.Header().Set("WWW-Authenticate", "Bearer")
			}
			WriteError(w, no.status, no.public)
			return
		}
		next.ServeHTTP(w, r.WithContext(context.WithValue(r.Context(), userKey{}, user)))
	})
}
