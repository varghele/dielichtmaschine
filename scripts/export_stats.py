"""What is in an exported workspace, and what leaving things out would save.

    python scripts/export_stats.py FILE.qxw [FILE.qxw ...]

Bytes by kind of function, then for the sequences: how many steps, blocks
and channel values are there twice. Text only, nothing is played
(docs/trials/f.md).
"""
import os
import re
import sys
from collections import Counter

FUNCTION = re.compile(r'    <Function ID="(\d+)" Type="(\w+)" Name="([^"]*)".*?'
                      r'\n    </Function>\n', re.S)
STEP = re.compile(r'<Step Number="\d+" (?:FadeIn="(\d+)" )?Hold="(\d+)" '
                  r'(?:FadeOut="0" )?Values="\d+"(?:/>|>([^<]*)</Step>)')


def read_values(text):
    """{(lamp, channel): value} as text."""
    out, tokens = {}, text.split(":") if text else []
    for lamp, pairs in zip(tokens[::2], tokens[1::2]):
        numbers = pairs.split(",")
        for channel, value in zip(numbers[::2], numbers[1::2]):
            out[lamp, channel] = value
    return out


def stats(path):
    with open(path, encoding="utf-8") as f:
        text = f.read()
    size, count = Counter(), Counter()
    result = {"bytes": os.path.getsize(path)}
    step_texts, sequences = Counter(), Counter()
    values = same = shell = 0
    for match in FUNCTION.finditer(text):
        _id, kind, name = match.groups()
        body = match.group(0)
        if kind == "Scene" and not name.startswith("Scene for "):
            kind = ("Scene, chaser step" if " Step" in name
                    else "Scene, preset")
        size[kind] += len(body)
        count[kind] += 1
        if kind != "Sequence":
            continue
        steps = STEP.findall(body)
        sequences[tuple(steps)] += 1
        shell += len(body) - sum(len(s[2]) for s in steps)
        before = {}
        for _fade, _hold, step in steps:
            step_texts[step] += 1
            now = read_values(step)
            values += len(now)
            same += sum(before.get(k) == v for k, v in now.items())
            before = now
    steps = sum(step_texts.values())
    step_bytes = sum(len(t) * n for t, n in step_texts.items())
    result.update(
        by_kind=dict(size), functions=dict(count), steps=steps,
        step_value_bytes=step_bytes, step_tag_bytes=shell,
        equal_steps_once=sum(len(t) * (n - 1) for t, n in step_texts.items()),
        equal_steps=steps - len(step_texts),
        equal_sequences=sum(sequences.values()) - len(sequences),
        equal_sequences_once=sum(
            (n - 1) * sum(len(s[2]) + 75 for s in q)
            for q, n in sequences.items()),
        values=values, values_as_before=same)
    return result


def main(paths):
    for path in paths:
        s = stats(path)
        mb = 1e6
        print(f"{os.path.basename(path)}: {s['bytes'] / mb:.1f} MB")
        for kind, size in sorted(s["by_kind"].items(), key=lambda x: -x[1]):
            print(f"  {kind:20} {size / mb:7.2f} MB  {s['functions'][kind]}")
        print(f"  steps {s['steps']}: values {s['step_value_bytes'] / mb:.2f} "
              f"MB, tags {s['step_tag_bytes'] / mb:.2f} MB")
        print(f"  equal steps once: {s['equal_steps']} steps, "
              f"-{s['equal_steps_once'] / mb:.2f} MB")
        print(f"  equal sequences once: {s['equal_sequences']} sequences, "
              f"-{s['equal_sequences_once'] / mb:.2f} MB")
        print(f"  values that did not change: "
              f"{100 * s['values_as_before'] / max(1, s['values']):.0f} % of "
              f"{s['values']}")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    main(sys.argv[1:])
