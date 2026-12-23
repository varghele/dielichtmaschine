"""Trial A: the light of the whole rig with NumPy (docs/trials/a.md).

Lanes, blocks, layers and their order stay as they are. What changes is who
does the counting: every running effect is worked out for all its lamps and
pixels at once, and all channels are written in one step.

    rig.py       the lamps as numbers: addresses, ranges, what a model writes
    levels.py    the dimmer effects, for many places at once
    moves.py     the movement shapes, the aim, the real yoke
    program.py   lanes -> parts that are kept -> one frame
    live.py      the Live tab: its effects and what is touched on top
    engine.py    all of it behind the interface of scripts/frame_referee.py
"""
