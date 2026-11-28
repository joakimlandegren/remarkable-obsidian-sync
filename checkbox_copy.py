"""Explicit offline archive-copy workflow; never cloud sync or import acknowledgement."""
import base64
from copy import copy
import fcntl
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import tempfile
from uuid import UUID, uuid5
import zipfile
from bound_tasks import task_lines
from native_checkbox_binding import bind, reconcile, task_positions, active_native_inventory
from native_checkbox_mapping import Refused, canonical, detect, digest, project, unique_object
from source_native_tick import splice, capability

LIMIT = 128 * 1024 * 1024


def capture(path):
    path = Path(path)
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode):
        raise Refused('regular non-symlink input required')
    with path.open('rb') as stream:
        if not os.path.samestat(before, os.fstat(stream.fileno())):
            raise Refused('input changed while opening')
        data = stream.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise Refused('input exceeds 128 MiB')
    return data


def load_archive(raw, page_id):
    from native_checkbox_mapping import literal_uuid
    literal_uuid(page_id)
    try:
        archive = zipfile.ZipFile(io.BytesIO(raw))
        infos = archive.infolist()
        names = [v.filename for v in infos]
        if len(names) != len(set(names)) or sum(v.file_size for v in infos) > LIMIT:
            raise Refused('duplicate members or oversized archive')
        for v in infos:
            p = PurePosixPath(v.filename)
            if p.is_absolute() or '..' in p.parts or '\\' in v.filename or stat.S_ISLNK(v.external_attr >> 16) or v.flag_bits & 1:
                raise Refused('unsafe archive member')
        contents = [n for n in names if n.endswith('.content')]
        if len(contents) != 1 or '/' in contents[0]:
            raise Refused('one exact native document required')
        document = contents[0][:-8]
        literal_uuid(document)
        metadata = json.loads(archive.read(document+'.metadata'), object_pairs_hook=unique_object)
        if metadata.get('type') != 'DocumentType' or metadata.get('deleted', False) is not False:
            raise Refused('not an active document')
        member = document+'/'+page_id+'.rm'
        source = dict(document_id=document, page_id=page_id, content=archive.read(contents[0]), page=archive.read(member))
        content = json.loads(source['content'], object_pairs_hook=unique_object)
        entries = content['cPages']['pages']
        entry, = [p for p in entries if p['id'] == page_id]
        if 'deleted' in entry and entry['deleted'] != {'value': False}:
            raise Refused('deleted/unsupported page status')
        detect(**source)
        return archive, source, member
    except Refused:
        raise
    except (ValueError, KeyError, OSError, zipfile.BadZipFile) as error:
        raise Refused('unsupported native archive') from error


def unpack_source(value):
    return {k:base64.b64decode(v, validate=True) if k in ('page', 'content') else v for k,v in value.items()}


def pack_source(source):
    return {k:base64.b64encode(v).decode() if isinstance(v, bytes) else v for k,v in source.items()}


def validate_additions(before, after):
    """Existing raw geometry/history cannot be removed or changed; only additions."""
    if (before['document_id'], before['page_id']) != (after['document_id'], after['page_id']):
        raise Refused('binding belongs to a different source')
    old, history, layer, authors, opaque = project(before['page'])
    new, new_history, new_layer, new_authors, new_opaque = project(after['page'])
    fresh = {s['id']:s for s in new}
    if history != new_history or layer != new_layer or opaque != new_opaque or any(new_authors.get(k) != v for k,v in authors.items()) or any(fresh.get(s['id']) != s for s in old):
        raise Refused('source changed existing geometry/history; not a strict addition')
    old_report, new_report = detect(**before), detect(**after)
    current = {c['anchor']:c for c in new_report['candidates']}
    for c in old_report['candidates']:
        other = current.get(c['anchor'])
        if other is None or other['state'] == 'unknown' or c['outline'] != other['outline'] or c['bounds'] != other['bounds'] or c['state'] == 'checked' and other['state'] != 'checked':
            raise Refused('known native checkbox removed/redrawn/ambiguous')


