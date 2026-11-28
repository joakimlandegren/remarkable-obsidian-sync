"""Side-effect-free application boundary, explicitly exclusive copied files only.

No real Obsidian/iCloud coordination or publication guarantee is implied. Caller
supplies source reader and image-only text callback; never native identities.
"""
import os,stat
from pathlib import Path
from native_checkbox_mapping import Refused
from native_task_import import prepare_jobs,transcribe_jobs
from import_history import local,owned_workspace


def synchronize_copy(work,source_reader,transcriber,expected_note_sha256,*,coordination=None):
    if coordination!='exclusive-copy':raise Refused('explicit exclusive-copy ownership required; shared-document writes disabled')
    work=local(work);info=work.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode & 0o077:raise Refused('exclusive-copy directory must be private0700')
    with owned_workspace(work) as owned:
        source=source_reader()
        state,current,known=owned.provenance(source,expected_note_sha256)
        retained_history=(work/'history.json').read_bytes()
        jobs=prepare_jobs(source)
        if state['phase']=='prepared':
            pending=state['pending']
            if set(pending)=={'before','after','prior_records','results'}:results=pending['results']
            else:raise Refused('legacy prepared state requires explicit original results')
        else:
            anchors={j['metadata']['anchor'] for j in jobs}-{r['anchor'] for r in known}
            results=transcribe_jobs(source,jobs,transcriber,anchors=anchors)
        if source_reader()!=source or (work/'history.json').read_bytes()!=retained_history:raise Refused('source/history changed during transcription')
        return owned.update(source,jobs,results,expected_note_sha256)


def prepare_completion_copy(work,source,anchor,transport,writer,expected_note_sha256,*,coordination=None):
    from task_publication import prepare
    return prepare(work,source,anchor,transport,writer,expected_note_sha256,coordination=coordination)


def resume_completion_copy(work,transport,*,coordination=None,fault=lambda point:None):
    from task_publication import resume
    return resume(work,transport,coordination=coordination,fault=fault)
