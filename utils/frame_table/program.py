"""The whole rig for one state of the lanes: which blocks run, and which of
them fade. Made once for each state (lanes.py), then ``run`` for a frame."""
from __future__ import annotations

from collections import OrderedDict

import numpy as np

from . import heads
from .dimmers import KERNELS, draw_ahead
from .looks import LookSet

SCALE, LERP, SNAP = 0, 1, 2
EMPTY = np.zeros(0, int)


def last_of_each(where, *others):
    """Each channel once: the last value counts."""
    if len(where) < 2:
        return where, *others
    order = np.argsort(where, kind="stable")
    last = np.append(where[order][1:] != where[order][:-1], True)
    keep = np.sort(order[last])
    return where[keep], *(o[keep] for o in others)


def _joined(parts, kind=int):
    return np.concatenate(parts) if parts else np.zeros(0, kind)


def _nbytes(value) -> int:
    if isinstance(value, np.ndarray):
        return value.nbytes
    if isinstance(value, dict):
        value = value.values()
    elif not isinstance(value, (list, tuple)):
        return 0
    return sum(map(_nbytes, value))


class _Terms:
    """Rows of a table that is summed up in every frame."""

    def __init__(self, *kinds):
        self._kinds = kinds
        self._parts = [[] for _ in kinds]

    def add(self, count, *columns):
        for part, column in zip(self._parts, columns):
            part.append(np.broadcast_to(column, count))

    def columns(self):
        return [_joined(p, k).astype(k) for p, k
                in zip(self._parts, self._kinds)]


