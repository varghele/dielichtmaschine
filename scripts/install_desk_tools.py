#!/usr/bin/env python3
"""Fetch QLC+ 4 and 5 and what else the desk tests (tests/desk) need, without
installing it.

    python scripts/install_desk_tools.py

Downloads the packages of the Ubuntu / Debian archive this computer uses and
unpacks them into ~/.cache/lichtmaschine-desk-tools; QLC+ 5 comes from
qlcplus.org, because the archive only has version 4. Needs no root rights and
changes nothing on the system; delete the folder to be rid of it.
"""

import hashlib
import os
import shutil
import subprocess
import sys
import urllib.request

TARGET = os.path.expanduser("~/.cache/lichtmaschine-desk-tools")
# Qt opens no window on an X screen without the cursor library.
PACKAGES = ["qlcplus", "qlcplus-data", "libxcb-cursor0"]

QLC5_URL = ("https://www.qlcplus.org/downloads/5.3.1/"
            "QLC%2B_5.3.1_x86_64.AppImage")
QLC5_SHA256 = ("1812858873dc07d0419941da3f978faf"
               "1524095f4fb0f101bbc07769e398d472")


def _output(*command):
    return subprocess.run(command, capture_output=True, text=True,
                          check=True).stdout


def _installed(package):
    result = subprocess.run(["dpkg-query", "-W", "-f=${Status}", package],
                            capture_output=True, text=True)
    return result.stdout == "install ok installed"


def missing_packages():
    """QLC+ and the libraries it needs that this computer does not have."""
    lines = _output(
        "apt-cache", "depends", "--recurse", "--no-recommends",
        "--no-suggests", "--no-conflicts", "--no-breaks", "--no-replaces",
        "--no-enhances", "qlcplus").splitlines()
    names = {line.strip() for line in lines if line[:1].isalnum()}
    return PACKAGES + sorted(
        name for name in names
        if name.startswith("libqt5") and ":" not in name
        and not name.endswith("-gles") and not _installed(name))


def fetch_qlcplus5():
    """Unpack the AppImage. It unpacks itself, so it has to run for that:
    only after the checksum fits, and without network or home folder."""
    folder = os.path.join(TARGET, "qlcplus5")
    os.makedirs(folder, exist_ok=True)
    image = os.path.join(folder, "q.AppImage")
    if not os.path.exists(image):
        print("Fetching", QLC5_URL)
        urllib.request.urlretrieve(QLC5_URL, image)
    with open(image, "rb") as f:
        if hashlib.sha256(f.read()).hexdigest() != QLC5_SHA256:
            sys.exit(f"{image} is not the expected file: delete it, try again")
    os.chmod(image, 0o755)
    subprocess.run(
        ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
         "--tmpfs", os.path.expanduser("~"), "--bind", folder, folder,
         "--unshare-net", "--unshare-pid", "--die-with-parent",
         "--chdir", folder, image, "--appimage-extract"],
        check=True, stdout=subprocess.DEVNULL)


def main():
    for tool in ("apt-get", "dpkg-deb", "bwrap"):
        if not shutil.which(tool):
            sys.exit(f"{tool} not found: this needs Ubuntu or Debian "
                     "with bubblewrap")
    packages = os.path.join(TARGET, "packages")
    os.makedirs(packages, exist_ok=True)
    names = missing_packages()
    print("Fetching", ", ".join(names))
    subprocess.run(["apt-get", "download", *names], cwd=packages, check=True)
    for name in sorted(os.listdir(packages)):
        subprocess.run(["dpkg-deb", "-x", os.path.join(packages, name),
                        os.path.join(TARGET, "root")], check=True)
    fetch_qlcplus5()
    print("Unpacked into", TARGET)


if __name__ == "__main__":
    main()
