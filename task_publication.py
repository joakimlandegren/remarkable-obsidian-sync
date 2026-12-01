"""Durable completion publication for explicitly owned copied notes, live OFF.

Transport is injected and must expose owned-loopback scope, snapshot() and
publish(intent). Exact original/result snapshots are never refreshed on retry.
"""
import base64,copy,fcntl,json
from pathlib import Path
from uuid import UUID
from native_checkbox_mapping import canonical,detect,digest,Refused
from native_checkbox_binding import reconcile,task_positions,active_native_inventory
from native_task_import import prepare_jobs,transcribe_jobs
from import_history import local,replace,owned_workspace


def b64(data):return base64.b64encode(data).decode('ascii')
def un64(value):return base64.b64decode(value,validate=True)
def sealed(value):return canonical({'value':value,'sha256':digest(canonical(value))})
def read_sealed(path):
    try:
        raw=path.read_bytes();envelope=json.loads(raw)
        if set(envelope)!={'value','sha256'} or digest(canonical(envelope['value']))!=envelope['sha256']:raise ValueError('seal')
        return envelope['value'],raw
    except (OSError,ValueError,KeyError,TypeError) as error:raise Refused('missing/corrupt durable state') from error

def index(raw):
    lines=raw.decode('ascii').splitlines()
    if len(lines)<2 or lines[0]!='4':raise Refused('only exact schema4 indexes supported')
    header=lines[1].split(':');entries=[line.split(':') for line in lines[2:]]
    if len(header)!=4 or header[0]!='0' or any(len(e)!=5 or e[1]!='0' for e in entries):raise Refused('index shape')
    if int(header[2])!=len(entries) or len({e[2] for e in entries})!=len(entries) or int(header[3])!=sum(int(e[4]) for e in entries):raise Refused('index identity/count/size')
    return header[1],entries

def encode_index(identity,entries):
    return ('4\n0:'+identity+':'+str(len(entries))+':'+str(sum(int(e[4]) for e in entries))+'\n'+''.join(':'.join(e)+'\n' for e in entries)).encode('ascii')

def validate_snapshot(snapshot):
    try:
        if set(snapshot)!={'root','root_bytes','document','members'}:raise ValueError('snapshot fields')
        root=snapshot['root'];root_bytes=un64(snapshot['root_bytes']);doc=un64(snapshot['document'])
        if set(root)!={'hash','generation','schemaVersion'} or root['schemaVersion']!=4 or type(root['generation']) is not int or root['generation']<1 or digest(root_bytes)!=root['hash']:raise ValueError('root integrity')
        root_id,roots=index(root_bytes);document_id,members=index(doc)
        if root_id!='.':raise ValueError('root identity')
        entry,=[e for e in roots if e[2]==document_id]
        if entry[0]!=digest(doc) or int(entry[3])!=len(members) or int(entry[4])!=sum(int(e[4]) for e in members):raise ValueError('document integrity')
        if set(snapshot['members'])!={e[2] for e in members}:raise ValueError('complete member names')
        for e in members:
            raw=un64(snapshot['members'][e[2]])
            if digest(raw)!=e[0] or len(raw)!=int(e[4]):raise ValueError('member integrity')
        return snapshot
    except (ValueError,KeyError,TypeError,UnicodeError) as error:raise Refused('invalid complete snapshot: '+str(error)) from error

def expected_result(snapshot,document_id,page_id,replacement):
    validate_snapshot(snapshot);future=copy.deepcopy(snapshot)
    identity,members=index(un64(snapshot['document']));root_id,roots=index(un64(snapshot['root_bytes']))
    if identity!=document_id:raise Refused('wrong target document')
    name=document_id+'/'+page_id+'.rm';entry,=[e for e in members if e[2]==name]
    delta=len(replacement)-int(entry[4]);entry[0]=digest(replacement);entry[4]=str(len(replacement))
    members.sort(key=lambda e:e[2]);doc=encode_index(identity,members)
    root_entry,=[e for e in roots if e[2]==identity];root_entry[0]=digest(doc);root_entry[4]=str(int(root_entry[4])+delta)
    raw_root=encode_index(root_id,roots);future.update(document=b64(doc),root_bytes=b64(raw_root))
    future['members'][name]=b64(replacement);future['root']={'hash':digest(raw_root),'generation':snapshot['root']['generation']+1,'schemaVersion':4}
    return validate_snapshot(future)


