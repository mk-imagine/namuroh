// whoami is the skeleton's one service (#88): it shows the signed-in user and
// keeps their notes. Its API is contracts/whoami (ADR 0008); it checks every
// token itself (ADR 0007) and reads and writes its own schema as its runtime
// user (ADR 0002), through a pool capped by ADR 0010's budget.
package main

import (
	"context"
	"errors"
	"log/slog"
	"net"
	"net/http"
	"os"
	"os/signal"
	"sync/atomic"
	"syscall"
	"time"

	"github.com/mk-imagine/namuroh/services/whoami/internal/platform"
)

const listenAddr = ":8080"

// livenessAddr is the healthcheck's own listener, on the container's
// loopback alone: no other container, and no request through the gateway,
// reaches it.
const livenessAddr = "127.0.0.1:8081"

func main() {
	if len(os.Args) == 2 && os.Args[1] == "healthcheck" {
		if healthy("http://" + livenessAddr) {
			os.Exit(0)
		}
		os.Exit(1)
	}
	log := slog.New(slog.NewJSONHandler(os.Stdout, nil))
	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()
	if err := run(ctx, log); err != nil {
		log.Error("whoami stopped", "error", err)
		os.Exit(1)
	}
}

// healthy is `whoami healthcheck`, for Compose (the image has no shell or
// curl): the liveness listener at base answers 200 while the API's server is
// listening. It touches no database, adds no route to the contract (ADR
// 0008), and logs nothing. Asking /me without a token instead (401) logged
// every probe, every 2 s, as a refused request (2026-12-18).
func healthy(base string) bool {
	client := &http.Client{Timeout: 3 * time.Second}
	resp, err := client.Get(base + "/")
	if err != nil {
		return false
	}
	_ = resp.Body.Close()
	return resp.StatusCode == http.StatusOK
}

// liveness answers every request with 200 while up() holds, else 503, and
// writes no log line.
func liveness(up func() bool) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Cache-Control", "no-store")
		if !up() {
			w.WriteHeader(http.StatusServiceUnavailable)
			return
		}
		w.WriteHeader(http.StatusOK)
	})
}

func run(ctx context.Context, log *slog.Logger) error {
	tokenCfg, err := platform.ConfigFromEnv()
	if err != nil {
		return err
	}
	tokenCfg.Logger = log
	dbCfg, err := dbConfigFromEnv()
	if err != nil {
		return err
	}

	db, err := openDB(dbCfg)
	if err != nil {
		return err
	}
	defer db.Close()
	checker, err := platform.NewChecker(ctx, tokenCfg)
	if err != nil {
		return err
	}

	srv := &http.Server{
		Addr:              listenAddr,
		Handler:           newHandler(checker.Require, newOracleStore(db, dbCfg, log), log),
		ReadHeaderTimeout: 5 * time.Second,
		ReadTimeout:       15 * time.Second,
		WriteTimeout:      15 * time.Second,
		IdleTimeout:       2 * time.Minute,
		ErrorLog:          slog.NewLogLogger(log.Handler(), slog.LevelWarn),
	}
	ln, err := net.Listen("tcp", listenAddr)
	if err != nil {
		return err
	}
	var listening atomic.Bool
	listening.Store(true)
	live := &http.Server{Addr: livenessAddr, Handler: liveness(listening.Load), ReadHeaderTimeout: 3 * time.Second}
	errc := make(chan error, 2)
	go func() { errc <- srv.Serve(ln) }()
	go func() { errc <- live.ListenAndServe() }()
	log.Info("whoami listening", "addr", listenAddr, "schema", dbCfg.Schema, "pool_max", dbCfg.PoolMax)

	select {
	case err := <-errc:
		return err
	case <-ctx.Done():
	}
	// Deploys stop a service before its new version starts (ADR 0010): finish
	// what's in flight, then close the pool's sessions.
	listening.Store(false)
	_ = live.Close()
	shutdownCtx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	if err := srv.Shutdown(shutdownCtx); err != nil && !errors.Is(err, http.ErrServerClosed) {
		return err
	}
	log.Info("whoami stopped cleanly")
	return nil
}
