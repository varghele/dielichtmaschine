"""Trial B (docs/trials/b.md): the song compiled into flat arrays for the
whole rig, and a frame calculated in a few steps over all of them.

    rig.py      addresses, places and yokes of all lamps
    dimmers.py  the dimmer effects, all rows of one effect at once
    heads.py    movement shapes, aims, yoke conversion, pose tracks
    lanes.py    blocks -> pieces -> programs -> the frame of a set of lanes
    busk.py     what the Live tab writes on top
    engine.py   the class for scripts/frame_referee.py
"""


class NotCovered(Exception):
    """This project needs something the table cannot do yet."""
