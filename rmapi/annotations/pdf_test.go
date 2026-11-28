package annotations

import (
	"fmt"
	"github.com/juruen/rmapi/internal/testfixture"
	pdf "github.com/unidoc/unipdf/v3/model"
	"os"
	"path/filepath"
	"testing"
)

func test(name string, t *testing.T) {
	dimensions := map[string][2]int{"a3": {842, 1191}, "a4": {595, 842}, "a5": {420, 595}, "letter": {612, 792}, "strange": {900, 300}}
	size, background := dimensions[name]
	var payload []byte
	if background {
		payload = testfixture.PDF(size[0], size[1])
	}
	zip := filepath.Join(t.TempDir(), fmt.Sprintf("%s.zip", name))
	if err := os.WriteFile(zip, testfixture.Notebook(payload), 0600); err != nil {
		t.Fatal(err)
	}
	outfile := filepath.Join(t.TempDir(), fmt.Sprintf("%s.pdf", name))
	options := PdfGeneratorOptions{AddPageNumbers: true, AllPages: false, AnnotationsOnly: false}
	generator := CreatePdfGenerator(zip, outfile, options)
	err := generator.Generate()

	if err != nil {
		t.Fatal(err)
	}
	file, err := os.Open(outfile)
	if err != nil {
		t.Fatal(err)
	}
	defer file.Close()
	reader, err := pdf.NewPdfReader(file)
	if err != nil {
		t.Fatal(err)
	}
	if count, err := reader.GetNumPages(); err != nil || count != 1 {
		t.Fatalf("page count: %d %v", count, err)
	}
	if background {
		page, err := reader.GetPage(1)
		if err != nil {
			t.Fatal(err)
		}
		box, err := page.GetMediaBox()
		if err != nil {
			t.Fatal(err)
		}
		if box.Urx-box.Llx != float64(size[0]) || box.Ury-box.Lly != float64(size[1]) {
			t.Fatal("background dimensions changed")
		}
	}
}
func TestGenerateA3(t *testing.T) {
	test("a3", t)
}
func TestGenerateA4(t *testing.T) {
	test("a4", t)
}

func TestGenerateA5(t *testing.T) {
	test("a5", t)
}
func TestGenerateLetter(t *testing.T) {
	test("letter", t)
}
func TestGenerateRM(t *testing.T) {
	test("rm", t)
}
func TestGenerateTmpl(t *testing.T) {
	test("tmpl", t)
}
func TestGenerateStrangeBug(t *testing.T) {
	test("strange", t)
}
