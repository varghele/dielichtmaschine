"""The form of every answer: text with the revision on top, cut to a size
a client can take, and errors as JSON with code, message and candidates."""

import json
from typing import Iterable, Optional

from authoring.errors import AuthoringError
from authoring.project_store import SHORTEST_REVISION

#: Characters of one answer. Outlines and field lists have about 2.5 to 3
#: characters a token, so this is about 6k to 7k tokens.
LIMIT = 18000
#: Characters of one line, so that no single one fills an answer.
LINE_LIMIT = 4000


def answer(text: str, project=None, from_line: Optional[int] = 1,
           narrow: str = "") -> str:
    """``text`` from a line on, as much as fits. The end says how much is
    missing and how to get it; ``project`` has a name and a revision, and
    ``narrow`` is a better way than reading on, or the only one when
    ``from_line`` is None."""
    ways = [narrow] if narrow else []
    more = from_line is not None
    from_line = from_line or 1
    lines = text.split("\n")
    if from_line > len(lines):
        raise AuthoringError("no_such_line", f"The answer has "
                             f"{len(lines)} lines, not {from_line}")
    # A whole hash costs a model 40 tokens each time it writes it.
    out = [f"project {project.name}, revision "
           f"{project.revision[:SHORTEST_REVISION]}"] if project else []
    if from_line > 1:
        out.append(f"(from line {from_line} of {len(lines)})")
    size = sum(map(len, out))
    for number, line in enumerate(lines[from_line - 1:], from_line):
        if len(line) > LINE_LIMIT:
            line = f"{line[:LINE_LIMIT]} (line cut, " \
                f"{len(line) - LINE_LIMIT} more characters)"
        size += len(line) + 1
        if size > LIMIT:
            if more:
                ways.insert(0, f"go on with from_line={number}")
            out.append(f"(cut: {len(lines) - number + 1} of {len(lines)} "
                       f"lines are missing; {', or '.join(ways)})")
            break
        out.append(line)
    return "\n".join(out)


def error_text(code: str, message: str, candidates: Iterable[str] = ()) -> str:
    error = {"code": code, "message": message}
    if candidates:
        error["candidates"] = list(candidates)
    return json.dumps(error, ensure_ascii=False)
