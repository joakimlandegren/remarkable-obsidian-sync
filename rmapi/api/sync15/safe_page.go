package sync15

import (
	"bytes"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"os"
	"regexp"
	"sort"
	"strconv"
	"strings"

	"github.com/juruen/rmapi/archive"
	"github.com/juruen/rmapi/config"
	"github.com/juruen/rmapi/encoding/rm"
	"github.com/juruen/rmapi/model"
	"github.com/juruen/rmapi/transport"
)

var ErrStalePage = errors.New("stale native-page snapshot")
var ErrPageRetryExhausted = errors.New("native-page root conflict retry exhausted")
var ErrPageAmbiguous = errors.New("ambiguous native-page publication; read back before retrying")
var pageIDToken = regexp.MustCompile(`^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$`)
var pageHashToken = regexp.MustCompile(`^[0-9a-f]{64}$`)

const pageLimit = 64 << 20
const pageAttempts = 3

func pageDigest(b []byte) string { h := sha256.Sum256(b); return hex.EncodeToString(h[:]) }

// validatePageEnvelope checks framing only, not CRDT/scene compatibility.
func validatePageEnvelope(b []byte) error {
	if !bytes.HasPrefix(b, []byte(rm.HeaderV6)) {
		return errors.New("requires native v6 envelope")
	}
	for offset := len(rm.HeaderV6); offset < len(b); {
		if len(b)-offset < 8 {
			return errors.New("truncated v6 block header")
		}
		n := uint64(binary.LittleEndian.Uint32(b[offset:]))
		// Native PageInfo and SceneInfo encode exactly minimum=0,current=1.
		knownZero := (b[offset+7] == 0x0a || b[offset+7] == 0x0d) && b[offset+5] == 0 && b[offset+6] == 1
		if b[offset+4] != 0 || (b[offset+5] == 0 && !knownZero) || b[offset+5] > b[offset+6] {
			return errors.New("unsupported v6 block version envelope")
		}
		if n > uint64(len(b)-offset-8) {
			return errors.New("truncated v6 block body")
		}
		offset += 8 + int(n)
	}
	return nil
}

func capturePage(path string) ([]byte, error) {
	before, err := os.Lstat(path)
	if err != nil {
		return nil, err
	}
	if !before.Mode().IsRegular() {
		return nil, errors.New("source must be a regular non-symlink file")
	}
	f, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	info, err := f.Stat()
	if err != nil {
		return nil, err
	}
	if !info.Mode().IsRegular() || !os.SameFile(before, info) {
		return nil, errors.New("source changed while opening")
	}
	b, err := io.ReadAll(io.LimitReader(f, pageLimit+1))
	if err != nil {
		return nil, err
	}
	if len(b) > pageLimit {
		return nil, errors.New("page exceeds 64 MiB limit")
	}
	if err = validatePageEnvelope(b); err != nil {
		return nil, err
	}
	return b, nil
}

// offlinePageStorage deliberately leaves real notebook writes disabled in this candidate.
// Reuse the configured transport, but refuse non-loopback endpoints and redirects.
func (ctx *ApiCtx) offlinePageStorage() (*BlobStorage, error) {
	origin := ""
	for _, s := range []string{config.RootGet, config.RootPut, config.BlobUrl} {
		u, err := url.Parse(s)
		if err != nil {
			return nil, err
		}
		ip := net.ParseIP(u.Hostname())
		if u.Scheme != "http" || ip == nil || !ip.IsLoopback() || u.User != nil || u.RawQuery != "" || u.Fragment != "" {
			return nil, errors.New("native-page writes disabled outside synthetic loopback transport")
		}
		if origin != "" && origin != u.Host {
			return nil, errors.New("native-page endpoints must share loopback origin")
		}
		origin = u.Host
	}
	if ctx.Http == nil || ctx.Http.Client == nil {
		return nil, errors.New("missing transport")
	}
	client := *ctx.Http.Client
	client.CheckRedirect = func(*http.Request, []*http.Request) error { return errors.New("native-page redirects disabled") }
	httpCtx := *ctx.Http
	httpCtx.Client = &client
	return NewBlobStorage(&httpCtx), nil
}

type pageIndex struct {
	entries  []*Entry
	lines    []string
	schema   string
	identity string
}

