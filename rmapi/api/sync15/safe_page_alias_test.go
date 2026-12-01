package sync15_test

import (
	"bytes"
	"fmt"
	"strings"
	"testing"

	"github.com/juruen/rmapi/api/sync15"
)

// A v3 index key commits to child hashes, not entry names. An unrelated, valid
// notebook can therefore already reference the replacement index's key without
// a SHA-256 collision. Failed root publication must not alter that notebook.
func TestSafePageDocumentIndexAliasPreservesUnrelated(t *testing.T) {
	f := newFixture(t)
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
	originalRoot := f.root
	beforeAll := snapshotBlobs(f)
	f.mode = "permanent"
	changed, err := invoke(t, f, f.doc.Hash, f.originalPage)
	f.mu.Lock()
	defer f.mu.Unlock()
	if err == nil || changed || f.root != originalRoot {
		t.Fatalf("expected rejected root publication: changed=%v err=%v", changed, err)
	}
	assertBlobsPreserved(t, f, beforeAll)
	if !bytes.Equal(before, f.blobs[otherHash]) {
		t.Fatalf("unrelated reachable document index %s overwritten before rejected root publication; puts=%d cas=%d", otherHash, f.puts, f.cas)
	}
}
