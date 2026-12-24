"""Writes an ElementTree the way ``minidom.toprettyxml(indent="  ")`` does,
byte for byte (Python 3.13; older ones differ in how they write a quotation
mark in a text and a line end in an attribute), but straight into the file.

minidom needs the whole text, a second tree and the whole result in memory
at once: gigabytes for the workspace of a large rig.
"""
from __future__ import annotations

import re

_SPECIAL = re.compile(r"[&<>\x00-\x08\x0b-\x1f\ufffe\uffff\ud800-\udfff]")
_SPECIAL_IN_ATTRIBUTE = re.compile(
    r"[&<>\"\x00-\x1f\ufffe\uffff\ud800-\udfff]")
_FORBIDDEN = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff\ud800-\udfff]")


def _check(text: str) -> None:
    """No parser reads these, so the file would not open."""
    if _FORBIDDEN.search(text):
        raise ValueError(f"character not allowed in XML: {text[:80]!r}")


def _text(text: str) -> str:
    if not _SPECIAL.search(text):
        return text
    _check(text)
    # A parser reads every kind of line end as \n.
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return (text.replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;"))


def _attribute(text: str) -> str:
    if not _SPECIAL_IN_ATTRIBUTE.search(text):
        return text
    _check(text)
    return (text.replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;")
            .replace("\r", "&#13;").replace("\n", "&#10;")
            .replace("\t", "&#9;"))


def write_pretty(element, write, indent: str = "") -> None:
    """``element`` with everything in it. No tails: nothing here sets one."""
    write(f"{indent}<{element.tag}")
    for name, value in element.items():
        write(f' {name}="{_attribute(value)}"')
    text = element.text
    if not len(element):
        write(f">{_text(text)}</{element.tag}>\n" if text else "/>\n")
        return
    write(">\n")
    if text:
        write(f"{indent}  {_text(text)}\n")
    for child in element:
        write_pretty(child, write, indent + "  ")
    write(f"{indent}</{element.tag}>\n")
