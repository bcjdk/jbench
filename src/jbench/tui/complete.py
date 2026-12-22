"""Console completion, derived from the Click command tree (no hand-written command list)."""
from collections.abc import Iterable

import click

from ..cli.commands import cli
from ..config import ALIAS_RE
from ..links import ISSUE_RE, PROJECT_RE
from ..requests import CommandRequest

_PROJECT_FLAGS = {"-p", "--project"}


def _is_project_ref(k: str) -> bool:
    return bool(PROJECT_RE.fullmatch(k) or ALIAS_RE.fullmatch(k))


def _standalone_only() -> set[str]:
    return {c.__name__.removesuffix("Request").lower() for c in CommandRequest.__subclasses__()
            if c.scope == "standalone"}


def complete(line: str, cursor: int, issue_keys: Iterable[str],
             project_keys: Iterable[str]) -> list[str]:
    """Candidates for the word ending at `cursor` (text after the cursor is ignored)."""
    head = line[:cursor]
    words = head.split()
    word = "" if not words or head[-1].isspace() else words.pop()
    cmd: click.Command = cli
    npos, skip = 0, False  # positional words given to the resolved command
    for w in words:
        if isinstance(cmd, click.Group) and (sub := cmd.commands.get(w)):
            if cmd is cli and w in _standalone_only():
                return []
            cmd, npos = sub, 0
        elif skip:
            skip = False
        elif w.startswith("-"):
            opt = next((p for p in cmd.params if isinstance(p, click.Option)
                        and w in (*p.opts, *p.secondary_opts)), None)
            skip = opt is not None and not opt.is_flag
        else:
            npos += 1
    prev = words[-1] if words else ""
    args = [p for p in cmd.params if isinstance(p, click.Argument)]
    arg = args[npos] if npos < len(args) else None
    if prev in _PROJECT_FLAGS:
        pool = list(project_keys)
    elif word.startswith("-"):
        pool = [o for p in cmd.params if isinstance(p, click.Option)
                for o in (*p.opts, *p.secondary_opts)]
    elif isinstance(cmd, click.Group):
        pool = [n for n in cmd.commands if cmd is not cli or n not in _standalone_only()]
    elif arg is not None and isinstance(arg.type, click.Choice):
        pool = list(arg.type.choices)
    elif arg is not None and arg.name == "command":
        pool = [n for n in cli.commands if n not in _standalone_only()]
    elif arg is not None and arg.name == "key":
        pool = [k for k in issue_keys if ISSUE_RE.fullmatch(k)]
    elif arg is not None and arg.name == "ref":
        pool = [k for k in issue_keys if ISSUE_RE.fullmatch(k)] + [
            k for k in project_keys if _is_project_ref(k)]
    else:
        pool = []
    if prev in _PROJECT_FLAGS:
        pool = [k for k in pool if _is_project_ref(k)]
    return sorted({p for p in pool if p.startswith(word)})
