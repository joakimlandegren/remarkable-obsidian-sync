package archive

import (
	"bytes"
	"github.com/juruen/rmapi/internal/testfixture"
	"testing"
)

func TestRead(t *testing.T) {
	zip := NewZip()

	data := testfixture.Notebook(nil)
	err := zip.Read(bytes.NewReader(data), int64(len(data)))
	if err != nil {
		t.Fatal(err)
	}
	if len(zip.Pages) != 1 || zip.Pages[0].Data == nil || zip.Pages[0].Pagedata != "Blank" {
		t.Fatal("synthetic page did not survive archive read")
	}
}
