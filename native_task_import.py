"""Offline source-owned row jobs and description-only task import.

No native writes or provider startup. Existing renderer is isolated at its pure
function boundary because importing the app would load dotenv/provider clients.
"""
import ast
import io
import json
import math
import re
import unicodedata
from pathlib import Path
from xml.etree import ElementTree as ET
import cairosvg
from rmscene.scene_stream import read_blocks,SceneLineItemBlock
from native_checkbox_mapping import detect,project,digest,canonical,Refused
from native_checkbox_binding import bind,reconcile,marker,active_native_inventory

DESCRIPTION_CONTEXT='Return only the one-line description in this isolated row. No checkbox, list syntax, identity, task marker, metadata, or extra rows.'

def _existing_renderer(page):
    path=Path(__file__).with_name('remarkable_to_obsidian.py');raw=path.read_bytes();tree=ast.parse(raw)
    function,=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='_render_rm_to_svg']
    constants={}
    for node in tree.body:
        if isinstance(node,ast.Assign):
            for name in node.targets:
                if isinstance(name,ast.Name) and name.id in ('RM_WIDTH','RM_HEIGHT'):constants[name.id]=ast.literal_eval(node.value)
    namespace=dict(constants,Path=Path,io=io,read_blocks=read_blocks,SceneLineItemBlock=SceneLineItemBlock)
    exec(compile(ast.Module(body=[function],type_ignores=[]),str(path),'exec'),namespace)
    class NativeBytes:
        def read_bytes(self):return page
    svg=namespace['_render_rm_to_svg'](NativeBytes())
    return svg,constants,{'file_sha256':digest(raw),'function_ast_sha256':digest(ast.dump(function).encode()),'adapter':'validated-flat-v6-source/unchanged-render-function/svg-viewport/cairosvg-v1'}

def _expanded(stroke):
    x,y,r,b=stroke['bounds'];m=stroke['footprint'];return [x-m,y-m,r+m,b+m]
def _intersects(a,b):return min(a[2],b[2])>max(a[0],b[0]) and min(a[3],b[3])>max(a[1],b[1])
def _union(boxes):return [min(b[0] for b in boxes),min(b[1] for b in boxes),max(b[2] for b in boxes),max(b[3] for b in boxes)]

def _single_label_line(labels,height):
    total=_union([v['bounds'] for v in labels])
    if total[3]-total[1]>1.35*height:raise Refused('wrapped/overlapping label extent')
    pending=set(range(len(labels)));components=[]
    while pending:
        group={pending.pop()};front=list(group)
        while front:
            a=labels[front.pop()]['bounds']
            adjacent={i for i in pending if max(a[0],labels[i]['bounds'][0])-min(a[2],labels[i]['bounds'][2])<=.12*height and max(a[1],labels[i]['bounds'][1])-min(a[3],labels[i]['bounds'][3])<=.12*height}
            pending-=adjacent;group|=adjacent;front.extend(adjacent)
        components.append(_union([labels[i]['bounds'] for i in group]))
    components.sort(key=lambda b:b[0])
    if max(b[1] for b in components)>min(b[3] for b in components):raise Refused('stacked/wrapped label components')
    for i,a in enumerate(components):
        if i and a[0]-components[i-1][2]>2*height:raise Refused('multicolumn/disconnected description')

