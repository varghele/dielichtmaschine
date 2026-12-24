"""The light of a frame, calculated for the whole rig at once
(docs/profiling-plan.md).

    table.py    FrameTable: a frame, the edits, the time between two frames
    sources.py  the layers of the output as arrays
    lanes.py    blocks -> pieces -> programs
    program.py  the rig in one state of the lanes; a frame of it
    dimmers.py  the dimmer effects, all rows of one effect at once
    looks.py    the looks
    heads.py    movement shapes, aims, yoke conversion, pose tracks
    busk.py     what the Live tab writes on top
    rig.py      addresses, places and yokes of all lamps
"""
