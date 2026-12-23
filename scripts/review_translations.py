"""Review a translation in a spreadsheet.

    python scripts/review_translations.py export german.csv
    python scripts/review_translations.py apply german.csv

``export`` writes one row per text: where it is shown, the English, the
translation and an empty ``correction`` column. ``apply`` puts every filled
correction into the catalog and refuses one that loses a placeholder such
as {0}. ``--language`` picks another catalog than German.
"""

import argparse
import csv
import os
import re
import sys
import xml.etree.ElementTree as ET

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, REPO_ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

FIELDS = ("screen", "english", "translation", "correction")
_PLACEHOLDER = re.compile(r"\{[^{}]*\}")


def _live_messages(root):
    """(screen, English, translation element) of every text in use."""
    for context in root.iter("context"):
        for message in context.iter("message"):
            translation = message.find("translation")
            if translation is None or translation.get("type") in (
                    "vanished", "obsolete"):
                continue
            yield (context.findtext("name"), message.findtext("source"),
                   translation)


def export_table(catalog: str, table: str) -> int:
    rows = [(screen, english, translation.text or "", "")
            for screen, english, translation
            in _live_messages(ET.parse(catalog).getroot())]
    # utf-8-sig and ";": opens with umlauts and columns in a German Excel
    with open(table, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f, delimiter=";")
        writer.writerow(FIELDS)
        writer.writerows(rows)
    return len(rows)


def apply_table(catalog: str, table: str):
    """(number of texts changed, problems)"""
    with open(table, encoding="utf-8-sig", newline="") as f:
        head = f.readline()
        f.seek(0)
        rows = list(csv.DictReader(
            f, delimiter=";" if head.count(";") >= head.count(",") else ","))
    # A spreadsheet may turn the line breaks inside a cell around.
    wanted = {(row["screen"], row["english"].replace("\r\n", "\n")):
              row["correction"].replace("\r\n", "\n")
              for row in rows if (row.get("correction") or "").strip()}
    tree = ET.parse(catalog)
    changed, problems = 0, []
    for screen, english, translation in _live_messages(tree.getroot()):
        text = wanted.pop((screen, english), None)
        if text is None or text == translation.text:
            continue
        if sorted(_PLACEHOLDER.findall(text)) != sorted(
                _PLACEHOLDER.findall(english)):
            problems.append(f"{screen}: placeholders differ from the "
                            f"English: {text!r}")
            continue
        translation.text = text
        translation.attrib.pop("type", None)
        changed += 1
    problems += [f"{screen}: no such text: {english!r}"
                 for screen, english in wanted]
    if changed:
        from update_translations import normalise_catalog
        tree.write(catalog, encoding="utf-8", xml_declaration=True)
        normalise_catalog(catalog)
    return changed, problems


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("action", choices=("export", "apply"))
    parser.add_argument("table", help="the CSV file")
    parser.add_argument("--language", default="de")
    args = parser.parse_args(argv)
    catalog = os.path.join(REPO_ROOT, "translations",
                           f"lichtmaschine_{args.language}.ts")
    if args.action == "export":
        print(f"{export_table(catalog, args.table)} texts written to "
              f"{args.table}")
        return 0
    changed, problems = apply_table(catalog, args.table)
    print(f"{changed} texts changed")
    for problem in problems:
        print("not applied:", problem)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
