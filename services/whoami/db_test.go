//go:build oracle

// The database tests: run by test-db.sh against Oracle Free, with the
// repository's migrations applied. They sign in as svc_whoami_app, as whoami
// does, and as the admin user only to count sessions.
package main

import (
	"context"
	"crypto/rand"
	"database/sql"
	"encoding/base32"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"os"
	"slices"
	"strings"
	"sync"
	"testing"
	"time"
)

var quiet = slog.New(slog.NewTextHandler(io.Discard, nil))

func testConfig(t *testing.T) dbConfig {
	t.Helper()
	cfg, err := dbConfigFromEnv()
	if err != nil {
		t.Fatal(err)
	}
	cfg.IdleTimeout = 2 * time.Second
	cfg.RetryFor = time.Second
	return cfg
}

func testStore(t *testing.T, cfg dbConfig) (*oracleStore, *sql.DB) {
	t.Helper()
	db, err := openDB(cfg)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { db.Close() })
	return newOracleStore(db, cfg, quiet), db
}

// adminDB signs in as the admin user, for what the runtime user may not do.
func adminDB(t *testing.T) *sql.DB {
	t.Helper()
	url, err := connectURL(dbConfig{DSN: os.Getenv("DB_DSN"), User: os.Getenv("ADMIN_USER"), Password: os.Getenv("ADMIN_PASSWORD")})
	if err != nil {
		t.Fatal(err)
	}
	db, err := sql.Open("oracle", url)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { db.Close() })
	return db
}

// sessions counts the runtime user's sessions, as the admin user.
func sessions(t *testing.T) int {
	t.Helper()
	var n int
	if err := adminDB(t).QueryRow(`select count(*) from v$session where username = upper(:1)`, os.Getenv("DB_USER")).Scan(&n); err != nil {
		t.Fatal(err)
	}
	return n
}

// uid returns a fresh user ID per test, so tests don't see each other's notes.
func uid(t *testing.T) string {
	t.Helper()
	var b [16]byte
	if _, err := rand.Read(b[:]); err != nil {
		t.Fatal(err)
	}
	const hex = "0123456789abcdef"
	var s strings.Builder
	for i, v := range b {
		if i == 4 || i == 6 || i == 8 || i == 10 {
			s.WriteByte('-')
		}
		s.WriteByte(hex[v>>4])
		s.WriteByte(hex[v&15])
	}
	return s.String()
}

func TestRoundTrip(t *testing.T) {
	st, _ := testStore(t, testConfig(t))
	ctx := context.Background()
	me, other := uid(t), uid(t)

	if notes, err := st.ListNotes(ctx, me); err != nil || notes == nil || len(notes) != 0 {
		t.Fatalf("a new user's notes: %#v, %v; want an empty, non-nil slice", notes, err)
	}
	before := time.Now().Add(-time.Minute)
	text := strings.Repeat("한", 1000) // 3,000 bytes in AL32UTF8
	first, err := st.CreateNote(ctx, me, text)
	if err != nil {
		t.Fatal(err)
	}
	if first.ID < 1 || first.Text != text || first.CreatedAt.Before(before) || first.CreatedAt.Location() != time.UTC {
		t.Fatalf("saved note: id %d, created %v, text kept %v", first.ID, first.CreatedAt, first.Text == text)
	}
	second, err := st.CreateNote(ctx, me, "second")
	if err != nil {
		t.Fatal(err)
	}
	if _, err := st.CreateNote(ctx, other, "someone else's"); err != nil {
		t.Fatal(err)
	}

	notes, err := st.ListNotes(ctx, me)
	if err != nil {
		t.Fatal(err)
	}
	if len(notes) != 2 || notes[0].ID != second.ID || notes[1].ID != first.ID || notes[1].Text != text {
		t.Fatalf("my notes, newest first: %+v", notes)
	}
	if !notes[1].CreatedAt.Equal(first.CreatedAt) {
		t.Fatalf("created_at read back %v, returned on insert %v", notes[1].CreatedAt, first.CreatedAt)
	}
}

