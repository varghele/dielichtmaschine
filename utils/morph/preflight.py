# utils/morph/preflight.py
"""Phase 2 of venue adaptation: the on-site pre-flight checklist
(design doc 7). The morph reconciled the show with config B; this
reconciles config B with physical reality - a GENERATED, operator-
driven checklist. The capture rule (7.1) is load-bearing: captured
values land in the CONFIG (calibration, geometry), never in show
blocks.

This module is the checklist MODEL: generation from plan + setlist
(7.3), persistence with per-item completion state (7.4), and the
export-guard predicate (7.5). Driving the rig into testable states and
the capture UI ride the Live surface and land with the pre-flight
screen; every item is operator-confirmed - the automation is in
generating items, never in judging correctness (7.2).
"""

from __future__ import annotations

import logging
import hashlib
import os
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

import yaml

from utils.morph.compile import SUBLANE_ATTRS
from utils.morph.plan import MorphEdge, MorphPlan

logger = logging.getLogger(__name__)

#: generated order (design doc 7.3): cheapest and grossest-error first
ITEM_ORDER = ("flash", "spot_verify", "focus_capture", "colour_sanity",
              "special_verify", "scrub")


def QT_TRANSLATE_NOOP(context: str, text: str) -> str:
    """Marks a text for scripts/update_translations.py, like PyQt's own.
    The command line uses this module without Qt, so the interface looks
    the German up where it shows the text."""
    return text


#: kind -> (title, instruction)
ITEM_TEXTS = {
    "flash": (
        QT_TRANSLATE_NOOP("Preflight", "Flash test · {group}"),
        QT_TRANSLATE_NOOP(
            "Preflight",
            "The app flashes the whole group at full. Confirm every "
            "fixture in the group lights - a silent fixture is a "
            "patch/address error.")),
    "spot_verify": (
        QT_TRANSLATE_NOOP("Preflight", "Aim check · {group} -> {spot}"),
        QT_TRANSLATE_NOOP(
            "Preflight",
            "All movers of {group} aim at {spot}, full, white. "
            "Confirm the beams land there; INCORRECT branches "
            "into orientation calibration and re-tests this "
            "item.")),
    "focus_capture": (
        QT_TRANSLATE_NOOP("Preflight", "Focus capture · {group}"),
        QT_TRANSLATE_NOOP(
            "Preflight",
            "Adjust focus/zoom live until the beam edge is crisp at "
            "the working distance, then CAPTURE - the value lands "
            "in the fixture calibration, never in the show.")),
    "colour_sanity": (
        QT_TRANSLATE_NOOP("Preflight", "Colour sanity · {group}"),
        QT_TRANSLATE_NOOP(
            "Preflight",
            "The app steps RED, GREEN, BLUE. Confirm the colours "
            "match the labels - a swap means wrong channel order or "
            "a different fixture mode than the rig list claimed.")),
    "special_verify": (
        QT_TRANSLATE_NOOP("Preflight", "Beam check · {group}"),
        QT_TRANSLATE_NOOP(
            "Preflight",
            "The app steps the routed gobo/prism states. Confirm "
            "they match.")),
    "scrub": (
        QT_TRANSLATE_NOOP("Preflight", "Scrub-through · {song}"),
        QT_TRANSLATE_NOOP(
            "Preflight",
            "Scrub the busiest section end to end and eyeball the "
            "whole picture.")),
}

GUARD_INCOMPLETE = QT_TRANSLATE_NOOP(
    "Preflight",
    "The venue pre-flight checklist is INCOMPLETE "
    "({0} item(s) open). A .qxw export bakes the "
    "current, unverified geometry into the file - native "
    "playback would keep following calibration fixes, the "
    "export will not.")
GUARD_STALE = QT_TRANSLATE_NOOP(
    "Preflight",
    "The project changed AFTER the pre-flight checklist was "
    "completed - the export would bake geometry the "
    "checklist never verified. Re-run the affected items "
    "or re-complete the checklist.")


@dataclass
class PreflightItem:
    item_id: str
    kind: str                 # one of ITEM_ORDER
    group: str                # target group under test ("" for scrub)
    title: str
    instruction: str
    #: what the app should drive when the item runs (interpreted by the
    #: pre-flight screen; the model just records it)
    drive_state: Dict = field(default_factory=dict)
    done: bool = False
    result: str = ""          # "ok" | "fixed" | "" (pending)
    completed_at: str = ""    # ISO timestamp, caller-stamped

    def texts(self, translate: Callable[[str], str] = str) -> Tuple[str, str]:
        """(title, instruction), each template passed through
        ``translate`` first. A saved item this version does not know keeps
        the texts it was saved with."""
        fields = {"group": self.group, **self.drive_state}
        try:
            title, instruction = ITEM_TEXTS[self.kind]
            return (translate(title).format(**fields),
                    translate(instruction).format(**fields))
        except KeyError:
            return self.title, self.instruction

    def to_dict(self) -> Dict:
        return {
            "item_id": self.item_id, "kind": self.kind,
            "group": self.group, "title": self.title,
            "instruction": self.instruction,
            "drive_state": self.drive_state, "done": self.done,
            "result": self.result, "completed_at": self.completed_at,
        }

    @classmethod
    def from_dict(cls, data: Dict) -> "PreflightItem":
        return cls(**{k: data.get(k, v) for k, v in {
            "item_id": "", "kind": "", "group": "", "title": "",
            "instruction": "", "drive_state": {}, "done": False,
            "result": "", "completed_at": ""}.items()})


