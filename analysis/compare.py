"""Which numbers of the light moved between two versions of a song. What
differs on the timeline is said by authoring/difference.py."""

#: Smaller steps than these are not worth a line.
_MOVED = {"brightness": 0.03, "peak": 0.05, "lit": 0.05,
          "changes_per_bar": 0.5, "on_beat": 0.1, "head_deg_per_s": 30}


def compare_light(old: dict, new: dict) -> dict:
    """What moved between two results of analysis.measures.analyze:
    ``moved`` a row for each number, ``found`` and ``solved`` the findings
    that came and went, ``still`` those there with other numbers."""
    moved = []
    before = {part["part"]: part for part in old["parts"]}
    for part in new["parts"]:
        last = before.get(part["part"])
        if last is None:
            continue
        for group, one, two in [("", last["rig"], part["rig"])] + [
                (name, last["groups"].get(name, {}),
                 part["groups"].get(name, {}))
                for name in {**last["groups"], **part["groups"]}]:
            for name, step in _MOVED.items():
                a, b = one.get(name), two.get(name)
                if a is None and b is None:
                    continue
                if a is None or b is None or abs(b - a) >= step - 1e-9:
                    moved.append({"part": part["part"], "group": group,
                                  "measure": name, "old": a, "new": b})
            a, b = (list(dict.fromkeys(
                c["name"] for c in numbers.get("colours", ())))
                for numbers in (one, two))
            if set(a) != set(b):
                moved.append({"part": part["part"], "group": group,
                              "measure": "colours", "old": a, "new": b})
    known, now = ({(f["code"], *f["of"]): f"{f['code']}: {f['text']}"
                   for f in report["findings"]} for report in (old, new))
    return {
        "moved": moved,
        "found": [text for key, text in now.items() if key not in known],
        "solved": [text for key, text in known.items() if key not in now],
        "still": [text for key, text in now.items()
                  if known.get(key, text) != text],
        "parts_only_old": [p for p in before if p not in
                           {q["part"] for q in new["parts"]}],
        "parts_only_new": [p["part"] for p in new["parts"]
                           if p["part"] not in before]}


def light_text(difference: dict) -> str:
    def value(v):
        if isinstance(v, list):
            return "+".join(v) or "none"
        return "none" if v is None else f"{v:g}"
    rows = {}
    for row in difference["moved"]:
        rows.setdefault((row["part"], row["group"]), []).append(
            f"{row['measure'].replace('_', ' ')} {value(row['old'])} -> "
            f"{value(row['new'])}")
    out = [f"{part}{f', {group}' if group else ''}: {', '.join(steps)}"
           for (part, group), steps in rows.items()]
    out += [f"new: {text}" for text in difference["found"]]
    out += [f"gone: {text}" for text in difference["solved"]]
    out += [f"still there, now: {text}" for text in difference["still"]]
    return "\n".join(out) or "The light is the same"
