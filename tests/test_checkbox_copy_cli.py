"""Offline user-facing entrypoint, generated ordinary native notebooks only."""
import io
import json
import sys
import zipfile
from pathlib import Path
import pytest
from native_scenes import scene
from native_checkbox_mapping import detect, digest
import remarkable_to_obsidian as app


def invoke(monkeypatch, capsys, *args):
    monkeypatch.setattr(sys, 'argv', ['remarkable_to_obsidian.py', *map(str, args)])
    app._main()
    return json.loads(capsys.readouterr().out)


def notebook(tmp_path):
    source, _, _ = scene(rows=2)
    path = tmp_path / 'original.rmdoc'
    with zipfile.ZipFile(path, 'w') as archive:
        archive.comment = b'keep archive comment'
        archive.writestr(source['document_id']+'.content', source['content'])
        archive.writestr(source['document_id']+'.metadata', json.dumps({'visibleName':'Notebook','type':'DocumentType'}))
        archive.writestr(source['document_id']+'/'+source['page_id']+'.rm', source['page'])
        archive.writestr('unrelated.bin', b'preserve\x00\xff')
    note = tmp_path / 'legacy.md'
    note.write_text('---\nremarkable_id: "'+source['document_id']+'"\n---\n\n- [x] My edited task ✅ 2026-11-28\n- [ ] Task two\nManual prose\n')
    return source, path, note


def test_ordinary_cli_adopts_legacy_and_produces_native_copy(tmp_path, monkeypatch, capsys):
    source, archive, note = notebook(tmp_path)
    original = archive.read_bytes()
    binding = tmp_path / 'binding.json'
    common = ['--checkbox-copy', 'preview', '--archive', archive, '--note', note, '--page-id', source['page_id']]
    preview = invoke(monkeypatch, capsys, *common)
    anchor = preview['candidates'][0]['anchor']
    second = preview['candidates'][1]['anchor']
    selection = ['--bind', '5:'+anchor, '--bind', '6:'+second]
    preview = invoke(monkeypatch, capsys, *common, *selection)
    invoke(monkeypatch, capsys, *common[:1], 'adopt', *common[2:], *selection, '--binding', binding, '--confirm', preview['confirmation'], '--exclusive-copy')
    assert 'My edited task ✅ 2026-11-28' in note.read_text()
    args = ['--checkbox-copy', 'preview', *common[2:], '--binding', binding]
    preview = invoke(monkeypatch, capsys, *args)
    output = tmp_path / 'import-copy'
    apply = ['--checkbox-copy', 'apply', *common[2:], '--binding', binding, '--output', output, '--confirm', preview['confirmation'], '--exclusive-copy']
    invoke(monkeypatch, capsys, *apply)
    with zipfile.ZipFile(output/'notebook.rmdoc') as result, zipfile.ZipFile(archive) as before:
        member = source['document_id']+'/'+source['page_id']+'.rm'
        fresh = detect(**dict(source, page=result.read(member)))
        assert [c['state'] for c in fresh['candidates']] == ['checked', 'empty']
        assert result.comment == before.comment
        for name in before.namelist():
            if name != member: assert result.read(name) == before.read(name)
    assert archive.read_bytes() == original
    assert 'Manual prose' in (output/'note.md').read_text()
    snapshot = {p.name:p.read_bytes() for p in output.iterdir()}
    invoke(monkeypatch, capsys, *apply)
    assert snapshot == {p.name:p.read_bytes() for p in output.iterdir()}


def test_generated_glyph_normalization_is_narrow():
    from bound_tasks import normalize_generated_tasks
    raw = '---\n- [✓] frontmatter\n---\n- [✓] task ✅ 2026-11-28\n```\n- [✓] code\n```\n    - [✓] indented\n- [/] custom\nprose [✓]\n'
    assert normalize_generated_tasks(raw) == raw.replace('- [✓] task', '- [x] task')


