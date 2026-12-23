"""Putting song audio into a project's bundle folder and finding it again.

The bundle (``Configuration.audio_bundle_dir``) is flat and songs refer to
their file by basename, so two different files with one name need two names
in there. Shared by the Shows and Structure tabs. Qt-free.
"""
from __future__ import annotations

import filecmp
import os
import re
import shutil
from typing import Optional


def same_audio(path_a: str, path_b: str) -> bool:
    """Both paths hold the same bytes (or are the same file)."""
    try:
        return (os.path.samefile(path_a, path_b)
                or filecmp.cmp(path_a, path_b, shallow=False))
    except OSError:
        return False


def bundle_audio_file(source: str, bundle_dir: str) -> str:
    """Make ``source`` available in ``bundle_dir`` and return the basename
    to store in the song.

    Never overwrites: a different file that already has the name keeps it
    and the new one becomes ``name-2.ext``, ``name-3.ext``, ... A file whose
    content is already bundled under one of those names is reused, so
    loading it again adds no copy. Raises OSError when copying fails.
    """
    stem, ext = os.path.splitext(os.path.basename(source))
    name, number = stem + ext, 1
    while os.path.exists(os.path.join(bundle_dir, name)):
        if same_audio(source, os.path.join(bundle_dir, name)):
            return name
        number += 1
        name = f"{stem}-{number}{ext}"
    # Through a temp name: an interrupted copy must not look like a
    # different file of that name on the next try.
    partial = os.path.join(bundle_dir, f".{name}.part")
    try:
        shutil.copy2(source, partial)
        os.replace(partial, os.path.join(bundle_dir, name))
    except BaseException:
        try:
            os.remove(partial)
        except OSError:
            pass
        raise
    return name


def resolve_audio_file(reference: str,
                       bundle_dir: Optional[str]) -> Optional[str]:
    """The file a song's stored audio reference points at, or None.

    A basename lives in the bundle. An absolute path (project not saved
    yet, or an old config) resolves to its bundled copy, unless the
    original still exists and the bundle's file of that name is a
    different one.
    """
    bundled = (os.path.join(bundle_dir, os.path.basename(reference))
               if bundle_dir else None)
    if bundled and not os.path.exists(bundled):
        bundled = None
    if os.path.isabs(reference) and os.path.exists(reference) and not (
            bundled and same_audio(reference, bundled)):
        return reference
    return bundled


def bundled_audio_of(song, bundle_dir: Optional[str]) -> Optional[str]:
    """The song's audio file when it is one of the bundle's, else None."""
    reference = song.timeline_data.audio_file_path \
        if song.timeline_data else None
    path = resolve_audio_file(reference, bundle_dir) \
        if reference and bundle_dir else None
    if path and os.path.realpath(os.path.dirname(path)) \
            == os.path.realpath(bundle_dir):
        return path
    return None


def _audio_names(data):
    """The basename of every audio reference in a project file's data."""
    if isinstance(data, dict):
        reference = data.get("audio_file_path")
        if isinstance(reference, str):
            yield re.split(r"[/\\]", reference)[-1]
        data = data.values()
    elif not isinstance(data, list):
        return
    for value in data:
        yield from _audio_names(value)


def used_by_neighbour(name: str, folder: str, own_file: str) -> bool:
    """Another project file in ``folder`` (they share one bundle, e.g.
    after Save As) refers to audio ``name``, or cannot be read."""
    import yaml
    from config.models import _YAML_SAFE_LOADER
    words = [w.encode() for w in re.findall(r"\w+", name, re.ASCII)]
    for entry in os.scandir(folder):
        if not entry.name.lower().endswith(
                (".lms", ".yaml", ".yml", ".autosave")) \
                or os.path.realpath(entry.path) == os.path.realpath(own_file):
            continue
        try:
            with open(entry.path, "rb") as f:
                text = f.read()
            # Parsing is slow; most files do not hold the name's words.
            if all(word in text for word in words) and any(
                    os.path.normcase(other) == os.path.normcase(name)
                    for other in _audio_names(yaml.load(text, _YAML_SAFE_LOADER))):
                return True
        except (OSError, yaml.YAMLError):
            return True
    return False


def delete_unused_audio(path: str, songs, bundle_dir: Optional[str],
                        project_file: str) -> bool:
    """Delete a file of the bundle that neither ``songs`` nor another
    project next to ``project_file`` uses."""
    used = [bundled_audio_of(song, bundle_dir) for song in songs]
    if not (bundle_dir and os.path.isfile(path)
            and os.path.realpath(os.path.dirname(path))
            == os.path.realpath(bundle_dir)) \
            or any(other and os.path.samefile(path, other)
                   for other in used) \
            or used_by_neighbour(os.path.basename(path),
                                 os.path.dirname(bundle_dir), project_file):
        return False
    os.remove(path)
    return True
