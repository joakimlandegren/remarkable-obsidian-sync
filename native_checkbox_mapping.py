"""Read-only native centerline candidates, not semantic tasks or an edit permit.

Supported: one explicit visible unanchored flat ink layer, current known v6
blocks, unique registrations/items and single-item deleted-line history.
Unknown projection refuses the page, never becomes an empty checkbox.
"""
import hashlib
import io
import json
import math
import struct
from dataclasses import fields,is_dataclass
from uuid import UUID
from rmscene import scene_stream as s, scene_items as si
from rmscene.scene_tree import SceneTree, ROOT_ID

class Refused(ValueError): pass

HEADER=b'reMarkable .lines file, version=6          '
VERSIONS={9:(1,1),0:(1,1),10:(0,1),13:(0,1),1:(1,1),2:(1,2),4:(1,1),5:(2,2)}
ZERO=s.CrdtId(0,0)
def digest(data): return hashlib.sha256(data).hexdigest()
def canonical(value): return json.dumps(value,sort_keys=True,separators=(',',':')).encode()
def literal_uuid(value):
    if not isinstance(value,str) or str(UUID(value))!=value: raise Refused('literal canonical UUID required')
def native_id(value): return f'{value.part1}:{value.part2}'
def unique_object(pairs):
    result={}
    for key,value in pairs:
        if key in result:raise Refused('duplicate content key')
        result[key]=value
    return result
def bounds(points):
    return [min(p[0] for p in points),min(p[1] for p in points),max(p[0] for p in points),max(p[1] for p in points)]
def distance(a,b): return math.hypot(a[0]-b[0],a[1]-b[1])
def inside(p,b): return b[0]<=p[0]<=b[2] and b[1]<=p[1]<=b[3]
def segment_hits(a,b,box):
    lo,hi=0.0,1.0
    for dimension in (0,1):
        delta=b[dimension]-a[dimension]
        if delta==0:
            if not box[dimension]<=a[dimension]<=box[dimension+2]: return False
        else:
            u,v=sorted(((box[dimension]-a[dimension])/delta,(box[dimension+2]-a[dimension])/delta))
            lo=max(lo,u);hi=min(hi,v)
            if lo>hi:return False
    return True