def prepare_jobs(source):
    report=detect(**source);candidates=sorted(report['candidates'],key=lambda c:c['bounds'][1])
    if not candidates or any(c['state']=='unknown' for c in candidates):raise Refused('no unambiguous source task rows')
    content=json.loads(source['content']);entry=next(p for p in content['cPages']['pages'] if p['id']==source['page_id'])
    if 'deleted' in entry and (not isinstance(entry['deleted'],dict) or entry['deleted'].get('value') is not False):raise Refused('deleted/unknown source page')
    strokes,_,_,_,_=project(source['page']);scales={f'{b.item.item_id.part1}:{b.item.item_id.part2}':b.item.value.thickness_scale for b in read_blocks(io.BytesIO(source['page'])) if isinstance(b,SceneLineItemBlock) and b.item.value is not None}
    for stroke in strokes:
        if len(stroke['points'])<2:raise Refused('single-point ink cannot use existing renderer')
        stroke['footprint']=max(stroke['margin'],max(1.0,scales[stroke['id']]*2)/2+1)
    byid={v['id']:v for v in strokes};owned={c['anchor']:list(c['outline_ids'])+c['mark_ids'] for c in candidates};reserved=[i for ids in owned.values() for i in ids]
    if len(reserved)!=len(set(reserved)):raise Refused('shared native row ink')
    corridors=[]
    for c in candidates:
        x,y,r,b=c['bounds'];h=b-y;corridors.append((y-.4*h,b+.4*h))
    if any(min(a[1],b[1])>max(a[0],b[0]) for i,a in enumerate(corridors) for b in corridors[i+1:]):raise Refused('overlapping/wrapped row corridors')
    width=min(c['bounds'][2]-c['bounds'][0] for c in candidates)
    if any(abs(a['bounds'][side]-b['bounds'][side])>.25*width for i,a in enumerate(candidates) for b in candidates[i+1:] for side in (0,2)):raise Refused('multiple checkbox columns')
    labels={c['anchor']:[] for c in candidates}
    for stroke in strokes:
        if stroke['id'] in reserved:continue
        box=_expanded(stroke);owners=[]
        for c,band in zip(candidates,corridors):
            if box[0]>c['bounds'][2] and band[0]<=box[1] and box[3]<=band[1]:owners.append(c['anchor'])
        if len(owners)!=1:raise Refused('unowned/ambiguous source row ink')
        labels[owners[0]].append(stroke)
    svg,dimensions,provenance=_existing_renderer(source['page']);root=ET.fromstring(svg)
    if len(root.findall('{http://www.w3.org/2000/svg}path'))!=len(strokes):raise Refused('renderer/projection ink mismatch')
    viewport=[float(v) for v in root.attrib['viewBox'].split()];jobs=[]
    for c in candidates:
        label=labels[c['anchor']];box=c['bounds'];height=box[3]-box[1]
        if not label or min(v['bounds'][0] for v in label)-box[2]>1.5*(box[2]-box[0]):raise Refused('missing/detached row description')
        _single_label_line(label,height)
        ids=owned[c['anchor']]+[v['id'] for v in label];crop=_union([_expanded(byid[i]) for i in ids]);crop=[crop[0]-4,crop[1]-4,crop[2]+4,crop[3]+4]
        if any(_intersects(crop,_expanded(v)) for v in strokes if v['id'] not in ids):raise Refused('crop includes foreign row ink')
        x=crop[0]+dimensions['RM_WIDTH']/2;y=crop[1]+dimensions['RM_HEIGHT']/2;w=crop[2]-crop[0];h=crop[3]-crop[1]
        if x<viewport[0] or y<viewport[1] or x+w>viewport[0]+viewport[2] or y+h>viewport[1]+viewport[3]:raise Refused('crop outside existing renderer viewport')
        row=ET.fromstring(svg);row.set('viewBox',f'{x} {y} {w} {h}');row.set('width',str(math.ceil(w)));row.set('height',str(math.ceil(h)))
        row_svg=ET.tostring(row);png=cairosvg.svg2png(bytestring=row_svg)
        metadata={'document_id':report['document_id'],'page_id':report['page_id'],'anchor':c['anchor'],'revision':report['revision'],'outline':c['outline'],'native_crop':crop,'row_ink_ids':sorted(ids),'label_ids':sorted(v['id'] for v in label),'renderer':provenance,'svg_sha256':digest(row_svg),'png_sha256':digest(png)}
        jobs.append({'job_id':digest(b'native-description-job-v1\0'+canonical(metadata)),'metadata':metadata,'svg':row_svg,'png':png})
    return jobs

