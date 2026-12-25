"""The form of every answer: text with the revision on top, cut to a size
a client can take, and errors as JSON with code, message and candidates."""

import json
from typing import Iterable

from authoring.errors import AuthoringError

#: Characters of one answer. Outlines and field lists have about 2.5 to 3
#: characters a token, so this is about 6k to 7k tokens.
LIMIT = 18000
#: Characters of one line, so that no single one fills an answer.
LINE_LIMIT = 4000


def answer(text: str, project=None, from_line: int = 1,
           narrow: str = "") -> str:
    """``text`` from a line on, as much as fits. The end says how much is
    missing and how to get it; ``narrow`` is a better way than reading on."""
    lines = text.split("\n")
    if from_line > len(lines):
        raise AuthoringError("no_such_line", f"The answer has "
                             f"{len(lines)} lines, not {from_line}")
    out = [f"project {project.name}, revision {project.revision}"] \
        if project else []
    if from_line > 1:
        out.append(f"(from line {from_line} of {len(lines)})")
    size = sum(map(len, out))
    for number, line in enumerate(lines[from_line - 1:], from_line):
        if len(line) > LINE_LIMIT:
            line = f"{line[:LINE_LIMIT]} (line cut, " \
                f"{len(line) - LINE_LIMIT} more characters)"
        size += len(line) + 1
        if size > LIMIT:
            out.append(f"(cut: {len(lines) - number + 1} of {len(lines)} "
                       f"lines are missing. Go on with from_line={number}"
                       f"{', or ' + narrow if narrow else ''})")
            break
        out.append(line)
    return "\n".join(out)


def error_text(code: str, message: str, candidates: Iterable[str] = ()) -> str:
    error = {"code": code, "message": message}
    if candidates:
        error["candidates"] = list(candidates)
    return json.dumps(error, ensure_ascii=False)