@dataclass
class PreflightChecklist:
    """The persisted checklist for one (plan, target config) pairing."""
    plan_hash: str = ""
    target_hash: str = ""
    items: List[PreflightItem] = field(default_factory=list)
    completed_at: str = ""    # stamped when the LAST item completes
    #: target-config content hash at completion time; a later
    #: calibration edit makes the completion stale (design doc 7.5)
    completed_target_hash: str = ""

    @property
    def complete(self) -> bool:
        return bool(self.items) and all(item.done for item in self.items)

    def pending(self) -> List[PreflightItem]:
        return [item for item in self.items if not item.done]

    def mark_done(self, item_id: str, result: str = "ok",
                  stamp: str = "") -> None:
        for item in self.items:
            if item.item_id == item_id:
                item.done = True
                item.result = result
                item.completed_at = stamp
                break

    def reopen(self, item_id: str) -> None:
        """The fix-and-re-test loop (design doc 7.2): remediation
        reopens the SAME item, never skips it."""
        for item in self.items:
            if item.item_id == item_id:
                item.done = False
                item.result = ""
                item.completed_at = ""
                break

    # -- persistence -------------------------------------------------------

    def to_dict(self) -> Dict:
        return {
            "preflight": 1,
            "plan_hash": self.plan_hash,
            "target_hash": self.target_hash,
            "completed_at": self.completed_at,
            "completed_target_hash": self.completed_target_hash,
            "items": [item.to_dict() for item in self.items],
        }

    def save(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as f:
            yaml.safe_dump(self.to_dict(), f, sort_keys=False,
                           allow_unicode=True)

    @classmethod
    def load(cls, path: str) -> "PreflightChecklist":
        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        checklist = cls(
            plan_hash=data.get("plan_hash", ""),
            target_hash=data.get("target_hash", ""),
            completed_at=data.get("completed_at", ""),
            completed_target_hash=data.get("completed_target_hash", ""))
        checklist.items = [PreflightItem.from_dict(i)
                           for i in data.get("items", [])]
        return checklist

    @staticmethod
    def default_path(config_path: str) -> str:
        base, _ext = os.path.splitext(config_path)
        return base + ".preflight.yaml"


# ---------------------------------------------------------------------------
# generation (design doc 7.3)
# ---------------------------------------------------------------------------

def _routed_sublanes(source_config, plan: MorphPlan) -> Dict[str, set]:
    """target group -> sublanes any edge feeds (regenerate included)."""
    routed: Dict[str, set] = {}
    for song_name in source_config.songs:
        for edge in plan.edges_for_song(song_name):
            if edge.mode == "regenerate" \
                    and edge.regenerate_strategy == "manual":
                continue
            routed.setdefault(edge.target_group, set()).add(edge.sublane)
    return routed


def _spots_used(source_config, target_config) -> List[str]:
    """Spot names the morphed shows will aim at: every spot the target
    config defines that any movement block references, plus the target
    config's own spots as fallback references."""
    used = set()
    for song in source_config.songs.values():
        if not song.timeline_data:
            continue
        for lane in song.timeline_data.lanes:
            for lb in lane.light_blocks:
                for m in lb.movement_blocks:
                    if m.target_spot_name:
                        used.add(m.target_spot_name)
    known = set(getattr(target_config, "spots", {}) or {})
    return sorted(used & known) or sorted(known)


def _group_has_movement(target_config, group: str) -> bool:
    caps = getattr(target_config.groups.get(group), "capabilities", None)
    return caps is None or caps.has_movement


def generate_checklist(source_config, plan: MorphPlan, target_config,
                       busiest_song: Optional[str] = None
                       ) -> PreflightChecklist:
    """The checklist the morph already knows how to write (7.3):
    flash tests first (patch/address), then spot verification
    (orientation), focus capture, colour sanity (channel order / mode),
    specials, and a final scrub-through."""
    routed = _routed_sublanes(source_config, plan)
    spots = _spots_used(source_config, target_config)
    items: List[PreflightItem] = []

    def add(kind, group, drive_state):
        item = PreflightItem(
            item_id=f"{kind}:{group or 'show'}:{len(items):03d}",
            kind=kind, group=group, title="", instruction="",
            drive_state=drive_state)
        item.title, item.instruction = item.texts()
        items.append(item)

    for group in sorted(routed):
        if "dimmer" in routed[group] or "colour" in routed[group]:
            add("flash", group, {"group": group, "action": "flash_full"})

    for group in sorted(routed):
        if "movement" in routed[group] and \
                _group_has_movement(target_config, group):
            for spot in spots:
                add("spot_verify", group,
                    {"group": group, "action": "aim_spot", "spot": spot})
            add("focus_capture", group,
                {"group": group, "action": "hold_aim_for_capture"})

    for group in sorted(routed):
        if "colour" in routed[group]:
            add("colour_sanity", group,
                {"group": group, "action": "rgb_steps"})

    for group in sorted(routed):
        if "special" in routed[group]:
            add("special_verify", group,
                {"group": group, "action": "special_steps"})

    scrub_song = busiest_song or (sorted(source_config.songs)[0]
                                  if source_config.songs else "")
    if scrub_song:
        add("scrub", "", {"song": scrub_song, "action": "scrub"})

    checklist = PreflightChecklist(items=items)
    return checklist


# ---------------------------------------------------------------------------
# standalone pre-flight (Tools > Venue Pre-Flight, no morph involved)
# ---------------------------------------------------------------------------

def derive_plan_from_config(config) -> MorphPlan:
    """A synthetic identity plan mirroring the config's OWN lane
    routing, so ``generate_checklist(config, plan, config)`` produces
    the same flash/aim/colour items for a rig that was never morphed -
    the Tools menu path. Edge ids are content-derived (not random) so
    :func:`plan_fingerprint` is stable across sessions and the saved
    checklist resumes."""
    plan = MorphPlan(name="preflight")
    groups = set(getattr(config, "groups", {}) or {})
    seen = set()
    for song in (getattr(config, "songs", {}) or {}).values():
        if not song.timeline_data:
            continue
        for lane in song.timeline_data.lanes:
            sublanes = set()
            for block in lane.light_blocks:
                for sublane, attr in SUBLANE_ATTRS.items():
                    if getattr(block, attr, None):
                        sublanes.add(sublane)
            targets = list(getattr(lane, "fixture_targets", []) or [])
            if not targets and getattr(lane, "fixture_group", ""):
                targets = [lane.fixture_group]
            for raw in targets:
                # Indexed targets ("Group:N") test the whole group.
                group = raw if raw in groups else raw.split(":")[0]
                if group not in groups:
                    continue
                for sublane in sorted(sublanes):
                    # Keyed by SELECTOR, not lane id: the same group's
                    # lane recurs in every song and would otherwise
                    # generate one identical synthetic edge per song.
                    key = (raw, sublane, group)
                    if key in seen:
                        continue
                    seen.add(key)
                    edge_id = hashlib.sha256(
                        "|".join(key).encode("utf-8")).hexdigest()[:12]
                    plan.edges.append(MorphEdge(
                        source_group=raw,
                        sublane=sublane, target_group=group,
                        edge_id=edge_id))
    return plan


def plan_fingerprint(plan: MorphPlan) -> str:
    """Stable content hash of a plan's WIRING. Metadata (name, notes,
    author, created date) and the config identity hashes are excluded:
    renaming or re-stamping a plan must not invalidate a half-finished
    checklist - only rewiring should trigger the regenerate offer."""
    data = plan.to_dict()
    for key in ("source_hash", "target_hash", "name", "notes",
                "author", "created"):
        data.pop(key, None)
    canonical = yaml.safe_dump(data, sort_keys=True, allow_unicode=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# export guard (design doc 7.5)
# ---------------------------------------------------------------------------

def export_guard_message(checklist_path: str,
                         current_target_hash: str,
                         translate: Callable[[str], str] = str
                         ) -> Optional[str]:
    """The hard warning the exporter must show, or None when clear.

    A `.qxw` export MATERIALIZES pan/tilt: exporting before pre-flight
    completion bakes uncalibrated geometry into the file. Also stale:
    the checklist completed, but the config changed afterwards."""
    if not os.path.exists(checklist_path):
        return None
    try:
        checklist = PreflightChecklist.load(checklist_path)
    except Exception:
        logger.debug("Pre-flight checklist unreadable; no export guard", exc_info=True)
        return None
    if not checklist.complete:
        remaining = len(checklist.pending())
        return translate(GUARD_INCOMPLETE).format(remaining)
    if checklist.completed_target_hash and \
            current_target_hash != checklist.completed_target_hash:
        return translate(GUARD_STALE)
    return None