def project(page):
    if not isinstance(page,bytes) or len(page)>64*1024*1024 or not page.startswith(HEADER): raise Refused('unsupported native envelope')
    frames=[];offset=len(HEADER)
    while offset<len(page):
        if offset+8>len(page):raise Refused('truncated frame')
        length,reserved,minimum,current,kind=struct.unpack_from('<IBBBB',page,offset);end=offset+8+length
        if reserved or VERSIONS.get(kind)!=(minimum,current) or end>len(page):raise Refused('unsupported/truncated frame')
        frames.append((kind,page[offset+8:end]));offset=end
    try: blocks=list(s.read_blocks(io.BytesIO(page)))
    except Exception as error: raise Refused('native reader refused') from error
    if len(blocks)!=len(frames) or any(isinstance(b,s.UnreadableBlock) for b in blocks):raise Refused('unreadable projection')
    maps=[(body,b) for (kind,body),b in zip(frames,blocks) if kind==9]
    if len(maps)!=1:raise Refused('one complete author map required')
    body,mapping=maps[0];reader=s.TaggedBlockReader(io.BytesIO(body));count=reader.data.read_varuint();authors=mapping.author_uuids
    if count!=len(authors) or not authors or len(set(authors.values()))!=len(authors) or any(not 0<i<256 for i in authors):raise Refused('duplicate/unsupported author binding')
    def check_ids(value):
        if isinstance(value,s.CrdtId):
            if value.part1 and value.part1 not in authors:raise Refused('unregistered native reference author')
        elif is_dataclass(value):
            for field in fields(value):check_ids(getattr(value,field.name))
        elif isinstance(value,(list,tuple)):
            for item in value:check_ids(item)
    for block in blocks:check_ids(block)
    declarations=[b for b in blocks if isinstance(b,s.SceneTreeBlock)]
    if len(declarations)!=1 or declarations[0].parent_id!=ROOT_ID or declarations[0].node_id!=ZERO:raise Refused('only one flat layer declaration supported')
    layer=declarations[0].tree_id
    nodes=[b.group.node_id for b in blocks if isinstance(b,s.TreeNodeBlock)]
    if len(nodes)!=2 or set(nodes)!={ROOT_ID,layer} or layer==ROOT_ID:raise Refused('ambiguous layer metadata')
    for block in blocks:
        if block.extra_data and not isinstance(block,(s.SceneInfo,s.PageInfoBlock,s.MigrationInfoBlock)):raise Refused('opaque projection-affecting data')
        if isinstance(block,s.SceneItemBlock) and block.extra_value_data:raise Refused('opaque item data')
        if isinstance(block,s.SceneInfo) and block.current_layer.value not in (ZERO,layer):raise Refused('unresolved current layer')
    try:
        tree=SceneTree();s.build_tree(tree,blocks)
        for group in (tree.root,tree[layer]):
            if group.visible.value is not True or any(getattr(group,a) is not None for a in ('anchor_id','anchor_type','anchor_threshold','anchor_origin_x')):raise Refused('hidden/anchored projection unsupported')
            items=group.children.sequence_items();ids={item.item_id for item in items}
            if any(ref!=ZERO and ref not in ids for item in items for ref in (item.left_id,item.right_id)):raise Refused('unresolved sequence history')
            list(group.children)  # Use installed CRDT order and cycle validation, not raw block order.
        links=tree.root.children.sequence_items()
        if len(links)!=1 or links[0].deleted_length or links[0].value is not tree[layer]:raise Refused('unresolved layer membership')
        item_blocks=[b for b in blocks if isinstance(b,s.SceneItemBlock)]
        if len({b.item.item_id for b in item_blocks})!=len(item_blocks):raise Refused('duplicate native item identity')
        if any(b.parent_id not in (ROOT_ID,layer) for b in item_blocks):raise Refused('unreachable native ink')
        strokes=[];history=[]
        for item_id in tree[layer].children:
            item=next(v for v in tree[layer].children.sequence_items() if v.item_id==item_id)
            if item.deleted_length:
                if item.deleted_length!=1 or item.value is not None:raise Refused('unsupported deletion history')
                history.append(native_id(item_id));continue
            line=item.value
            if not isinstance(line,si.Line) or not line.points or line.move_id is not None:raise Refused('unreadable/moved ink')
            if item_id.part1 not in authors:raise Refused('unregistered stroke author')
            if line.color!=si.PenColor.BLACK or line.tool not in (si.Pen.BALLPOINT_1,si.Pen.BALLPOINT_2,si.Pen.FINELINER_1,si.Pen.FINELINER_2,si.Pen.MARKER_1,si.Pen.MARKER_2):raise Refused('eraser/color/tool projection unsupported')
            points=[(p.x,p.y) for p in line.points]
            if not all(math.isfinite(x) and math.isfinite(y) for x,y in points) or not math.isfinite(line.thickness_scale) or line.thickness_scale<=0:raise Refused('invalid native coordinates')
            # Conservative full-width margin (native width uses quarter coordinate units).
            margin=max(p.width for p in line.points)*line.thickness_scale/4
            if not math.isfinite(margin) or margin<=0:raise Refused('unsupported stroke width')
            strokes.append({'id':native_id(item_id),'identity':{'actor_uuid':str(authors[item_id.part1]),'actor_index':item_id.part1,'counter':item_id.part2},'points':points,'bounds':bounds(points),'margin':margin})
    except Refused:raise
    except Exception as error:raise Refused('scene/CRDT projection refused') from error
    return strokes,history,layer,authors,[(type(b).__name__,b.extra_data) for b in blocks if b.extra_data]

def bracket(stroke):
    points=stroke['points'];x,y,r,b=stroke['bounds'];w=r-x;h=b-y
    if not 12<=h<=300 or not .12*h<=w<=.8*h:return None
    a,z=sorted((points[0],points[-1]),key=lambda p:p[1])
    if a[1]>y+.22*h or z[1]<b-.25*h:return None
    middle=[p[0] for p in points if y+.2*h<=p[1]<=y+.8*h]
    # A two-point side segment has its middle on the segment, not in sampled vertices.
    for p,q in zip(points,points[1:]):
        if min(p[1],q[1])<=y+.5*h<=max(p[1],q[1]) and p[1]!=q[1]:middle.append(p[0]+(q[0]-p[0])*(y+.5*h-p[1])/(q[1]-p[1]))
    if not middle:return None
    if min(a[0],z[0])-min(middle)>=.35*w:return 'left'
    if max(middle)-max(a[0],z[0])>=.35*w:return 'right'
    return None

def closed_box(stroke):
    p=stroke['points'];x,y,r,b=stroke['bounds'];w=r-x;h=b-y
    if not 12<=h<=300 or not .5<=w/h<=2.2 or distance(p[0],p[-1])>.15*min(w,h):return False
    if any(min(abs(px-x),abs(px-r),abs(py-y),abs(py-b))>.13*min(w,h) for px,py in p):return False
    if any(min(abs((a[0]+z[0])/2-x),abs((a[0]+z[0])/2-r),abs((a[1]+z[1])/2-y),abs((a[1]+z[1])/2-b))>.13*min(w,h) for a,z in zip(p,p[1:])):return False
    if not .75*2*(w+h)<=sum(distance(a,z) for a,z in zip(p,p[1:]))<=1.4*2*(w+h):return False
    return all(min(distance(corner,point) for point in p)<=.16*min(w,h) for corner in ((x,y),(r,y),(r,b),(x,b)))

