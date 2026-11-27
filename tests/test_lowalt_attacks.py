import pytest

from isacsim.attacks.base import AttackSpec
from isacsim.config import load_scene
from isacsim.core.engine import Simulation
from isacsim.core.records import MemorySink
from isacsim.detect.reference import ReferenceDetector


def _run(atype: str, duration: float = 15.0):
    scene = load_scene("configs/scenes/lowalt_logistics.yaml")
    scene.duration_s = duration
    sink = MemorySink(limit=200_000)
    det = ReferenceDetector(scene)
    sim = Simulation(scene, sink=sink, run_id=f"atk-{atype}", detector=det)
    sim.scheduler.submit(AttackSpec(type=atype, duration=8.0, start=2.0,
                                    amplitude=0.6))
    sim.run()
    assert sim.state == "stopped" and sim.error is None
    return scene, sink.records, sim, det


@pytest.mark.parametrize("atype", ["U1", "U2", "U3", "U4", "U5", "U6"])
def test_lowalt_campaigns_emit_truth_and_evidence(atype):
    _, records, sim, det = _run(atype)
    assert len(sim.truth.events) == 1
    ev = sim.truth.events[0]
    assert ev.campaign == atype
    assert ev.observed["evidence_missing"] == []
    streams = {r.stream for r in records}
    assert "uav.c2" in streams
    assert "defense.action" in streams
    assert det.alerts


def test_u2_device_accepts_but_utm_rejects():
    _, records, sim, det = _run("U2")
    c2 = [r.payload for r in records if r.stream == "uav.c2"
          and str(r.payload.get("issued_by", "")).startswith("atk:")]
    utm = [r.payload for r in records if r.stream == "utm.command"]
    assert c2 and c2[0]["status"] == "pass"
    reject = next(p for p in utm if p["action"] == "reject")
    assert reject["reason"] == "outside_corridor"
    assert any(a.rule == "c2_out_of_plan" for a in det.alerts)
    chains = [r.payload for r in records if r.stream == "chain.event"]
    assert any(p["template"] == "U2" for p in chains)


def test_u1_nav_mismatch_and_defense():
    _, _, sim, det = _run("U1")
    rules = {a.rule for a in det.alerts}
    assert "utm_nav_mismatch" in rules or "uav_telemetry_isac_mismatch" in rules
    assert sim.stats.defense_actions
    assert any(a.get("action") in ("switch_nav", "hold")
               for a in sim.stats.defense_actions)
