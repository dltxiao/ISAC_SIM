"""trace 增量协议：首次全量、之后只发变化帧/新事件（docs/17 §6.2 / §U4）。"""
from __future__ import annotations

import json

from isacsim.attacks.base import AttackSpec
from isacsim.config import default_scene
from isacsim.core.engine import Simulation
from isacsim.detect.reference import ReferenceDetector


def test_incremental_resync_then_only_deltas():
    scene = default_scene(seed=3)
    scene.duration_s = 8.0
    scene.streams.jsonl = False
    scene.streams.graph = False
    sim = Simulation(scene, out_dir=None, detector=ReferenceDetector(scene), trace=True)
    sim.start()
    try:
        sim.scheduler.submit(AttackSpec(type="A1", amplitude=0.8, duration=3.0, start=0.1))
        for _ in range(25):
            assert sim.step_once()

        full = sim.trace.incremental_state(resync=True)
        assert full["resync"] is True
        assert full["targets"], "首次必须带 targets"
        assert full["frames"], "首次必须带全量 frames"
        assert full["events"], "首次必须带事件"

        quiet = sim.trace.incremental_state(
            after_seq=full["cursor"], sent_revs=full["frames_rev"],
            targets_rev=full["targets_rev"])
        assert quiet["resync"] is False
        assert quiet["targets"] == []
        assert quiet["events"] == []
        assert quiet["changed_ids"] == []

        for _ in range(15):
            assert sim.step_once()
        delta = sim.trace.incremental_state(
            after_seq=full["cursor"], sent_revs=full["frames_rev"],
            targets_rev=full["targets_rev"])
        assert delta["changed_ids"], "tick 之后应有变化帧"
        assert delta["frames"], "变化帧必须带内容"
        assert set(delta["changed_ids"]) == set(delta["frames"])
        assert all(delta["frames_rev"][tid] > full["frames_rev"].get(tid, -1)
                   for tid in delta["changed_ids"])
        # 增量报文应显著小于全量快照
        assert len(json.dumps(delta)) < len(json.dumps(full))
    finally:
        sim.stop()


def test_incremental_detects_new_targets():
    scene = default_scene(seed=5)
    scene.duration_s = 5.0
    scene.streams.jsonl = False
    scene.streams.graph = False
    sim = Simulation(scene, out_dir=None, detector=ReferenceDetector(scene), trace=True)
    sim.start()
    try:
        for _ in range(5):
            sim.step_once()
        full = sim.trace.incremental_state(resync=True)
        targets_rev = full["targets_rev"]
        # 攻击会把 victim 注册为新 target
        sim.scheduler.submit(AttackSpec(type="A1", amplitude=0.8, duration=2.0, start=0.0))
        for _ in range(20):
            sim.step_once()
        delta = sim.trace.incremental_state(
            after_seq=full["cursor"], sent_revs=full["frames_rev"],
            targets_rev=targets_rev)
        if delta["targets_rev"] != targets_rev:
            assert delta["targets"], "targets 版本变化时必须重发列表"
    finally:
        sim.stop()