def tick(stroke,box):
    points=stroke['points'];h=box[3]-box[1];w=box[2]-box[0]
    bottom=max(range(len(points)),key=lambda i:points[i][1])
    if not 0<bottom<len(points)-1:return False
    a,v,z=points[0],points[bottom],points[-1]
    if not inside(v,box) or not inside(a,[box[0]-.1*w,box[1]-.1*h,box[2]+.1*w,box[3]+.1*h]):return False
    if not (a[0]<v[0]<z[0] and v[1]-a[1]>.12*h and v[1]-z[1]>.4*h and z[1]>=box[1]-2*h):return False
    for segment in (points[:bottom+1],points[bottom:]):
        if sum(distance(p,q) for p,q in zip(segment,segment[1:]))>1.8*distance(segment[0],segment[-1]):return False
    return True

def detect(document_id,page_id,content,page):
    try:
        literal_uuid(document_id);literal_uuid(page_id);metadata=json.loads(content,object_pairs_hook=unique_object)
        pages=metadata['cPages']['pages'];ids=[p['id'] for p in pages]
        if metadata.get('fileType')!='notebook' or len(ids)!=len(set(ids)) or ids.count(page_id)!=1:raise Refused('wrong/ambiguous source page identity')
        for value in ids:literal_uuid(value)
        strokes,history,layer,authors,opaque=project(page)
    except Refused:raise
    except Exception as error:raise Refused('invalid source/projection') from error
    proposals=[];sides=[(stroke,bracket(stroke)) for stroke in strokes]
    for stroke in strokes:
        if closed_box(stroke):proposals.append(([stroke],stroke['bounds']))
    for left,side in sides:
        if side!='left':continue
        for right,other in sides:
            if other!='right':continue
            a,b=left['bounds'],right['bounds'];height=max(a[3]-a[1],b[3]-b[1]);box=[a[0],min(a[1],b[1]),b[2],max(a[3],b[3])]
            if a[2]>=b[0] or not .65<=(a[3]-a[1])/(b[3]-b[1])<=1.55:continue
            if abs(a[1]-b[1])>.3*height or abs(a[3]-b[3])>.3*height or not .5<=(box[2]-box[0])/(box[3]-box[1])<=2.2:continue
            proposals.append(([left,right],box))
    candidates=[]
    for outline,box in proposals:
        ids={v['id'] for v in outline};marks=[]
        for stroke in strokes:
            if stroke['id'] in ids:continue
            margin=stroke['margin'];expanded=[box[0]-margin,box[1]-margin,box[2]+margin,box[3]+margin]
            points=stroke['points']
            if inside(points[0],expanded) or any(segment_hits(p,q,expanded) for p,q in zip(points,points[1:])):marks.append(stroke)
        state='empty' if not marks else ('checked' if len(marks)==1 and tick(marks[0],box) else 'unknown')
        if any(v['margin']>.12*min(box[2]-box[0],box[3]-box[1]) for v in outline):state='unknown'
        identity=sorted((v['identity'] for v in outline),key=lambda v:(v['actor_uuid'],v['actor_index'],v['counter']))
        layer_binding=[layer.part1,layer.part2,str(authors[layer.part1]) if layer.part1 else 'reserved-zero']
        anchor=digest(canonical(['native-outline-v1',document_id,page_id,layer_binding,identity]))
        candidates.append({'anchor':anchor,'outline':identity,'outline_ids':sorted(ids),'bounds':box,'state':state,'mark_ids':[v['id'] for v in marks],'semantic_task':False,'edit_permission':False,'reason':'unambiguous supported geometry' if state!='unknown' else 'ambiguous intersecting ink'})
    for i,candidate in enumerate(candidates):
        for other in candidates[i+1:]:
            a,b=candidate['bounds'],other['bounds']
            if set(candidate['outline_ids'])&set(other['outline_ids']) or min(a[2],b[2])>max(a[0],b[0]) and min(a[3],b[3])>max(a[1],b[1]):
                candidate['state']=other['state']='unknown';candidate['reason']=other['reason']='overlapping/shared outlines'
    return {'document_id':document_id,'page_id':page_id,'revision':{'page_sha256':digest(page),'content_sha256':digest(content)},'projection':'single explicit visible unanchored flat black ink layer; native centerlines and conservative widths','layer_id':native_id(layer),'authors':{str(i):{'uuid':str(u),'wire_uuid_hex':u.bytes_le.hex()} for i,u in authors.items()},'candidates':candidates,'history_ids':history,'opaque_non_ink_metadata':[{'class':name,'bytes':len(data),'sha256':digest(data)} for name,data in opaque],'transcription_or_task_semantics':False}
