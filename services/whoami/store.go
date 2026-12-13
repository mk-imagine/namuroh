package main

import (
	"context"
	"database/sql"
	"fmt"
	"log/slog"
	"time"

	"github.com/mk-imagine/namuroh/services/whoami/contract"
)

// maxNotes is how many notes GET /notes returns at most (contract: Notes).
const maxNotes = 100

// store is what the handlers need from the database.
type store interface {
	// ListNotes returns the user's newest notes first, at most maxNotes. It
	// never returns a nil slice: the contract wants [] for none.
	ListNotes(ctx context.Context, uid string) ([]contract.Note, error)
	// CreateNote saves a note for the user and returns it as saved.
	CreateNote(ctx context.Context, uid, text string) (contract.Note, error)
}

// oracleStore keeps notes in the notes table of whoami's schema, signed in as
// its runtime user (ADR 0002).
type oracleStore struct {
	db    *sql.DB
	retry time.Duration
	log   *slog.Logger
	list  string
	ins   string
}

func newOracleStore(db *sql.DB, cfg dbConfig, log *slog.Logger) *oracleStore {
	// cfg.Schema matched schemaPattern, so it is safe in SQL text.
	return &oracleStore{
		db:    db,
		retry: cfg.RetryFor,
		log:   log,
		list: fmt.Sprintf(`select id, text, created_at from %s.notes
			where owner_uid = :1 order by created_at desc, id desc
			fetch first %d rows only`, cfg.Schema, maxNotes),
		ins: fmt.Sprintf(`insert into %s.notes (owner_uid, text) values (:1, :2)
			returning id, created_at into :3, :4`, cfg.Schema),
	}
}

func (s *oracleStore) ListNotes(ctx context.Context, uid string) ([]contract.Note, error) {
	c, err := conn(ctx, s.db, s.retry, s.log)
	if err != nil {
		return nil, err
	}
	defer c.Close()
	rows, err := c.QueryContext(ctx, s.list, uid)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	notes := []contract.Note{}
	for rows.Next() {
		var (
			id      int
			text    string
			created time.Time
		)
		if err := rows.Scan(&id, &text, &created); err != nil {
			return nil, err
		}
		notes = append(notes, contract.Note{ID: id, Text: text, CreatedAt: created.UTC()})
	}
	return notes, rows.Err()
}

func (s *oracleStore) CreateNote(ctx context.Context, uid, text string) (contract.Note, error) {
	c, err := conn(ctx, s.db, s.retry, s.log)
	if err != nil {
		return contract.Note{}, err
	}
	defer c.Close()
	var (
		id      int64
		created time.Time
	)
	if _, err := c.ExecContext(ctx, s.ins, uid, text, sql.Out{Dest: &id}, sql.Out{Dest: &created}); err != nil {
		return contract.Note{}, err
	}
	return contract.Note{ID: int(id), Text: text, CreatedAt: created.UTC()}, nil
}
