from isacsim.config import load_scene
from isacsim.core.engine import Simulation
from isacsim.core.records import MemorySink
from isacsim.layers.utm_deconflict import (choose_maneuver, find_conflicts,
                                           predict_trajectory, separation)
from isacsim.world.airspace import RoutePoint, UavState


def _state(uid: str, x: float, y: float, z: float = 60.0) -> UavState:
    return UavState(
        uav_id=uid, mission_id=f"M-{uid}", phase="CRUISE", t=0.0,
        x=x, y=y, z=z, vx=10.0, vy=0.0, vz=0.0, heading_deg=0.0,
        pitch_deg=0.0, roll_deg=0.0, battery_pct=90.0, energy_wh=450.0,
        flight_mode="auto", link_state="ok", rid_state="on", payload_kg=0.0,
    )


def test_4d_prediction_finds_crossing_conflict_and_resolves():
    a = _state("A", 0.0, 0.0)
    b = _state("B", 100.0, 0.0)
    ra = [RoutePoint(100.0, 0.0, 60.0, "CRUISE")]
    rb = [RoutePoint(0.0, 0.0, 60.0, "CRUISE")]
    ta = predict_trajectory(a, ra, horizon_s=20.0, dt=1.0)
    tb = predict_trajectory(b, rb, horizon_s=20.0, dt=1.0)
    conflicts = find_conflicts({"A": ta, "B": tb})
    assert conflicts
    c = conflicts[0]
    assert c.t_loss > 0.0
    m = choose_maneuver(c, {"A": a, "B": b}, {"A": ra, "B": rb},
                        {"A": (50.0, 120.0), "B": (50.0, 120.0)})
    assert m is not None
    assert m.after_m > m.before_m
    # 机动后的预测必须不再构成间隔冲突（调速/高度/悬停三者之一）。
    if m.kind == "altitude":
        after = predict_trajectory(a if m.uav_id == "A" else b,
                                   ra if m.uav_id == "A" else rb,
                                   z_offset=m.altitude_m - 60.0)
    elif m.kind == "speed":
        after = predict_trajectory(a if m.uav_id == "A" else b,
                                   ra if m.uav_id == "A" else rb,
                                   speed_mps=m.speed_mps)
    else:
        after = predict_trajectory(a if m.uav_id == "A" else b,
                                   ra if m.uav_id == "A" else rb,
                                   hold_s=m.hold_s)
    other = tb if m.uav_id == "A" else ta
    assert not separation(after, other).conflict


def test_4d_deconfliction_updates_plan_and_flows_to_c2():
    scene = load_scene("configs/scenes/lowalt_logistics.yaml")
    scene.duration_s = 60.0
    sink = MemorySink(limit=120_000)
    sim = Simulation(scene, sink=sink, run_id="utm-4d-test")
    sim.run()
    assert sim.state == "stopped" and sim.error is None

    events = [r.payload for r in sink.records if r.stream == "utm.deconflict"]
    applies = [p for p in events if p["action"] == "apply"]
    assert applies, "4D conflict should produce a deconfliction maneuver"
    assert {p["maneuver"] for p in applies} <= {"speed", "altitude", "hold"}
    assert all(p.get("separation_after_m", 0) >= p.get("separation_before_m", 0)
               for p in applies)

    plans = [r.payload for r in sink.records if r.stream == "utm.flightplan"]
    revised = [p for p in plans if p.get("revision")]
    assert revised
    assert any(p.get("slot") and p.get("trajectory") for p in revised)
    assert any(p.get("waypoints") for p in revised)

    cmds = [r.payload for r in sink.records if r.stream == "utm.command"]
    deconf = [p for p in cmds if p.get("action") in ("deconflict", "renew", "release")]
    assert deconf
    accepted = [r.payload for r in sink.records if r.stream == "uav.c2"
                and r.payload.get("issued_by") == "utm:UTM-01"
                and r.payload.get("status") == "pass"]
    assert accepted, "deconfliction C2 must pass device/UTM validation"
    assert not sim.airspace.conflicts(), "deconfliction should restore separation"
