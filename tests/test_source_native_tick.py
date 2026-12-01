"""Source-driven completion on synthetic native scenes; no device fixtures."""
import pytest
from native_scenes import scene, encode
from native_checkbox_mapping import detect, Refused
from source_native_tick import apply
import reviewed_native as native


@pytest.mark.parametrize('actor,x,y', [(7, 20, 40), (31, -400, 100), (63, 170, -220)])
def test_completion_preserves_native_frames_and_replays(tmp_path, actor, x, y):
    source, _, _ = scene(actor=actor, x=x, y=y, rows=2)
    report = detect(**source)
    target = report['candidates'][0]
    folder = tmp_path / 'native'
    result, status = apply(source, target['anchor'], report['revision'], folder)
    assert status == 'created'
    fresh_source = dict(source, page=result)
    fresh = detect(**fresh_source)
    expected = {c['anchor']: c['state'] for c in report['candidates']}
    expected[target['anchor']] = 'checked'
    assert {c['anchor']: c['state'] for c in fresh['candidates']} == expected
    before, after = native.frames(source['page']), native.frames(result)
    assert before[1:] == after[1:-1]
    assert native.registrations(after[0][1])[:-1] == native.registrations(before[0][1])
    assert apply(source, target['anchor'], report['revision'], folder) == (result, 'verified_noop')
    assert apply(fresh_source, target['anchor'], fresh['revision'], folder) == (result, 'verified_noop')


def test_stale_revision_and_actor_collision_refuse_before_writes(tmp_path):
    source, blocks, _ = scene()
    report = detect(**source)
    anchor = report['candidates'][0]['anchor']
    folder = tmp_path / 'native'
    with pytest.raises(Refused):
        apply(source, anchor, dict(report['revision'], page_sha256='0' * 64), folder)
    with pytest.raises(Refused):
        apply(source, anchor, report['revision'], folder, actor_uuid=str(blocks[0].author_uuids[7]))
    assert not folder.exists()


def test_opaque_native_metadata_refuses_before_writes(tmp_path):
    source, blocks, _ = scene()
    report = detect(**source)
    blocks[3].extra_data = b'synthetic-unknown-metadata'
    opaque = dict(source, page=encode(blocks))
    with pytest.raises(Refused):
        apply(opaque, report['candidates'][0]['anchor'], report['revision'], tmp_path / 'native')
    assert not (tmp_path / 'native').exists()
