"""Caller-owned copied-note history. No implicit first import or live IO.

An exclusive NEW workspace is the explicit first-import bootstrap. Its directory
must never be reused/recreated as recovery. Cooperating writers use its lock;
uncooperative editors cannot be atomically excluded by portable file APIs.
"""
import fcntl
import json
import os
import stat
import tempfile
from contextlib import contextmanager
from pathlib import Path
from uuid import UUID,uuid4
from native_checkbox_mapping import detect,digest,canonical,Refused
from native_checkbox_binding import note_document,reconcile,active_native_inventory
from native_task_import import import_note
ROOT=Path(__file__).resolve().parent.parent


def local(work):
    work=Path(work)
    if work.is_symlink() or not work.resolve().is_relative_to(ROOT):raise Refused('outside isolated workspace')
    return work.resolve()


def sync_dir(path):
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY)
    try:os.fsync(fd)
    finally:os.close(fd)


def replace(path,data):
    path=Path(path)
    directory=path.parent.lstat()
    if not stat.S_ISDIR(directory.st_mode) or directory.st_uid!=os.getuid() or directory.st_mode & 0o022:raise Refused('replacement requires owned non-writable directory')
    if path.is_symlink():raise Refused('symlink target')
    if path.exists():
        target=path.lstat()
        if not stat.S_ISREG(target.st_mode) or target.st_uid!=os.getuid() or target.st_nlink!=1:raise Refused('nonregular/aliased replacement target')
    # Old predictable temporaries are obstructions, never trusted or truncated.
    legacy=path.with_name(path.name+'.pending')
    if os.path.lexists(legacy):raise FileExistsError('existing temporary obstruction',str(legacy))
    fd,name=tempfile.mkstemp(prefix=path.name+'.pending-',dir=path.parent)
    temporary=Path(name)
    # mkstemp uses O_EXCL and mode0600; validate the held descriptor, not a link.
    with os.fdopen(fd,'wb') as stream:
        owned=os.fstat(stream.fileno())
        if not stat.S_ISREG(owned.st_mode) or owned.st_uid!=os.getuid() or owned.st_nlink!=1:raise Refused('invalid exclusive temporary')
        stream.write(data);stream.flush();os.fsync(stream.fileno())
        observed=temporary.lstat()
        if (observed.st_dev,observed.st_ino,observed.st_nlink)!=(owned.st_dev,owned.st_ino,1):raise Refused('temporary identity changed')
        temporary.replace(path);sync_dir(path.parent)


def save(work,value):
    replace(work/'history.json',canonical({'value':value,'sha256':digest(canonical(value))}))


def bootstrap(work,note,source,expected_note_sha256):
    work=local(work)
    if digest(note.encode())!=expected_note_sha256:raise Refused('stale bootstrap note')
    report=detect(**source);note_document(note,report['document_id'])
    if 'rm-task:' in note:raise Refused('bootstrap requires explicitly unbound copied note')
    # mkdir is exclusive: lost/corrupt state can never trigger reinitialization.
    work.mkdir(mode=0o700);sync_dir(work.parent)
    with (work/'lock').open('xb'):pass
    replace(work/'note.md',note.encode())
    save(work,{'version':1,'workspace':str(work),'note_id':str(uuid4()),'document_id':report['document_id'],'page_id':report['page_id'],'phase':'bootstrap','bootstrap_sha256':expected_note_sha256,'records':[],'revision':report['revision'],'pending':None})


def workspace_ready(work):
    """The same durable-file requirements apply before and after publication."""
    work=local(work)
    directory=work.lstat()
    if not stat.S_ISDIR(directory.st_mode) or directory.st_uid!=os.getuid() or directory.st_mode & 0o022:raise Refused('invalid owned workspace directory')
    for name in ['lock','note.md','history.json']:
        path=work/name
        try:entry=path.lstat()
        except FileNotFoundError as error:raise Refused('missing durable identity state') from error
        if not stat.S_ISREG(entry.st_mode) or entry.st_uid!=os.getuid() or entry.st_nlink!=1:raise Refused('invalid durable identity file')
        if name!='lock' and os.path.lexists(path.with_name(name+'.pending')):raise Refused('existing temporary obstruction')
    return work


@contextmanager
def owned_workspace(work):
    work=workspace_ready(work)
    with (work/'lock').open('rb') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError as error:raise Refused('workspace locked') from error
        owned=_OwnedWorkspace(work,lock)
        owned.ready()
        yield owned


