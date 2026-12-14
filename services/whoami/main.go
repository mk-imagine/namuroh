// whoami is the skeleton's one service (#88): it shows the signed-in user and
// keeps their notes. Its API is contracts/whoami (ADR 0008); it checks every
// token itself (ADR 0007) and reads and writes its own schema as its runtime
// user (ADR 0002), through a pool capped by ADR 0010's budget.
package main

import (
	"context"
	"errors"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"

	"github.com/mk-imagine/namuroh/services/whoami/internal/platform"
)

const listenAddr = ":8080"

func main() {
	if len(os.Args) == 2 && os.Args[1] == "healthcheck" {
		if healthy("http://127.0.0.1" + listenAddr) {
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
// curl): whoami at base answers /me, asked without a token, with its 401. That
// shows the server and its token check are up, without touching the database
// or adding a route to the contract (ADR 0008).
func healthy(base string) bool {
	client := &http.Client{Timeout: 3 * time.Second}
	resp, err := client.Get(base + "/me")
	if err != nil {
		return false
	}
	_ = resp.Body.Close()
	return resp.StatusCode == http.StatusUnauthorized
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
	errc := make(chan error, 1)
	go func() { errc <- srv.ListenAndServe() }()
	log.Info("whoami listening", "addr", listenAddr, "schema", dbCfg.Schema, "pool_max", dbCfg.PoolMax)

	select {
	case err := <-errc:
		return err
	case <-ctx.Done():
	}
	// Deploys stop a service before its new version starts (ADR 0010): finish
	// what's in flight, then close the pool's sessions.
	shutdownCtx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	if err := srv.Shutdown(shutdownCtx); err != nil && !errors.Is(err, http.ErrServerClosed) {
		return err
	}
	log.Info("whoami stopped cleanly")
	return nil
}