func TestAtMostAHundredNotes(t *testing.T) {
	st, _ := testStore(t, testConfig(t))
	ctx := context.Background()
	me := uid(t)
	var last int
	for i := 0; i < maxNotes+5; i++ {
		n, err := st.CreateNote(ctx, me, "note")
		if err != nil {
			t.Fatal(err)
		}
		last = n.ID
	}
	notes, err := st.ListNotes(ctx, me)
	if err != nil {
		t.Fatal(err)
	}
	if len(notes) != maxNotes || notes[0].ID != last {
		t.Fatalf("got %d notes, newest %d; want %d, newest %d", len(notes), notes[0].ID, maxNotes, last)
	}
}

// The runtime user can read and write rows, and nothing more (ADR 0002).
func TestRuntimeUserCannotChangeTables(t *testing.T) {
	cfg := testConfig(t)
	_, db := testStore(t, cfg)
	for _, ddl := range []string{
		"create table " + cfg.Schema + ".extra (id number)",
		"drop table " + cfg.Schema + ".notes",
		"alter table " + cfg.Schema + ".notes add (extra number)",
	} {
		_, err := db.Exec(ddl)
		if err == nil || !strings.Contains(err.Error(), "ORA-01031") {
			t.Errorf("%s: %v, want ORA-01031", ddl, err)
		}
	}
}

// The runtime user reads and adds notes through object grants on notes alone
// (svc_whoami/004), and holds no schema privilege (#224): one would reach the
// schema's migration history (SCHEMA_MIGRATIONS) and every later table. So it
// does whoami's work, and can't read or write the migration history, or
// change or remove a note.
func TestRuntimeUserReachesNotesAlone(t *testing.T) {
	cfg := testConfig(t)
	st, db := testStore(t, cfg)
	admin := adminDB(t)
	user := strings.ToUpper(cfg.User)
	list := func(query string) []string {
		t.Helper()
		rows, err := admin.Query(query, user)
		if err != nil {
			t.Fatal(err)
		}
		defer rows.Close()
		var out []string
		for rows.Next() {
			var s string
			if err := rows.Scan(&s); err != nil {
				t.Fatal(err)
			}
			out = append(out, s)
		}
		if err := rows.Err(); err != nil {
			t.Fatal(err)
		}
		return out
	}
	if got := list(`select owner || '.' || table_name || ' ' || privilege from dba_tab_privs
		where grantee = :1 order by 1`); !slices.Equal(got, []string{"SVC_WHOAMI.NOTES INSERT", "SVC_WHOAMI.NOTES SELECT"}) {
		t.Errorf("object grants %q, want insert and select on notes alone", got)
	}
	if got := list(`select privilege || ' on ' || schema from dba_schema_privs where grantee = :1 order by 1`); len(got) != 0 {
		t.Errorf("schema privileges %q, want none: they reach the migration history and every later table (#224)", got)
	}
	if got := list(`select privilege from dba_sys_privs where grantee = :1 order by 1`); !slices.Equal(got, []string{"CREATE SESSION"}) {
		t.Errorf("system privileges %q, want CREATE SESSION alone", got)
	}

	// whoami's work: a note added, then listed.
	ctx := context.Background()
	me := uid(t)
	n, err := st.CreateNote(ctx, me, "through the object grant")
	if err != nil {
		t.Fatalf("adding a note: %v", err)
	}
	if notes, err := st.ListNotes(ctx, me); err != nil || len(notes) != 1 || notes[0].ID != n.ID {
		t.Fatalf("listing the note: %+v, %v", notes, err)
	}

	// Nothing else, in a transaction rolled back, so a grant that lets one
	// through changes nothing.
	tx, err := db.BeginTx(ctx, nil)
	if err != nil {
		t.Fatal(err)
	}
	defer tx.Rollback()
	history := cfg.Schema + ".schema_migrations"
	var count int
	if err := tx.QueryRowContext(ctx, "select count(*) from "+history).Scan(&count); err == nil || !strings.Contains(err.Error(), "ORA-00942") {
		t.Errorf("reading the migration history: %v, want ORA-00942", err)
	}
	for _, write := range []string{
		"insert into " + history + " (filename, sha256) values ('999_ahead.sql', 'x')",
		"update " + history + " set sha256 = 'x'",
		"delete from " + history,
		"update " + cfg.Schema + ".notes set text = 'changed'",
		"delete from " + cfg.Schema + ".notes",
	} {
		_, err := tx.ExecContext(ctx, write)
		if err == nil || (!strings.Contains(err.Error(), "ORA-00942") && !strings.Contains(err.Error(), "ORA-41900")) {
			t.Errorf("%s: %v, want ORA-00942 or ORA-41900", write, err)
		}
	}
}

