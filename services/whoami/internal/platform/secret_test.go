package platform_test

import (
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/mk-imagine/namuroh/services/whoami/internal/platform"
)

func TestSecret(t *testing.T) {
	dir := t.TempDir()
	write := func(name, body string) string {
		p := filepath.Join(dir, name)
		if err := os.WriteFile(p, []byte(body), 0o400); err != nil {
			t.Fatal(err)
		}
		return p
	}
	withNewline := write("a", "pw-from-file\n")
	noNewline := write("b", "pw2")
	empty := write("c", "\n")

	for _, tc := range []struct {
		name, value, file, want, err string
	}{
		{name: "from the variable", value: "pw", want: "pw"},
		{name: "from the file, newline dropped", file: withNewline, want: "pw-from-file"},
		{name: "from the file, no newline", file: noNewline, want: "pw2"},
		{name: "neither set", want: ""},
		{name: "both set", value: "pw", file: noNewline, err: "both"},
		{name: "a missing file", file: filepath.Join(dir, "nope"), err: "no such file"},
		{name: "an empty file", file: empty, err: "is empty"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			os.Unsetenv("TEST_SECRET")
			os.Unsetenv("TEST_SECRET_FILE")
			if tc.value != "" {
				t.Setenv("TEST_SECRET", tc.value)
			}
			if tc.file != "" {
				t.Setenv("TEST_SECRET_FILE", tc.file)
			}
			got, err := platform.Secret("TEST_SECRET")
			if tc.err != "" {
				if err == nil || !strings.Contains(err.Error(), tc.err) {
					t.Fatalf("got %q, %v; want an error with %q", got, err, tc.err)
				}
				return
			}
			if err != nil || got != tc.want {
				t.Fatalf("got %q, %v; want %q", got, err, tc.want)
			}
		})
	}
}
