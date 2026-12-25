"""A project as a QLC+ workspace, in a new file.

The export itself is ``main.py export`` (utils/export_cli.py), run in a
child process into a folder of its own: so it is the same file byte for
byte, it can be stopped, and nothing that exists can be overwritten."""

import logging
import os
import re
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass
from typing import Callable, List, Optional

from analysis import child
from authoring.errors import AuthoringError

logger = logging.getLogger(__name__)

EXTENSION = ".qxw"
QLC_VERSIONS = ("4.14.4", "5.2.1")
_LONGEST_S = 900.0
_SPACE = "{http://www.qlcplus.org/Workspace}"
#: Fixture definitions that QLC+ does not have (utils/create_workspace.py).
_COMPANIONS = "gdtf_companion_fixtures"


@dataclass
class Exported:
    size: int
    counts: List[str]           # read from the file
    warnings: List[str]
    companions: List[str]       # names of files written beside


def export_project(path: str, revision: str, out: str,
                   qlc_version: str = QLC_VERSIONS[0],
                   cancelled: Optional[Callable[[], bool]] = None
                   ) -> Exported:
    """Write the project at ``path`` to the new file ``out``.
    ``revision``: the whole one of the project file."""
    if qlc_version not in QLC_VERSIONS:
        raise AuthoringError("bad_choice", f"The version is one of "
                             f"{', '.join(QLC_VERSIONS)}", QLC_VERSIONS)
    refuse_existing(out)
    with tempfile.TemporaryDirectory(prefix="lichtmaschine-") as folder:
        made = os.path.join(folder, "workspace" + EXTENSION)
        try:
            answer = child.run("authoring.export", {
                "project": path, "revision": revision, "out": made,
                "version": qlc_version}, _LONGEST_S, cancelled)
        except AuthoringError as error:
            if error.code != child.CRASHED:
                raise
            raise AuthoringError("export_failed", f"The export failed "
                                 f"({error})") from None
        if cancelled and cancelled():
            raise AuthoringError("cancelled", "Cancelled, nothing is written")
        with open(made, "rb") as file:
            data = file.read()
        write_new(out, data)
        warnings = [line.replace(folder + os.sep, "")
                    for line in answer["warnings"]]
        companions = _add_companions(os.path.join(folder, _COMPANIONS),
                                     os.path.dirname(out), warnings)
    with open(out, "rb") as file:
        written = file.read()
    if written != data:
        raise AuthoringError("not_kept", f"'{os.path.basename(out)}' is not "
                             f"what was written")
    return Exported(len(written), counts_of(written), warnings, companions)


def refuse_existing(out: str) -> None:
    if not os.path.lexists(out):
        return
    stem, number = out[:-len(EXTENSION)], 2
    while os.path.lexists(f"{stem}-{number}{EXTENSION}"):
        number += 1
    free = os.path.basename(f"{stem}-{number}{EXTENSION}")
    raise AuthoringError("file_exists", f"There is a file "
                         f"'{os.path.basename(out)}' already, and it is not "
                         f"overwritten. '{free}' is free", [free])


def write_new(path: str, data: bytes) -> None:
    """A file that was not there, whole or not at all."""
    try:
        with open(path, "xb") as file:
            try:
                file.write(data)
                file.flush()
            except BaseException:
                file.close()
                os.remove(path)
                raise
    except FileExistsError:
        refuse_existing(path)
        raise
    except OSError as error:
        raise AuthoringError("cannot_write", f"'{os.path.basename(path)}' "
                             f"cannot be written ({error.strerror})"
                             ) from error


def counts_of(data: bytes) -> List[str]:
    engine = ET.fromstring(data).find(_SPACE + "Engine")
    functions = engine.findall(_SPACE + "Function")
    kinds = Counter(function.get("Type") for function in functions)
    songs = [f"'{function.get('Name')}' "
             f"({len(function.findall(_SPACE + 'Track'))} tracks)"
             for function in functions if function.get("Type") == "Show"]
    return [f"{len(engine.findall(_SPACE + 'Fixture'))} fixtures, "
            f"{len(functions)} functions: " + ", ".join(
                f"{count} {kind}" for kind, count in sorted(kinds.items())),
            "songs: " + (", ".join(songs) or "none")]


def _add_companions(source, folder, warnings) -> List[str]:
    if not os.path.isdir(source):
        return []
    target = os.path.join(folder, _COMPANIONS)
    names = []
    try:
        os.makedirs(target, exist_ok=True)
    except OSError as error:
        warnings.append(f"the folder {_COMPANIONS} could not be made "
                        f"({error.strerror})")
        return []
    for name in sorted(os.listdir(source)):
        with open(os.path.join(source, name), "rb") as file:
            data = file.read()
        there = os.path.join(target, name)
        try:
            if os.path.lexists(there):
                with open(there, "rb") as file:
                    if file.read() != data:
                        warnings.append(
                            f"{_COMPANIONS}/{name} is there already with "
                            f"other content and was left as it is")
                continue
            write_new(there, data)
            names.append(f"{_COMPANIONS}/{name}")
        except (OSError, AuthoringError) as error:
            warnings.append(f"{_COMPANIONS}/{name} was not written: {error}")
    return names


# -- in the child -------------------------------------------------------------

def _export(order) -> dict:
    import io
    from contextlib import redirect_stderr
    from utils.export_cli import run_export_cli
    from utils.project_file import content_hash
    said = io.StringIO()
    with redirect_stderr(said):
        code = run_export_cli([order["project"], "--out", order["out"],
                               "--qlc-version", order["version"]])
    if content_hash(order["project"]) != order["revision"]:
        raise AuthoringError("old_revision", "The project was written "
                             "meanwhile. Export it again")
    lines = said.getvalue().splitlines()
    if code:
        folder = os.path.dirname(order["project"])
        why = next((line for line in lines if line.startswith("error: ")),
                   "error: unknown")
        raise AuthoringError("export_failed", "The export failed: " + why[
            7:].replace(folder + os.sep, ""))
    return {"warnings": [re.sub("^warning: ", "", line) for line in lines
                         if line.startswith("warning: ")]}


if __name__ == "__main__":
    sys.exit(child.serve(_export))
