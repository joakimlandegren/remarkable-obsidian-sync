// Package testfixture constructs synthetic documents in memory; no device data.
package testfixture

import (
	"archive/zip"
	"bytes"
	"encoding/binary"
	"fmt"
)

// Lines encodes one layer, one black fineliner and two deterministic points.
// It intentionally does not use the production encoder/decoder.
func Lines(version int) []byte {
	var out bytes.Buffer
	fmt.Fprintf(&out, "reMarkable .lines file, version=%d          ", version)
	values := []interface{}{uint32(1), uint32(1), uint32(4), uint32(0), uint32(0), float32(2)}
	if version == 5 {
		values = append(values, float32(0))
	}
	values = append(values, uint32(2))
	for _, point := range [][2]float32{{20, 40}, {90, 100}} {
		values = append(values, point[0], point[1], float32(1), float32(0), float32(2), float32(0.5))
	}
	for _, value := range values {
		if err := binary.Write(&out, binary.LittleEndian, value); err != nil {
			panic(err)
		}
	}
	return out.Bytes()
}

// PDF makes a one-page PDF with explicit dimensions and an empty content stream.
func PDF(width, height int) []byte {
	objects := []string{
		"<< /Type /Catalog /Pages 2 0 R >>",
		"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
		fmt.Sprintf("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Resources << >> /Contents 4 0 R >>", width, height),
		"<< /Length 0 >>\nstream\nendstream",
	}
	var out bytes.Buffer
	out.WriteString("%PDF-1.4\n")
	offsets := []int{0}
	for i, object := range objects {
		offsets = append(offsets, out.Len())
		fmt.Fprintf(&out, "%d 0 obj\n%s\nendobj\n", i+1, object)
	}
	start := out.Len()
	fmt.Fprintf(&out, "xref\n0 %d\n0000000000 65535 f \n", len(offsets))
	for _, offset := range offsets[1:] {
		fmt.Fprintf(&out, "%010d 00000 n \n", offset)
	}
	fmt.Fprintf(&out, "trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n", len(offsets), start)
	return out.Bytes()
}

// Notebook creates a complete single-page archive, optionally PDF-backed.
func Notebook(payload []byte) []byte {
	var out bytes.Buffer
	writer := zip.NewWriter(&out)
	kind := "notebook"
	if payload != nil {
		kind = "pdf"
	}
	entries := []struct {
		name string
		data []byte
	}{
		{"synthetic.content", []byte(fmt.Sprintf(`{"fileType":%q,"pageCount":1,"pages":["0"]}`, kind))},
		{"synthetic.pagedata", []byte("Blank\n")},
		{"synthetic/0.rm", Lines(5)},
	}
	if payload != nil {
		entries = append(entries, struct {
			name string
			data []byte
		}{"synthetic.pdf", payload})
	}
	for _, entry := range entries {
		file, err := writer.Create(entry.name)
		if err != nil {
			panic(err)
		}
		if _, err = file.Write(entry.data); err != nil {
			panic(err)
		}
	}
	if err := writer.Close(); err != nil {
		panic(err)
	}
	return out.Bytes()
}