// The pool opens sessions on demand, stops at its cap, waits rather than
// fails when full, and closes idle sessions (ADR 0010, #12).
func TestPoolAgainstItsCap(t *testing.T) {
	cfg := testConfig(t)
	st, db := testStore(t, cfg)
	ctx := context.Background()
	if n := sessions(t); n != 0 {
		t.Fatalf("%d sessions before any request, want 0", n)
	}

	// Hold both of the pool's connections: a third request waits, and gets
	// one as soon as a connection is free.
	held := make([]*sql.Conn, cfg.PoolMax)
	for i := range held {
		c, err := db.Conn(ctx)
		if err != nil {
			t.Fatal(err)
		}
		if err := c.PingContext(ctx); err != nil {
			t.Fatal(err)
		}
		held[i] = c
	}
	if n := sessions(t); n != cfg.PoolMax {
		t.Fatalf("%d sessions with the pool full, want %d", n, cfg.PoolMax)
	}
	done := make(chan error, 1)
	go func() { _, err := st.ListNotes(ctx, uid(t)); done <- err }()
	select {
	case err := <-done:
		t.Fatalf("a request didn't wait for the full pool: %v", err)
	case <-time.After(500 * time.Millisecond):
	}
	held[0].Close()
	if err := <-done; err != nil {
		t.Fatalf("the waiting request failed: %v", err)
	}
	if n := sessions(t); n > cfg.PoolMax {
		t.Fatalf("%d sessions, over the cap of %d", n, cfg.PoolMax)
	}

	// A request that can't get a connection within its time gets 503's error.
	shortCtx, cancel := context.WithTimeout(ctx, 300*time.Millisecond)
	defer cancel()
	c, _ := db.Conn(ctx)
	_, err := st.ListNotes(shortCtx, uid(t))
	if !errors.Is(err, errUnavailable) {
		t.Fatalf("a request past its time with the pool full: %v, want errUnavailable", err)
	}
	c.Close()
	held[1].Close()

	// Idle sessions close after IdleTimeout. database/sql checks once per
	// IdleTimeout, so allow two.
	deadline := time.Now().Add(3*cfg.IdleTimeout + 2*time.Second)
	for sessions(t) != 0 {
		if time.Now().After(deadline) {
			t.Fatalf("%d sessions still open after %v idle", sessions(t), 3*cfg.IdleTimeout)
		}
		time.Sleep(500 * time.Millisecond)
	}
}