def validate_intent(intent,work):
    """Read-only semantic validation; ordinary checksums are not associations."""
    try:
        required={'version','workspace','phase','document_id','page_id','anchor','source_revision','source','expected','replacement','records','note_before','note_after','history_before','history_prepared','history_after','actor_files','ack'}
        if type(intent) is not dict or set(intent)!=required or type(intent['version']) is not int or intent['version']!=1:raise ValueError('intent schema/version')
        for key in ['workspace','phase','document_id','page_id','anchor','replacement','note_before','note_after','history_before','history_prepared','history_after']:
            if type(intent[key]) is not str:raise ValueError('intent field type: '+key)
        if intent['workspace']!=str(work) or intent['phase'] not in ['prepared','publishing','acknowledged','verified','completed']:raise ValueError('intent workspace/phase')
        for key in ['document_id','page_id']:
            if str(UUID(intent[key]))!=intent[key]:raise ValueError('literal source identity')
        anchor=intent['anchor']
        if len(anchor)!=64 or any(c not in '0123456789abcdef' for c in anchor):raise ValueError('anchor type/format')
        ack=intent['ack']
        if ack is not None:
            if type(ack) is not dict or not set(ack)<={'go_api_called','changed','error'} or type(ack.get('error')) is not str or any(type(ack[k]) is not bool for k in ['go_api_called','changed'] if k in ack):raise ValueError('acknowledgement schema')
        if intent['phase'] in ['prepared','publishing'] and ack is not None:raise ValueError('premature acknowledgement')
        if intent['phase']=='acknowledged' and ack is None:raise ValueError('missing acknowledgement')
        before=validate_snapshot(intent['source']);expected=validate_snapshot(intent['expected'])
        doc=intent['document_id'];page=intent['page_id'];entry=doc+'/'+page+'.rm'
        source={'document_id':doc,'page_id':page,'content':un64(before['members'][doc+'.content']),'page':un64(before['members'][entry])}
        report=detect(**source)
        if type(intent['source_revision']) is not dict or intent['source_revision']!=report['revision']:raise ValueError('source revision association')
        candidates={c['anchor']:c for c in report['candidates']}
        if anchor not in candidates or candidates[anchor]['state']!='empty':raise ValueError('unknown/rebound target anchor')
        def history_value(encoded):
            raw=un64(encoded);envelope=json.loads(raw)
            if type(envelope) is not dict or set(envelope)!={'value','sha256'} or digest(canonical(envelope['value']))!=envelope['sha256']:raise ValueError('retained history seal')
            return envelope['value'],raw
        history,history_raw=history_value(intent['history_before'])
        history_keys={'version','workspace','note_id','document_id','page_id','phase','bootstrap_sha256','records','revision','pending'}
        if type(history) is not dict or set(history)!=history_keys or type(history['version']) is not int or history['version']!=1 or history['workspace']!=str(work) or history['phase']!='committed' or history['pending'] is not None or history['revision']!=report['revision'] or (history['document_id'],history['page_id'])!=(doc,page):raise ValueError('retained history identity/state')
        if type(history['note_id']) is not str or str(UUID(history['note_id']))!=history['note_id'] or type(history['bootstrap_sha256']) is not str or len(history['bootstrap_sha256'])!=64:raise ValueError('retained note identity')
        records=intent['records']
        if type(records) is not list or not records or records!=history['records']:raise ValueError('records differ from retained history')
        for record in records:
            if type(record) is not dict or set(record)!={'document_id','page_id','anchor','outline','marker'} or any(type(record[k]) is not str for k in ['document_id','page_id','anchor','marker']) or type(record['outline']) is not list:raise ValueError('binding record types')
            for point in record['outline']:
                if type(point) is not dict or set(point)!={'actor_uuid','actor_index','counter'} or type(point['actor_uuid']) is not str or type(point['actor_index']) is not int or type(point['counter']) is not int:raise ValueError('outline identity types')
        if len({r['anchor'] for r in records})!=len(records) or {r['anchor'] for r in records}!=set(candidates):raise ValueError('complete unique binding coverage')
        note=un64(intent['note_before']);reconcile(note.decode(),source,records,report['revision'])
        active_native_inventory(note.decode(),records)
        target,=[r for r in records if r['anchor']==anchor]
        if not task_positions(note.decode(),[target['marker']])[target['marker']][1]:raise ValueError('target completion not requested')
        replacement=un64(intent['replacement'])
        if expected_result(before,doc,page,replacement)!=expected:raise ValueError('changed original result/preconditions')
        import reviewed_native as native
        folder=work/'publication/native';names={'journal.json','journal.sha256','OFFLINE-NOT-FOR-IMPORT.rm'}
        if type(intent['actor_files']) is not dict or set(intent['actor_files'])!=names or {p.name for p in folder.iterdir()}!=names:raise ValueError('complete actor journal required')
        for name,h in intent['actor_files'].items():
            p=folder/name
            if type(h) is not str or len(h)!=64 or not p.is_file() or p.is_symlink() or digest(p.read_bytes())!=h:raise ValueError('actor file binding')
        journal_raw=(folder/'journal.json').read_bytes();journal=json.loads(journal_raw)
        if set(journal)!={'source','output','actor_uuid','actor_index','issued_counter','next_counter','target'} or digest(journal_raw)!=(folder/'journal.sha256').read_text().strip():raise ValueError('native journal shape/seal')
        if digest(source['page'])!=native.PAGE_HASH or journal['source']!=digest(source['page']) or journal['output']!=digest(replacement) or journal['target']!='first' or type(journal['actor_index']) is not int or type(journal['issued_counter']) is not int or journal['issued_counter']!=1 or type(journal['next_counter']) is not int or journal['next_counter']!=2 or str(UUID(journal['actor_uuid']))!=journal['actor_uuid']:raise ValueError('native journal/source allocation')
        if native.splice(source['page'],journal['actor_uuid'],journal['actor_index'])!=replacement or (folder/'OFFLINE-NOT-FOR-IMPORT.rm').read_bytes()!=replacement:raise ValueError('native proposal is not journal-derived')
        derived=dict(source,page=replacement);fresh=detect(**derived)
        states={c['anchor']:c['state'] for c in report['candidates']};states[anchor]='checked'
        if {c['anchor']:c['state'] for c in fresh['candidates']}!=states or {c['anchor']:c['outline'] for c in fresh['candidates']}!={c['anchor']:c['outline'] for c in report['candidates']}:raise ValueError('proposal target/outline association')
        after_note=reconcile(note.decode(),derived,records,fresh['revision']).encode()
        active_native_inventory(after_note.decode(),records)
        after_history=copy.deepcopy(history);after_history.update(phase='committed',pending=None,revision=fresh['revision'])
        prepared_history=copy.deepcopy(after_history);prepared_history.update(phase='prepared',pending={'before':note.decode(),'after':after_note.decode()})
        after_raw=sealed(after_history) if after_note!=note else history_raw;prepared_raw=sealed(prepared_history)
        if un64(intent['note_after'])!=after_note or un64(intent['history_after'])!=after_raw or un64(intent['history_prepared'])!=prepared_raw:raise ValueError('regenerated note/history follow-up differs')
        current=((work/'note.md').read_bytes(),(work/'history.json').read_bytes())
        allowed=[(note,history_raw)]
        if intent['phase']=='verified':allowed += [(note,prepared_raw),(after_note,prepared_raw),(after_note,after_raw)]
        if intent['phase']=='completed':allowed=[(after_note,after_raw)]
        if current not in allowed:raise ValueError('conflicting note/history follow-up state')
        active_native_inventory(current[0].decode(),records)
        return before,expected,replacement,current[0],current[1]
    except (OSError,ValueError,KeyError,TypeError,AttributeError,UnicodeError) as error:
        raise Refused('invalid semantic publication intent: '+str(error)) from error

