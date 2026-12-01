"""Fixture-bound OFFLINE EXPERIMENT NOT FOR IMPORT/UPLOAD. No transport/application imports."""
from dataclasses import fields,is_dataclass
import hashlib
import io
import json
from pathlib import Path
import struct
from uuid import UUID,uuid4
from rmscene.scene_stream import read_blocks,AuthorIdsBlock,SceneLineItemBlock,UnreadableBlock
from rmscene.tagged_block_common import CrdtId
from rmscene.tagged_block_writer import TaggedBlockWriter

ROOT=Path(__file__).resolve().parent
HEADER=b'reMarkable .lines file, version=6          '
PAGE_HASH='c04974af6a0316297379d03a75ade31a2e573482321165772b6bfcd2335b71e8'
POINTS=[(-480.0,180.0),(-465.0,205.0),(-435.0,160.0)]
VERSIONS={9:(1,1),0:(1,1),10:(0,1),13:(0,1),1:(1,1),2:(1,2),4:(1,1),5:(2,2),7:(1,1)}
class Refused(ValueError): pass

def sha(data): return hashlib.sha256(data).hexdigest()
def canonical(value): return (json.dumps(value,sort_keys=True,separators=(',',':'))+'\n').encode()
def frames(raw):
    if raw[:43]!=HEADER: raise Refused('unsupported header')
    result=[]; offset=43
    while offset<len(raw):
        if offset+8>len(raw): raise Refused('truncated header')
        length,reserved,minimum,current,kind=struct.unpack_from('<IBBBB',raw,offset)
        end=offset+8+length
        if end>len(raw) or reserved or VERSIONS.get(kind)!=(minimum,current): raise Refused('unsupported/malformed frame')
        result.append((kind,raw[offset:end])); offset=end
    if not result or result[0][0]!=9 or sum(k==9 for k,_ in result)!=1: raise Refused('one first author map required')
    return result

def varint(stream):
    value=shift=0
    while shift<70:
        b=stream.read(1)
        if not b: raise Refused('truncated varint')
        value|=(b[0]&127)<<shift
        if b[0]<128: return value
        shift+=7
    raise Refused('oversized varint')

def tagged(raw):
    stream=io.BytesIO(raw); result={}
    while stream.tell()<len(raw):
        tag=varint(stream); index,kind=tag>>4,tag&15
        if index in result: raise Refused('duplicate tagged field')
        if kind==15:
            b=stream.read(1)
            if not b: raise Refused('truncated id')
            value=(b[0],varint(stream))
        elif kind in (1,4,8):
            value=stream.read(kind)
            if len(value)!=kind: raise Refused('truncated scalar')
        elif kind==12:
            size=stream.read(4)
            if len(size)!=4: raise Refused('truncated length')
            n,=struct.unpack('<I',size); value=stream.read(n)
            if len(value)!=n: raise Refused('truncated subblock')
        else: raise Refused('unsupported tag')
        result[index]=(kind,value)
    return result

def registrations(frame):
    stream=io.BytesIO(frame[8:]); n=varint(stream); entries=[]
    for _ in range(n):
        if varint(stream)!=12: raise Refused('invalid author entry')
        size=stream.read(4)
        if len(size)!=4: raise Refused('truncated author')
        length,=struct.unpack('<I',size); body=io.BytesIO(stream.read(length))
        if varint(body)!=16: raise Refused('invalid uuid length')
        wire=body.read(16); index_raw=body.read(2)
        if len(wire)!=16 or len(index_raw)!=2 or body.read(): raise Refused('invalid author body')
        index,=struct.unpack('<H',index_raw); entries.append((index,wire))
    if stream.read(): raise Refused('unknown author data')
    if len({i for i,_ in entries})!=n or len({u for _,u in entries})!=n: raise Refused('duplicate registration')
    if any(not 0<i<256 for i,_ in entries): raise Refused('unsupported author slot')
    return entries

def inspect(raw):
    fs=frames(raw); entries=registrations(fs[0][1]); blocks=list(read_blocks(io.BytesIO(raw)))
    if len(blocks)!=len(fs) or any(isinstance(b,UnreadableBlock) for b in blocks): raise Refused('unreadable native block')
    ids=[]
    def walk(v):
        if isinstance(v,CrdtId): ids.append((v.part1,v.part2))
        elif is_dataclass(v):
            for f in fields(v): walk(getattr(v,f.name))
        elif isinstance(v,(list,tuple)):
            for x in v: walk(x)
    for b in blocks: walk(b)
    lines=[]
    for kind,frame in fs:
        if kind!=5: continue
        envelope=tagged(frame[8:]); item=envelope[2][1]
        line={'item':item,'parent':envelope[1][1],'left':envelope[3][1],'right':envelope[4][1]}
        if 6 in envelope:
            value=envelope[6][1]
            if value[0]!=3: raise Refused('unexpected line type')
            inner=tagged(value[1:]); line['timestamp']=inner[6][1]; line['move']=inner.get(7,(None,None))[1]
            ids.append(line['timestamp'])
            if line['move'] is not None: ids.append(line['move'])
        lines.append(line)
    if len({tuple(x['item']) for x in lines})!=len(lines): raise Refused('reused line identity')
    # Exact fixture's preserved extra fields contain reserved-actor LWW stamps only.
    for b in blocks:
        if b.extra_data:
            if type(b).__name__!='SceneInfo': raise Refused('unsupported opaque metadata')
            extras=tagged(b.extra_data)
            if set(extras)!={6,7,8,9}: raise Refused('unsupported SceneInfo tail')
            for key in (6,8,9):
                stamp=tagged(extras[key][1])[1][1]
                ids.append(stamp)
    allowed={0,*[i for i,_ in entries]}
    if any(a not in allowed for a,c in ids): raise Refused('unregistered native ID')
    return fs,entries,blocks,ids,lines

