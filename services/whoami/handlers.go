package main

import (
	"context"
	"errors"
	"log/slog"
	"net/http"

	"github.com/mk-imagine/namuroh/services/whoami/contract"
	"github.com/mk-imagine/namuroh/services/whoami/internal/platform"
)

// newHandler serves whoami's contract (contracts/whoami). Every path, unknown
// ones included, is behind the token check, so a caller without a valid
// token learns nothing about which paths exist.
func newHandler(require func(http.Handler) http.Handler, st store, log *slog.Logger) http.Handler {
	h := &handlers{st: st, log: log}
	mux := http.NewServeMux()
	mux.HandleFunc("GET /me", h.me)
	mux.HandleFunc("GET /notes", h.listNotes)
	mux.HandleFunc("POST /notes", h.createNote)
	return require(mux)
}

type handlers struct {
	st  store
	log *slog.Logger
}

func (h *handlers) me(w http.ResponseWriter, r *http.Request) {
	user, _ := platform.UserFrom(r.Context())
	groups := user.Groups
	if groups == nil {
		groups = []string{}
	}
	platform.WriteJSON(w, http.StatusOK, contract.Me{NamurohUID: user.UID, Groups: groups})
}

func (h *handlers) listNotes(w http.ResponseWriter, r *http.Request) {
	user, _ := platform.UserFrom(r.Context())
	ctx, cancel := context.WithTimeout(r.Context(), requestTimeout)
	defer cancel()
	notes, err := h.st.ListNotes(ctx, user.UID)
	if err != nil {
		h.dbError(w, r, err)
		return
	}
	if notes == nil {
		notes = []contract.Note{}
	}
	platform.WriteJSON(w, http.StatusOK, contract.Notes{Notes: notes})
}

func (h *handlers) createNote(w http.ResponseWriter, r *http.Request) {
	user, _ := platform.UserFrom(r.Context())
	var in contract.NewNote
	if err := platform.DecodeJSON(w, r, &in); err != nil {
		platform.WriteError(w, http.StatusBadRequest, err.Error())
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), requestTimeout)
	defer cancel()
	note, err := h.st.CreateNote(ctx, user.UID, in.Text)
	if err != nil {
		h.dbError(w, r, err)
		return
	}
	platform.WriteJSON(w, http.StatusCreated, note)
}

// dbError answers a failed database call: 503 when no session could be had,
// 500 otherwise. The caller never sees the database's message.
func (h *handlers) dbError(w http.ResponseWriter, r *http.Request, err error) {
	if errors.Is(err, errUnavailable) {
		platform.WriteError(w, http.StatusServiceUnavailable, "the database is unavailable")
		return
	}
	if r.Context().Err() != nil {
		return // the caller went away
	}
	h.log.Error("database call failed", "method", r.Method, "path", r.URL.Path, "error", err)
	platform.WriteError(w, http.StatusInternalServerError, "internal error")
}
