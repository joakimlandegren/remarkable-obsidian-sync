package sync15_test

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/juruen/rmapi/api"
	"github.com/juruen/rmapi/api/sync15"
	"github.com/juruen/rmapi/config"
	"github.com/juruen/rmapi/encoding/rm"
	"github.com/juruen/rmapi/filetree"
	"github.com/juruen/rmapi/model"
	"github.com/juruen/rmapi/shell"
	"github.com/juruen/rmapi/transport"
)

const docID = "11111111-1111-4111-8111-111111111111"
const pageID = "22222222-2222-4222-8222-222222222222"

func digest(b []byte) string { h := sha256.Sum256(b); return hex.EncodeToString(h[:]) }
func native(n byte) []byte   { return append([]byte(rm.HeaderV6), 1, 0, 0, 0, 0, 1, 1, 254, n) }

type pageAPI interface {
	ReplaceNativePage(string, string, string, string, string) (bool, error)
}
type fixture struct {
	mu           sync.Mutex
	blobs        map[string][]byte
	root         string
	generation   int64
	doc          *sync15.BlobDoc
	entries      []*sync15.Entry
	beforeRoot   string
	puts, cas    int
	mode         string
	server       *httptest.Server
	ctx          *sync15.ApiCtx
	path         string
	originalPage string
	docSchema    string
}

