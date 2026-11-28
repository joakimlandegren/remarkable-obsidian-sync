package sync15_test

import (
	"bytes"
	"errors"
	"fmt"
	"github.com/juruen/rmapi/api/sync15"
	"os"
	"strings"
	"testing"
)

func completeProofFixture(t *testing.T, schema string) *fixture {
	f := newFixture(t)
	f.docSchema = schema
	f.setDoc()
	// Preserve noncanonical spelling of an untouched document record too.
	for _, e := range f.doc.Files {
		if e.DocumentID == docID+".metadata" {
			raw := bytes.Replace(f.blobs[f.doc.Hash], []byte(e.Line()+"\n"), []byte(fmt.Sprintf("%s:0:%s:00:00%d\n", e.Hash, e.DocumentID, e.Size)), 1)
			if schema == "4" {
				f.doc.Hash = digest(raw)
				f.entries[0].Hash = f.doc.Hash
			}
			f.blobs[f.doc.Hash] = raw
		}
	}
	otherID := "55555555-5555-4555-8555-555555555555"
	var other []*sync15.Entry
	for _, old := range f.doc.Files {
		e := *old
		e.DocumentID = strings.Replace(e.DocumentID, docID, otherID, 1)
		if old.DocumentID == docID+"/"+pageID+".rm" {
			e.Hash = f.store(native(2))
			e.Size = int64(len(native(2)))
		}
		other = append(other, &e)
	}
	otherHash, err := sync15.HashEntries(other)
	if err != nil {
		t.Fatal(err)
	}
	var index strings.Builder
	index.WriteString("3\n")
	var size int64
	for _, e := range other {
		index.WriteString(e.Line() + "\n")
		size += e.Size
	}
	before := []byte(index.String())
	f.blobs[otherHash] = append([]byte(nil), before...)
	// Replace the old opaque unrelated entry: both root entries now point to
	// complete, correctly named notebook indexes and all their existing blobs.
	f.entries = []*sync15.Entry{f.entries[0], {
		Hash: otherHash, Type: sync15.FileType, DocumentID: otherID,
		Subfiles: len(other), Size: size,
	}}
	var root strings.Builder
	var total int64
	for _, e := range f.entries {
		total += e.Size
	}
	fmt.Fprintf(&root, "4\n0:.:%d:%d\n", len(f.entries), total)
	for _, e := range f.entries {
		fmt.Fprintf(&root, "%s:%s:%s:%d:%d\n", e.Hash, e.Type, e.DocumentID, e.Subfiles, e.Size)
	}
	f.root = f.store([]byte(root.String()))

	f.entries = append(f.entries, &sync15.Entry{DocumentID: "opaque-raw-entry", Hash: f.store([]byte("initial")), Type: sync15.FileType, Size: 7})
	f.setRoot()
	// Deliberately noncanonical raw numbers: untouched root records must survive exactly.
	raw := bytes.Replace(f.blobs[f.root], []byte(":opaque-raw-entry:0:7\n"), []byte(":opaque-raw-entry:00:007\n"), 1)
	f.root = f.store(raw)
	f.beforeRoot = f.root
	return f
}