def prepare(work,source,anchor,transport,writer,expected_note_sha256,*,coordination=None):
    if coordination!='exclusive-copy' or getattr(transport,'scope',None)!='owned-loopback':raise Refused('only exclusive-copy/owned-loopback publication allowed')
    with owned_workspace(work):
        return _prepare(work,source,anchor,transport,writer,expected_note_sha256)


def _prepare(work,source,anchor,transport,writer,expected_note_sha256):
    work=local(work);folder=work/'publication'
    if folder.exists():raise Refused('publication already reserved; resume existing intent, never recreate')
    history,history_raw=read_sealed(work/'history.json');note=(work/'note.md').read_bytes()
    if history['phase']!='committed' or history['workspace']!=str(work) or digest(note)!=expected_note_sha256:raise Refused('stale/uncommitted note history')
    report=detect(**source);records=history['records'];reconcile(note.decode(),source,records,report['revision'])
    active_native_inventory(note.decode(),records)
    if history['revision']!=report['revision'] or {r['anchor'] for r in records}!={c['anchor'] for c in report['candidates']}:raise Refused('publication requires exact committed source/binding coverage')
    record,=[r for r in records if r['anchor']==anchor]
    candidate,=[c for c in report['candidates'] if c['anchor']==anchor]
    if candidate['state']!='empty' or not task_positions(note.decode(),[record['marker']])[record['marker']][1]:raise Refused('completion not requested for empty native task')
    before=validate_snapshot(transport.snapshot());doc=source['document_id'];page=source['page_id'];entry=doc+'/'+page+'.rm'
    if before['members'].get(entry)!=b64(source['page']) or before['members'].get(doc+'.content')!=b64(source['content']):raise Refused('source bytes do not match remote intent')
    folder.mkdir(mode=0o700)
    with (folder/'lock').open('xb'):pass
    replacement=writer(source,anchor,folder/'native')
    derived=dict(source,page=replacement);derived_report=detect(**derived)
    if {c['anchor']:c['outline'] for c in derived_report['candidates']}!={c['anchor']:c['outline'] for c in report['candidates']}:raise Refused('writer changed native identities')
    expected=expected_result(before,doc,page,replacement)
    after_note=reconcile(note.decode(),derived,records,derived_report['revision']).encode()
    active_native_inventory(after_note.decode(),records)
    after_history=copy.deepcopy(history);after_history.update(phase='committed',pending=None,revision=derived_report['revision'])
    prepared_history=copy.deepcopy(after_history);prepared_history.update(phase='prepared',pending={'before':note.decode(),'after':after_note.decode()})
    history_after=sealed(after_history) if after_note!=note else history_raw
    intent={'version':1,'workspace':str(work),'phase':'prepared','document_id':doc,'page_id':page,'anchor':anchor,'source_revision':report['revision'],'source':before,'expected':expected,'replacement':b64(replacement),'records':records,'note_before':b64(note),'note_after':b64(after_note),'history_before':b64(history_raw),'history_prepared':b64(sealed(prepared_history)),'history_after':b64(history_after),'actor_files':{p.name:digest(p.read_bytes()) for p in (folder/'native').iterdir() if p.is_file()},'ack':None}
    if (work/'note.md').read_bytes()!=note or (work/'history.json').read_bytes()!=history_raw:raise Refused('note/history changed while preparing')
    validate_intent(intent,work)
    replace(folder/'intent.json',sealed(intent));return intent

