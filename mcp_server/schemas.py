"""What several tools take, described for the client."""

from typing import Annotated

from mcp.types import ToolAnnotations
from pydantic import Field

ProjectName = Annotated[str, Field(
    description="project file, as project_info lists it")]
FromLine = Annotated[int, Field(
    ge=1, description="go on in a cut answer")]

#: A time, as SongClock.seconds takes it.
TIME = {"anyOf": [
    {"type": "number"},
    {"type": "object", "required": ["part"], "properties": {
        "part": {"type": "string"}, "bar": {"type": "integer"},
        "beat": {"type": "number"}}}]}
TIME_TEXT = 'A time is seconds, or {"part": "Chorus#2", "bar": 1, ' \
    '"beat": 1}, counted from 1'

READS = ToolAnnotations(read_only_hint=True, open_world_hint=False)
#: Every state before is kept, but what a write replaces is gone from the
#: file: a client may well ask its user.
WRITES = ToolAnnotations(read_only_hint=False, destructive_hint=True,
                         idempotent_hint=False, open_world_hint=False)
#: Writes a file that was not there, and nothing else.
CREATES = ToolAnnotations(read_only_hint=False, destructive_hint=False,
                          idempotent_hint=False, open_world_hint=False)
