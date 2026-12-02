"""层流水线：顺序、trace 边界、ctx.layer()（docs/17 §U11）。"""
from __future__ import annotations

from isacsim.config import default_scene
from isacsim.core.engine import Simulation
from isacsim.detect.reference import ReferenceDetector

ROAD_ORDER = ["sensing", "v2x", "uu", "core", "auth", "platform", "control", "task", "edge"]


def _sim():
    scene = default_scene(seed=3)
    scene.duration_s = 1.0
    scene.streams.jsonl = False
    scene.streams.graph = True
    return Simulation(scene, out_dir=None, detector=ReferenceDetector(scene))


def test_road_layer_slots_are_ordered_and_boundaries_declared():
    sim = _sim()
    names = [slot.name for slot in sim._layer_slots]
    assert names == ROAD_ORDER
    assert [slot.name for slot in sim._layer_slots if slot.boundary] == ["core", "platform"]
    assert sim._layer_slots[0].layer is sim.sensing
    assert sim._layer_slots[-1].layer is sim.edge


def test_step_once_dispatches_each_slot_once_in_order():
    sim = _sim()
    names = [slot.name for slot in sim._layer_slots]
    seen: list[str] = []
    for slot in sim._layer_slots:
        slot.layer.tick = lambda ctx, n=slot.name: seen.append(n)
    sim.start()
    try:
        assert sim.step_once()
        assert seen == names
        assert sim.last_ctx.layer("core") is sim.core
        assert sim.last_ctx.layer("nope") is None
    finally:
        sim.stop()


def test_edge_layer_can_be_disabled_by_streams():
    scene = default_scene(seed=3)
    scene.streams.jsonl = False
    scene.streams.graph = False
    sim = Simulation(scene, out_dir=None, detector=ReferenceDetector(scene))
    assert "edge" not in [slot.name for slot in sim._layer_slots]
