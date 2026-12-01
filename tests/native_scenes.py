"""Synthetic native scenes ONLY. Not an editor for supplied/native device pages."""
import io,json
from uuid import uuid4
from rmscene import scene_stream as s,scene_items as si
from rmscene.crdt_sequence import CrdtSequenceItem
from rmscene.tagged_block_common import CrdtId,LwwValue

def encode(blocks):
    out=io.BytesIO();s.write_blocks(out,blocks);return out.getvalue()

def scene(*,checked=False,closed=False,actor=7,start=101,x=20,y=40,author=None,doc=None,page=None,rows=1):
    author=author or uuid4();doc=doc or str(uuid4());page=page or str(uuid4())
    root=CrdtId(0,1);layer=CrdtId(0,211);zero=CrdtId(0,0)
    blocks=[s.AuthorIdsBlock({actor:author}),s.SceneTreeBlock(layer,zero,True,root),s.TreeNodeBlock(si.Group(root)),s.TreeNodeBlock(si.Group(layer)),s.SceneGroupItemBlock(root,CrdtSequenceItem(CrdtId(0,213),zero,zero,0,layer))]
    left=zero; counter=start; outlines=[]
    def line(points):
        nonlocal left,counter
        item=CrdtId(actor,counter);counter+=1
        value=si.Line(si.PenColor.BLACK,si.Pen.FINELINER_2,[si.Point(px,py,0,0,16,128) for px,py in points],1.0,0.0)
        blocks.append(s.SceneLineItemBlock(layer,CrdtSequenceItem(item,left,zero,0,value)));left=item;return item
    for row in range(rows):
        yy=y+row*160
        if closed: ids=[line([(x,yy),(x+70,yy),(x+70,yy+60),(x,yy+60),(x,yy)])]
        else: ids=[line([(x+20,yy),(x,yy),(x,yy+60),(x+20,yy+60)]),line([(x+80,yy),(x+100,yy),(x+100,yy+60),(x+80,yy+60)])]
        outlines.append(ids)
        if checked:line([(x+30,yy+35),(x+45,yy+50),(x+65,yy-30)])
    source={'document_id':doc,'page_id':page,'content':json.dumps({'fileType':'notebook','cPages':{'pages':[{'id':page}]}}).encode(),'page':encode(blocks)}
    return source,blocks,outlines
