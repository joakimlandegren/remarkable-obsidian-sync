package sync15

import (
	"bytes"
	"strings"
	"testing"
)

// Pinned rmapi-js d245849a032f2fb7da6b31deaae6c2f2cf73272c,
// src/index.spec.ts:1322-1345. This is offline format parity, not server acceptance.
func TestSchema4DocumentPinnedParity(t *testing.T) {
	id := "043eccc1-35a8-467b-a5f3-7196cb1f57d2"
	e := &Entry{Hash: "25aaaed381540046fce6defef9aa30faa7c0bcacffe42f5cef99643ae66ddfc1", Type: FileType, DocumentID: id + ".metadata", Size: 219}
	p := pageIndex{schema: SchemaVersionV4, identity: id, entries: []*Entry{e}, lines: []string{e.Line()}}
	b := p.bytes()
	if pageDigest(b) != "3c89dd3036f0b335188659d4f7139fcfd906167d99729d638af956906b647646" {
		t.Fatalf("pinned hash mismatch: %s bytes=%q", pageDigest(b), b)
	}
	parsed, err := readPageIndex(b, SchemaVersionV4, id)
	if err != nil || !bytes.Equal(parsed.bytes(), b) {
		t.Fatalf("readback: %v", err)
	}
	for _, mode := range []string{"identity", "count", "size", "subfiles", "duplicate", "truncated"} {
		t.Run(mode, func(t *testing.T) {
			bad := string(b)
			switch mode {
			case "identity":
				bad = strings.Replace(bad, "0:"+id+":", "0:.:", 1)
			case "count":
				bad = strings.Replace(bad, ":1:219\n", ":2:219\n", 1)
			case "size":
				bad = strings.Replace(bad, ":1:219\n", ":1:218\n", 1)
			case "subfiles":
				bad = strings.Replace(bad, ".metadata:0:219", ".metadata:1:219", 1)
			case "duplicate":
				bad = strings.Replace(bad, ":1:219\n", ":2:438\n", 1) + e.Line() + "\n"
			case "truncated":
				bad = strings.TrimSuffix(bad, "\n")
			}
			if _, err := readPageIndex([]byte(bad), SchemaVersionV4, id); err == nil {
				t.Fatal("accepted malformed v4 document")
			}
		})
	}
}
