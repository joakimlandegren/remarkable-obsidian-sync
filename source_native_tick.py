"""Bounded source-driven raw-preserving tick for flat v6 scenes, offline only.

Unlike the unchanged fixture editor, this derives layer/bbox/identity from the
accepted projection. Reject opaque data and non-root timestamp conventions:
installed rmscene discards timestamps on read and emits0:1 on write; never
silently normalize unknown clocks or whole-page serialize original blocks.
"""
import base64,io,json,struct
from pathlib import Path
from uuid import UUID,uuid4
from rmscene import scene_stream as s,scene_items as si
from rmscene.scene_tree import SceneTree
from rmscene.tagged_block_common import CrdtId
from rmscene.tagged_block_writer import TaggedBlockWriter
from native_checkbox_mapping import detect,project,canonical,digest,Refused
from import_history import local,replace
import reviewed_native as wire


def reviewed_scene_info(block):
    """Narrow known extension: zero origin, matching finite page extents and LWW flag.

    Preserve raw bytes; never interpret arbitrary unknown SceneInfo as safe ink.
    """
    import math
    if not isinstance(block,s.SceneInfo):return False
    try:
        tail=wire.tagged(block.extra_data)
        if set(tail)!={6,7,8,9} or any(v[0]!=12 for v in tail.values()):return False
        values={k:wire.tagged(tail[k][1]) for k in (6,8,9)}
        if any(set(v)!={1,2} or v[1][0]!=15 or v[1][1][0]!=0 or v[2][0]!=12 for v in values.values()):return False
        if values[6][2][1]!=bytes(32) or values[9][2][1]!=b'\x01':return False
        extents=tail[7][1]
        if len(extents)!=16 or values[8][2][1]!=extents:return False
        return all(math.isfinite(v) and v>0 for v in struct.unpack('<dd',extents))
    except (ValueError,KeyError,struct.error):return False


def capability(source,anchor,*,allow_reviewed_metadata=False):
    report=detect(**source);candidate,=[c for c in report['candidates'] if c['anchor']==anchor]
    blocks=list(s.read_blocks(io.BytesIO(source['page'])))
    if any((b.extra_data and not (allow_reviewed_metadata and reviewed_scene_info(b))) or getattr(b,'extra_value_data',b'') for b in blocks):raise Refused('opaque native metadata requires explicit format review')
    frames,authors,_,ids,lines=wire.inspect(source['page'])
    if any(line.get('timestamp',(0,1))!=(0,1) for line in lines):raise Refused('unsupported native timestamp convention')
    _,_,layer,_,_=project(source['page']);tree=SceneTree();s.build_tree(tree,blocks);last=list(tree[layer].children)[-1]
    return report,candidate,frames,authors,ids,layer,last


def splice(source,anchor,actor_uuid,index,*,allow_reviewed_metadata=False):
    report,candidate,frames,authors,ids,layer,last=capability(source,anchor,allow_reviewed_metadata=allow_reviewed_metadata)
    actor=UUID(actor_uuid).bytes_le
    if index in {a for a,_ in authors} or actor in {u for _,u in authors} or any(a==index for a,c in ids) or not 0<index<256:raise Refused('native actor collision')
    if candidate['state']!='empty':raise Refused('target is not unambiguous empty checkbox')
    count=len(authors)
    if count>=127:raise Refused('unsupported author count encoding')
    old=frames[0][1];entry=b'\x0c'+struct.pack('<I',19)+b'\x10'+actor+struct.pack('<H',index)
    body=bytes([count+1])+old[9:]+entry;author_frame=struct.pack('<I',len(body))+old[4:8]+body
    x,y,r,b=candidate['bounds'];w=r-x;h=b-y;points=[(x+.3*w,y+.4*h),(x+.48*w,y+.8*h),(x+.8*w,y-.3*h)]
    output=io.BytesIO();writer=TaggedBlockWriter(output)
    with writer.write_block(5,2,2):
        for tag,value in [(1,layer),(2,CrdtId(index,1)),(3,last),(4,CrdtId(0,0))]:writer.write_id(tag,value)
        writer.write_int(5,0)
        with writer.write_subblock(6):
            writer.data.write_uint8(3);writer.write_int(1,int(si.Pen.FINELINER_2));writer.write_int(2,int(si.PenColor.BLACK));writer.write_double(3,1.0);writer.write_float(4,0.0)
            with writer.write_subblock(5):
                for px,py in points:writer.data.write_bytes(struct.pack('<ffHHBB',px,py,0,16,0,128))
            writer.write_id(6,CrdtId(0,1))
    result=wire.HEADER+author_frame+b''.join(frame for _,frame in frames[1:])+output.getvalue()
    fresh=detect(**dict(source,page=result));before={c['anchor']:c['state'] for c in report['candidates']};after={c['anchor']:c['state'] for c in fresh['candidates']}
    expected=dict(before);expected[anchor]='checked'
    if after!=expected or wire.frames(result)[1:-1]!=frames[1:]:raise Refused('tick ownership/frame preservation failure')
    return result


def apply(source,anchor,expected_revision,folder,*,actor_uuid=None):
    folder=local(folder);report,candidate,frames,authors,ids,layer,last=capability(source,anchor)
    if report['revision']!=expected_revision:raise Refused('stale native source revision')
    if folder.exists():
        try:
            envelope=json.loads((folder/'journal.json').read_bytes());journal=envelope['value']
            if digest(canonical(journal))!=envelope['sha256'] or set(journal)!={'document_id','page_id','anchor','revision','source','result','actor_uuid','actor_index'}:raise ValueError('journal integrity')
            original=(folder/'source.rm').read_bytes();result=(folder/'result.rm').read_bytes()
            if (journal['document_id'],journal['page_id'],journal['anchor'])!=(source['document_id'],source['page_id'],anchor) or digest(original)!=journal['source'] or digest(result)!=journal['result']:raise ValueError('journal identity')
            if source['page'] not in [original,result] or report['revision']['content_sha256']!=journal['revision']['content_sha256']:raise ValueError('changed source preconditions')
            rebuilt=splice(dict(source,page=original),anchor,journal['actor_uuid'],journal['actor_index'])
            if rebuilt!=result:raise ValueError('changed native proposal')
            return result,'verified_noop'
        except (OSError,ValueError,KeyError,TypeError) as error:raise Refused('missing/conflicting native journal') from error
    if candidate['state']=='checked':return source['page'],'already_checked_noop'
    actor_uuid=actor_uuid or str(uuid4());index=next(i for i in range(1,256) if i not in {a for a,_ in authors})
    result=splice(source,anchor,actor_uuid,index)
    journal={'document_id':source['document_id'],'page_id':source['page_id'],'anchor':anchor,'revision':report['revision'],'source':digest(source['page']),'result':digest(result),'actor_uuid':actor_uuid,'actor_index':index}
    folder.mkdir(mode=0o700)
    replace(folder/'source.rm',source['page']);replace(folder/'result.rm',result);replace(folder/'journal.json',canonical({'value':journal,'sha256':digest(canonical(journal))}))
    return result,'created'
