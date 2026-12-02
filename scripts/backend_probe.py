#!/usr/bin/env python
"""后端设计评审的只读复现脚本（不修改仓库内任何文件）。

用法::

    .venv/bin/python scripts/backend_probe.py --case all
    .venv/bin/python scripts/backend_probe.py --case race      # 并发读路径竞态
    .venv/bin/python scripts/backend_probe.py --case contract  # schemas/ 与实现漂移
    .venv/bin/python scripts/backend_probe.py --case cost      # 快照构建成本

每个 case 打印一段可直接粘进评审文档的证据；运行产物写到系统临时目录并删除。
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# ---------------------------------------------------------------- 公共工具


def _new_runner(scene, *, trace: bool = False):
    from isacsim.core.engine import Simulation
    from isacsim.detect.reference import ReferenceDetector

    return Simulation(scene, out_dir=None, detector=ReferenceDetector(scene), trace=trace)


# ---------------------------------------------------------------- case: race


def case_race(attempts: int = 3, duration: float = 25.0) -> int:
    """Web 读路径（core.snapshot / Simulation.snapshot）与仿真线程并存时的竞态。

    仿真线程在 tick 内 append 滚动窗口；Web 线程在同一时刻 sum() 同一 deque，
    触发 `RuntimeError: deque mutated during iteration`。
    """
    from isacsim.attacks.base import AttackSpec
    from isacsim.config import default_scene

    print("== case race: Web 读路径 vs 仿真线程 ==")
    hits = 0
    for attempt in range(attempts):
        scene = default_scene(seed=11 + attempt)
        scene.duration_s = duration
        scene.streams.jsonl = False
        scene.streams.graph = False
        sim = _new_runner(scene)
        sim.start()
        # A5 每 tick 都在 AMF/SMF 上增加到达量，滚动窗口被持续改写
        sim.scheduler.submit(AttackSpec(type="A5", amplitude=1.0, duration=10.0, start=1.5))
        errors: list[str] = []
        reads = 0

        def reader() -> None:
            nonlocal reads
            while sim.state in ("running", "paused"):
                try:
                    sim.snapshot()          # /api/state、/api/stream
                    sim.core.snapshot()     # /api/core
                    sim.platform.snapshot()  # /api/platform
                    reads += 1
                except Exception:  # noqa: BLE001 - 这里就是被测对象
                    errors.append(traceback.format_exc().strip().splitlines()[-3:])
                    return

        thread = threading.Thread(target=reader, daemon=True)
        thread.start()
        sim.run()
        thread.join(timeout=2)
        if errors:
            hits += 1
            print(f"  attempt {attempt + 1}: FAIL after {reads} reads")
            for line in errors[0]:
                print(f"    {line.strip()}")
        else:
            print(f"  attempt {attempt + 1}: ok ({reads} reads)")
    print(f"== race: {hits}/{attempts} 次复现 ==")
    return 0 if hits else 1


# ---------------------------------------------------------------- case: contract


def _jsonl_records(path: Path):
    opener = (lambda p: p.open(encoding="utf-8"))
    name = path.name
    if name.endswith(".jsonl.gz"):
        import gzip

        opener = lambda p: gzip.open(p, "rt", encoding="utf-8")  # noqa: E731
    with opener(path) as fh:
        for line in fh:
            line = line.strip()
            if line:
                yield json.loads(line)


def _schema_patterns() -> dict[str, re.Pattern]:
    record = json.loads((ROOT / "schemas/record.v2.json").read_text(encoding="utf-8"))
    props = record["properties"]
    return {
        "stream": re.compile(props["stream"]["pattern"]),
        "entity": re.compile(props["entity"]["pattern"]),
    }


def _truth_enum() -> set[str]:
    truth = json.loads((ROOT / "schemas/truth.v2.json").read_text(encoding="utf-8"))
    return set(truth["properties"]["campaign"]["enum"])


def _run_to(dir_path: Path, scene, *, atype: str | None = None, seconds: float = 3.0) -> None:
    from isacsim.attacks.base import AttackSpec
    from isacsim.core.engine import Simulation

    scene.duration_s = seconds
    scene.streams.jsonl = True
    scene.streams.graph = False
    sim = Simulation(scene, out_dir=dir_path)
    if atype:
        sim.scheduler.submit(AttackSpec(type=atype, amplitude=0.8,
                                        duration=min(2.0, seconds / 2), start=0.5))
    sim.run()


def case_contract(seconds: float = 3.0) -> int:
    """用 schemas/record.v2.json、truth.v2.json 校验真实输出，统计越界项。"""
    from isacsim.config import default_scene, load_scene

    print("== case contract: schemas/ vs 实际输出 ==")
    patterns = _schema_patterns()
    enum = _truth_enum()
    tmp = Path(tempfile.mkdtemp(prefix="isacsim-probe-"))
    bad_stream: dict[str, str] = {}
    bad_entity: dict[str, str] = {}
    bad_campaign: dict[str, str] = {}
    total = 0
    try:
        road = tmp / "road"
        _run_to(road, default_scene(seed=7), atype="A1", seconds=seconds)
        low = tmp / "lowalt"
        _run_to(low, load_scene(ROOT / "configs/scenes/lowalt_logistics.yaml"),
                atype="U2", seconds=seconds)
        for run in (road, low):
            for path in sorted(run.glob("*.jsonl")):
                for rec in _jsonl_records(path):
                    total += 1
                    if not patterns["stream"].match(rec["stream"]):
                        bad_stream.setdefault(rec["stream"], path.name)
                    if not patterns["entity"].match(rec["entity"]):
                        bad_entity.setdefault(rec["entity"].split(":", 1)[0] + ":",
                                              path.name)
            for event in _jsonl_records(run / "truth" / "events.jsonl"):
                if event["campaign"] not in enum:
                    bad_campaign.setdefault(event["campaign"], str(run.name))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"  扫描记录 {total} 条")
    print(f"  stream 越界 ({len(bad_stream)}): {sorted(bad_stream)}")
    print(f"  entity 前缀越界 ({len(bad_entity)}): {sorted(bad_entity)}")
    print(f"  truth campaign 越界 ({len(bad_campaign)}): {sorted(bad_campaign)}")
    ok = not (bad_stream or bad_entity or bad_campaign)
    print("== contract:", "PASS" if ok else "FAIL（schema 已落后于实现）", "==")
    return 0 if ok else 1


# ---------------------------------------------------------------- case: cost


def case_cost(seconds: float = 12.0) -> int:
    """快照构建成本：/api/state 与 /api/trace/stream 每次推送的实际开销。"""
    from isacsim.config import default_scene

    print("== case cost: 快照构建 ==")
    scene = default_scene(seed=11)
    scene.duration_s = seconds
    scene.streams.jsonl = False
    scene.streams.graph = True
    sim = _new_runner(scene, trace=True)
    sim.run()

    def measure(fn, n: int = 30) -> tuple[float, int]:
        t0 = time.perf_counter()
        payload = None
        for _ in range(n):
            payload = fn()
        dt = (time.perf_counter() - t0) / n * 1000.0
        size = len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
        return dt, size

    snap_ms, snap_b = measure(sim.snapshot)
    trace_ms, trace_b = measure(sim.trace.snapshot)
    print(f"  Simulation.snapshot(): {snap_ms:.2f} ms / {snap_b / 1024:.1f} KiB"
          f"  → /api/stream 0.15 s 间隔 ≈ {snap_b / 1024 / 0.15:.0f} KiB/s·客户端")
    print(f"  TraceService.snapshot(): {trace_ms:.2f} ms / {trace_b / 1024:.1f} KiB"
          f"  → /api/trace/stream 每次 cursor 变化 ≈ {trace_b / 1024 * 10:.0f} KiB/s·客户端")
    print("  （两者都在 uvicorn 事件循环线程内同步构建）")
    return 0


# ---------------------------------------------------------------- main


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="后端设计评审只读复现脚本")
    parser.add_argument("--case", default="all",
                        choices=["all", "race", "contract", "cost"])
    parser.add_argument("--attempts", type=int, default=3, help="race 复现次数（默认 3）")
    parser.add_argument("--duration", type=float, default=25.0,
                        help="每轮仿真时长，秒（默认 25）")
    args = parser.parse_args(argv)

    print(f"python: {__import__('sys').version.split()[0]}  root: {ROOT}")
    rc = 0
    if args.case in ("all", "contract"):
        rc |= case_contract()
    if args.case in ("all", "cost"):
        rc |= case_cost()
    if args.case in ("all", "race"):
        rc |= case_race(attempts=args.attempts, duration=args.duration)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