def resume(work,transport,*,coordination=None,fault=lambda point:None):
    if coordination!='exclusive-copy' or getattr(transport,'scope',None)!='owned-loopback':raise Refused('live/shared publication disabled')
    work=local(work);folder=work/'publication'
    if not (folder/'lock').is_file() or (folder/'lock').is_symlink():raise Refused('missing publication lock')
    with owned_workspace(work) as owned, (folder/'lock').open('rb') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError as error:raise Refused('publication locked') from error
        intent,_=read_sealed(folder/'intent.json')
        before,expected,replacement,note,history=validate_intent(intent,work)
        doc=intent['document_id'];page=intent['page_id'];entry=doc+'/'+page+'.rm'
        try:current=validate_snapshot(transport.snapshot())
        except OSError:return {'phase':'pending_readback','intent_phase':intent['phase']}
        if current==before:
            if intent['phase']!='prepared':return {'phase':'pending_unknown_ack','intent_phase':intent['phase']}
            intent['phase']='publishing';replace(folder/'intent.json',sealed(intent))
            try:ack=transport.publish(intent)
            except OSError:ack={'error':'unknown acknowledgement'}
            fault('after_publish')
            intent.update(phase='acknowledged',ack=ack);replace(folder/'intent.json',sealed(intent))
            try:current=validate_snapshot(transport.snapshot())
            except OSError:return {'phase':'pending_readback','intent_phase':intent['phase']}
        if current!=expected:raise Refused('source/root/member drift; original intent cannot be rebased')
        if intent['phase']=='completed':
            if note!=un64(intent['note_after']) or history!=un64(intent['history_after']):raise Refused('completed note/history changed')
            return {'phase':'completed','snapshot_verified':True,'note_sha256':digest(note),'anchor':intent['anchor']}
        intent['phase']='verified';replace(folder/'intent.json',sealed(intent));fault('after_readback')
        source={'document_id':doc,'page_id':page,'content':un64(expected['members'][doc+'.content']),'page':un64(expected['members'][entry])}
        jobs=prepare_jobs(source);results=transcribe_jobs(source,jobs,lambda image,*,context:'ignored existing task description')
        updated,records=owned.update(source,jobs,results,digest(note))
        if updated.encode()!=un64(intent['note_after']) or records!=intent['records'] or (work/'history.json').read_bytes()!=un64(intent['history_after']):raise Refused('note/history completion follow-up mismatch')
        fault('after_note')
        intent['phase']='completed';replace(folder/'intent.json',sealed(intent))
        return {'phase':'completed','snapshot_verified':True,'note_sha256':digest(updated.encode()),'anchor':intent['anchor']}
