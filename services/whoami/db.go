package main

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"log/slog"
	"os"
	"regexp"
	"strconv"
	"strings"
	"time"

	go_ora "github.com/sijms/go-ora/v2"
	"github.com/sijms/go-ora/v2/network"

	"github.com/mk-imagine/namuroh/services/whoami/internal/platform"
)

// Pool settings from ADR 0010.
const (
	// defaultPoolMax is the default cap: the pool's maximum, and its runtime
	// user's SESSIONS_PER_USER (profile svc_app_2).
	defaultPoolMax = 2
	// maxPoolMax is the whole services' share of the 30 sessions.
	maxPoolMax = 22
	// idleTimeout is how long an idle connection is kept before it closes.
	idleTimeout = 60 * time.Second
	// retryFor is how long a refused connection is retried before the request
	// is answered 503 (#62).
	retryFor = 3 * time.Second
	// requestTimeout bounds each request's database work, waiting for a free
	// connection included.
	requestTimeout = 5 * time.Second
)

// errUnavailable means no database session could be had in time: the
// database refused one, or the pool stayed full. Handlers answer it with 503.
var errUnavailable = errors.New("the database is unavailable")

// dbConfig is the database part of whoami's configuration.
type dbConfig struct {
	// DSN is a full connect descriptor: plain TCP to the local container, TLS
	// to the cloud (ADR 0002).
	DSN      string
	User     string
	Password string
	// Schema is the owner whose tables whoami reads and writes (ADR 0002).
	Schema string
	// PoolMax is the pool's maximum, the same number as its runtime user's
	// profile cap (ADR 0010).
	PoolMax int
	// IdleTimeout and RetryFor are idleTimeout and retryFor, except in tests.
	IdleTimeout time.Duration
	RetryFor    time.Duration
}

// A schema name, unquoted, as it goes into SQL text.
var schemaPattern = regexp.MustCompile(`^[a-z][a-z0-9_]{0,127}$`)

// The descriptor asks for TLS: go-ora needs its SSL option set to match.
var tcpsPattern = regexp.MustCompile(`(?i)\(\s*protocol\s*=\s*tcps\s*\)`)

func dbConfigFromEnv() (dbConfig, error) {
	// DB_PASSWORD_FILE in production (ADR 0013).
	password, err := platform.Secret("DB_PASSWORD")
	if err != nil {
		return dbConfig{}, err
	}
	cfg := dbConfig{
		DSN:         os.Getenv("DB_DSN"),
		User:        os.Getenv("DB_USER"),
		Password:    password,
		Schema:      os.Getenv("DB_SCHEMA"),
		PoolMax:     defaultPoolMax,
		IdleTimeout: idleTimeout,
		RetryFor:    retryFor,
	}
	if v := os.Getenv("DB_POOL_MAX"); v != "" {
		n, err := strconv.Atoi(v)
		if err != nil {
			return cfg, fmt.Errorf("DB_POOL_MAX %q is not a number", v)
		}
		cfg.PoolMax = n
	}
	return cfg, cfg.validate()
}

func (c dbConfig) validate() error {
	for name, v := range map[string]string{"DB_DSN": c.DSN, "DB_USER": c.User, "DB_PASSWORD": c.Password, "DB_SCHEMA": c.Schema} {
		if v == "" {
			return fmt.Errorf("%s is not set", name)
		}
	}
	if !schemaPattern.MatchString(c.Schema) {
		return fmt.Errorf("DB_SCHEMA %q is not a lowercase schema name", c.Schema)
	}
	if _, err := connectURL(c); err != nil {
		return err
	}
	if c.PoolMax < 1 || c.PoolMax > maxPoolMax {
		return fmt.Errorf("DB_POOL_MAX %d is outside 1 to %d", c.PoolMax, maxPoolMax)
	}
	return nil
}

// openDB returns the pool. It opens connections only when a request needs
// one, keeps at most PoolMax, and closes each after IdleTimeout unused, so a
// quiet whoami holds no sessions (ADR 0010).
func openDB(cfg dbConfig) (*sql.DB, error) {
	url, err := connectURL(cfg)
	if err != nil {
		return nil, err
	}
	db, err := sql.Open("oracle", url)
	if err != nil {
		return nil, err
	}
	db.SetMaxOpenConns(cfg.PoolMax)
	db.SetMaxIdleConns(cfg.PoolMax)
	db.SetConnMaxIdleTime(cfg.IdleTimeout)
	return db, nil
}

// connectURL turns DB_DSN, a full connect descriptor, into go-ora's URL
// through BuildJDBC, with SSL on when the descriptor says tcps (ADR 0002).
func connectURL(cfg dbConfig) (string, error) {
	if !strings.HasPrefix(strings.TrimSpace(cfg.DSN), "(") {
		return "", errors.New("DB_DSN is not a connect descriptor: (description=...)")
	}
	opts := map[string]string{}
	if tcpsPattern.MatchString(cfg.DSN) {
		opts["SSL"] = "enable"
	}
	return go_ora.BuildJDBC(cfg.User, cfg.Password, cfg.DSN, opts), nil
}

// Sign-in errors that waiting won't fix: a wrong password, a locked account,
// an expired password. Retrying them only adds failed sign-ins.
var noRetry = map[int]bool{1017: true, 28000: true, 28001: true}

func retryable(err error) bool {
	var oe *network.OracleError
	if errors.As(err, &oe) {
		return !noRetry[oe.ErrCode]
	}
	return true
}

// conn takes a connection from the pool. When the database refuses a new
// one, it retries with backoff for up to retryFor, then gives up with
// errUnavailable (#62). The database refuses one when the runtime user is at
// its profile cap (ORA-02391) or all 30 sessions are taken. A full database
// gives no Oracle error: it resets the connection (go-ora: "read: connection
// reset by peer", a *net.OpError), and the listener then answers ORA-12523
// until a session is free. Only taking a connection is retried, never a
// statement, so nothing runs twice, and sign-in errors waiting won't fix
// aren't retried. When the pool is full, conn waits for a free connection
// until ctx ends, then also returns errUnavailable.
func conn(ctx context.Context, db *sql.DB, retry time.Duration, log *slog.Logger) (*sql.Conn, error) {
	deadline := time.Now().Add(retry)
	wait := 100 * time.Millisecond
	for attempt := 1; ; attempt++ {
		c, err := db.Conn(ctx)
		if err == nil {
			return c, nil
		}
		if ctx.Err() != nil {
			if errors.Is(ctx.Err(), context.DeadlineExceeded) {
				log.Warn("no database connection in time", "attempts", attempt, "error", err)
				return nil, fmt.Errorf("%w: %v", errUnavailable, err)
			}
			return nil, ctx.Err()
		}
		if !retryable(err) {
			log.Error("the database refused the sign-in", "error", err)
			return nil, fmt.Errorf("%w: %v", errUnavailable, err)
		}
		if time.Now().Add(wait).After(deadline) {
			log.Warn("the database refused a connection; giving up", "attempts", attempt, "error", err)
			return nil, fmt.Errorf("%w: %v", errUnavailable, err)
		}
		log.Info("the database refused a connection; retrying", "attempt", attempt, "error", err)
		select {
		case <-time.After(wait):
		case <-ctx.Done():
			return nil, fmt.Errorf("%w: %v", errUnavailable, ctx.Err())
		}
		wait = min(wait*2, time.Second)
	}
}
