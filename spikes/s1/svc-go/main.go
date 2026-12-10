// S1 spike: a Go service that owns schema svc_go and reaches Oracle with
// go-ora (pure Go, no Instant Client).
//
//	GET  /health     -> 200 once the database answers
//	POST /roundtrip  -> insert a row into its own table and read it back
//	GET  /isolation  -> try to read OTHER_SCHEMA.items; expect ORA-00942
package main

import (
	"context"
	"database/sql"
	"encoding/json"
	"fmt"
	"log"
	"net/http"
	"os"
	"strings"
	"time"

	go_ora "github.com/sijms/go-ora/v2"
)

func main() {
	// DB_DSN is a full connect descriptor, the same one the migration runner
	// and the Rust service use. go-ora reads host, port and service from it,
	// but turns TLS on only through its SSL option, not from the descriptor's
	// protocol, so ask for it whenever the descriptor says tcps.
	dsn := env("DB_DSN")
	opts := map[string]string{}
	if strings.Contains(strings.ToLower(strings.Join(strings.Fields(dsn), "")), "(protocol=tcps)") {
		opts["SSL"] = "true"
	}
	url := go_ora.BuildJDBC(env("DB_USER"), env("DB_PASSWORD"), dsn, opts)
	db, err := sql.Open("oracle", url)
	if err != nil {
		log.Fatal(err)
	}
	// Connection budget: at most 2 sessions per service.
	db.SetMaxOpenConns(2)
	db.SetMaxIdleConns(1)
	db.SetConnMaxIdleTime(5 * time.Minute)

	other := env("OTHER_SCHEMA")

	http.HandleFunc("GET /health", func(w http.ResponseWriter, r *http.Request) {
		if err := db.PingContext(r.Context()); err != nil {
			reply(w, 503, map[string]any{"ok": false, "error": err.Error()})
			return
		}
		reply(w, 200, map[string]any{"ok": true})
	})

	http.HandleFunc("POST /roundtrip", func(w http.ResponseWriter, r *http.Request) {
		ctx, cancel := context.WithTimeout(r.Context(), 10*time.Second)
		defer cancel()
		note := fmt.Sprintf("go %s", time.Now().UTC().Format(time.RFC3339Nano))
		var id int64
		if _, err := db.ExecContext(ctx,
			"insert into items (note) values (:1) returning id into :2",
			note, sql.Out{Dest: &id}); err != nil {
			reply(w, 500, map[string]any{"ok": false, "error": err.Error()})
			return
		}
		var got string
		if err := db.QueryRowContext(ctx,
			"select note from items where id = :1", id).Scan(&got); err != nil {
			reply(w, 500, map[string]any{"ok": false, "error": err.Error()})
			return
		}
		reply(w, 200, map[string]any{"ok": got == note, "id": id, "note": got})
	})

	http.HandleFunc("GET /isolation", func(w http.ResponseWriter, r *http.Request) {
		var n int64
		err := db.QueryRowContext(r.Context(),
			fmt.Sprintf("select count(*) from %s.items", other)).Scan(&n)
		if err == nil {
			reply(w, 200, map[string]any{"blocked": false, "rows": n})
			return
		}
		reply(w, 200, map[string]any{
			"blocked": strings.Contains(err.Error(), "ORA-00942"),
			"error":   err.Error(),
		})
	})

	log.Println("svc-go listening on :8080")
	log.Fatal(http.ListenAndServe(":8080", nil))
}

func env(k string) string {
	v := os.Getenv(k)
	if v == "" {
		log.Fatalf("missing env %s", k)
	}
	return v
}

func reply(w http.ResponseWriter, code int, body any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(code)
	_ = json.NewEncoder(w).Encode(body)
}
