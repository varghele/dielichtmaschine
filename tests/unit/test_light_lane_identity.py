"""A lane keeps its id on the way through the timeline: plans of the
morph format 1 name their lanes by it (utils/morph/plan.py)."""

from config.models import LightLane as LaneModel
from timeline.light_lane import LightLane


def test_the_id_survives_the_timeline():
    model = LaneModel(name="Wash", fixture_targets=["A"], lane_id="abc")
    assert LightLane.from_data_model(model).to_data_model().lane_id == "abc"


def test_saving_twice_gives_the_same_id():
    lane = LightLane("New")
    assert lane.to_data_model().lane_id == lane.to_data_model().lane_id


def test_new_lanes_differ():
    assert LightLane("A").lane_id != LightLane("B").lane_id
