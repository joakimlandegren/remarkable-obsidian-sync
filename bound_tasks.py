"""Explicit marked-checkbox projection; no detection, file IO, OCR or transport."""
import re

class BindingError(ValueError):
    pass


def _inline_context(line, hidden):
    """Return visible characters and standalone comments, retaining open contexts.

    A binding comment is eligible only as its own complete, top-level comment,
    never because its bytes occur inside another comment, code or HTML tag.
    """
    visible=set();comments=set();position=0;ambiguous=False
    while position<len(line):
        if hidden:
            kind,end=hidden
            if kind=='unsupported':break
            if kind=='code':
                closing=re.search(r'(?<!`)'+re.escape(end)+r'(?!`)',line[position:])
                finish=position+closing.end() if closing else None
            else:
                closing=line.find(end,position)
                finish=closing+len(end) if closing>=0 else None
            if finish is None:break
            position=finish;hidden=None
            continue
        if line.startswith('<!--',position):
            end=line.find('-->',position+4)
            if end<0:
                hidden=('comment','-->');ambiguous=True
                break
            if position and line[position-1]=='\\':ambiguous=True
            else:comments.add((position,end+3))
            position=end+3
        elif line.startswith('%%',position):
            hidden=('obsidian','%%');position+=2
        elif line[position]=='`':
            opening=re.match(r'`+',line[position:])
            assert opening is not None
            token=opening.group()
            hidden=('code',token);position+=len(token)
        elif line[position]=='<':
            # Unsupported inline HTML is not an identity-bearing task row.
            # Consume quoted attributes as one tag, including any fake marker.
            ambiguous=True;quote=None;position+=1
            while position<len(line):
                char=line[position];position+=1
                if quote:
                    if char==quote:quote=None
                elif char in ('"',"'"):quote=char
                elif char=='>':break
            else:
                # Unknown multiline attributes cannot be safely resumed at a
                # later '>' (which may itself be quoted). Refuse to EOF.
                hidden=('unsupported','')
        else:
            visible.add(position);position+=1
    return visible,comments,hidden,ambiguous


def task_lines(markdown, *, markers=(), statuses=' xX'):
    """Yield flat tasks only with active prefixes and unambiguous marker spans.

    Exclude frontmatter, fences, HTML raw blocks/comments and Obsidian %% comments.
    Generic HTML blocks end on a blank line (Markdown semantics); script/style/
    pre/textarea, declarations, CDATA and processing instructions use terminators.
    Unsupported inline HTML and incomplete inline syntax conservatively refuse a
    row rather than guessing. This is not a general Markdown/HTML renderer.
    """
    offset=0;fence=None;frontmatter=False;block=None;hidden=None
    pattern=re.compile(r'^ {0,3}[-*] \[(['+re.escape(statuses)+r'])\] ')
    for number,line in enumerate(markdown.splitlines(keepends=True)):
        match=None;stripped=line.lstrip()
        if number==0 and line.strip()=='---':frontmatter=True
        elif frontmatter:
            if line.strip()=='---':frontmatter=False
        elif fence:
            closing=re.match(re.escape(fence[0])+r'{'+str(fence[1])+r',}\s*$',stripped)
            if closing:fence=None
        else:
            opening=re.match(r'(`{3,}|~{3,})',stripped) if not hidden and not block else None
            if opening:
                token=opening.group(1);fence=(token[0],len(token))
            else:
                if not hidden and not block:
                    raw=re.match(r'^ {0,3}<(script|style|pre|textarea)(?=[\s>/])',line,re.I)
                    if raw:block=re.compile(r'</'+raw.group(1)+r'\s*>',re.I)
                    elif re.match(r'^ {0,3}<\?',line):block=re.compile(r'\?>')
                    elif re.match(r'^ {0,3}<!\[CDATA\[',line):block=re.compile(r'\]\]>')
                    elif re.match(r'^ {0,3}<![A-Z]',line):block=re.compile('>')
                    elif re.match(r'^ {0,3}</?[A-Za-z][A-Za-z0-9-]*(?=[\s>/])',line):
                        _,_,unfinished,_=_inline_context(line,None)
                        block=re.compile(r'(?!)') if unfinished else 'blank'
                if block:
                    ended=not line.strip() if block=='blank' else block.search(line)
                    if ended:block=None
                else:
                    was_hidden=hidden is not None
                    visible,comments,hidden,ambiguous=_inline_context(line,hidden)
                    candidate=pattern.match(line)
                    if candidate and not was_hidden and not hidden and not ambiguous:
                        prefix=range(candidate.start(),candidate.end())
                        if all(i in visible for i in prefix):match=candidate
                    for marker in markers:
                        if marker not in line:continue
                        start=line.find(marker);end=start+len(marker)
                        eligible=((start,end) in comments if marker.startswith('<!--')
                                  else all(i in visible for i in range(start,end)))
                        if not eligible:match=None
        yield offset,line,match
        offset+=len(line)


def normalize_generated_tasks(markdown: str) -> str:
    """Normalize only generated, active flat task prefixes; never existing notes."""
    changes=[offset+match.start(1) for offset,_,match in task_lines(markdown,statuses='✓') if match]
    for position in reversed(changes):markdown=markdown[:position]+'x'+markdown[position+1:]
    return markdown


def bound_statuses(markdown: str, markers) -> dict[str, tuple[int, bool]]:
    """Accept flat marked tasks with 0–3 leading spaces, never tabs or 4+ spaces.

    Unsupported indentation refuses; this is not nested-list/CommonMark parsing.
    Missing, duplicated and non-task markers also refuse.
    """
    positions={}
    for offset,line,match in task_lines(markdown,markers=markers):
        for marker in markers:
            if marker not in line:continue
            if line.count(marker)!=1 or marker in positions:raise BindingError('duplicate bound task marker')
            if not match:raise BindingError('marker is not an active checkbox')
            positions[marker]=(offset+match.start(1),match.group(1).lower()=='x')
    if set(positions)!=set(markers):raise BindingError('missing bound task marker')
    return positions


def complete_bound_tasks(markdown: str, completions: dict[str,bool]) -> str:
    if any(type(value) is not bool for value in completions.values()):raise BindingError('unknown completion state')
    positions=bound_statuses(markdown,completions)
    changes=[positions[marker][0] for marker,done in completions.items() if done and not positions[marker][1]]
    for index in sorted(changes,reverse=True):markdown=markdown[:index]+'x'+markdown[index+1:]
    return markdown