def prepare(raw, note_raw, page_id, binding_raw=None, selections=()):
    archive, source, member = load_archive(raw, page_id)
    note = note_raw.decode('utf-8')
    report = detect(**source)
    if any(c['state']=='unknown' for c in report['candidates']):raise Refused('ambiguous native geometry')
    records = []
    if binding_raw:
        state = json.loads(binding_raw, object_pairs_hook=unique_object)
        if set(state) != {'version','source','records','adoption'} or state['version'] != 1:
            raise Refused('unsupported binding schema')
        validate_additions(unpack_source(state['source']), source)
        records = state['records']
        # Resume an interrupted adoption without inventing a baseline.
        if digest(note_raw) == state['adoption']['before']:
            note = base64.b64decode(state['adoption']['after'], validate=True).decode('utf-8')
        reconcile(note, source, records, report['revision'])
        active_native_inventory(note, records)
    if selections:
        existing = {r['anchor'] for r in records}
        if any(s['anchor'] in existing for s in selections):
            raise Refused('anchor already bound; retain original binding')
        note, added = bind(note, source, selections, report['revision'], digest(note.encode()))
        records += added
    if records:
        for record in records:
            capability(source, record['anchor'], allow_reviewed_metadata=True)
        active_native_inventory(note, records)
        reconcile(note, source, records, report['revision'])
    confirmation = digest(canonical({'archive':digest(raw),'note':digest(note_raw),'binding':digest(binding_raw or b''),'page':page_id,'selections':selections}))
    return archive, source, member, report, note, records, confirmation


def selection(value):
    try:
        row, anchor = value.split(':')
        if not re.fullmatch('[0-9a-f]{64}', anchor) or not row.isdecimal():
            raise ValueError()
        return {'row':int(row), 'anchor':anchor}
    except ValueError as error:
        raise Refused('binding must be exact ROW:ANCHOR from preview') from error


