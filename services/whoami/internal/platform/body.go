package platform

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
)

// MaxBody is the largest request body DecodeJSON reads.
const MaxBody = 1 << 20

// ErrNullBody is DecodeJSON's error for a body of null.
var ErrNullBody = errors.New("the body is null")

// DecodeJSON decodes a request's JSON body into v, a contract type. Every
// error it returns is safe to send back, with 400.
//
// It refuses what the generated decoders accept (ADR 0008, rule 2): a body of
// null, which they turn into a value with every field empty. It also refuses
// a body over MaxBody, and anything after the first JSON value. The contract
// type's own decoder then checks required fields and limits; fields it
// doesn't know are ignored, since schemas stay open.
func DecodeJSON(w http.ResponseWriter, r *http.Request, v any) error {
	data, err := io.ReadAll(http.MaxBytesReader(w, r.Body, MaxBody))
	if err != nil {
		if errors.As(err, new(*http.MaxBytesError)) {
			return fmt.Errorf("the body is over %d bytes", MaxBody)
		}
		return errors.New("the body could not be read")
	}
	dec := json.NewDecoder(bytes.NewReader(data))
	var raw json.RawMessage
	if err := dec.Decode(&raw); err != nil {
		return errors.New("the body is not JSON")
	}
	if _, err := dec.Token(); err != io.EOF {
		return errors.New("the body holds more than one JSON value")
	}
	if bytes.Equal(raw, []byte("null")) {
		return ErrNullBody
	}
	return json.Unmarshal(raw, v)
}

// WriteJSON sends v as JSON with the given status.
func WriteJSON(w http.ResponseWriter, status int, v any) {
	data, err := json.Marshal(v)
	if err != nil {
		status, data = http.StatusInternalServerError, []byte(`{"error":"the response could not be encoded"}`)
	}
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_, _ = w.Write(append(data, '\n'))
}

// errorBody is the error shape every contract's Error has.
type errorBody struct {
	Error string `json:"error"`
}

// WriteError sends {"error": message} with the given status.
func WriteError(w http.ResponseWriter, status int, message string) {
	WriteJSON(w, status, errorBody{Error: message})
}