// Do not use Mirror here: its maps discard duplicate IDs and its unchanged-hash
// fast path can retain an obsolete generation. Read exact fresh indexes on every attempt.
func readPageIndex(b []byte, schema, identity string) (pageIndex, error) {
	bad := errors.New("unsupported or ambiguous native-page index")
	if len(b) == 0 || b[len(b)-1] != '\n' {
		return pageIndex{}, bad
	}
	lines := strings.Split(string(b[:len(b)-1]), "\n")
	if len(lines) == 0 || lines[0] != schema {
		return pageIndex{}, bad
	}
	start := 1
	count := -1
	var total int64
	if schema == SchemaVersionV4 {
		if len(lines) < 2 {
			return pageIndex{}, bad
		}
		fields := strings.Split(lines[1], ":")
		if len(fields) != 4 || fields[0] != "0" || fields[1] != identity {
			return pageIndex{}, bad
		}
		var err error
		count, err = strconv.Atoi(fields[2])
		if err != nil || count < 0 {
			return pageIndex{}, bad
		}
		total, err = strconv.ParseInt(fields[3], 10, 64)
		if err != nil || total < 0 {
			return pageIndex{}, bad
		}
		start = 2
	}
	index := pageIndex{schema: schema, identity: identity}
	seen := map[string]bool{}
	var size int64
	for _, line := range lines[start:] {
		e, err := parseEntry(line)
		if err != nil || !pageHashToken.MatchString(e.Hash) || e.DocumentID == "" || e.Size < 0 || e.Subfiles < 0 || seen[e.DocumentID] {
			return pageIndex{}, bad
		}
		if (schema == SchemaVersionV3 && (e.Type != FileType || e.Subfiles != 0)) || (schema == SchemaVersionV4 && (e.Type != FileType || (identity != "." && e.Subfiles != 0))) {
			return pageIndex{}, bad
		}
		seen[e.DocumentID] = true
		index.entries = append(index.entries, e)
		index.lines = append(index.lines, line)
		if e.Size > int64(^uint64(0)>>1)-size {
			return pageIndex{}, bad
		}
		size += e.Size
	}
	if count >= 0 && (len(index.entries) != count || size != total) {
		return pageIndex{}, bad
	}
	return index, nil
}
func (p pageIndex) bytes() []byte {
	var b strings.Builder
	b.WriteString(p.schema + "\n")
	if p.schema == SchemaVersionV4 {
		var total int64
		for _, e := range p.entries {
			total += e.Size
		}
		fmt.Fprintf(&b, "0:%s:%d:%d\n", p.identity, len(p.entries), total)
	}
	for _, line := range p.lines {
		b.WriteString(line + "\n")
	}
	return []byte(b.String())
}
func (p pageIndex) find(id string) (int, error) {
	for i, e := range p.entries {
		if e.DocumentID == id {
			return i, nil
		}
	}
	return -1, fmt.Errorf("exact target %s absent", id)
}
func readPageBlob(b *BlobStorage, hash, name string) ([]byte, error) {
	r, err := b.GetReader(hash, name)
	if err != nil {
		return nil, err
	}
	defer r.Close()
	data, err := io.ReadAll(io.LimitReader(r, pageLimit+1))
	if err != nil {
		return nil, err
	}
	if len(data) > pageLimit {
		return nil, errors.New("blob exceeds native-page limit")
	}
	return data, nil
}
func checkedPageBlob(b *BlobStorage, e *Entry) ([]byte, error) {
	data, err := readPageBlob(b, e.Hash, e.DocumentID)
	if err != nil {
		return nil, err
	}
	if pageDigest(data) != e.Hash || int64(len(data)) != e.Size {
		return nil, errors.New("native-page blob integrity mismatch")
	}
	return data, nil
}

type pageSnapshot struct {
	root, doc      pageIndex
	document, page int
	generation     int64
}

func loadPageSnapshot(b *BlobStorage, docID, pageID, expectedDoc, expectedPage string) (pageSnapshot, error) {
	var s pageSnapshot
	rootHash, gen, err := b.GetRootIndex()
	if err != nil {
		return s, err
	}
	if !pageHashToken.MatchString(rootHash) || gen < 0 {
		return s, errors.New("invalid remote root")
	}
	data, err := readPageBlob(b, rootHash, "root.docSchema")
	if err != nil {
		return s, err
	}
	if pageDigest(data) != rootHash {
		return s, errors.New("root integrity mismatch")
	}
	s.root, err = readPageIndex(data, SchemaVersionV4, ".")
	if err != nil {
		return s, err
	}
	s.document, err = s.root.find(docID)
	if err != nil {
		return s, err
	}
	entry := s.root.entries[s.document]
	if entry.Hash != expectedDoc {
		return s, ErrStalePage
	}
	data, err = readPageBlob(b, entry.Hash, docID+".docSchema")
	if err != nil {
		return s, err
	}
	schema := SchemaVersionV3
	if bytes.HasPrefix(data, []byte("4\n")) {
		schema = SchemaVersionV4
	}
	s.doc, err = readPageIndex(data, schema, docID)
	if err != nil {
		return s, err
	}
	copyEntries := append([]*Entry(nil), s.doc.entries...)
	hash := pageDigest(data)
	if schema == SchemaVersionV3 {
		hash, err = HashEntries(copyEntries)
	}
	if err != nil || hash != entry.Hash || entry.Subfiles != len(s.doc.entries) {
		return s, errors.New("document integrity mismatch")
	}
	var size int64
	for _, e := range s.doc.entries {
		if e.Size > int64(^uint64(0)>>1)-size {
			return s, errors.New("document size overflow")
		}
		size += e.Size
	}
	if size != entry.Size {
		return s, errors.New("document size mismatch")
	}
	mi, err := s.doc.find(docID + ".metadata")
	if err != nil {
		return s, err
	}
	data, err = checkedPageBlob(b, s.doc.entries[mi])
	if err != nil {
		return s, err
	}
	var metadata archive.MetadataFile
	if json.Unmarshal(data, &metadata) != nil || metadata.CollectionType != model.DocumentType || metadata.Deleted {
		return s, errors.New("target is not an existing document")
	}
	ci, err := s.doc.find(docID + ".content")
	if err != nil {
		return s, err
	}
	data, err = checkedPageBlob(b, s.doc.entries[ci])
	if err != nil {
		return s, err
	}
	var content struct {
		FileType string `json:"fileType"`
	}
	if json.Unmarshal(data, &content) != nil || content.FileType != "notebook" {
		return s, errors.New("target is not a native notebook")
	}
	s.page, err = s.doc.find(docID + "/" + pageID + ".rm")
	if err != nil {
		return s, err
	}
	page := s.doc.entries[s.page]
	if page.Hash != expectedPage {
		return s, ErrStalePage
	}
	data, err = checkedPageBlob(b, page)
	if err != nil {
		return s, err
	}
	if err = validatePageEnvelope(data); err != nil {
		return s, err
	}
	s.generation = gen
	return s, nil
}