// A pool set above the profile's cap is refused by the database (ORA-02391),
// retried, and answered as unavailable; a session freed during the retries
// lets the request through (ADR 0010, #62).
func TestRefusedConnectionIsRetried(t *testing.T) {
	cfg := testConfig(t)
	// Another pool, as a second copy of whoami would be, takes the profile's
	// two sessions.
	other, err := openDB(cfg)
	if err != nil {
		t.Fatal(err)
	}
	defer other.Close()
	ctx := context.Background()
	var held []*sql.Conn
	for range 2 {
		c, err := other.Conn(ctx)
		if err == nil {
			err = c.PingContext(ctx)
		}
		if err != nil {
			t.Fatal(err)
		}
		held = append(held, c)
	}

	st, _ := testStore(t, cfg)
	start := time.Now()
	_, err = st.ListNotes(ctx, uid(t))
	if !errors.Is(err, errUnavailable) {
		t.Fatalf("with the profile's sessions taken: %v, want errUnavailable", err)
	}
	if !strings.Contains(err.Error(), "ORA-02391") {
		t.Errorf("go-ora's error for a refused session: %v, want ORA-02391", err)
	}
	t.Logf("refused after %v: %v", time.Since(start).Round(time.Millisecond), err)
	if took := time.Since(start); took < cfg.RetryFor/2 || took > cfg.RetryFor+2*time.Second {
		t.Errorf("gave up after %v, want about %v", took, cfg.RetryFor)
	}

	// Free a session while the request is retrying: it gets through.
	slow := cfg
	slow.RetryFor = 5 * time.Second
	st2, _ := testStore(t, slow)
	var wg sync.WaitGroup
	wg.Add(1)
	go func() {
		defer wg.Done()
		time.Sleep(700 * time.Millisecond)
		other.SetMaxIdleConns(0) // so returning the connection closes its session
		held[0].Close()
	}()
	if _, err := st2.ListNotes(ctx, uid(t)); err != nil {
		t.Fatalf("a session freed during the retries: %v", err)
	}
	wg.Wait()
	held[1].Close()
}

// A full database refuses a new session without an Oracle error: the
// database resets the connection, and the listener then answers ORA-12523
// until a session is free. Both are retried, then answered as unavailable;
// a session freed during the retries lets the request through (ADR 0010,
// #62). The PDB's sessions parameter stands in for the cloud's 30: it is set
// 8 above the sessions open now (earlier tests' may still be closing), and
// the admin user fills the rest.
func TestFullDatabaseIsRetried(t *testing.T) {
	cfg := testConfig(t)
	ctx := context.Background()
	admin := adminDB(t)
	var limit string
	if err := admin.QueryRow(`select value from v$parameter where name = 'sessions'`).Scan(&limit); err != nil {
		t.Fatal(err)
	}
	var open int
	if err := admin.QueryRow(`select count(*) from v$session where con_id = sys_context('userenv', 'con_id')`).Scan(&open); err != nil {
		t.Fatal(err)
	}
	if _, err := admin.Exec(fmt.Sprintf(`alter system set sessions = %d container = current`, open+8)); err != nil {
		t.Fatal(err)
	}
	filler := adminDB(t)
	filler.SetMaxIdleConns(0) // so returning a connection closes its session
	var held []*sql.Conn
	t.Cleanup(func() {
		for _, c := range held {
			c.Close()
		}
		if _, err := admin.Exec(`alter system set sessions = ` + limit + ` container = current`); err != nil {
			t.Errorf("restoring sessions to %s: %v", limit, err)
		}
	})
	// Take sessions until the database refuses one. Sessions earlier tests
	// closed can take a moment to go, so fill again until a second passes
	// with none freed.
	var firstErr, fillErr error
	fill := func() (added int) {
		for range 20 {
			c, err := filler.Conn(ctx)
			if err == nil {
				err = c.PingContext(ctx)
			}
			if err != nil {
				if firstErr == nil {
					firstErr = err
				}
				fillErr = err
				return added
			}
			held = append(held, c)
			added++
		}
		t.Fatalf("the database took 20 more sessions past a limit of %d", open+8)
		return added
	}
	fill()
	for round := 0; ; round++ {
		time.Sleep(time.Second)
		if fill() == 0 {
			break
		}
		if round == 10 {
			t.Fatal("sessions kept being freed for 10 s")
		}
	}
	if len(held) < 2 {
		t.Fatalf("filling the database: %d sessions, then %v", len(held), fillErr)
	}
	t.Logf("the database full after %d more sessions: refused first with %v, last with %v", len(held), firstErr, fillErr)

	st, _ := testStore(t, cfg)
	start := time.Now()
	_, err := st.ListNotes(ctx, uid(t))
	if !errors.Is(err, errUnavailable) {
		t.Fatalf("with the database full: %v, want errUnavailable", err)
	}
	if msg := err.Error(); !strings.Contains(msg, "connection reset by peer") && !strings.Contains(msg, "ORA-12523") {
		t.Errorf("go-ora's error for a full database: %v, want a reset connection or ORA-12523", err)
	}
	t.Logf("refused after %v: %v", time.Since(start).Round(time.Millisecond), err)
	if took := time.Since(start); took < cfg.RetryFor/2 || took > cfg.RetryFor+2*time.Second {
		t.Errorf("gave up after %v, want about %v", took, cfg.RetryFor)
	}

	// Free two sessions while the request is retrying (two, in case one of
	// Oracle's own jobs takes one): it gets through.
	slow := cfg
	slow.RetryFor = 5 * time.Second
	st2, _ := testStore(t, slow)
	var wg sync.WaitGroup
	wg.Add(1)
	go func() {
		defer wg.Done()
		time.Sleep(700 * time.Millisecond)
		for _, c := range held[:2] {
			c.Close()
		}
	}()
	if _, err := st2.ListNotes(ctx, uid(t)); err != nil {
		t.Fatalf("sessions freed during the retries: %v", err)
	}
	wg.Wait()
	held = held[2:]
}

