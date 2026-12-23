"""Run a real program where it can do no harm: no network but its own
loopback, a private home folder, and no access to the user's screen.

DMX can therefore never reach a rig, whatever a test switches on, and the
settings of the user stay as they are. Uses bubblewrap (``bwrap``).
"""

import os
import shutil
import subprocess

TOOLS = os.path.expanduser("~/.cache/lichtmaschine-desk-tools/root/usr")
TOOL_LIBRARIES = os.path.join(TOOLS, "lib", "x86_64-linux-gnu")
QLC5 = os.path.expanduser(
    "~/.cache/lichtmaschine-desk-tools/qlcplus5/squashfs-root/AppRun")
REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


def missing(*tools):
    """Why the test cannot run on this computer, or None."""
    for tool in ("bwrap", *tools):
        if not shutil.which(tool):
            return f"{tool} is not installed"
    if not os.path.exists(os.path.join(TOOLS, "bin", "qlcplus")):
        return "run python scripts/install_desk_tools.py first"
    probe = subprocess.run(["bwrap", "--dev-bind", "/", "/", "--unshare-net",
                            "true"], capture_output=True)
    return None if probe.returncode == 0 else "bwrap may not cut off the network"


def run(command, home, *, qlc=False, own_proc=False, timeout=100,
        **environment):
    """The finished process of ``command``, its output in ``stdout``.
    ``own_proc``: /proc shows the processes inside, to measure them."""
    home = str(home)
    os.makedirs(home, exist_ok=True)
    box = ["bwrap", "--dev-bind", "/", "/", "--unshare-net", "--unshare-pid",
           "--die-with-parent", "--chdir", REPO_ROOT]
    if own_proc:
        box += ["--proc", "/proc"]
    if qlc:
        box += ["--overlay-src", TOOLS, "--overlay-src", "/usr",
                "--ro-overlay", "/usr"]
    env = {key: value for key, value in os.environ.items()
           if key not in ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY",
                          "DBUS_SESSION_BUS_ADDRESS")}
    env.update(HOME=home, XDG_CONFIG_HOME=home + "/config",
               XDG_DATA_HOME=home + "/data", XDG_CACHE_HOME=home + "/cache",
               SDL_AUDIODRIVER="dummy", **environment)
    return subprocess.run(box + [str(part) for part in command], env=env,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, timeout=timeout)
