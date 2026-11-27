from isacsim.config import IntruderCfg, load_scene
from isacsim.core.engine import Simulation
from isacsim.core.records import MemorySink
from isacsim.detect.reference import ReferenceDetector


def test_noncooperative_intruder_is_detected():
    scene = load_scene("configs/scenes/lowalt_logistics.yaml")
    scene.duration_s = 9.0
    scene.airspace.intruders = [
        IntruderCfg(id="INTR-01", x=600, y=450, z=80, speed_mps=5,
                    heading_deg=0, rcs_dbsm=-18),
    ]
    sink = MemorySink(limit=100_000)
    det = ReferenceDetector(scene)
    sim = Simulation(scene, sink=sink, run_id="intr-test", detector=det)
    sim.run()
    assert sim.state == "stopped" and sim.error is None
    tracks = [r.payload for r in sink.records
              if r.stream == "sensing.radar.track"
              and r.entity == "uav:INTR-01"]
    assert tracks and tracks[0]["target_kind"] == "air"
    assert tracks[0]["identity_state"] == "unassociated"
    objs = [o for r in sink.records if r.stream == "sensing.objects"
            for o in r.payload.get("objects", []) if o.get("cls") == "intruder"]
    assert objs
    assert any(a.rule == "air_ghost_track" and a.entity == "uav:INTR-01"
               for a in det.alerts)
    assert any(a.get("action") == "isolate_sensor"
               for a in sim.stats.defense_actions)