def create(path, data):
    with Path(path).open('xb') as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def run(args):
    if not all((args.archive, args.note, args.page_id)):
        raise Refused('--archive, --note and --page-id are required')
    raw, note_raw = capture(args.archive), capture(args.note)
    binding = Path(args.binding) if args.binding else None
    binding_raw = capture(binding) if binding and binding.exists() else None
    selections = [selection(v) for v in args.bind]
    archive, source, member, report, note, records, confirmation = prepare(raw, note_raw, args.page_id, binding_raw, selections)
    if args.checkbox_copy == 'preview':
        return {'mode':'exported-copy-only','confirmation':confirmation,'archive_sha256':digest(raw),'note_sha256':digest(note_raw),'document_id':source['document_id'],'page_id':source['page_id'],'candidates':report['candidates'],'rows':[{'row':i+1,'text':line.rstrip('\r\n')} for i,(_,line,m) in enumerate(task_lines(note)) if m], 'bound':len(records)}
    if not args.exclusive_copy or args.confirm != confirmation:
        raise Refused('fresh --confirm hash and --exclusive-copy required; close all editors')
    if binding is None or not records:
        raise Refused('explicit binding required; preview and select exact rows/anchors')
    # Advisory lock coordinates this CLI only, not Obsidian or iCloud. These modes
    # are deliberately restricted to exclusively owned copied files.
    with Path(args.note).open('rb') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        def fresh():
            if capture(args.archive) != raw or capture(args.note) != note_raw or (capture(binding) if binding.exists() else None) != binding_raw:
                raise Refused('concurrent source/note/binding edit')
        fresh()
        if args.checkbox_copy == 'adopt':
            if not selections and not binding_raw:
                raise Refused('adoption needs explicit row/anchor selections')
            state = {'version':1,'source':pack_source(source),'records':records,'adoption':{'before':digest(note_raw),'after':base64.b64encode(note.encode()).decode()}}
            data = canonical(state)
            # One durable manifest precedes marker insertion. Restart can recover
            # before/after note states; neither existing history nor text is reset.
            if binding_raw is not None and not selections:
                data = binding_raw
            if binding_raw is None:
                create(binding, data)
            elif data != binding_raw:
                fd, pending = tempfile.mkstemp(prefix='.binding-',dir=binding.parent)
                try:
                    with os.fdopen(fd,'wb') as out:
                        out.write(data); out.flush(); os.fsync(out.fileno())
                    fresh()
                    os.replace(pending,binding)
                finally:
                    if os.path.exists(pending): os.unlink(pending)
            if capture(args.archive) != raw or capture(args.note) != note_raw:
                raise Refused('input changed; manifest retained for recovery')
            if note.encode() != note_raw:
                fd, temp = tempfile.mkstemp(prefix='.checkbox-', dir=Path(args.note).parent)
                try:
                    with os.fdopen(fd,'wb') as out:
                        out.write(note.encode()); out.flush(); os.fsync(out.fileno())
                    if capture(args.note) != note_raw: raise Refused('note changed before adoption')
                    os.replace(temp,args.note)
                finally:
                    if os.path.exists(temp): os.unlink(temp)
            return {'adopted':len(records),'binding':str(binding),'note_sha256':digest(note.encode()),'cloud_updated':False}
        if selections:
            raise Refused('adopt additions before apply')
        if not binding_raw or not args.output:
            raise Refused('apply requires durable --binding and distinct --output directory')
        page = source['page']
        positions = task_positions(note, [r['marker'] for r in records])
        for record in records:
            if positions[record['marker']][1]:
                current = dict(source, page=page)
                latest = detect(**current)
                candidate, = [c for c in latest['candidates'] if c['anchor'] == record['anchor']]
                if candidate['state'] == 'empty':
                    capability(current, record['anchor'], allow_reviewed_metadata=True)
                    actor = uuid5(UUID(source['document_id']), digest(raw)+record['anchor'])
                    authors = project(page)[3]
                    index = next((v for v in range(1,256) if v not in authors), None)
                    if index is None: raise Refused('native author slots exhausted')
                    page = splice(current, record['anchor'], str(actor), index, allow_reviewed_metadata=True)
        reconciled = reconcile(note, dict(source,page=page), records, detect(**dict(source,page=page))['revision'])
        out = io.BytesIO()
        with zipfile.ZipFile(out,'w') as result:
            result.comment = archive.comment
            for info in archive.infolist():
                result.writestr(copy(info), page if info.filename == member else archive.read(info))
        result_raw = out.getvalue()
        # Separate reader verifies complete archive closure, not only target hash.
        checked, checked_source, _ = load_archive(result_raw, args.page_id)
        if checked_source['page'] != page or checked.namelist() != archive.namelist() or checked.comment != archive.comment:
            raise Refused('archive readback failed')
        for name in archive.namelist():
            if name != member and checked.read(name) != archive.read(name): raise Refused('unrelated archive bytes changed')
        receipt = canonical({'mode':'import-as-distinct-copy','input_sha256':digest(raw),'binding_sha256':digest(binding_raw),'note_sha256':digest(note_raw),'output_sha256':digest(result_raw),'page_sha256':digest(page),'original_updated':False,'import_acknowledged':False})
        files = {'notebook.rmdoc':result_raw,'note.md':reconciled.encode(),'receipt.json':receipt}
        target = Path(args.output)
        fresh()
        if target.exists():
            if target.is_symlink() or not target.is_dir() or not (target/'receipt.json').is_file() or capture(target/'receipt.json')!=receipt or not set(p.name for p in target.iterdir())<=set(files) or any(capture(target/n)!=v for n,v in files.items() if (target/n).exists()):
                raise Refused('output occupied/changed; never overwrite')
            complete=set(p.name for p in target.iterdir())==set(files)
        else:
            target.mkdir(mode=0o700)  # Exclusive creation; never replace another directory.
            create(target/'receipt.json',receipt)
            complete=False
        for name,data in files.items():
            if not (target/name).exists():create(target/name,data)
        if any(capture(target/n)!=v for n,v in files.items()):raise Refused('output readback failed')
        return {'output':str(target),'status':'verified_noop' if complete else 'created','original_updated':False}
