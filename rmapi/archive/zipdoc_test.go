package archive

import (
	"fmt"
	"github.com/juruen/rmapi/internal/testfixture"
	"os"
	"path/filepath"
	"testing"
)

func TestZipFile(t *testing.T) {
	source := filepath.Join(t.TempDir(), "synthetic.pdf")
	if err := os.WriteFile(source, testfixture.PDF(595, 842), 0600); err != nil {
		t.Fatal(err)
	}
	d, err := CreateZipDocument("1234", source)
	fmt.Println(d)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { os.Remove(d) })
	if id, err := GetIdFromZip(d); err != nil || id != "1234" {
		t.Fatalf("archive identity: %q %v", id, err)
	}

}
