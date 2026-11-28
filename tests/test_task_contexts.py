"""Active-prefix and identity semantics shared by native CLI and generated text."""
import json
import pytest
from bound_tasks import BindingError, bound_statuses, normalize_generated_tasks, task_lines
from test_checkbox_copy_cli import invoke, notebook
from native_checkbox_mapping import detect


CONTEXTS = [
    ('<!--\n', '-->\n'),
    ('%%\n', '%%\n'),
    ('<div>\n', '</div>\n\n'),
    ('<custom-element>\n', '</custom-element>\n\n'),
    ('<script>\n', '</script>\n'),
    ('<style>\n', '</style>\n'),
    ('<pre>\n', '</pre>\n'),
    ('<textarea>\n', '</textarea>\n'),
    ('<?instruction\n', '?>\n'),
    ('<!DECLARATION\n', '>\n'),
    ('<![CDATA[\n', ']]>\n'),
]
TOKEN = '<!-- rm-task:native-v1:unit -->'


@pytest.mark.parametrize('opening,closing', CONTEXTS)
def test_initial_cli_adoption_refuses_inactive_examples(tmp_path, monkeypatch, capsys, opening, closing):
    source, archive, note = notebook(tmp_path)
    lines = note.read_text().splitlines(keepends=True)
    note.write_text(''.join(lines[:4])+opening+''.join(lines[4:])+closing)
    anchor = detect(**source)['candidates'][0]['anchor']
    common = ['--archive',archive,'--note',note,'--page-id',source['page_id']]
    preview = invoke(monkeypatch,capsys,'--checkbox-copy','preview',*common)
    assert preview['rows'] == []
    binding = tmp_path/'binding.json'
    before = {p.name:p.read_bytes() for p in tmp_path.iterdir()}
    with pytest.raises(SystemExit) as refused:
        invoke(monkeypatch,capsys,'--checkbox-copy','adopt',*common,'--bind','6:'+anchor,
               '--binding',binding,'--confirm',preview['confirmation'],'--exclusive-copy')
    assert refused.value.code == 2
    assert before == {p.name:p.read_bytes() for p in tmp_path.iterdir()}


@pytest.mark.parametrize('opening,closing', CONTEXTS)
def test_bound_row_later_hidden_refuses_cli_before_effects(tmp_path, monkeypatch, capsys, opening, closing):
    source, archive, note = notebook(tmp_path)
    binding = tmp_path/'binding.json'
    common = ['--archive',archive,'--note',note,'--page-id',source['page_id'],'--binding',binding]
    anchors = [c['anchor'] for c in detect(**source)['candidates']]
    selections = ['--bind','5:'+anchors[0],'--bind','6:'+anchors[1]]
    preview = invoke(monkeypatch,capsys,'--checkbox-copy','preview',*common,*selections)
    invoke(monkeypatch,capsys,'--checkbox-copy','adopt',*common,*selections,
           '--confirm',preview['confirmation'],'--exclusive-copy')
    active = invoke(monkeypatch,capsys,'--checkbox-copy','preview',*common)
    assert len(active['rows']) == 2  # Inline generated binding comments are active.
    lines = note.read_text().splitlines(keepends=True)
    lines[4] = opening+lines[4]+closing
    note.write_text(''.join(lines))
    before = {p.name:p.read_bytes() for p in tmp_path.iterdir()}
    for mode, extra in [('preview', []), ('apply', ['--output',tmp_path/'output',
                        '--confirm',active['confirmation'],'--exclusive-copy'])]:
        with pytest.raises(SystemExit) as refused:
            invoke(monkeypatch,capsys,'--checkbox-copy',mode,*common,*extra)
        assert refused.value.code == 2
        assert before == {p.name:p.read_bytes() for p in tmp_path.iterdir()}


@pytest.mark.parametrize('opening,closing', CONTEXTS)
def test_generated_glyph_in_hidden_content_is_byte_preserved(opening, closing):
    example = '- [✓] example ✅ 2026-11-28\n'
    markdown = opening+example+closing+'- [✓] visible '+TOKEN+'\n'
    assert normalize_generated_tasks(markdown) == opening+example+closing+'- [x] visible '+TOKEN+'\n'


