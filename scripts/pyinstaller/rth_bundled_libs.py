"""PyInstaller runtime hook: find the shared libraries in the package.

sounddevice asks ``ctypes.util.find_library("portaudio")``, which on Linux
only knows the libraries of the system. The build carries its own
``libportaudio.so.2``, but without this hook the app only started on
computers that have PortAudio installed (found in the v1.5.6 trial build).
"""

import ctypes.util
import glob
import os
import sys


def _install(bundle_dir):
    system_lookup = ctypes.util.find_library

    def find_library(name):
        bundled = sorted(glob.glob(
            os.path.join(glob.escape(bundle_dir), f"lib{name}.so*")))
        return bundled[0] if bundled else system_lookup(name)

    ctypes.util.find_library = find_library


if sys.platform.startswith("linux") and hasattr(sys, "_MEIPASS"):
    _install(sys._MEIPASS)
