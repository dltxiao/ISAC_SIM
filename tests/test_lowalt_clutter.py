from isacsim.config import load_scene
from isacsim.core.engine import Simulation
from isacsim.core.records import MemorySink
from isacsim.detect.reference import ReferenceDetector


def test_birds_and_clutter_are_objects_not_attack_tracks():
    scene = load_scene("configs/scenes/lowalt_logistics.yaml")
    scene.duration_s = 8.0
    for s in scene.sensors:
        if s.kind == "isac":
            s.clutter_rate = 5.0
            s.bird_rate = 5.0
    sink = MemorySink(limit=120_000)
    det = ReferenceDetector(scene)
    sim = Simulation(scene, sink=sink, run_id="clutter-test", detector=det)
    sim.run()
    assert sim.state == "stopped" and sim.error is None
    kinds = {o.get("target_kind") for r in sink.records if r.stream == "sensing.objects"
             for o in r.payload.get("objects", [])}
    assert {"bird", "clutter"} <= kinds
    assert not any(a.rule == "air_ghost_track" for a in det.alerts)
