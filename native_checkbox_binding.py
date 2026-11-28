"""Explicit candidate/row binding; no label matching, migration, IO or app import."""
import re
from bound_tasks import bound_statuses,complete_bound_tasks,BindingError,task_lines
from native_checkbox_mapping import detect,digest,Refused

TASK_MARKER_START=re.compile(r'<!--\s*rm-task\s*:',re.IGNORECASE)

def require_row_identity(line,token,allow_unmarked=False):
    count=len(TASK_MARKER_START.findall(line))
    if count==0 and allow_unmarked:return
    if count!=1 or line.count(token)!=1:raise Refused('checkbox row has ambiguous task identities')

def active_native_inventory(note,records):
    """Single-page workspace: no active foreign/unproven native IDs are adopted.

    Token recognition is lexical only; active Markdown semantics are shared with
    bound_statuses. Unmarked legacy tasks and inactive examples stay untouched.
    """
    allowed={r['marker'] for r in records};seen=[]
    for _,line,match in task_lines(note,markers=allowed):
        if match is None:continue
        for token in re.finditer(r'<!--\s*rm-task\s*:\s*native-[^\r\n]*?(?:-->|$)',line.rstrip('\r\n'),re.I):
            value=token.group()
            if value not in allowed:raise Refused('active native marker lacks durable provenance')
            seen.append(value)
    if len(seen)!=len(set(seen)) or set(seen)!=allowed:raise Refused('missing/duplicate active native marker')


def task_positions(note,tokens):
    positions=bound_statuses(note,tokens)
    checkboxes=[position for position,_ in positions.values()]
    if len(checkboxes)!=len(set(checkboxes)):raise Refused('native identities resolve to the same checkbox')
    offset=0
    for line in note.splitlines(keepends=True):
        end=offset+len(line)
        for token,(position,_) in positions.items():
            if offset<=position<end:require_row_identity(line,token)
        offset=end
    return positions

def marker(report,anchor):return f'<!-- rm-task:native-v1:{report["document_id"]}/{report["page_id"]}/{anchor} -->'
def checked_source(source,revision):
    report=detect(**source)
    if report['revision']!=revision:raise Refused('stale source revision')
    candidates={c['anchor']:c for c in report['candidates']}
    if len(candidates)!=len(report['candidates']):raise Refused('duplicate native anchor')
    return report,candidates

def note_document(note,document_id):
    parts=note.split('---',2)
    if len(parts)!=3 or parts[0] or re.findall(r'^remarkable_id: "([^"]+)"\r?$',parts[1],re.M)!=[document_id]:raise Refused('wrong note document binding')

def bind(note,source,selections,revision,note_revision):
    """Initial row refs are explicit 1-based rows under an exact note fingerprint.

    They are never reused as identity. Unselected legacy rows remain unbound.
    """
    report,candidates=checked_source(source,revision);note_document(note,report['document_id'])
    if digest(note.encode())!=note_revision:raise Refused('stale note row reference')
    lines=note.splitlines(keepends=True);records=[];rows=set();anchors=set()
    for selection in selections:
        if set(selection)!={'anchor','row'}:raise Refused('explicit candidate and row required')
        anchor,row=selection['anchor'],selection['row']
        if anchor in anchors or row in rows or type(row) is not int or not 1<=row<=len(lines):raise Refused('duplicate/invalid explicit binding')
        if anchor not in candidates or candidates[anchor]['state']=='unknown':raise Refused('missing/ambiguous native candidate')
        token=marker(report,anchor);line=lines[row-1]
        require_row_identity(line,token,allow_unmarked=True)
        if token not in line:
            ending='\r\n' if line.endswith('\r\n') else ('\n' if line.endswith('\n') else '')
            lines[row-1]=line[:len(line)-len(ending) if ending else len(line)]+' '+token+ending
        records.append({'document_id':report['document_id'],'page_id':report['page_id'],'anchor':anchor,'outline':candidates[anchor]['outline'],'marker':token})
        rows.add(row);anchors.add(anchor)
    result=''.join(lines)
    try:task_positions(result,[r['marker'] for r in records])
    except BindingError as error:raise Refused('not an active uniquely marked task') from error
    return result,records

def reconcile(note,source,records,revision):
    report,candidates=checked_source(source,revision);note_document(note,report['document_id']);completions={}
    for record in records:
        if set(record)!={'document_id','page_id','anchor','outline','marker'}:raise Refused('invalid binding record')
        anchor=record['anchor'];candidate=candidates.get(anchor)
        if (record['document_id'],record['page_id'])!=(report['document_id'],report['page_id']):raise Refused('wrong source identity')
        if candidate is None or candidate['state']=='unknown' or candidate['outline']!=record['outline']:raise Refused('native outline missing/redrawn/ambiguous')
        token=marker(report,anchor)
        if token!=record['marker'] or token in completions:raise Refused('duplicate/changed task identity')
        completions[token]=candidate['state']=='checked'
    try:
        task_positions(note,completions)
        return complete_bound_tasks(note,completions)
    except BindingError as error:raise Refused('missing/duplicate/inactive task marker') from error