def test_bound_note_is_never_regenerated_even_with_matching_hash(tmp_path):
    path = tmp_path/'note.md'
    path.write_text('- [ ] manual <!-- rm-task:native-v1:identity -->\n')
    with pytest.raises(ValueError): app._check_note_output(path, digest(path.read_bytes()))


@pytest.mark.parametrize('status', ['✓', '/', '-', '?'])
def test_unknown_legacy_status_refuses_before_adoption(tmp_path, monkeypatch, capsys, status):
    from native_checkbox_mapping import Refused
    source, archive, note = notebook(tmp_path)
    note.write_text(note.read_text().replace('[x]', '['+status+']'))
    anchor = detect(**source)['candidates'][0]['anchor']
    before = note.read_bytes()
    with pytest.raises(SystemExit) as refused:
        invoke(monkeypatch, capsys, '--checkbox-copy', 'preview', '--archive', archive, '--note', note, '--page-id', source['page_id'], '--bind', '5:'+anchor)
    assert refused.value.code == 2
    assert note.read_bytes() == before
    assert set(p.name for p in tmp_path.iterdir()) == {'legacy.md','original.rmdoc'}


def test_stale_confirmation_has_zero_effects(tmp_path, monkeypatch, capsys):
    from native_checkbox_mapping import Refused
    source, archive, note = notebook(tmp_path)
    anchor = detect(**source)['candidates'][0]['anchor']
    args = ['--archive', archive, '--note', note, '--page-id', source['page_id'], '--bind', '5:'+anchor]
    preview = invoke(monkeypatch, capsys, '--checkbox-copy','preview',*args)
    note.write_text(note.read_text()+'new manual text\n')
    before = note.read_bytes()
    with pytest.raises(SystemExit) as refused:
        invoke(monkeypatch,capsys,'--checkbox-copy','adopt',*args,'--binding',tmp_path/'binding.json','--confirm',preview['confirmation'],'--exclusive-copy')
    assert not (tmp_path/'binding.json').exists()
    assert refused.value.code == 2
    assert note.read_bytes() == before


def test_expansion_preserves_existing_geometry_and_refuses_redraw():
    from checkbox_copy import validate_additions
    from native_scenes import encode
    from native_checkbox_mapping import Refused
    from copy import deepcopy
    before, blocks, _ = scene(rows=1)
    after, _, _ = scene(rows=2, author=blocks[0].author_uuids[7], doc=before['document_id'], page=before['page_id'])
    validate_additions(before, after)
    changed = deepcopy(blocks)
    changed[-1].item.value.points[0].x += 1
    with pytest.raises(Refused):validate_additions(before,dict(before,page=encode(changed)))


def test_native_completion_wins_without_rewriting_manual_text(tmp_path, monkeypatch, capsys):
    from checkbox_copy import prepare
    source, blocks, _ = scene(checked=True,rows=2)
    output = io.BytesIO()
    with zipfile.ZipFile(output,'w') as z:
        z.writestr(source['document_id']+'.content',source['content'])
        z.writestr(source['document_id']+'.metadata','{"type":"DocumentType"}')
        z.writestr(source['document_id']+'/'+source['page_id']+'.rm',source['page'])
    text = ('---\r\nremarkable_id: "'+source['document_id']+'"\r\n---\r\n- [ ] custom description ✅ 2026-11-28\r\n').encode()
    anchor = detect(**source)['candidates'][0]['anchor']
    values = prepare(output.getvalue(),text,source['page_id'],selections=[{'row':4,'anchor':anchor}])
    from native_checkbox_binding import reconcile
    reconciled = reconcile(values[4],source,values[5],values[3]['revision'])
    assert '- [x] custom description ✅ 2026-11-28\r\n' not in reconciled  # marker follows description
    assert '- [x] custom description ✅ 2026-11-28 <!-- rm-task:' in reconciled
    assert reconciled.endswith('\r\n')