def line_frame(actor,counter,left):
    buf=io.BytesIO(); w=TaggedBlockWriter(buf)
    with w.write_block(5,2,2):
        for index,pair in ((1,(0,11)),(2,(actor,counter)),(3,left),(4,(0,0))): w.write_id(index,CrdtId(*pair))
        w.write_int(5,0)
        with w.write_subblock(6):
            w.data.write_uint8(3)
            w.write_int(1,17); w.write_int(2,0); w.write_double(3,2.0); w.write_float(4,0.0)
            with w.write_subblock(5):
                for x,y in POINTS: w.data.write_bytes(struct.pack('<ffHHBB',x,y,0,16,0,128))
            # All 34 legitimate sample strokes encode this same existing root ID.
            # This is not a newly allocated author-0 operation or new actor counter.
            w.write_id(6,CrdtId(0,1))
    return buf.getvalue()

def splice(raw,actor_uuid,index,counter=1):
    fs,entries,blocks,ids,lines=inspect(raw)
    wire=UUID(actor_uuid).bytes_le
    if index in {i for i,_ in entries} or wire in {u for _,u in entries}: raise Refused('actor collision/rebinding')
    if not 0<index<256 or counter!=1 or (index,counter) in ids: raise Refused('invalid/reused counter')
    if any(a==index for a,c in ids): raise Refused('actor reference collision')
    old=fs[0][1]; count=len(entries)
    if not count<127: raise Refused('unsupported map count')
    entry=b'\x0c'+struct.pack('<I',19)+b'\x10'+wire+struct.pack('<H',index)
    body=bytes([count+1])+old[9:]+entry
    enlarged=struct.pack('<I',len(body))+old[4:8]+body
    left=lines[-1]['item']
    result=HEADER+enlarged+b''.join(frame for _,frame in fs[1:])+line_frame(index,counter,left)
    new=inspect(result)
    if new[1][:-1]!=entries or new[0][1:-1]!=fs[1:]: raise Refused('preservation failure')
    return result

def apply(raw,original,folder,target='first'):
    """Only caller-supplied frozen original or its sealed exact result is accepted."""
    if sha(original)!=PAGE_HASH:
        known=ROOT/'output/synthetic-original.rm'; digest=ROOT/'output/synthetic-source.sha256'
        if not known.exists() or not digest.exists() or original!=known.read_bytes() or sha(original)!=digest.read_text().strip():
            raise Refused('unrecognized original fingerprint')
    if not folder.resolve().is_relative_to(ROOT): raise Refused('output outside checkpoint')
    folder.mkdir(parents=True,exist_ok=True)
    output=folder/'OFFLINE-NOT-FOR-IMPORT.rm'; journal=folder/'journal.json'; seal=folder/'journal.sha256'
    if target not in ('first','second'): raise Refused('missing target')
    if target=='second' and sha(original)!=PAGE_HASH: raise Refused('checked target only established on real fixture')
    if journal.exists() or seal.exists() or output.exists():
        if not all(p.exists() for p in (output,journal,seal)): raise Refused('missing identity state: decision required')
        jraw=journal.read_bytes()
        if sha(jraw)!=seal.read_text().strip(): raise Refused('edited identity journal')
        j=json.loads(jraw)
        if set(j)!={'source','output','actor_uuid','actor_index','issued_counter','next_counter','target'}: raise Refused('journal shape')
        if j['source']!=sha(original) or j['next_counter']!=2 or j['issued_counter']!=1 or j['target']!='first': raise Refused('inconsistent journal')
        expected=splice(original,j['actor_uuid'],j['actor_index'])
        if sha(expected)!=j['output'] or output.read_bytes()!=expected: raise Refused('stale/edited result')
        if raw not in (original,expected): raise Refused('stale input')
        return (raw if target=='second' else expected),'verified_noop'
    if raw!=original: raise Refused('wrong original fingerprint')
    inspect(original)
    if target=='second': return raw,'already_checked_noop'
    actor=str(uuid4()); index=next(i for i in range(1,256) if i not in {a for a,_ in inspect(original)[1]})
    result=splice(original,actor,index)
    j={'source':sha(original),'output':sha(result),'actor_uuid':actor,'actor_index':index,'issued_counter':1,'next_counter':2,'target':'first'}
    for path,data in ((journal,canonical(j)),(seal,(sha(canonical(j))+'\n').encode()),(output,result)):
        with path.open('xb') as file: file.write(data)
    return result,'created'
