package platform

import (
	"fmt"
	"os"
	"strings"
)

// Secret reads a secret the way every service takes one (ADR 0013): from the
// file NAME_FILE names, which is how production hands secrets over, or else
// from NAME itself. One trailing newline is dropped. Setting both is an
// error, as is an empty file; with neither set, Secret returns "" and the
// caller decides whether that's allowed.
func Secret(name string) (string, error) {
	path, fromFile := os.LookupEnv(name + "_FILE")
	value, inline := os.LookupEnv(name)
	switch {
	case fromFile && inline:
		return "", fmt.Errorf("both %s and %s_FILE are set", name, name)
	case !fromFile:
		return value, nil
	}
	b, err := os.ReadFile(path)
	if err != nil {
		return "", fmt.Errorf("%s_FILE: %w", name, err)
	}
	s := strings.TrimSuffix(strings.TrimSuffix(string(b), "\n"), "\r")
	if s == "" {
		return "", fmt.Errorf("%s_FILE: %s is empty", name, path)
	}
	return s, nil
}