def test_known_scene_metadata_is_shape_checked():
    import struct
    from rmscene import scene_stream as s
    from source_native_tick import reviewed_scene_info
    from rmscene.tagged_block_writer import TaggedBlockWriter
    def tail(extents=(1400.,1800.)):
        stream=io.BytesIO();w=TaggedBlockWriter(stream)
        dimensions=struct.pack('<dd',*extents)
        for tag,value in ((6,bytes(32)),(7,dimensions),(8,dimensions),(9,b'\x01')):
            with w.write_subblock(tag):
                if tag!=7:
                    w.write_id(1,s.CrdtId(0,2))
                    with w.write_subblock(2):w.data.write_bytes(value)
                else:w.data.write_bytes(value)
        return stream.getvalue()
    block=object.__new__(s.SceneInfo);block.extra_data=tail()
    assert reviewed_scene_info(block)
    block.extra_data=tail((float('nan'),1800.))
    assert not reviewed_scene_info(block)
    block.extra_data=tail()+b'\x00'
    assert not reviewed_scene_info(block)


def test_incremental_explicit_adoption_retains_known_edits(tmp_path, monkeypatch, capsys):
    source, archive, note = notebook(tmp_path)
    anchors=[c['anchor'] for c in detect(**source)['candidates']]
    binding=tmp_path/'binding.json'
    common=['--archive',archive,'--note',note,'--page-id',source['page_id'],'--binding',binding]
    for row,anchor in zip((5,6),anchors):
        selected=['--bind',str(row)+':'+anchor]
        p=invoke(monkeypatch,capsys,'--checkbox-copy','preview',*common,*selected)
        invoke(monkeypatch,capsys,'--checkbox-copy','adopt',*common,*selected,'--confirm',p['confirmation'],'--exclusive-copy')
    assert len(json.loads(binding.read_bytes())['records'])==2
    assert 'My edited task ✅ 2026-11-28' in note.read_text()
    assert note.read_text().count('<!-- rm-task:')==2


def test_ordinary_sync_checks_bound_note_before_unchanged_skip(tmp_path):
    notebook={'id':'exact-id','path':'/Notebook','name':'Notebook','version':1,'modified':'same'}
    path=app._note_path(str(tmp_path),notebook);path.parent.mkdir(parents=True)
    raw='- [ ] keep <!-- rm-task:native-v1:exact -->\n'
    path.write_text(raw)
    state={'exact-id':{'version':1,'path':'/Notebook','name':'Notebook','output_hash':digest(path.read_bytes())}}
    summary=app.sync_notebooks([notebook],state,str(tmp_path),'MUST-NOT-RUN','unused',False,None,str(tmp_path/'state.json'))
    assert len(summary.errored)==1 and not summary.skipped
    assert path.read_text()==raw
    assert not (tmp_path/'state.json').exists()


def test_ambiguous_native_page_refuses_even_for_unrelated_selection(tmp_path):
    from checkbox_copy import prepare
    from native_scenes import encode
    from native_checkbox_mapping import Refused
    from rmscene import scene_stream as s, scene_items as si
    from rmscene.crdt_sequence import CrdtSequenceItem
    source,blocks,_=scene(rows=2)
    root=blocks[-1].parent_id
    line=si.Line(si.PenColor.BLACK,si.Pen.FINELINER_2,[si.Point(30,220,0,0,16,128),si.Point(50,240,0,0,16,128)],1.,0.)
    blocks.append(s.SceneLineItemBlock(root,CrdtSequenceItem(s.CrdtId(7,999),blocks[-1].item.item_id,s.CrdtId(0,0),0,line)))
    source=dict(source,page=encode(blocks))
    stream=io.BytesIO()
    with zipfile.ZipFile(stream,'w') as z:
        z.writestr(source['document_id']+'.content',source['content'])
        z.writestr(source['document_id']+'.metadata','{"type":"DocumentType"}')
        z.writestr(source['document_id']+'/'+source['page_id']+'.rm',source['page'])
    assert any(c['state']=='unknown' for c in detect(**source)['candidates'])
    with pytest.raises(Refused):prepare(stream.getvalue(),b'',source['page_id'])