// A wrong password isn't retried: waiting won't fix it, and each retry is
// another failed sign-in.
func TestWrongPasswordIsNotRetried(t *testing.T) {
	cfg := testConfig(t)
	cfg.Password = "Pw1wrong0000000000000"
	cfg.RetryFor = 3 * time.Second
	db, err := openDB(cfg)
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	// Oracle delays each failed sign-in by about a second, so count the
	// attempts in the log rather than timing them.
	var logged strings.Builder
	log := slog.New(slog.NewTextHandler(&logged, nil))
	_, err = conn(context.Background(), db, cfg.RetryFor, log)
	if !errors.Is(err, errUnavailable) || !strings.Contains(err.Error(), "ORA-01017") {
		t.Fatalf("with a wrong password: %v, want errUnavailable with ORA-01017", err)
	}
	if strings.Contains(logged.String(), "retrying") {
		t.Fatalf("a wrong password was retried:\n%s", logged.String())
	}
}

// Failed sign-ins never lock the account (profile svc_app_2, ADR 0002).
func TestFailedSignInsDontLock(t *testing.T) {
	cfg := testConfig(t)
	bad := cfg
	bad.Password = "Pw1wrong0000000000000"
	for range 12 {
		db, err := openDB(bad)
		if err != nil {
			t.Fatal(err)
		}
		if err := db.Ping(); err == nil {
			t.Fatal("signed in with a wrong password")
		}
		db.Close()
	}
	_, db := testStore(t, cfg)
	if err := db.Ping(); err != nil {
		t.Fatalf("after 12 failed sign-ins: %v", err)
	}
}

// A changed password leaves the old one working during the rollover, so a
// rotation needs no downtime (profile svc_app_2, ADR 0002). The old password
// keeps working, so the other tests aren't affected.
func TestPasswordRollover(t *testing.T) {
	cfg := testConfig(t)
	var b [10]byte
	if _, err := rand.Read(b[:]); err != nil {
		t.Fatal(err)
	}
	next := cfg
	next.Password = "Pw1" + strings.ToLower(strings.TrimRight(base32.StdEncoding.EncodeToString(b[:]), "="))
	if _, err := adminDB(t).Exec(fmt.Sprintf(`alter user %s identified by "%s"`, cfg.User, next.Password)); err != nil {
		t.Fatal(err)
	}
	for name, c := range map[string]dbConfig{"old": cfg, "new": next} {
		_, db := testStore(t, c)
		if err := db.Ping(); err != nil {
			t.Errorf("the %s password after the change: %v", name, err)
		}
	}
}