func snapshotBlobs(f *fixture) map[string][]byte {
	before := map[string][]byte{}
	for h, b := range f.blobs {
		before[h] = append([]byte(nil), b...)
	}
	return before
}
func assertBlobsPreserved(t *testing.T, f *fixture, before map[string][]byte) {
	t.Helper()
	for h, b := range before {
		if !bytes.Equal(b, f.blobs[h]) {
			t.Fatalf("initially reachable blob/index %s overwritten", h)
		}
	}
}
func rootDocument(t *testing.T, f *fixture) (string, []byte) {
	t.Helper()
	for _, line := range strings.Split(string(f.blobs[f.root]), "\n")[2:] {
		fields := strings.Split(line, ":")
		if len(fields) == 5 && fields[2] == docID {
			return fields[0], f.blobs[fields[0]]
		}
	}
	t.Fatal("missing exact document identity")
	return "", nil
}
func TestSchema4CompleteNotebookProof(t *testing.T) {
	for _, schema := range []string{"3", "4"} {
		for _, mode := range []string{"success", "permanent", "same-page", "same-document", "proof-unrelated", "exhaust"} {
			t.Run("v"+schema+"/"+mode, func(t *testing.T) {
				f := completeProofFixture(t, schema)
				before := snapshotBlobs(f)
				originalDoc := f.doc.Hash
				originalLines := strings.Split(string(f.blobs[originalDoc]), "\n")
				otherEntry := fmt.Sprintf("%s:%s:%s:%d:%d", f.entries[1].Hash, f.entries[1].Type, f.entries[1].DocumentID, f.entries[1].Subfiles, f.entries[1].Size)
				if mode != "success" {
					f.mode = mode
				}
				changed, err := invoke(t, f, originalDoc, f.originalPage)
				f.mu.Lock()
				assertBlobsPreserved(t, f, before)
				published := string(f.blobs[f.root])
				if !strings.Contains(published, otherEntry+"\n") {
					t.Fatal("unrelated complete notebook changed")
				}
				hash, doc := rootDocument(t, f)
				switch mode {
				case "success", "proof-unrelated":
					if err != nil || !changed {
						t.Fatalf("publication: changed=%v err=%v", changed, err)
					}
					if digest(doc) != hash || !bytes.HasPrefix(doc, []byte("4\n0:"+docID+":")) {
						t.Fatal("document not full-byte addressed v4 with exact ID")
					}
					for _, line := range originalLines {
						fields := strings.Split(line, ":")
						if len(fields) == 5 && fields[2] != docID+"/"+pageID+".rm" && !strings.Contains(string(doc), line+"\n") {
							t.Fatalf("lost raw document entry %s", fields[2])
						}
					}
					if !bytes.Equal(f.blobs[digest(native(2))], native(2)) || !strings.Contains(string(doc), digest(native(2))+":0:"+docID+"/"+pageID+".rm:") {
						t.Fatal("wrong target page identity/bytes")
					}
					if mode == "success" && !strings.Contains(published, ":opaque-raw-entry:00:007\n") {
						t.Fatal("raw root entry normalized")
					}
					if mode == "proof-unrelated" && (f.cas != 2 || !strings.Contains(published, digest([]byte("fresh!!"))+":0:opaque-raw-entry:0:7\n") || !strings.Contains(published, ":fresh-entry:0:5\n")) {
						t.Fatal("lost fresh concurrent root entries")
					}
				case "same-page", "same-document":
					if changed || !errors.Is(err, sync15.ErrStalePage) || f.cas != 1 || hash != f.doc.Hash {
						t.Fatalf("stale CAS result %v %v cas=%d", changed, err, f.cas)
					}
					if mode == "same-page" && !strings.Contains(string(doc), digest(native(9))+":0:"+docID+"/"+pageID+".rm:") {
						t.Fatal("overwrote newer page")
					}
					if mode == "same-document" {
						newMetadata := []byte(`{"type":"DocumentType","visibleName":"concurrent"}`)
						if !strings.Contains(string(doc), digest(newMetadata)+":0:"+docID+".metadata:") || !bytes.Equal(f.blobs[digest(newMetadata)], newMetadata) {
							t.Fatal("lost newer metadata reference/bytes")
						}
					}
				case "permanent":
					if changed || !errors.Is(err, sync15.ErrPageAmbiguous) || f.cas != 1 || f.root != f.beforeRoot {
						t.Fatalf("rejection: %v %v cas=%d", changed, err, f.cas)
					}
				case "exhaust":
					if changed || !errors.Is(err, sync15.ErrPageRetryExhausted) || f.cas != 3 || f.root != f.beforeRoot {
						t.Fatalf("exhaustion: %v %v cas=%d", changed, err, f.cas)
					}
				}
				f.mu.Unlock()
				if mode == "success" || mode == "proof-unrelated" {
					// Already-v4 no-op, then a second real v4 update through the same HTTP boundary.
					changed, err = invoke(t, f, hash, digest(native(2)))
					if changed || err != nil {
						t.Fatalf("v4 no-op: %v %v", changed, err)
					}
					if err = os.WriteFile(f.path, native(4), 0600); err != nil {
						t.Fatal(err)
					}
					changed, err = invoke(t, f, hash, digest(native(2)))
					if !changed || err != nil {
						t.Fatalf("v4 second update: %v %v", changed, err)
					}
					f.mu.Lock()
					defer f.mu.Unlock()
					assertBlobsPreserved(t, f, before)
					_, doc = rootDocument(t, f)
					if !strings.Contains(string(doc), digest(native(4))+":0:"+docID+"/"+pageID+".rm:") {
						t.Fatal("second v4 update missing")
					}
				}
			})
		}
	}
}
