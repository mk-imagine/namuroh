package main

import (
	"encoding/json"
	"fmt"
)

func main() {
	var v struct{ Text string `json:"text"` }
	err := json.Unmarshal([]byte(`{"text":"a\ud800b"}`), &v)
	fmt.Printf("err=%v text=%q bytes=% x\n", err, v.Text, v.Text)
}