def _validated_jobs(source,jobs):
    expected=prepare_jobs(source)
    if not isinstance(jobs,list) or len(jobs)!=len(expected) or any(not isinstance(j,dict) or set(j)!={'job_id','metadata','svg','png'} for j in jobs):raise Refused('missing/malformed jobs')
    supplied={j['job_id']:j for j in jobs}
    if len(supplied)!=len(jobs) or supplied!={j['job_id']:j for j in expected}:raise Refused('wrong/stale/corrupt source jobs/assets')
    return expected

def _description(text):
    if not isinstance(text,str) or not text or len(text)>500 or text!=text.strip() or text.splitlines()!=[text] or any(unicodedata.category(c).startswith('C') for c in text):raise Refused('description must be bounded single-line text')
    if any(c in text for c in '<>[]`') or re.search(r'rm-task\s*:',text,re.I):raise Refused('task marker/structured text injection')
    return text

def transcribe_jobs(source,jobs,transcriber,*,anchors=None):
    expected=_validated_jobs(source,jobs)
    if anchors is not None and (not isinstance(anchors,set) or not anchors<={j['metadata']['anchor'] for j in expected}):raise Refused('invalid transcription selection')
    results=[]
    for job in expected:
        if anchors is not None and job['metadata']['anchor'] not in anchors:continue
        # Only immutable image bytes and fixed description instruction cross this boundary.
        text=_description(transcriber(job['png'],context=DESCRIPTION_CONTEXT))
        results.append({'job_id':job['job_id'],'context_sha256':digest(canonical(job['metadata'])),'description':text})
    return results

def import_note(note,source,jobs,results,expected_note_sha256,*,known_records=None):
    """Only validated durable provenance may authorize a mixed additive batch.

    Stateless callers retain the original all-or-none contract. Known rows are
    validated before additions and never need replacement descriptions.
    """
    if not isinstance(note,str) or digest(note.encode())!=expected_note_sha256:raise Refused('stale copied note')
    jobs=_validated_jobs(source,jobs);expected={j['job_id']:j for j in jobs};descriptions={}
    if not isinstance(results,list):raise Refused('missing job results')
    for result in results:
        if not isinstance(result,dict) or set(result)!={'job_id','context_sha256','description'}:raise Refused('wrong job result schema')
        key=result['job_id']
        if key not in expected or key in descriptions or result['context_sha256']!=digest(canonical(expected[key]['metadata'])):raise Refused('wrong/stale/duplicate job result')
        descriptions[key]=_description(result['description'])
    report=detect(**source);ending='\r\n' if '\r\n' in note else '\n'
    known=set()
    if known_records is not None:
        reconcile(note,source,known_records,report['revision'])
        known={r['anchor'] for r in known_records}
        active_native_inventory(note,known_records)
    required={j['job_id'] for j in jobs if j['metadata']['anchor'] not in known}
    if set(descriptions) not in [required,set(expected)]:raise Refused('missing job results')
    # Check the whole current set before absence can authorize any new rows.
    present=[marker(report,job['metadata']['anchor']) in note for job in jobs]
    if known_records is None and any(present) and not all(present):raise Refused('partial existing native task set')
    if not note:note=f'---{ending}remarkable_id: "{source["document_id"]}"{ending}---{ending}{ending}'
    selections=[]
    for job in jobs:
        token=marker(report,job['metadata']['anchor']);rows=[i+1 for i,line in enumerate(note.splitlines(keepends=True)) if token in line]
        if len(rows)>1:raise Refused('duplicate existing native task')
        if rows:row=rows[0]
        else:
            if not note.endswith(('\n','\r')):note+=ending
            row=len(note.splitlines())+1;note+='- [ ] '+descriptions[job['job_id']]+ending
        selections.append({'anchor':job['metadata']['anchor'],'row':row})
    bound,records=bind(note,source,selections,report['revision'],digest(note.encode()))
    return reconcile(bound,source,records,report['revision']),records
