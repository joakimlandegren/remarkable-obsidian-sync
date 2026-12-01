package sync15_test

import (
	"github.com/juruen/rmapi/api"
	"github.com/juruen/rmapi/config"
	"github.com/juruen/rmapi/shell"
	"os"
	"strings"
	"testing"
)

func TestSafePageCapturedBytes(t *testing.T) {
	f := newFixture(t)
	f.mode = "local-snapshot"
	changed, err := invoke(t, f, f.doc.Hash, f.originalPage)
	if err != nil || !changed {
		t.Fatalf("capture: %v %v", changed, err)
	}
	actual, err := os.ReadFile(f.path)
	if err != nil {
		t.Fatal(err)
	}
	if digest(actual) == digest(native(2)) {
		t.Fatal("fixture did not race the source file")
	}
	if string(f.blobs[digest(native(2))]) != string(native(2)) {
		t.Fatal("uploaded bytes differ from captured hash")
	}
}
func TestSafePageRealWritesDisabled(t *testing.T) {
	f := newFixture(t)
	config.RootPut = "https://example.invalid/root"
	if _, err := invoke(t, f, f.doc.Hash, f.originalPage); err == nil || !strings.Contains(err.Error(), "disabled") {
		t.Fatalf("real write gate: %v", err)
	}
	if f.puts != 0 || f.cas != 0 {
		t.Fatal("gate allowed a mutation")
	}
}
func TestSafePageCLIRejects(t *testing.T) {
	for _, args := range [][]string{
		{"update-page"},
		{"update-page", "--force", "x.rm"},
		{"update-page", "--document=bad", "x.rm"},
	} {
		t.Run(strings.Join(args, " "), func(t *testing.T) {
			f := newFixture(t)
			if err := shell.RunShell(cliAPI{f.ctx}, &api.UserInfo{}, args, false); err == nil {
				t.Fatal("CLI accepted invalid invocation")
			}
			if f.puts != 0 || f.cas != 0 {
				t.Fatal("invalid CLI mutated remote state")
			}
		})
	}
}
