"""读路径并发契约：仿真线程写、观察者线程读，不允许抛迭代异常。

对应 docs/17 §U1 的验收：A5 运行中持续 `sim.snapshot()`（以及层级快照）
不出现 `deque/dict mutated during iteration`。
"""
from __future__ import annotations

import json
import threading
import time

from isacsim.attacks.base import AttackSpec
from isacsim.config import default_scene
from isacsim.core.engine import Simulation
from isacsim.detect.reference import ReferenceDetector


def _scene(seconds: float = 6.0, seed: int = 11):
    scene = default_scene(seed=seed)
    scene.duration_s = seconds
    scene.streams.jsonl = False
    scene.streams.graph = False
    return scene


def test_snapshot_is_safe_while_a5_runs():
    scene = _scene()
    sim = Simulation(scene, out_dir=None, detector=ReferenceDetector(scene))
    sim.start()
    sim.scheduler.submit(AttackSpec(type="A5", amplitude=1.0, duration=5.0, start=0.5))

    errors: list[str] = []
    reads = 0

    def reader() -> None:
        nonlocal reads
        while sim.state in ("running", "paused"):
            try:
                payload = sim.snapshot()
                json.dumps(payload, ensure_ascii=False)   # SSE 真正会做的事
                sim.core.snapshot()                        # /api/core 的直接读法
                sim.platform.snapshot()
                reads += 1
            except Exception as exc:  # noqa: BLE001 - 这里就是被测对象
                errors.append(f"{type(exc).__name__}: {exc}")
                return

    thread = threading.Thread(target=reader, daemon=True)
    thread.start()
    sim.run()
    thread.join(timeout=2)

    assert not errors, errors[:1]
    assert reads > 100, f"读得太少：{reads}"
    assert sim.error is None, f"仿真线程异常退出：{sim.error}"


def test_snapshot_result_is_a_copy_and_published():
    scene = _scene(seconds=2.0)
    sim = Simulation(scene, out_dir=None, detector=ReferenceDetector(scene))
    sim.start()
    assert sim._snap is not None, "start() 应先发布一份初始快照"
    first = sim.snapshot()
    first["run_id"] = "tampered"          # 调用方只应改顶层附加字段
    second = sim.snapshot()
    assert second["run_id"] != "tampered"
    sim.run()


def test_snapshot_reflects_state_changes_without_waiting_for_tick():
    scene = _scene(seconds=3.0)
    sim = Simulation(scene, out_dir=None, detector=ReferenceDetector(scene))
    sim.start()
    sim.pause()
    time.sleep(0.05)
    assert sim.snapshot()["state"] == "paused"
    sim.resume()
    assert sim.snapshot()["state"] == "running"
    sim.run()