class _OwnedWorkspace:
    def __init__(self,work,lock):self.work=work;self.lock=lock

    def ready(self):
        workspace_ready(self.work)
        held=os.fstat(self.lock.fileno());current=(self.work/'lock').lstat()
        if (held.st_dev,held.st_ino)!=(current.st_dev,current.st_ino):raise Refused('workspace lock identity changed')

    def provenance(self,source,expected_note_sha256):
        """Validate durable provenance under this held lock BEFORE callbacks."""
        self.ready();work=self.work
        try:
            envelope=json.loads((work/'history.json').read_bytes());state=envelope['value']
            if set(envelope)!={'value','sha256'} or digest(canonical(state))!=envelope['sha256']:raise ValueError('checksum')
            if set(state)!={'version','workspace','note_id','document_id','page_id','phase','bootstrap_sha256','records','revision','pending'} or type(state['version']) is not int or state['version']!=1 or state['workspace']!=str(work) or state['phase'] not in ['bootstrap','prepared','committed']:raise ValueError('shape/identity')
            if not isinstance(state['records'],list) or not isinstance(state['revision'],dict):raise ValueError('record/revision types')
            if not isinstance(state['note_id'],str) or str(UUID(state['note_id']))!=state['note_id']:raise ValueError('note identity')
            hashes=[state['bootstrap_sha256'],*state['revision'].values()]
            if set(state['revision'])!={'page_sha256','content_sha256'} or any(not isinstance(h,str) or len(h)!=64 or any(c not in '0123456789abcdef' for c in h) for h in hashes):raise ValueError('revision/hash format')
            report=detect(**source)
            if (state['document_id'],state['page_id'])!=(report['document_id'],report['page_id']):raise Refused('history source identity changed')
            current=(work/'note.md').read_bytes()
            if digest(current)!=expected_note_sha256:raise Refused('stale copied note')
            note_document(current.decode(),state['document_id'])
            if state['phase']=='bootstrap':
                if state['records'] or state['pending'] is not None or digest(current)!=state['bootstrap_sha256'] or state['revision']!=report['revision'] or 'rm-task:' in current.decode():raise Refused('bootstrap note/source changed')
                known=[]
            elif state['phase']=='committed':
                if not state['records'] or state['pending'] is not None:raise Refused('missing committed bindings')
                known=state['records']
                reconcile(current.decode(),source,known,report['revision'])
                active_native_inventory(current.decode(),known)
            else:
                pending=state['pending']
                if not isinstance(pending,dict) or set(pending) not in [{'before','after'},{'before','after','prior_records','results'}] or any(not isinstance(pending[k],str) for k in ['before','after']):raise Refused('invalid prepared state')
                if state['revision']!=report['revision']:raise Refused('pending source changed')
                if current not in [pending['before'].encode(),pending['after'].encode()]:raise Refused('concurrent note edit during recovery')
                reconcile(pending['after'],source,state['records'],report['revision'])
                active_native_inventory(pending['after'],state['records'])
                if {r['anchor'] for r in state['records']}!={c['anchor'] for c in report['candidates']}:raise Refused('incomplete prepared records')
                known=pending.get('prior_records')
                if known is not None:
                    if not isinstance(known,list):raise Refused('invalid prior records')
                    # Membership in BEFORE, not journal assertions, determines retained rows.
                    retained=[r for r in state['records'] if r['marker'] in pending['before']]
                    if known!=retained:raise Refused('prepared prior provenance mismatch')
                    reconcile(pending['before'],source,known,report['revision'])
                    active_native_inventory(pending['before'],known)
                else:
                    # Legacy two-field journals retain explicit original-result replay.
                    retained=[r for r in state['records'] if r['marker'] in pending['before']]
                    active_native_inventory(pending['before'],retained)
            return state,current,known
        except (ValueError,KeyError,TypeError,AttributeError) as error:raise Refused('corrupt/conflicting history') from error

    def update(self,source,jobs,results,expected_note_sha256,*,fault=lambda point:None):
        state,current,known=self.provenance(source,expected_note_sha256);work=self.work
        report=detect(**source)
        if state['phase']=='prepared':
            pending=state['pending']
            retained_results=pending.get('results',results)
            if results!=retained_results:raise Refused('recovery result mismatch')
            # Re-derive the complete record set and EXACT note bytes from source,
            # validated prior identities and schema-checked description results.
            verified,records=import_note(pending['before'],source,jobs,retained_results,digest(pending['before'].encode()),known_records=known)
            if verified!=pending['after'] or records!=state['records']:raise Refused('pending import mismatch')
            if current!=verified.encode():replace(work/'note.md',verified.encode())
            if (work/'note.md').read_bytes()!=verified.encode():raise Refused('concurrent recovery note edit')
            state.update(phase='committed',pending=None);save(work,state)
            return verified,records
        updated,records=import_note(current.decode(),source,jobs,results,digest(current),known_records=known)
        if any(r not in records for r in known):raise Refused('binding history changed')
        if updated.encode()==current and state['phase']=='committed':return updated,records
        pending={'before':current.decode(),'after':updated}
        # Preserve the old completion-only journal contract used by publication.
        if records!=known:pending.update(prior_records=known,results=results)
        state.update(phase='prepared',records=records,revision=report['revision'],pending=pending)
        save(work,state);fault('prepared')
        if (work/'note.md').read_bytes()!=current:raise Refused('concurrent note edit before replacement')
        replace(work/'note.md',updated.encode());fault('note-replaced')
        if (work/'note.md').read_bytes()!=updated.encode():raise Refused('concurrent note edit after replacement')
        state.update(phase='committed',pending=None);save(work,state);fault('committed')
        return updated,records


def update(work,source,jobs,results,expected_note_sha256,*,fault=lambda point:None):
    with owned_workspace(work) as owned:
        return owned.update(source,jobs,results,expected_note_sha256,fault=fault)
