from native_scenes import scene,encode
from native_checkbox_mapping import detect

def test_diagonal_self_crossing_outline_is_not_empty_box():
    source,blocks,_=scene(closed=True)
    points=blocks[5].item.value.points
    points[1].x,points[1].y=90,100
    points[2].x,points[2].y=20,100
    points[3].x,points[3].y=90,40
    report=detect(**dict(source,page=encode(blocks)))
    assert all(c['state']=='unknown' for c in report['candidates'])

def test_overwide_outline_never_means_empty():
    source,blocks,_=scene(closed=True)
    for p in blocks[5].item.value.points:p.width=200
    report=detect(**dict(source,page=encode(blocks)))
    assert [c['state'] for c in report['candidates']]==['unknown']
