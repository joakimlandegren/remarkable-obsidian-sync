"""Explicit marked-checkbox projection; no detection, file IO, OCR or transport."""
import re

class BindingError(ValueError):
    pass


def task_lines(markdown):
    """Yield every line with the existing flat-task match, or None if inactive."""
    offset=0;fence=None;frontmatter=False
    for number,line in enumerate(markdown.splitlines(keepends=True)):
        stripped=line.lstrip()
        if number==0 and line.strip()=='---':frontmatter=True
        elif frontmatter and line.strip()=='---':frontmatter=False
        opening=re.match(r'(`{3,}|~{3,})',stripped)
        if opening:
            token=opening.group(1)
            if fence is None:fence=(token[0],len(token))
            elif token[0]==fence[0] and len(token)>=fence[1]:fence=None
        match=re.match(r'^ {0,3}[-*] \[([ xX])\] ',line)
        yield offset,line,None if frontmatter or fence is not None else match
        offset+=len(line)


def normalize_generated_tasks(markdown: str) -> str:
    """Normalize only generated, active flat task prefixes; never existing notes."""
    changes=[]
    for offset,line,match in task_lines(markdown):
        # The active scanner deliberately rejects unknown statuses. Probe a
        # same-length canonical prefix to reuse its fence/frontmatter rules.
        glyph=re.match(r'^ {0,3}[-*] \[✓\] ',line)
        if glyph:
            position=offset+line.index('✓')
            probe=markdown[:position]+'x'+markdown[position+1:]
            if any(o==offset and m for o,_,m in task_lines(probe)):changes.append(position)
    for position in reversed(changes):markdown=markdown[:position]+'x'+markdown[position+1:]
    return markdown


def bound_statuses(markdown: str, markers) -> dict[str, tuple[int, bool]]:
    """Accept flat marked tasks with 0–3 leading spaces, never tabs or 4+ spaces.

    Unsupported indentation refuses; this is not nested-list/CommonMark parsing.
    Missing, duplicated and non-task markers also refuse.
    """
    positions={}
    for offset,line,match in task_lines(markdown):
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
