from isacsim.config import load_scene
from isacsim.core.engine import Simulation
from isacsim.core.records import MemorySink


def test_conflict_speed_advisory_flows_to_c2():
    scene = load_scene("configs/scenes/lowalt_logistics.yaml")
    scene.duration_s = 60.0
    sink = MemorySink(limit=120_000)
    sim = Simulation(scene, sink=sink, run_id="utm-speed-test")
    sim.run()
    assert sim.state == "stopped" and sim.error is None
    cmds = [r.payload for r in sink.records if r.stream == "utm.command"]
    speed = [p for p in cmds if p.get("action") == "speed"]
    assert speed, "conflict should produce a speed advisory"
    uid = speed[0]["uav_id"]
    c2 = [r.payload for r in sink.records if r.stream == "uav.c2"
          and r.payload.get("uav_id") == uid
          and str(r.payload.get("issued_by")) == "utm:UTM-01"]
    assert c2 and c2[0]["status"] == "pass"
