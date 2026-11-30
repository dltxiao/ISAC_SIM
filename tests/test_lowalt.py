import pytest

from isacsim.config import ConfigError, load_scene, scene_from_dict
from isacsim.core.engine import Simulation
from isacsim.core.records import MemorySink


def _scene(duration=8.0):
    s = load_scene("configs/scenes/lowalt_logistics.yaml")
    s.duration_s = duration
    return s


def _run(duration=8.0, run_id="lowalt-test"):
    scene = _scene(duration)
    sink = MemorySink(limit=200_000)
    sim = Simulation(scene, sink=sink, run_id=run_id)
    sim.run()
    assert sim.state == "stopped"
    assert sim.error is None
    return scene, sink.records, sim


def test_lowalt_profile_and_config():
    scene = _scene(1.0)
    assert scene.profile == "lowalt"
    assert scene.airspace is not None
    assert scene.airspace.bounds.zmax == 300.0
    assert len(scene.uavs.fleet) == 4
    with pytest.raises(ConfigError):
        scene_from_dict({"profile": "lowalt", "sensors": [
            {"id": "S", "kind": "isac", "el_fov_deg": 60}]})
    with pytest.raises(ConfigError):
        scene_from_dict({"profile": "iov", "sensors": [
            {"id": "S", "kind": "rsu"}], "airspace": {
                "docks": [{"id": "D", "x": 0, "y": 0}],
                "corridors": [{"id": "C", "waypoints": [[0, 0, 50], [1, 1, 50]]}],
                "delivery_points": [{"id": "P", "x": 1, "y": 1}]}, "uavs": {
                "types": [{"id": "T"}], "fleet": [{"id": "U", "type": "T"}],
                "missions": []}})


def test_lowalt_runs_without_sumo_and_emits_streams():
    scene, records, sim = _run(8.0)
    streams = {r.stream for r in records}
    for name in ("sensing.gnss", "uav.telemetry", "uav.mission", "uav.rid",
                 "uav.c2", "link.c2", "uu.attach", "state.snapshot",
                 "utm.flightplan", "logi.order", "graph.snapshot"):
        assert name in streams, name
    assert "sensing.radar.track" in streams
    assert sim.airspace is not None
    uavs = sim.airspace.uavs()
    assert len(uavs) == 4
    assert all(u.phase != "PARKED" for u in uavs.values())
    assert all(u.z > 1.0 for u in uavs.values())
    states = [r.payload for r in records if r.stream == "state.snapshot"]
    assert states
    snap = states[-1]
    assert snap["entity_kind"] == "uav"
    assert set(snap["layer_mask"]) == {"device", "network", "task"}
    assert snap["device"]["x"] is not None
    assert snap["network"]["cell_id"]
    assert snap["task"]["mission_id"]


def test_lowalt_is_deterministic():
    _, a, _ = _run(4.0, run_id="det-a")
    _, b, _ = _run(4.0, run_id="det-b")
    ka = [(r.stream, r.ts_ns, r.source, r.entity, r.payload) for r in a]
    kb = [(r.stream, r.ts_ns, r.source, r.entity, r.payload) for r in b]
    assert ka == kb
    assert not any("mavlink" in r.stream.lower() for r in a)



def test_lowalt_record_contract_for_prototype():
    _, records, _ = _run(10.0)
    by = {}
    for r in records:
        by.setdefault(r.stream, []).append(r.payload)
    tel = by["uav.telemetry"][0]
    for key in ("uav_id", "mission_id", "phase", "x", "y", "z", "battery_pct",
                "link_state", "rid_state", "payload_kg", "seq"):
        assert key in tel
    assert "true_x" not in tel and "nav_err_m" not in tel
    link = by["link.c2"][0]
    for key in ("uav_id", "cell_id", "rsrp_dbm", "sinr_db", "rtt_ms", "jitter_ms",
                "loss", "qos_5qi"):
        assert key in link
    rid = by["uav.rid"][0]
    for key in ("uav_id", "operator_id", "x", "y", "z", "sig_status", "takeoff_point"):
        assert key in rid
    c2 = by["uav.c2"][0]
    assert c2["direction"] in ("ul", "dl")
    plan = by["utm.flightplan"][0]
    assert {"plan_id", "uav_id", "corridor_id", "status"} <= set(plan)



def test_lowalt_trace_has_uav_fleet():
    scene = _scene(2.0)
    sim = Simulation(scene, run_id="trace-uav", trace=True)
    sim.run()
    assert sim.state == "stopped" and sim.error is None
    assert sim.trace is not None
    snap = sim.trace.snapshot()
    assert snap["frames"]["uav:fleet"]["values"]["total"] == 4
