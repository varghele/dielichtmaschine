"""How a tool does long work, and the tool that asks for it later.

The first call waits a little and answers directly when that was enough,
otherwise with the name of a job (jobs.py)."""

from typing import Annotated, Any, Callable, Optional

import anyio
from mcp.server.mcpserver import Image
from pydantic import Field

from mcp_server.answers import answer
from mcp_server.jobs import Result
from mcp_server.schemas import READS, FromLine

#: How long the first call waits for a result, and one that asks for it.
WAIT_S, ASK_WAIT_S = 5.0, 20.0


async def long_work(server, projects, project: str, title: str, asked: str,
                    prepare: Callable[[object], Callable[[object], Result]],
                    from_line: int = 1) -> Any:
    """``prepare`` gets the opened project, says what is wrong with the
    question at once, and returns the work. ``asked``: everything else that
    makes this question another one."""
    def start():
        with projects.open(project) as opened:
            heading = projects.heading(opened.path, opened.revision)
            started.append(server.jobs.start(
                (opened.path, opened.revision, title, asked), title,
                heading, prepare(opened)))
    started = []
    try:
        await anyio.to_thread.run_sync(start)
        (job, _new), = started
        await _wait(job, WAIT_S)
    except anyio.get_cancelled_exc_class():
        for job, new in started:
            if new:             # nobody knows its name
                job.cancel()
        raise
    return _answer(job, from_line)


def register(server, projects) -> None:
    jobs = server.jobs

    @server.tool(annotations=READS, structured_output=False)
    async def job(job: Annotated[Optional[str], Field(
                      description="its name, such as J1; leave out for a "
                      "list")] = None,
                  cancel: bool = False, from_line: FromLine = 1) -> Any:
        """Result or state of long work that another tool has begun. Waits up
        to 20 s for the result."""
        if job is None:
            return answer("\n".join(
                f"{one.name} {one.title} in {one.project.name}: "
                f"{one.state()}" for one in jobs.all()) or "No jobs yet",
                from_line=from_line)
        found = jobs.get(job)
        if cancel:
            found.cancel()
        await _wait(found, ASK_WAIT_S)
        return _answer(found, from_line)


async def _wait(job, seconds: float) -> None:
    # Not in a thread: that could not be interrupted when the client goes.
    with anyio.move_on_after(seconds):
        while not job.ended:
            await anyio.sleep(0.05)


def _answer(job, from_line: int):
    if not job.ended or job.was_cancelled:
        return answer(f"{job.name} {job.title}: {job.state()}" + (
            "" if job.ended else f". Ask the tool job for {job.name}, or go "
            f"on with something else"), job.project)
    if job.error:
        raise job.error
    # What wrote the project has another revision now.
    text = answer(job.result.text, job.result.project or job.project,
                  from_line, "ask for less")
    if job.result.picture is None:
        return text
    return [text, Image(data=job.result.picture, format="jpeg")]
