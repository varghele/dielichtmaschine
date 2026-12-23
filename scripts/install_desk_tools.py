#!/usr/bin/env python3
"""Fetch QLC+ and what else the desk tests (tests/desk) need, without
installing it.

    python scripts/install_desk_tools.py

Downloads the packages of the Ubuntu / Debian archive this computer uses and
unpacks them into ~/.cache/lichtmaschine-desk-tools. Needs no root rights and
changes nothing on the system; delete the folder to be rid of it.
"""

import os
import shutil
import subprocess
import sys

TARGET = os.path.expanduser("~/.cache/lichtmaschine-desk-tools")
# Qt opens no window on an X screen without the cursor library.
PACKAGES = ["qlcplus", "qlcplus-data", "libxcb-cursor0"]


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


def main():
    for tool in ("apt-get", "dpkg-deb"):
        if not shutil.which(tool):
            sys.exit(f"{tool} not found: this needs Ubuntu or Debian")
    packages = os.path.join(TARGET, "packages")
    os.makedirs(packages, exist_ok=True)
    names = missing_packages()
    print("Fetching", ", ".join(names))
    subprocess.run(["apt-get", "download", *names], cwd=packages, check=True)
    for name in sorted(os.listdir(packages)):
        subprocess.run(["dpkg-deb", "-x", os.path.join(packages, name),
                        os.path.join(TARGET, "root")], check=True)
    print("Unpacked into", TARGET)


if __name__ == "__main__":
    main()