func (f *fixture) store(b []byte) string {
	h := digest(b)
	f.blobs[h] = append([]byte(nil), b...)
	return h
}
func (f *fixture) setRoot() {
	var b strings.Builder
	var total int64
	for _, e := range f.entries {
		total += e.Size
	}
	fmt.Fprintf(&b, "4\n0:.:%d:%d\n", len(f.entries), total)
	for _, e := range f.entries {
		fmt.Fprintf(&b, "%s:%s:%s:%d:%d\n", e.Hash, e.Type, e.DocumentID, e.Subfiles, e.Size)
	}
	f.root = f.store([]byte(b.String()))
}
func (f *fixture) setDoc() {
	f.doc.Rehash()
	r, _ := f.doc.IndexReader()
	b, _ := io.ReadAll(r)
	if f.docSchema == "4" {
		var out strings.Builder
		fmt.Fprintf(&out, "4\n0:%s:%d:%d\n", docID, len(f.doc.Files), f.doc.Size)
		for _, e := range f.doc.Files {
			out.WriteString(e.Line() + "\n")
		}
		b = []byte(out.String())
		f.doc.Hash = digest(b)
	}
	f.blobs[f.doc.Hash] = b
	f.entries[0].Hash = f.doc.Hash
	f.entries[0].Size = f.doc.Size
	f.entries[0].Subfiles = len(f.doc.Files)
	f.setRoot()
}
func newFixture(t *testing.T) *fixture {
	t.Helper()
	f := &fixture{blobs: map[string][]byte{}, generation: 1}
	f.doc = sync15.NewBlobDoc("unchanged", docID, model.DocumentType, "")
	for name, b := range map[string][]byte{docID + ".metadata": []byte(`{"type":"DocumentType","visibleName":"unchanged"}`), docID + ".content": []byte(`{"fileType":"notebook","pages":["` + pageID + `"]}`), docID + "/" + pageID + ".rm": native(1), docID + "/33333333-3333-4333-8333-333333333333.rm": native(3), docID + "/" + pageID + "-metadata.json": []byte(`{"layers":[1]}`)} {
		f.doc.AddFile(&sync15.Entry{Hash: f.store(b), Type: sync15.FileType, DocumentID: name, Size: int64(len(b))})
	}
	f.originalPage = digest(native(1))
	f.entries = []*sync15.Entry{{DocumentID: docID, Type: sync15.FileType}, {DocumentID: "unrelated-root", Hash: f.store([]byte("opaque")), Type: sync15.FileType, Size: 7}}
	f.setDoc()
	f.beforeRoot = f.root
	f.server = httptest.NewServer(http.HandlerFunc(f.serve))
	t.Cleanup(f.server.Close)
	oldB, oldG, oldP := config.BlobUrl, config.RootGet, config.RootPut
	config.BlobUrl = f.server.URL + "/files/"
	config.RootGet = f.server.URL + "/root"
	config.RootPut = f.server.URL + "/root"
	t.Cleanup(func() { config.BlobUrl = oldB; config.RootGet = oldG; config.RootPut = oldP })
	t.Setenv("XDG_CACHE_HOME", t.TempDir())
	// Do not Mirror: the operation must use fresh exact indexes, not a lossy cached tree.
	httpCtx := &transport.HttpClientCtx{Client: f.server.Client(), Tokens: model.AuthTokens{UserToken: "synthetic"}}
	f.ctx = &sync15.ApiCtx{Http: httpCtx}
	f.path = filepath.Join(t.TempDir(), "page.rm")
	if err := os.WriteFile(f.path, native(2), 0600); err != nil {
		t.Fatal(err)
	}
	return f
}
func (f *fixture) serve(w http.ResponseWriter, r *http.Request) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if r.URL.Path == "/root" {
		if r.Method == http.MethodGet && f.mode == "local-snapshot" {
			os.WriteFile(f.path, native(8), 0600)
		}
		if r.Method == http.MethodPut {
			f.cas++
			var q model.BlobRootStorageRequest
			json.NewDecoder(r.Body).Decode(&q)
			switch f.mode {
			case "same-page":
				for _, e := range f.doc.Files {
					if e.DocumentID == docID+"/"+pageID+".rm" {
						e.Hash = f.store(native(9))
					}
				}
				f.setDoc()
				f.generation++
				f.mode = ""
			case "same-document":
				for _, e := range f.doc.Files {
					if e.DocumentID == docID+".metadata" {
						data := []byte(`{"type":"DocumentType","visibleName":"concurrent"}`)
						e.Hash = f.store(data)
						e.Size = int64(len(data))
					}
				}
				f.doc.Size = 0
				for _, e := range f.doc.Files {
					f.doc.Size += e.Size
				}
				f.setDoc()
				f.generation++
				f.mode = ""
			case "proof-unrelated":
				f.entries[2].Hash = f.store([]byte("fresh!!"))
				f.entries = append(f.entries, &sync15.Entry{DocumentID: "fresh-entry", Hash: f.store([]byte("fresh")), Type: sync15.FileType, Size: 5})
				f.setRoot()
				f.generation++
				f.mode = ""
			case "unrelated":
				f.entries[1].Hash = f.store([]byte("changed"))
				f.setRoot()
				f.generation++
				f.mode = ""
			case "generation":
				f.generation++
				f.mode = ""
			case "exhaust":
				f.generation++
			case "permanent":
				http.Error(w, "fail", 500)
				return
			}
			if q.Generation != f.generation {
				w.WriteHeader(412)
				return
			}
			f.root = q.Hash
			f.generation++
			if f.mode == "ambiguous" {
				w.Write([]byte("invalid acknowledgement"))
				return
			}
			if f.mode == "timeout" {
				time.Sleep(60 * time.Millisecond)
			}
		}
		if f.mode == "readback" && f.cas > 0 {
			http.Error(w, "readback failed", 500)
			return
		}
		json.NewEncoder(w).Encode(model.BlobRootStorageResponse{Hash: f.root, Generation: f.generation, Schema: 4})
		return
	}
	h := strings.TrimPrefix(r.URL.Path, "/files/")
	if r.Method == http.MethodPut {
		f.puts++
		if f.mode == "upload" || (f.mode == "doc-upload" && r.Header.Get("rm-filename") == docID+".docSchema") || (f.mode == "root-upload" && r.Header.Get("rm-filename") == "root.docSchema") {
			http.Error(w, "fail", 500)
			return
		}
		b, _ := io.ReadAll(r.Body)
		// v3 document indexes use the rmapi hash-of-sorted-child-hashes algorithm.
		if r.Header.Get("rm-filename") == docID+".docSchema" && bytes.HasPrefix(b, []byte("3\n")) {
			// Retain legacy overwrite-capable storage, not a create-only backend.
		} else if digest(b) != h {
			http.Error(w, "hash mismatch", 400)
			return
		}
		f.blobs[h] = b
		w.WriteHeader(200)
		return
	}
	b, ok := f.blobs[h]
	if !ok {
		http.NotFound(w, r)
		return
	}
	w.Write(b)
}
func invoke(t *testing.T, f *fixture, docHash, pageHash string) (bool, error) {
	t.Helper()
	a, ok := any(f.ctx).(pageAPI)
	if !ok {
		t.Fatal("missing guarded native-page API")
	}
	return a.ReplaceNativePage(docID, pageID, docHash, pageHash, f.path)
}
func TestSafePagePublication(t *testing.T) {
	f := newFixture(t)
	original := f.doc.Hash
	changed, err := invoke(t, f, original, f.originalPage)
	if err != nil || !changed {
		t.Fatalf("changed=%v err=%v", changed, err)
	}
	f.mu.Lock()
	published := string(f.blobs[f.root])
	f.mu.Unlock()
	if !strings.Contains(published, f.entries[1].Hash+":0:unrelated-root:0:7") {
		t.Fatal("lost unrelated root")
	}
	// Read the published doc, checking every unrelated entry and exact target bytes.
	lines := strings.Split(published, "\n")
	fields := strings.Split(lines[2], ":")
	docBytes := string(f.blobs[fields[0]])
	for _, e := range f.doc.Files {
		if e.DocumentID != docID+"/"+pageID+".rm" && !strings.Contains(docBytes, e.Line()) {
			t.Fatalf("lost %s", e.DocumentID)
		}
	}
	if !strings.Contains(docBytes, digest(native(2))+":0:"+docID+"/"+pageID+".rm") {
		t.Fatal("wrong target")
	}
	// The original precondition must safely conflict on a completed retry.
	if _, err = invoke(t, f, original, f.originalPage); err == nil || !strings.Contains(err.Error(), "stale") {
		t.Fatalf("retry: %v", err)
	}
	if f.cas != 1 {
		t.Fatalf("duplicate mutation %d", f.cas)
	}
	changed, err = invoke(t, f, fields[0], digest(native(2)))
	if err != nil || changed || f.cas != 1 {
		t.Fatalf("no-op: %v %v", changed, err)
	}
}
func TestSafePageCAS(t *testing.T) {
	for _, mode := range []string{"same-page", "same-document", "unrelated", "generation", "exhaust", "permanent", "upload", "doc-upload", "root-upload", "ambiguous", "timeout", "readback"} {
		t.Run(mode, func(t *testing.T) {
			f := newFixture(t)
			f.mode = mode
			if mode == "timeout" {
				f.ctx.Http.Client.Timeout = 10 * time.Millisecond
			}
			changed, err := invoke(t, f, f.doc.Hash, f.originalPage)
			f.mu.Lock()
			defer f.mu.Unlock()
			if mode == "unrelated" || mode == "generation" {
				if err != nil || !changed || f.cas != 2 {
					t.Fatalf("%s: %v %v cas=%d", mode, changed, err, f.cas)
				}
				if !strings.Contains(string(f.blobs[f.root]), f.entries[1].Hash) {
					t.Fatal("lost concurrent root")
				}
				return
			}
			if err == nil || changed {
				t.Fatalf("false success: %v %v", changed, err)
			}
			if (mode == "same-page" || mode == "same-document") && (!strings.Contains(err.Error(), "stale") || f.cas != 1) {
				t.Fatalf("stale retry: %v cas=%d", err, f.cas)
			}
			if mode == "exhaust" && f.cas != 3 {
				t.Fatalf("unbounded/exhausted %d", f.cas)
			}
			if mode == "ambiguous" || mode == "timeout" || mode == "readback" {
				if !strings.Contains(err.Error(), "ambiguous") {
					t.Fatalf("missing ambiguity: %v", err)
				}
			} else if mode != "same-page" && mode != "same-document" && f.root != f.beforeRoot {
				t.Fatal("rejected publication changed root")
			}
		})
	}
}
func TestSafePageValidation(t *testing.T) {
	for _, mode := range []string{"id", "hash", "missing-file", "directory", "symlink", "header", "truncated", "stale-page", "stale-document", "missing-page", "duplicate-page", "duplicate-document", "not-document", "not-notebook", "corrupt-blob", "root-count", "bad-root-hash", "bad-doc-hash", "wrong-doc-schema", "uppercase-hash", "trailing-hash"} {
		t.Run(mode, func(t *testing.T) {
			f := newFixture(t)
			d, p, dh, ph := docID, pageID, f.doc.Hash, f.originalPage
			switch mode {
			case "uppercase-hash":
				ph = strings.ToUpper(ph)
			case "trailing-hash":
				ph += " "
			case "root-count":
				raw := f.blobs[f.root]
				raw = bytes.Replace(raw, []byte("0:.:2:"), []byte("0:.:3:"), 1)
				f.root = f.store(raw)
			case "bad-root-hash":
				f.blobs[f.root] = []byte("corrupt")
			case "bad-doc-hash":
				f.blobs[dh] = []byte("3\n")
			case "wrong-doc-schema":
				f.blobs[dh] = bytes.Replace(f.blobs[dh], []byte("3\n"), []byte("4\n"), 1)
			case "id":
				d = strings.ToUpper(docID) + " "
			case "hash":
				ph = "xyz"
			case "missing-file":
				f.path += "absent"
			case "directory":
				f.path = t.TempDir()
			case "symlink":
				link := f.path + ".link"
				os.Symlink(f.path, link)
				f.path = link
			case "header":
				os.WriteFile(f.path, []byte(rm.HeaderV5), 0600)
			case "truncated":
				os.WriteFile(f.path, append([]byte(rm.HeaderV6), 1), 0600)
			case "stale-page":
				ph = digest([]byte("other"))
			case "stale-document":
				dh = digest([]byte("other"))
			case "missing-page":
				p = "44444444-4444-4444-8444-444444444444"
			case "duplicate-page":
				f.doc.Files = append(f.doc.Files, f.doc.Files[0])
				f.setDoc()
				dh = f.doc.Hash
			case "duplicate-document":
				f.entries = append(f.entries, f.entries[0])
				f.setRoot()
			case "not-document", "not-notebook":
				for _, e := range f.doc.Files {
					if strings.HasSuffix(e.DocumentID, ".metadata") && mode == "not-document" {
						b := []byte(`{"type":"CollectionType"}`)
						e.Hash = f.store(b)
						e.Size = int64(len(b))
					}
					if strings.HasSuffix(e.DocumentID, ".content") && mode == "not-notebook" {
						b := []byte(`{"fileType":"pdf"}`)
						e.Hash = f.store(b)
						e.Size = int64(len(b))
					}
				}
				f.setDoc()
				dh = f.doc.Hash
			case "corrupt-blob":
				f.blobs[f.originalPage] = native(7)
			}
			originalRoot := f.root
			a, ok := any(f.ctx).(pageAPI)
			if !ok {
				t.Fatal("missing guarded native-page API")
			}
			_, err := a.ReplaceNativePage(d, p, dh, ph, f.path)
			if err == nil || f.puts != 0 || f.cas != 0 || f.root != originalRoot {
				t.Fatalf("validation err=%v puts=%d cas=%d", err, f.puts, f.cas)
			}
		})
	}
}

type cliAPI struct{ *sync15.ApiCtx }

func (cliAPI) Filetree() *filetree.FileTreeCtx { tree := filetree.CreateFileTreeCtx(); return &tree }
func TestSafePageCLI(t *testing.T) {
	f := newFixture(t)
	// RunShell's ordinary setup requires a file tree; use a wrapper with only that seam replaced.
	wrapped := cliAPI{ApiCtx: f.ctx}
	err := shell.RunShell(wrapped, &api.UserInfo{}, []string{"update-page", "--document=" + docID, "--page=" + pageID, "--expect-document=" + f.doc.Hash, "--expect-page=" + f.originalPage, f.path}, false)
	if err != nil || f.cas != 1 {
		t.Fatalf("CLI did not publish: %v cas=%d", err, f.cas)
	}
}
