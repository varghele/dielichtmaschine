"""python main.py mcp --allow DIR: serve projects over stdin and stdout.

Without --allow only the demos of the program can be read, and nothing can
be written. The folder the client happens to start the server in is no safe
default: that can be the whole home folder."""

import argparse
import os
import signal
import sys
import threading
from contextlib import redirect_stdout

from utils.paths import get_project_root


def run_mcp_cli(argv) -> int:
    parser = argparse.ArgumentParser(
        prog="lichtmaschine mcp",
        description="MCP server for LLM clients. It speaks over stdin and "
                    "stdout and is started by the client.")
    parser.add_argument(
        "--allow", action="append", metavar="DIR",
        help="folder with projects that may be read and edited, with "
             "everything below it; can be given several times. Default: "
             "only the demos, only to read")
    allowed = parser.parse_args(argv).allow
    folders = allowed or [os.path.join(get_project_root(), "demos")]
    for folder in folders:
        if not os.path.isdir(folder):
            parser.error(f"--allow: there is no folder {folder}")
    # stdout belongs to the protocol. While the server runs, server.py
    # takes care of that, here it is about what prints on import.
    os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
    # For the children: the same draft twice (authoring/generate.py).
    os.environ["PYTHONHASHSEED"] = "0"
    with redirect_stdout(sys.stderr):
        try:
            import mcp  # noqa: F401
        except ImportError:
            print("The MCP server needs its SDK: "
                  "pip install -r requirements-mcp.txt", file=sys.stderr)
            return 1
        from mcp_server.projects import Projects
        from mcp_server.server import build_server
        server = build_server(Projects(folders, writable=bool(allowed)))
    _end_on_signals(server.jobs)
    server.run()
    return 0


def _end_on_signals(jobs) -> None:
    """The end of stdin is the usual end. Ctrl+C and a polite kill cannot
    wait for it: the thread that reads stdin cannot be interrupted."""
    ending = []

    def end():
        jobs.close()                # its children and temporary folders go
        os._exit(0)

    def on_signal(_number, _frame):
        if ending:
            os._exit(1)             # once more: do not even wait
        ending.append(True)
        # Not here: the interrupted code may hold the lock of the jobs.
        threading.Thread(target=end, daemon=True).start()
    for number in (signal.SIGINT, signal.SIGTERM):
        signal.signal(number, on_signal)