class Program:
    """``levels`` holds, one after the other: a 1; the rows of the dimmer
    effects; the levels of the last frame; those of lamps without a dimmer
    under a look; the channels of the looks; the levels of segments that
    fade. A channel is ``int(factor * levels[follow])``, and one of a look
    is rounded instead. One that fades is the weighted sum of several."""

    def __init__(self, lanes, running, grades):
        self.lanes = lanes
        rig = lanes.rig
        by_stack = OrderedDict()
        for row, grade in zip(running.tolist(), grades.tolist()):
            by_stack.setdefault(int(lanes.stack_of[row]), []).append(
                (int(lanes.position[row]), grade, row))
        self._rows_of = {}
        self._fades = {}
        self._weights = []          # rows of the weight table
        self._layers = []           # (stack, [(piece, grade, block)])
        table = []
        for number, layers in by_stack.items():
            stack = lanes.all[number]
            # What a full layer hides is not there (visible_layers).
            top = max((i for i, (_, g, _) in enumerate(layers) if g == 2),
                      default=0)
            shown = []
            for position, grade, row in layers[top:]:
                piece = stack.pieces[position]
                shown.append((piece, grade, len(table)))
                block = piece.block
                table.append((row, piece.speed or 1.0,
                              getattr(block, "build_fraction", 0.7),
                              getattr(block, "direction", "") == "out",
                              getattr(block, "direction", "") == "down"))
            self._layers.append((stack, shown))
        rows = np.array([t[0] for t in table], int)
        self.clock = lanes.clock[rows]
        self.start, self.end = lanes.start[rows], lanes.end[rows]
        self.ramp_in, self.ramp_out = lanes.ramp_in[rows], lanes.ramp_out[rows]
        self.values = {
            "start": self.start, "duration": self.end - self.start,
            "speed": np.array([t[1] for t in table], float),
            "build": np.array([t[2] for t in table], float),
            "out": np.array([t[3] for t in table], bool),
            "down": np.array([t[4] for t in table], bool)}
        self._build_rows()
        self._build_looks(rig)
        self._build_channels(rig)
        self._build_heads(rig)
        # Only needed to put it together.
        del self._layers, self._owner, self._heads_order, self._fades, \
            self._weights, self._rows_of, self._look_at, self._undimmed_at
        self.bytes = _nbytes({k: v for k, v in vars(self).items()
                              if k != "lanes"})

    # -- rows ----------------------------------------------------------------

    def _build_rows(self):
        """Where the rows of each piece are in ``levels``."""
        by_kind = {}
        for stack, shown in self._layers:
            if stack.attr == "dimmer_blocks":
                for piece, _, block in shown:
                    if piece.kinds and piece.rows:
                        by_kind.setdefault(piece.kinds, []).append(
                            (piece, block))
        at = 1
        self.kernels = []
        for kind, members in by_kind.items():
            columns = {name: np.concatenate([p.columns[name]
                                             for p, _ in members])
                       for name in members[0][0].columns if name != "flat"}
            columns["j"] = np.repeat([b for _, b in members],
                                     [p.rows for p, _ in members])
            start = at
            for piece, block in members:
                self._rows_of[block] = at
                at += piece.rows
            if kind == "sparkle":
                columns["table"] = self.lanes.rig.sparkles
                columns["blocks"] = [
                    (b, self._rows_of[b] - start,
                     self._rows_of[b] - start + p.rows) for p, b in members]
            self.kernels.append((KERNELS[kind], slice(start, at), columns))
        self.kept_at = at

    def _follow(self, piece, block, follow):
        """Rows of a piece as places in ``levels``."""
        return np.where(follow < 0, 0, follow + self._rows_of.get(block, 0))

    # -- looks ---------------------------------------------------------------

    def _build_looks(self, rig):
        """The looks of all lanes together, and where their values are in
        ``levels``."""
        self._look_at, self._undimmed_at = {}, {}
        at = self.undimmed_from = self.kept_at + rig.segment_count
        dimmed, found = {}, []
        for stack, shown in self._layers:
            if stack.attr == "dimmer_blocks":
                dimmed[id(stack.lane)] = shown
            elif stack.attr == "colour_blocks":
                looks = [s for s in shown if s[0].look is not None]
                found += [(stack, *s) for s in looks]
                layout = looks[0][0].columns if looks else None
                if looks and layout["undimmed_count"] \
                        and id(stack.lane) in dimmed:
                    self._undimmed_at[id(stack.lane)] = at
                    at += layout["undimmed_count"]
        self.undimmed_count = at - self.undimmed_from
        # Which, factor, row, weight row, place, whole steps.
        terms = _Terms(int, float, int, int, int, bool)
        for stack, shown in self._layers:
            start = self._undimmed_at.get(id(stack.lane))
            if start is not None and stack.attr == "colour_blocks":
                layout = next(s[0].columns for s in shown
                              if s[0].look is not None)
                self._undimmed_terms(terms, layout, start,
                                     dimmed[id(stack.lane)])
        self._undimmed_terms_made = terms
        self.looks = LookSet([piece.look for _, piece, _, _ in found]) \
            if found else None
        self.look_block = np.array([f[3] for f in found], int)
        self.looks_from = at
        # Row in the LookSet, and the level it follows.
        self._look_rows, self._look_piece = [], []
        for number, (stack, piece, _, block) in enumerate(found):
            self._look_at[block] = at, number
            self._look_rows.append(self.looks.colour_starts[number]
                                   + piece.factor)
            self._look_piece.append((at - self.looks_from, piece))
            at += len(piece.where)
        self.look_rows = _joined(self._look_rows)
        self.look_follow = np.zeros(len(self.look_rows), int)
        self.fade_from = at

    def _undimmed_terms(self, terms, layout, start, shown):
        """LookPlan.fold_levels: the dimmer blocks of the lane as a level."""
        alone = len(shown) == 1 and shown[0][1] == 2
        row = -1 if alone else self._coefficients(
            [b for _, _, b in shown], False)
        for position, (piece, _, block) in enumerate(shown):
            for lamp, first, count in layout["undimmed"]:
                own = piece.undimmed.get(lamp)
                if own is None:
                    continue
                in_segments, rows = own
                rows = rows if in_segments else rows[:1]
                if len(rows) == 1:
                    rows = rows * count
                rows = np.array(rows[:count], int)
                amount = piece.block.intensity
                terms.add(len(rows), start - self.undimmed_from + first
                          + np.arange(len(rows)),
                          int(amount) if in_segments else amount,
                          self._follow(piece, block, rows), row, position,
                          not in_segments)

    # -- fading --------------------------------------------------------------

    def _coefficients(self, members, based):
        """A row of the weight table for blocks that fade over each other,
        bottom up; ``based``: the lowest counts in full."""
        key = tuple(members), based
        if key not in self._fades:
            self._fades[key] = len(self._weights)
            self._weights.append(key)
        return self._fades[key]

    def _fold(self, layers, classes):
        """``layers``: [(keys, grade, block)] bottom up, each key once in a
        layer. ``classes`` of a key: how it blends. Yields (kind of result,
        keys, [(layer, places in the layer, weight row, position)])."""
        keys = [k for k, _, _ in layers]
        if all(len(k) == len(keys[0]) and (k == keys[0]).all()
               for k in keys[1:]):
            union = keys[0]
            present = np.ones((len(layers), len(union)), bool)
            places = np.tile(np.arange(len(union)), (len(layers), 1))
        else:
            union = np.unique(np.concatenate(keys))
            present = np.zeros((len(layers), len(union)), bool)
            places = np.zeros((len(layers), len(union)), int)
            for n, k in enumerate(keys):
                at = np.searchsorted(union, k)
                present[n, at] = True
                places[n, at] = np.arange(len(k))
        if not len(union):
            return
        pattern = (present * (1 << np.arange(len(layers)))[:, None]).sum(
            axis=0) * 3 + classes(union)
        for code in np.unique(pattern).tolist():
            chosen = np.flatnonzero(pattern == code)
            blend, bits = code % 3, code // 3
            if blend == SCALE:
                members, based = [n for n in range(len(layers))], False
            else:
                members, based = [], True
                for n, (_, grade, _) in enumerate(layers):
                    if not bits >> n & 1:
                        if grade >= 1:      # over the half: it is gone
                            members = []
                    elif blend == SNAP:
                        members = [n] if grade >= 1 or not members \
                            else members
                    else:
                        members.append(n)
            if not members:
                continue
            if blend == SNAP:
                yield union[chosen], [
                    (members[0], places[members[0], chosen], None, 0)]
                continue
            row = self._coefficients([layers[n][2] for n in members], based)
            yield union[chosen], [
                (n, places[n, chosen], row, position)
                for position, n in enumerate(members) if bits >> n & 1]

    # -- channels ------------------------------------------------------------

    def _build_channels(self, rig):
        single = _Terms(int, float, int, float)     # where, factor, follow,
        #                                             what rounding adds
        # Which, factor, follow, weight row, place, whole steps.
        fading = _Terms(int, float, int, int, int, bool)
        fading_where, owners = [], []
        fade_segments = _Terms(int, int, int, int)  # which, follow, row, place
        lights = []
        fade_count = segment_fades = 0
        order = 0
        heads_ = []
        scopes = {}
        dimmed = {}
        dimmer_order = {}
        self.uses_kept = False
        coloured = self.lanes.coloured
        for stack, shown in self._layers:
            if stack.attr == "dimmer_blocks" and stack.lane.scope in coloured:
                dimmed.setdefault(stack.lane.scope, []).append(
                    shown[0][0].lamps)
        kept_of = {}
        for scope, lamps in dimmed.items():
            kept = np.zeros(len(rig.lamps), bool)
            kept[np.concatenate(lamps)] = True
            kept_of[scope] = np.repeat(kept, rig.segments)
        numbers = self.kept_at + np.arange(rig.segment_count)
        for stack, shown in self._layers:
            if stack.attr == "movement_blocks":
                heads_.append((order, stack, shown))
                order += 1
                continue
            scope = stack.lane.scope
            source = scopes.get(scope)
            if source is None and scope in coloured:
                # Until a dimmer of this frame says otherwise: what the
                # last frame left, where a dimmer still runs.
                kept = kept_of.get(scope)
                source = scopes[scope] = np.zeros(rig.segment_count, int) \
                    if kept is None else np.where(kept, numbers, 0)
            alone = len(shown) == 1 and shown[0][1] == 2
            if stack.attr == "dimmer_blocks":
                dimmer_order[id(stack.lane)] = order, shown
                follows = [self._follow(p, b, p.follow) for p, _, b in shown]
                if source is None:
                    pass
                elif alone:
                    piece, _, block = shown[0]
                    source[piece.cleared] = 0
                    source[piece.segments] = self._follow(
                        piece, block, piece.levels)
                else:
                    source[shown[0][0].cleared] = 0
                    layers = [(p.segments, g, b) for p, g, b in shown]
                    for keys, terms in self._fold(
                            layers, lambda k: np.where(
                                rig.segment_scales[k], SCALE, LERP)):
                        which = segment_fades + np.arange(len(keys))
                        for n, places, row, position in terms:
                            piece, _, block = shown[n]
                            fade_segments.add(
                                len(keys), which, self._follow(
                                    piece, block, piece.levels[places]),
                                row, position)
                        source[keys] = self.fade_from + which
                        segment_fades += len(keys)
            elif stack.attr == "colour_blocks":
                follows = [np.where(p.follow < 0, 0, source[p.follow])
                           for p, _, _ in shown]
                self.uses_kept |= any(self._touches(f, rig) for f in follows)
                for n, (piece, _, block) in enumerate(shown):
                    if piece.look is not None:
                        follows[n] = self._follow_look(
                            stack, piece, block, follows[n])
                if id(stack.lane) in dimmer_order \
                        and any(p.look is not None for p, _, _ in shown):
                    lights.append((dimmer_order[id(stack.lane)][0], order,
                                   shown, alone))
            else:
                follows = [np.zeros(len(p.where), int) for p, _, _ in shown]
            factors = [p.factor if p.look is None else np.ones(len(p.where))
                       for p, _, _ in shown]
            if alone:
                piece = shown[0][0]
                single.add(len(piece.where), piece.where, factors[0],
                           follows[0], 0.0 if piece.look is None else 0.5)
                owners.append((order, len(piece.where), False))
            else:
                for keys, terms in self._fold(
                        [(p.where, g, b) for p, g, b in shown],
                        lambda k: rig.blend[k].astype(int)):
                    n, places, row, _ = terms[0]
                    if row is None:
                        single.add(len(keys), keys, factors[n][places],
                                   follows[n][places],
                                   0.0 if shown[n][0].look is None else 0.5)
                        owners.append((order, len(keys), False))
                        continue
                    which = fade_count + np.arange(len(keys))
                    for n, places, row, position in terms:
                        fading.add(len(keys), which, factors[n][places],
                                   follows[n][places], row, position,
                                   shown[n][0].look is None)
                    fading_where.append(keys)
                    owners.append((order, len(keys), True))
                    fade_count += len(keys)
            order += 1

        self.segment_fades = segment_fades
        self.segment_terms = fade_segments.columns()
        self.size = self.fade_from + segment_fades
        #: Where the level of each segment is after this frame.
        self.source = scopes.get(0)

        # Who has the last word on a channel.
        self._owner = np.full(rig.size, -1, np.int64)
        single_order = np.repeat([o for o, _, f in owners if not f],
                                 [c for _, c, f in owners if not f]) \
            .astype(int)
        fading_order = np.repeat([o for o, _, f in owners if f],
                                 [c for _, c, f in owners if f]).astype(int)
        where, factor, follow, half = single.columns()
        fade_where = _joined(fading_where)
        self._owner[where] = single_order       # the last one stays
        other = np.full(rig.size, -1, np.int64)
        other[fade_where] = fading_order
        self._owner = np.maximum(self._owner, other)
        self._heads_order = heads_
        for number, stack, shown in heads_:
            tail = shown[0][0].tail[0]
            self._owner[tail] = np.maximum(self._owner[tail], number)

        keep = self._owner[where] == single_order
        where, factor, follow, half = (
            a[keep] for a in (where, factor, follow, half))
        fixed = follow == 0
        idle = self.lanes.idle
        self.base = rig.idle.copy() if idle else np.zeros(rig.size, np.uint8)
        self.claims = rig.idle_claims.copy() if idle \
            else np.zeros(rig.size, bool)
        self.base[where[fixed]] = np.clip(
            np.trunc(factor[fixed]), 0, 255).astype(np.uint8)
        self.where, self.factor, self.follow, self.half = (
            a[~fixed] for a in (where, factor, follow, half))
        self.clip = bool(((self.factor > 255) | (self.factor < 0)).any()
                         or self.half.any())
        self.claims[where] = True

        keep = self._owner[fade_where] == fading_order
        number = np.cumsum(keep) - 1
        which, factor, follow, row, place, steps = fading.columns()
        kept = keep[which] if len(which) else np.zeros(0, bool)
        self.fade_where = fade_where[keep]
        self.fade_which = number[which[kept]] if len(which) else EMPTY
        self.fade_factor, self.fade_follow, self.fade_steps = (
            a[kept] for a in (factor, follow, steps))
        self._fade_places = row[kept], place[kept]
        self.claims[self.fade_where] = True
        self._build_lights(lights)

    def _follow_look(self, stack, piece, block, follow):
        """Its channels in ``levels``, and what level each of them has."""
        at, _ = self._look_at[block]
        rows = at + np.arange(len(piece.where))
        start = self._undimmed_at.get(id(stack.lane))
        if start is not None:
            level = piece.columns["level"]
            follow = np.where(level >= 0, start + level, follow)
        self.look_follow[rows - self.looks_from] = follow
        return rows

    def _build_lights(self, lights):
        """The dimmers of a lane that shows a look take its brightness
        (LookPlan.fixture_light)."""
        where, count = [], 0
        terms = _Terms(int, int, int, int)      # which, row, weight, place
        for first, last, shown, alone in lights:
            layout = next(p.columns for p, _, _ in shown
                          if p.look is not None)
            at, light = layout["dimmers"], layout["light"]
            keep = (self._owner[at] >= first) & (self._owner[at] <= last)
            at, light = at[keep], light[keep]
            row = -1 if alone else self._coefficients(
                [b for _, _, b in shown], False)
            for position, (piece, _, block) in enumerate(shown):
                terms.add(len(at), count + np.arange(len(at)),
                          0 if piece.look is None else 1
                          + self.looks.light_starts[self._look_at[block][1]]
                          + light, row, position)
            where.append(at)
            count += len(at)
        self.light_where = _joined(where)
        self.light_terms = terms.columns()

    def _touches(self, follow, rig):
        return bool(((follow >= self.kept_at)
                     & (follow < self.kept_at + rig.segment_count)).any())

    # -- heads ---------------------------------------------------------------

    def _build_heads(self, rig):
        self.moving = None
        rows, count, tails = [], 0, [[], [], []]
        self.reference_row = np.full(len(rig.lamps), -1)
        for number, stack, shown in self._heads_order:
            first = shown[0][0]
            where, head, part = first.tail
            keep = self._owner[where] == number
            if not keep.any():
                continue
            # Only the heads this lane has the last word on.
            wins = np.zeros(first.rows, bool)
            wins[head[keep]] = True
            chosen = np.flatnonzero(wins)
            place = np.cumsum(wins) - 1 + count
            alone = len(shown) == 1 and shown[0][1] == 2
            row = None if alone else self._coefficients(
                [b for _, _, b in shown], True)
            for position, (piece, _, block) in enumerate(shown):
                rows.append((piece, block, chosen, count, row, position))
            for column, value in zip(tails, (
                    where[keep], place[head[keep]], part[keep])):
                column.append(value)
            self.reference_row[first.lamps[chosen]] = \
                count + np.arange(len(chosen))
            count += len(chosen)
        self._finish_weights()
        if not rows:
            return
        columns = {k: np.concatenate([r[0].columns[k][r[2]] for r in rows])
                   for k in rows[0][0].columns}
        columns["on_plane"] = np.flatnonzero(columns["flat"])
        counts = [len(r[2]) for r in rows]
        shapes = np.concatenate([r[0].shapes[r[2]] for r in rows])
        depth, last = self._depth, len(self._weights) * self._depth
        self.moving = {
            "columns": columns, "shapes": heads.shape_groups(shapes, columns),
            "j": np.repeat([r[1] for r in rows], counts),
            "targets": np.concatenate(
                [r[3] + np.arange(len(r[2])) for r in rows]),
            "fades": np.repeat([last if r[4] is None else r[4] * depth + r[5]
                                for r in rows], counts),
            "count": count,
            "where": np.concatenate(tails[0]),
            "take": np.concatenate(tails[1]) * 4 + np.concatenate(tails[2])}
        self.fades_heads = any(r[4] is not None for r in rows)
        self.claims[self.moving["where"]] = True
        if self.lanes.has_tracks:
            self._heads = [(r[0], r[1], r[2]) for r in rows]
            self._join_tracks()

    def _join_tracks(self):
        self._joined = [piece.track for piece, _, _ in self._heads]
        self.tracks = _one_list([(piece.track, chosen)
                                 for piece, _, chosen in self._heads])

    def _finish_weights(self):
        """The table of the blocks that fade over each other."""
        self._depth = depth = max((len(m) for m, _ in self._weights),
                                  default=1)
        count = len(self._weights)
        self.fade_blocks = np.zeros((count, depth), int)
        self.fade_used = np.zeros((count, depth), bool)
        self.fade_based = np.zeros(count, bool)
        for row, (members, based) in enumerate(self._weights):
            self.fade_blocks[row, :len(members)] = members
            self.fade_used[row, :len(members)] = True
            self.fade_based[row] = based

        def places(row, place):
            # After the table comes a 1, for what does not fade.
            return np.where(row < 0, count * depth, row * depth + place)
        self.fade_weight = places(*self._fade_places)
        which, follow, row, place = self.segment_terms
        self.segment_terms = which, follow, places(row, place)
        which, light, row, place = self.light_terms
        self.light_terms = which, light, places(row, place)
        which, factor, follow, row, place, steps = \
            self._undimmed_terms_made.columns()
        self.undimmed_terms = (which, factor, follow, places(row, place),
                               steps)
        del self._undimmed_terms_made, self._look_rows, self._look_piece, \
            self._fade_places

    # -- a frame -------------------------------------------------------------

    def run(self, times, bpms):
        """(channels, claims, None or (pose of the track, whether there is
        one) of every row of ``reference_row``)"""
        lanes, values = self.lanes, self.values
        now = times[self.clock]
        values["time"] = now - self.start
        values["beat"] = 60.0 / bpms[self.clock]
        weights = self._weigh(now)

        levels = np.empty(self.size)
        levels[0] = 1.0
        for kernel, place, columns in self.kernels:
            levels[place] = kernel(columns, values)
        if self.uses_kept:
            levels[self.kept_at:self.undimmed_from] = lanes.kept
        if self.segment_fades:
            which, follow, weight = self.segment_terms
            levels[self.fade_from:] = np.bincount(
                which, levels[follow] * weights[weight], self.segment_fades)
        lights = None
        if self.looks is not None:
            lights = self._run_looks(levels, weights, bpms)

        out = self.base.copy()
        amount = self.factor * levels[self.follow]
        if self.clip:
            amount = np.clip(amount + self.half, 0.0, 255.0)
        out[self.where] = amount.astype(np.uint8)
        if len(self.fade_where):
            amount = self.fade_factor * levels[self.fade_follow]
            amount = np.clip(np.where(self.fade_steps, np.trunc(amount),
                                      amount), 0.0, 255.0)
            out[self.fade_where] = np.clip(np.floor(np.bincount(
                self.fade_which, amount * weights[self.fade_weight],
                len(self.fade_where)) + 0.5), 0, 255).astype(np.uint8)
        if len(self.light_where):
            which, light, weight = self.light_terms
            light = np.bincount(which, lights[light] * weights[weight],
                                len(self.light_where))
            out[self.light_where] = np.clip(np.floor(
                out[self.light_where] * light + 0.5), 0, 255).astype(np.uint8)
        if self.source is None:
            lanes.kept.fill(1.0)
        else:
            lanes.kept = levels[self.source]
        poses = self._move(out, weights) if self.moving else None
        return out, self.claims, poses

    def _run_looks(self, levels, weights, bpms):
        if self.undimmed_count:
            which, factor, follow, weight, steps = self.undimmed_terms
            amount = factor * levels[follow]
            amount = np.where(steps, np.trunc(amount), amount) / 255.0
            levels[self.undimmed_from:self.looks_from] = np.bincount(
                which, amount * weights[weight], self.undimmed_count)
        block = self.look_block
        # In the order of effects.looks.look_beat, to the last bit.
        colours, lights = self.looks.run(
            self.values["time"][block] * bpms[self.clock[block]] / 60.0
            * self.values["speed"][block])
        levels[self.looks_from:self.fade_from] = \
            colours[self.look_rows] * levels[self.look_follow]
        return np.append(1.0, lights)

    def _weigh(self, now):
        """The share of every block in what it fades over, and a 1."""
        if not len(self.fade_blocks):
            return np.ones(self._depth)
        weight = np.ones(len(now))
        since, left = now - self.start, self.end - now
        fading = since < self.ramp_in
        weight[fading] = since[fading] / self.ramp_in[fading]
        fading = left < self.ramp_out
        weight[fading] = np.minimum(weight[fading],
                                    left[fading] / self.ramp_out[fading])
        table = np.where(self.fade_used, weight[self.fade_blocks], 0.0)
        over = np.ones_like(table)
        for column in range(table.shape[1] - 2, -1, -1):
            over[:, column] = over[:, column + 1] * (1.0 - table[:, column + 1])
        table[self.fade_based, 0] = 1.0
        return np.append((table * over).reshape(-1), np.ones(self._depth))

    def _move(self, out, weights):
        moving, values = self.moving, self.values
        lanes = self.lanes
        duration = values["duration"]
        with np.errstate(divide="ignore", invalid="ignore"):
            cycles = np.where(duration > 0, duration / (values["beat"] * 4)
                              * values["speed"] * 0.25, 0.0)
            turns = np.where(duration > 0, values["time"] / duration,
                             0.0) * cycles
        if lanes.has_tracks:
            self._follow_tempo(cycles.tolist())
        turns = turns[moving["j"]]
        aims = heads.movement_at(lanes.rig, moving["columns"], turns,
                                 moving["shapes"])
        if self.fades_heads:
            aims = self._sum(aims, weights)
        value = heads.split16(aims)
        parts = np.stack([value[:, 0] >> 8, value[:, 0] & 255,
                          value[:, 1] >> 8, value[:, 1] & 255], axis=1)
        out[moving["where"]] = parts.reshape(-1)[moving["take"]]
        if not lanes.has_tracks:
            return None
        tracks = self.tracks
        poses = np.zeros((len(turns), 2))
        if len(tracks["xs"]):
            x = np.where(tracks["cyclic"], turns % 1.0,
                         np.minimum(np.maximum(turns, 0.0), tracks["end"]))
            first, count = tracks["first"], tracks["count"]
            at = np.searchsorted(tracks["line"],
                                 x + tracks["base"], "right") - 1
            at = np.maximum(first, np.minimum(at, first + count - 2))
            at = np.minimum(at, len(tracks["xs"]) - 1)
            after = np.minimum(at + 1, np.maximum(first + count - 1, 0))
            a, b = tracks["xs"][at], tracks["xs"][after]
            share = np.where(b > a, (x - a) / np.where(b > a, b - a, 1.0),
                             0.0)[:, None]
            pose = tracks["poses"]
            poses = pose[at] + share * (pose[after] - pose[at])
        if self.fades_heads:
            poses = self._sum(poses, weights)
        known = np.ones(moving["count"], bool)
        known[moving["targets"][~tracks["known"]]] = False
        return poses, known

    def _follow_tempo(self, cycles):
        changed = [(piece, cycles[block]) for piece, block, _ in self._heads
                   if abs(piece.cycles - cycles[block]) > 1e-9]
        if changed:
            self.lanes.follow_tempo(changed)
        if any(old is not piece.track for old, (piece, _, _)
               in zip(self._joined, self._heads)):
            self._join_tracks()

    def _sum(self, pairs, weights):
        moving = self.moving
        share = weights[moving["fades"]]
        return np.stack([np.bincount(
            moving["targets"], pairs[:, axis] * share, moving["count"])
            for axis in (0, 1)], axis=1)

    def draw_ahead(self, until, start=None) -> bool:
        """The random numbers of the next frames, or of the first ones when
        this state begins at ``start``. False: no time left."""
        values, ahead = self.values, 2
        if start is not None:
            values, ahead = {**values, "time": start - self.start}, 0
        return all(draw_ahead(columns, values, until, ahead)
                   for _, _, columns in self.kernels if "blocks" in columns)


def _one_list(tracks):
    """The tracks of several pieces, of the chosen heads each."""
    parts, samples, all_heads = [], 0, 0
    for whole, chosen in tracks:
        part = {k: whole[k][chosen] for k in ("known", "first", "count",
                                              "end", "cyclic")}
        part["first"] = part["first"] + samples
        part["base"] = 2.0 * (all_heads + chosen)
        part["xs"], part["poses"] = whole["xs"], whole["poses"]
        part["line"] = whole["line"] + 2.0 * all_heads
        samples += len(whole["xs"])
        all_heads += len(whole["count"])
        parts.append(part)
    return {k: np.concatenate([p[k] for p in parts]) for k in parts[0]}
