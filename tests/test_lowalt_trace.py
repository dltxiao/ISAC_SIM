import pytest

from isacsim.attacks.base import AttackSpec
from isacsim.config import load_scene
from isacsim.core.engine import Simulation
from isacsim.core.records import MemorySink
from isacsim.detect.reference import ReferenceDetector
from isacsim.trace.profiles import profile_for


def _run(atype: str, duration: float = 16.0):
    scene = load_scene("configs/scenes/lowalt_logistics.yaml")
    scene.duration_s = duration
    sink = MemorySink(limit=200_000)
    det = ReferenceDetector(scene)
    sim = Simulation(scene, sink=sink, run_id=f"trace-{atype}",
                     detector=det, trace=True)
    sim.scheduler.submit(AttackSpec(type=atype, duration=8.0, start=2.0,
                                    amplitude=0.6))
    sim.run()
    assert sim.state == "stopped" and sim.error is None
    return sim, sink.records


def test_u_profiles_registered():
    for atype in ("U1", "U2", "U3", "U4", "U5", "U6"):
        profile = profile_for(atype)
        assert profile.id == atype.lower()
        assert len(profile.stages) >= 5
        assert profile.stages[0].id == "S0"
        assert profile.stages[-1].id == "END"


@pytest.mark.parametrize("atype", ["U1", "U2", "U3", "U4", "U5", "U6"])
def test_u_campaign_stage_evidence_complete(atype):
    sim, _ = _run(atype)
    assert sim.trace is not None
    snap = sim.trace.snapshot()
    bar = snap["stage_bar"]
    assert bar and bar["type"] == atype
    assert [st["id"] for st in bar["stages"]] == [
        st.id for st in profile_for(atype).stages]
    assert all(st["status"] == "done" for st in bar["stages"]), bar["stages"]
    for st in bar["stages"]:
        if st["id"] in ("S0", "END"):
            continue
        ev = st["evidence"]
        assert ev and ev.get("kind")
        assert isinstance(ev.get("data"), dict) and ev["data"]


def test_trace_lowalt_watch_targets_and_frames():
    sim, records = _run("U2")
    snap = sim.trace.snapshot()
    ids = {t["id"] for t in snap["targets"]}
    for uid in ("UAV-01", "UAV-02", "UAV-03", "UAV-04"):
        assert f"uav:{uid}.state" in ids
        assert f"uav:{uid}.c2" in ids
    assert "isac:ISAC-01.tracks" in ids
    assert "utm:plan" in ids
    assert "logi:order" in ids
    assert "state:snapshots" in ids
    assert "chain:events" in ids
    assert "def:actions" in ids
    # 低空追踪页不应出现车联网专属 target。
    assert "veh:fleet" not in ids
    assert "net:pc5" not in ids
    assert "sensor:ISAC-01.objects" not in ids
    frames = snap["frames"]
    assert frames["uav:UAV-01.state"]["values"]["phase"]
    assert frames["state:snapshots"]["values"]["total"] == 4
    assert frames["utm:plan"]["values"]["plans"]
    assert frames["logi:order"]["values"]["orders"]
    assert frames["isac:ISAC-01.tracks"]["values"]["rows"]
    # C2 表只保留上行，不能混入 2 Hz 心跳。
    rows = frames["uav:UAV-01.c2"]["values"]["rows"]
    assert rows and all(r["direction"] == "ul" for r in rows)
    # UTM 拒绝必须有事件证据，且 stage 证据带 reason。
    rejected = [r.payload for r in records
                if r.stream == "utm.command" and r.payload.get("action") == "reject"]
    assert rejected and rejected[0].get("reason")


def test_u1_stage_evidence_keeps_spoof_payload():
    sim, _ = _run("U1")
    bar = sim.trace.snapshot()["stage_bar"]
    s1 = next(st for st in bar["stages"] if st["id"] == "S1")
    ev = s1["evidence"]
    assert ev["kind"] == "uav.gnss.spoof"
    assert ev["data"].get("spoofed") is True
    assert ev["target_id"] == "uav:UAV-03.state"
