"""Opens a workspace in QLC+ and measures it. Runs inside the sandbox:

    qlc_loader.py <workspace> <function id> <seconds> <result.json> <program...>

The time until QLC+ answers with the function of the file, the memory then,
and, if ``seconds`` is above 0, playing that long: processor time, memory and
the gaps between the frames it sends. Ends QLC+ above LIMIT_MB. Standard
library only, like qlc_player.py.
"""

import json
import os
import socket
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from qlc_player import NODE, WEB, Remote, patch_outputs  # noqa: E402

LIMIT_MB = 8000
FREE_MB = 2500          # of the whole computer
PATIENCE_S = 900
TICKS = os.sysconf("SC_CLK_TCK")


def children(pid):
    """``pid`` and everything it started."""
    parents = {}
    for name in os.listdir("/proc"):
        if name.isdigit():
            try:
                with open(f"/proc/{name}/stat") as f:
                    parents[int(name)] = int(f.read().rsplit(")", 1)[1].split()[1])
            except OSError:
                pass
    found, more = [pid], [pid]
    while more:
        more = [p for p, parent in parents.items() if parent in more]
        found += more
    return found


def usage(pid):
    """(memory in MB, processor seconds) of QLC+ with its children."""
    memory = seconds = 0
    for p in children(pid):
        try:
            with open(f"/proc/{p}/stat") as f:
                fields = f.read().rsplit(")", 1)[1].split()
            seconds += (int(fields[11]) + int(fields[12])) / TICKS
            memory += int(fields[21]) * os.sysconf("SC_PAGE_SIZE") / 1e6
        except OSError:
            pass
    return memory, seconds


def free_mb():
    with open("/proc/meminfo") as f:
        for line in f:
            if line.startswith("MemAvailable"):
                return int(line.split()[1]) / 1000


def main(workspace, function, seconds, target, *program):
    home = os.environ["HOME"]
    patched = os.path.join(home, "patched.qxw")
    patch_outputs(workspace, patched)
    result = {"stopped": None, "peak_mb": 0}
    node = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    node.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    node.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
    node.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4_000_000)
    node.bind((NODE, 6454))
    node.settimeout(0.5)
    began = time.monotonic()
    with open(os.path.join(home, "qlcplus.log"), "w") as log:
        process = subprocess.Popen(
            [*program, "--web", "--nowm", "--open", patched],
            stdout=log, stderr=subprocess.STDOUT)
    done = threading.Event()

    def watch():
        while not done.wait(0.1) and process.poll() is None:
            memory, _ = usage(process.pid)
            result["peak_mb"] = max(result["peak_mb"], round(memory))
            if memory > LIMIT_MB or free_mb() < FREE_MB:
                result["stopped"] = f"at {memory:.0f} MB, {free_mb():.0f} free"
                for pid in children(process.pid):
                    os.kill(pid, 9)

    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    try:
        while True:     # the port may open long before the file is read
            assert process.poll() is None, "QLC+ ended"
            assert time.monotonic() - began < PATIENCE_S, "QLC+ hangs"
            try:
                socket.create_connection(WEB, 1).close()
                break
            except OSError:
                time.sleep(0.1)
        remote = Remote(process)
        remote.send(f"QLC+API|getFunctionType|{function}")
        remote.socket.settimeout(PATIENCE_S)
        result["kind"] = remote.socket.recv(65536).decode(
            "utf-8", "replace").rsplit("|", 1)[-1]
        result["open_s"] = round(time.monotonic() - began, 1)
        memory, cpu = usage(process.pid)
        result.update(open_mb=round(memory), open_cpu_s=round(cpu, 1))
        if float(seconds) > 0:
            time.sleep(2)
            _, cpu = usage(process.pid)
            start = time.monotonic()
            remote.send(f"QLC+API|setFunctionStatus|{function}|1")
            arrivals = {}
            while (time.monotonic() - start < float(seconds)
                   and process.poll() is None):
                try:
                    data, _ = node.recvfrom(2048)
                except socket.timeout:
                    continue
                if data[8:10] == b"\x00\x50":
                    arrivals.setdefault(data[14] | data[15] << 8, []).append(
                        time.monotonic() - start)
            if process.poll() is not None:
                result["ended"] = process.returncode    # minus the signal
                result["ended_after_s"] = round(time.monotonic() - start, 1)
            memory, after = usage(process.pid)
            gaps = sorted(b - a for times in arrivals.values()
                          for a, b in zip(times, times[1:]) if a > 1)
            result.update(
                play_mb=round(memory), universes=len(arrivals),
                play_cpu_percent=round(100 * (after - cpu) / float(seconds)),
                frames_per_s=round(sum(map(len, arrivals.values()))
                                   / max(1, len(arrivals)) / float(seconds), 1),
                gap_p95_ms=round(1000 * gaps[int(len(gaps) * .95)]) if gaps else None,
                gap_max_ms=round(1000 * gaps[-1]) if gaps else None)
    except (AssertionError, OSError) as error:
        result["error"] = str(error) or type(error).__name__
    finally:
        done.set()
        for pid in children(process.pid):
            try:
                os.kill(pid, 9)
            except OSError:
                pass
        process.wait()
    if "ended" in result or "error" in result:
        with open(os.path.join(home, "qlcplus.log")) as f:
            result["log"] = f.read()[-400:]
    with open(target, "w") as f:
        json.dump(result, f)


if __name__ == "__main__":
    main(*sys.argv[1:])
