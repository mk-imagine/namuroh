package platform_test

import (
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/mk-imagine/namuroh/services/whoami/contract"
	"github.com/mk-imagine/namuroh/services/whoami/internal/platform"
)

func decode(body string) (contract.NewNote, error) {
	var n contract.NewNote
	r := httptest.NewRequest(http.MethodPost, "/notes", strings.NewReader(body))
	err := platform.DecodeJSON(httptest.NewRecorder(), r, &n)
	return n, err
}

func TestDecodeJSON(t *testing.T) {
	// The generated decoder skips its required-field checks for null, as
	// ADR 0008 found: a Me with no limits on its fields takes it. (NewNote
	// refuses null only by chance, since its empty text is under minLength.)
	var me contract.Me
	if err := json.Unmarshal([]byte("null"), &me); err != nil {
		t.Fatalf("the generated decoder now refuses null (%v); ADR 0008's rule 2 may be moot", err)
	}
	r := httptest.NewRequest(http.MethodGet, "/", strings.NewReader("null"))
	if err := platform.DecodeJSON(httptest.NewRecorder(), r, &me); !errors.Is(err, platform.ErrNullBody) {
		t.Errorf("DecodeJSON took null into a Me: %v", err)
	}

	if n, err := decode(`{"text": "hello", "pinned": true}`); err != nil || n.Text != "hello" {
		t.Errorf("a note with a field the contract doesn't know: %v, %+v", err, n)
	}
	cases := []struct{ name, body, want string }{
		{"null", `null`, "the body is null"},
		{"null with spaces", " \n null \t", "the body is null"},
		{"empty", ``, "the body is not JSON"},
		{"not JSON", `text=hello`, "the body is not JSON"},
		{"two values", `{"text": "a"} {"text": "b"}`, "more than one JSON value"},
		{"a missing required field", `{}`, "field text in NewNote: required"},
		{"a field out of range", `{"text": ""}`, "must be >= 1"},
		{"an array", `[{"text": "a"}]`, "cannot unmarshal array"},
		{"over the limit", `{"text": "` + strings.Repeat("a", platform.MaxBody) + `"}`, "the body is over"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			_, err := decode(tc.body)
			if err == nil || !strings.Contains(err.Error(), tc.want) {
				t.Fatalf("error %v, want one holding %q", err, tc.want)
			}
		})
	}
	if _, err := decode("null"); !errors.Is(err, platform.ErrNullBody) {
		t.Errorf("null: %v is not ErrNullBody", err)
	}
}

func TestWriteError(t *testing.T) {
	w := httptest.NewRecorder()
	platform.WriteError(w, http.StatusBadRequest, "the body is null")
	if w.Code != 400 || w.Header().Get("Content-Type") != "application/json" {
		t.Fatalf("%d %q", w.Code, w.Header().Get("Content-Type"))
	}
	var e contract.Error
	if err := json.Unmarshal(w.Body.Bytes(), &e); err != nil || e.Error != "the body is null" {
		t.Fatalf("not the contract's Error shape: %v %s", err, w.Body)
	}
}