// ReplaceNativePage replaces one exact existing page, conditional on both original
// hashes on every CAS attempt. It does not use or mutate the legacy mirror/cache.
// changed=false,nil is a verified no-op. Publication uncertainty is never success.
func (ctx *ApiCtx) ReplaceNativePage(docID, pageID, expectedDoc, expectedPage, path string) (changed bool, err error) {
	if !pageIDToken.MatchString(docID) || !pageIDToken.MatchString(pageID) || !pageHashToken.MatchString(expectedDoc) || !pageHashToken.MatchString(expectedPage) {
		return false, errors.New("requires literal lowercase UUID IDs and 64-hex SHA-256 hashes")
	}
	data, err := capturePage(path)
	if err != nil {
		return false, err
	}
	hash := pageDigest(data)
	b, err := ctx.offlinePageStorage()
	if err != nil {
		return false, err
	}
	for attempt := 0; attempt < pageAttempts; attempt++ {
		s, err := loadPageSnapshot(b, docID, pageID, expectedDoc, expectedPage)
		if err != nil {
			return false, err
		}
		if hash == expectedPage {
			return false, nil
		}
		page := s.doc.entries[s.page]
		oldSize := page.Size
		page.Hash = hash
		page.Size = int64(len(data))
		s.doc.lines[s.page] = page.Line()
		// ponytail: only this loopback experiment writes v4 documents; legacy writers stay unchanged.
		s.doc.schema = SchemaVersionV4
		s.doc.identity = docID
		// Keep untouched records byte-for-byte while sorting by their literal IDs.
		sort.SliceStable(s.doc.lines, func(i, j int) bool {
			return strings.Split(s.doc.lines[i], ":")[2] < strings.Split(s.doc.lines[j], ":")[2]
		})
		docBytes := s.doc.bytes()
		docHash := pageDigest(docBytes)
		document := s.root.entries[s.document]
		document.Hash = docHash
		delta := page.Size - oldSize
		var total int64
		for _, e := range s.root.entries {
			total += e.Size
		}
		if delta > 0 && total > int64(^uint64(0)>>1)-delta {
			return false, errors.New("updated root size overflow")
		}
		document.Size += delta
		s.root.lines[s.document] = fmt.Sprintf("%s:%s:%s:%d:%d", document.Hash, document.Type, document.DocumentID, document.Subfiles, document.Size)
		rootBytes := s.root.bytes()
		rootHash := pageDigest(rootBytes)
		for _, blob := range []struct {
			hash, name string
			data       []byte
		}{{hash, page.DocumentID, data}, {docHash, docID + ".docSchema", docBytes}, {rootHash, "root.docSchema", rootBytes}} {
			if err = b.UploadBlob(blob.hash, blob.name, bytes.NewReader(blob.data)); err != nil {
				return false, err
			}
		}
		_, err = b.WriteRootIndex(rootHash, s.generation, false)
		if errors.Is(err, transport.ErrWrongGeneration) {
			continue
		}
		if err != nil {
			return false, fmt.Errorf("%w: %v", ErrPageAmbiguous, err)
		}
		// Readback must establish this exact resulting target in a current root.
		if _, err = loadPageSnapshot(b, docID, pageID, docHash, hash); err != nil {
			return false, fmt.Errorf("%w: %v", ErrPageAmbiguous, err)
		}
		return true, nil
	}
	return false, ErrPageRetryExhausted
}
