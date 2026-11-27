from isacsim.config import load_scene
from isacsim.core.engine import Simulation
from isacsim.core.records import MemorySink


def test_mixed_profile_has_uav_and_vehicle_state():
    scene = load_scene("configs/scenes/lowalt_logistics.yaml")
    scene.profile = "mixed"
    scene.world.sumo.enabled = True
    scene.duration_s = 2.0
    sink = MemorySink(limit=100_000)
    sim = Simulation(scene, sink=sink, run_id="mixed-state-test")
    sim.run()
    assert sim.state == "stopped" and sim.error is None
    snaps = [r.payload for r in sink.records if r.stream == "state.snapshot"]
    kinds = {p["entity_kind"] for p in snaps}
    assert kinds == {"uav", "vehicle"}
    veh = next(p for p in snaps if p["entity_kind"] == "vehicle")
    assert veh["device"]["x"] is not None
    assert veh["network"]["session_state"] in ("connected", "idle")
    assert "missing" in veh["quality"]
