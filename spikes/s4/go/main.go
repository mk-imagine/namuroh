// S4's Go service: serves GET /manifest and POST /heartbeat with the types
// generated from contract/contract.json (package contract, generated at build
// time; a committed copy is in contract/ for editors).
package main

import (
	"encoding/json"
	"log"
	"net/http"
	"os"
	"time"

	"s4/svc-go/contract"
)

func writeJSON(w http.ResponseWriter, status int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(v)
}

func main() {
	if len(os.Args) > 1 && os.Args[1] == "-healthcheck" {
		resp, err := http.Get("http://127.0.0.1:8000/healthz")
		if err != nil || resp.StatusCode != http.StatusOK {
			os.Exit(1)
		}
		os.Exit(0)
	}
	// EXTRA_FIELD plays a newer service: its manifest has a field this contract doesn't.
	extra := os.Getenv("EXTRA_FIELD") != ""

	mux := http.NewServeMux()
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusOK)
	})
	mux.HandleFunc("GET /manifest", func(w http.ResponseWriter, r *http.Request) {
		m := contract.Manifest{
			Id:          "svc-go",
			Name:        "Go service",
			Version:     1,
			Permissions: []string{"posts.read", "posts.write"},
			Components:  []string{"post-list"},
		}
		if !extra {
			writeJSON(w, http.StatusOK, m)
			return
		}
		b, _ := json.Marshal(m)
		var obj map[string]any
		_ = json.Unmarshal(b, &obj)
		obj["owner_team"] = "platform"
		writeJSON(w, http.StatusOK, obj)
	})
	mux.HandleFunc("POST /heartbeat", func(w http.ResponseWriter, r *http.Request) {
		var hb contract.Heartbeat
		// The generated UnmarshalJSON checks required fields, the enum and load's bounds.
		if err := json.NewDecoder(http.MaxBytesReader(w, r.Body, 64<<10)).Decode(&hb); err != nil {
			writeJSON(w, http.StatusBadRequest, contract.Error{Error: err.Error()})
			return
		}
		log.Printf("heartbeat from %q, instance %q, status %q, sent %s", hb.ServiceId, hb.InstanceId, hb.Status, hb.SentAt.Format(time.RFC3339))
		writeJSON(w, http.StatusOK, contract.HeartbeatAck{ServiceId: hb.ServiceId, Accepted: true, TtlSeconds: 60})
	})
	log.Println("svc-go on :8000")
	log.Fatal(http.ListenAndServe(":8000", mux))
}
