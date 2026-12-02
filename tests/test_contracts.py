"""数据契约：跑双场景各 1 s，按 schemas/*.v3.json 校验每条记录与真值。"""
from __future__ import annotations

import json
import re
from pathlib import Path

from isacsim.attacks.base import AttackSpec
from isacsim.config import ROOT, default_scene, load_scene
from isacsim.core.engine import Simulation
from isacsim.detect.reference import ReferenceDetector

SCHEMAS = Path(__file__).resolve().parent.parent / "schemas"
RECORD = json.loads((SCHEMAS / "record.v3.json").read_text(encoding="utf-8"))
TRUTH = json.loads((SCHEMAS / "truth.v3.json").read_text(encoding="utf-8"))
STREAM_RE = re.compile(RECORD["properties"]["stream"]["pattern"])
ENTITY_RE = re.compile(RECORD["properties"]["entity"]["pattern"])
RECORD_KEYS = set(RECORD["properties"])
TRUTH_KEYS = set(TRUTH["properties"])
CAMPAIGNS = set(TRUTH["properties"]["campaign"]["enum"])


def _run(scene, atype: str, root: Path, name: str) -> Path:
    scene.duration_s = 1.4
    scene.streams.jsonl = True
    scene.streams.graph = False
    out = root / name
    sim = Simulation(scene, out_dir=out, detector=ReferenceDetector(scene))
    sim.start()
    try:
        sim.scheduler.submit(AttackSpec(type=atype, amplitude=0.8, duration=1.2, start=0.0))
        while sim.step_once():
            pass
    finally:
        sim.stop()
    return out


def _jsonl_records(run_dir: Path):
    for path in sorted(run_dir.glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                yield path.name, json.loads(line)


def test_record_and_truth_contract_for_both_scenes(tmp_path):
    lowalt = load_scene(ROOT / "configs/scenes/lowalt_logistics.yaml")
    cases = [("road", default_scene(seed=7), "A1"), ("lowalt", lowalt, "U1")]
    for name, scene, atype in cases:
        run_dir = _run(scene, atype, tmp_path, name)

        seen = 0
        for filename, rec in _jsonl_records(run_dir):
            seen += 1
            assert set(rec) <= RECORD_KEYS, f"{filename}: 未知字段 {set(rec) - RECORD_KEYS}"
            assert rec["schema"] == "isacsim.record/3"
            assert STREAM_RE.match(rec["stream"]), f"{filename}: stream={rec['stream']}"
            assert ENTITY_RE.match(rec["entity"]), f"{filename}: entity={rec['entity']}"
        assert seen > 100, f"{name} 记录太少：{seen}"

        events_path = run_dir / "truth" / "events.jsonl"
        assert events_path.exists(), f"{name} 缺少 truth/events.jsonl"
        events = [json.loads(line) for line in
                  events_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        assert events, f"{name} 没有真值事件"
        for event in events:
            assert set(event) <= TRUTH_KEYS, f"未知真值字段 {set(event) - TRUTH_KEYS}"
            assert event["campaign"] in CAMPAIGNS, event["campaign"]
            for required in TRUTH["required"]:
                assert required in event, f"缺少 {required}"


def test_schema_files_are_valid_json():
    for name in ("record.v3.json", "truth.v3.json"):
        data = json.loads((SCHEMAS / name).read_text(encoding="utf-8"))
        assert data["$schema"].startswith("https://json-schema.org/")