@pytest.mark.parametrize('description', [
    'visible '+TOKEN,
    'visible <!-- unrelated comment --> '+TOKEN,
    'visible %% hidden description %% '+TOKEN,
    'visible `example <!-- not identity -->` '+TOKEN,
])
def test_standalone_marker_after_active_prefix_is_accepted(description):
    line = '- [x] '+description+'\n'
    assert bound_statuses(line,[TOKEN]) == {TOKEN:(3,True)}
    generated = line.replace('[x]','[✓]',1)
    assert normalize_generated_tasks(generated) == line


@pytest.mark.parametrize('description', [
    '<!-- hidden '+TOKEN+' -->',
    '\\'+TOKEN,
    '%% hidden '+TOKEN+' %%',
    '`'+TOKEN+'`',
    '<code>'+TOKEN+'</code>',
    '<span hidden>'+TOKEN+'</span>',
    '<span title="'+TOKEN+'">description</span>',
])
def test_active_prefix_does_not_authorize_hidden_marker(description):
    line = '- [x] '+description+'\n'
    with pytest.raises(BindingError):bound_statuses(line,[TOKEN])


@pytest.mark.parametrize('opening', ['<!--\n','%%\n','<pre>\n','<div>\n','<?x\n','<![CDATA[\n'])
def test_unclosed_context_never_authorizes_or_normalizes_tasks(opening):
    text = opening+'- [✓] hidden\n- [x] bound '+TOKEN+'\n'
    assert normalize_generated_tasks(text) == text
    assert all(match is None for _,_,match in task_lines(text))
    with pytest.raises(BindingError):bound_statuses(text,[TOKEN])


def test_comment_syntax_in_fenced_examples_does_not_hide_later_task():
    example = '```html\n<!--\n%%\n<div>\n```\n'
    line = '- [✓] actual '+TOKEN+'\n'
    assert normalize_generated_tasks(example+line) == example+line.replace('[✓]','[x]')
    assert bound_statuses(example+line.replace('[✓]','[x]'),[TOKEN])[TOKEN][1]


@pytest.mark.parametrize('opening', ['<div title="unfinished\n', '- prose <span title="unfinished\n'])
def test_ambiguous_multiline_html_cannot_reactivate_at_blank_line(opening):
    text=opening+'\n- [✓] hidden in unsupported attribute\n- [x] bound '+TOKEN+'\n\">\n- [✓] still ambiguous\n'
    assert normalize_generated_tasks(text)==text
    with pytest.raises(BindingError):bound_statuses(text,[TOKEN])


@pytest.mark.parametrize('wrap', ['%% {} %%', '`{}`', '<!-- outer {} -->'])
def test_cli_active_prefix_cannot_reuse_hidden_binding_marker(tmp_path, monkeypatch, capsys, wrap):
    source,archive,note=notebook(tmp_path)
    binding=tmp_path/'binding.json'
    common=['--archive',archive,'--note',note,'--page-id',source['page_id'],'--binding',binding]
    anchor=detect(**source)['candidates'][0]['anchor']
    preview=invoke(monkeypatch,capsys,'--checkbox-copy','preview',*common,'--bind','5:'+anchor)
    invoke(monkeypatch,capsys,'--checkbox-copy','adopt',*common,'--bind','5:'+anchor,
           '--confirm',preview['confirmation'],'--exclusive-copy')
    token=json.loads(binding.read_bytes())['records'][0]['marker']
    note.write_text(note.read_text().replace(token,wrap.format(token)))
    before={p.name:p.read_bytes() for p in tmp_path.iterdir()}
    with pytest.raises(SystemExit) as refused:
        invoke(monkeypatch,capsys,'--checkbox-copy','preview',*common)
    assert refused.value.code==2
    assert before=={p.name:p.read_bytes() for p in tmp_path.iterdir()}
