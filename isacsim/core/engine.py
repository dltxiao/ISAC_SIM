"""仿真主循环：SUMO + 各层 + 攻击调度 + 真值 + 统计。"""
from __future__ import annotations

import contextlib
import json
import threading
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

from ..config import ROOT, SceneCfg
from ..truth.model import TruthStore
from .context import HookBus, SimContext
from .layer_protocol import LayerSlot
from .preflight import estimate_scene
from .records import NullSink, Record, make_sink
from .stats import RunStats


class Simulation:
    def __init__(self, scene: SceneCfg, *, run_id: str | None = None,
                 out_dir: str | Path | None = None, sink=None,
                 stats: RunStats | None = None, detector=None,
                 realtime: bool = False, speed: float = 1.0,
                 trace: bool = False) -> None:
        self.scene = scene
        self.run_id = run_id or f"{scene.name}-{scene.seed}-{int(time.time())}"
        self.out_dir = Path(out_dir) if out_dir else None
        self.stats = stats or RunStats()
        from .stats import CountingSink
        if sink is not None:
            # 外部传入的 sink 也要计数：真值 observed.evidence_seen 依赖
            # stats.stream_records，少了这层会永远判“证据缺失”。
            self.sink = sink if isinstance(sink, CountingSink) else CountingSink(sink, self.stats)
        elif self.out_dir:
            self.sink = make_sink(self.out_dir, self.run_id, scene.streams, self.stats)
        else:
            self.sink = CountingSink(NullSink(), self.stats)
        self.detector = detector
        if detector is not None and getattr(detector, "stats", None) is None:
            detector.stats = self.stats
        self.realtime = realtime
        self.speed = float(speed)

        self.sumo = None
        self.t = 0.0
        self.tick = 0
        self.truth = TruthStore(self.out_dir / "truth" if self.out_dir else None)
        self.hooks = HookBus()
        self.flags: dict[str, list[str]] = {}

        self._stop = threading.Event()
        self._paused = threading.Event()
        self._paused_ack = threading.Event()
        self._pause_gate = threading.Condition()
        self._step_budget: int | None = None
        self._step_mode: str | None = None
        self._pause_reason: str | None = None
        self.state = "idle"
        self.error: str | None = None
        self._started_wall = 0.0
        self._net_json: dict[str, Any] | None = None
        self.last_ctx = None
        # 读路径契约：仿真线程在 tick 末尾发布一份自包含快照，Web 线程只读它。
        # 这样读侧不再迭代正在被写入的 deque/dict（见 docs/17 §U1）。
        self._snap: dict[str, Any] | None = None
        # 跨 tick 的低空队列/隔离状态：UTM/防御在 UavLayer 之后写入，必须保留到
        # 下一 tick 才不会被新建的 SimContext 丢掉。
        self._lowalt_extras: dict[str, Any] = {}

        from ..attacks.scheduler import AttackScheduler
        from ..layers.auth import AuthLayer
        from ..layers.control import ControlLayer
        from ..layers.core import CoreLayer
        from ..layers.edge import EdgeLayer
        from ..layers.platform import PlatformLayer
        from ..layers.sensing import SensingLayer
        from ..layers.task import TaskLayer
        from ..layers.uu import UuLayer
        from ..layers.v2x import V2XLayer

        from ..layers.logistics import LogisticsLayer
        from ..layers.lowalt_chain import LowAltChainBuilder
        from ..layers.lowalt_defense import LowAltDefenseLayer
        from ..layers.lowalt_sensing import LowAltSensingLayer
        from ..layers.lowalt_state import LowAltStateLayer
        from ..layers.uav import UavLayer
        from ..layers.uav_nav import UavNavigator
        from ..layers.utm import UtmLayer
        from ..world.airspace import AirspaceBackend

        self.profile = scene.profile
        self.airspace = (AirspaceBackend(scene)
                         if scene.profile in ("lowalt", "mixed") else None)
        self.sensing = SensingLayer(scene) if scene.profile in ("iov", "mixed") else None
        self.v2x = V2XLayer(scene) if scene.profile in ("iov", "mixed") else None
        self.uu = UuLayer(scene)
        self.core = CoreLayer(scene) if scene.core.enabled else None
        self.platform = PlatformLayer(scene) if scene.platform.enabled else None
        self.auth = AuthLayer(scene)
        self.control = (ControlLayer(scene, self.sensing)
                        if scene.profile in ("iov", "mixed") else None)
        self.task = TaskLayer(scene) if scene.profile in ("iov", "mixed") else None
        self.edge = EdgeLayer(scene)
        self.lowalt_sensing = (LowAltSensingLayer(scene)
                               if scene.profile in ("lowalt", "mixed") else None)
        self.uav_nav = (UavNavigator(scene)
                        if scene.profile in ("lowalt", "mixed") else None)
        self.uav = UavLayer(scene) if scene.profile in ("lowalt", "mixed") else None
        self.utm = UtmLayer(scene) if scene.profile in ("lowalt", "mixed") else None
        self.logistics = (LogisticsLayer(scene)
                          if scene.profile in ("lowalt", "mixed") else None)
        self.state_layer = (LowAltStateLayer(scene)
                            if scene.profile in ("lowalt", "mixed") else None)
        self.chain_layer = (LowAltChainBuilder(scene)
                            if scene.profile in ("lowalt", "mixed") else None)
        self.defense_layer = (LowAltDefenseLayer(scene)
                              if scene.profile in ("lowalt", "mixed") else None)
        self.scheduler = AttackScheduler(scene, self.stats, self.truth, scene.seed, self.run_id)

        self.trace = None
        if trace:
            from ..trace.service import TraceService
            self.trace = TraceService(self)

        # 层序/边界集中声明；step_once 只按槽位顺序执行（docs/17 §U11）
        self._layer_slots = self._build_layer_slots()

        # 先发布一份初始快照：Web 线程在 run() 启动窗口内也能读到完整结构，
        # 不会与 SUMO/层初始化并发构建（start() 会再发布一次）。
        self._snap = self._build_snapshot()

    # ------------------------------------------------------------------
    def _build_layer_slots(self) -> tuple[LayerSlot, ...]:
        """层序与 trace 边界的唯一声明处；None 表示该场景不启用这一层。"""
        ordered = (
            LayerSlot("sensing", self.sensing),
            LayerSlot("lowalt_sensing", self.lowalt_sensing),
            LayerSlot("v2x", self.v2x),
            LayerSlot("uu", self.uu),
            LayerSlot("uav", self.uav),
            LayerSlot("core", self.core, "core"),
            LayerSlot("auth", self.auth),
            LayerSlot("utm", self.utm),
            LayerSlot("logistics", self.logistics),
            LayerSlot("platform", self.platform, "platform"),
            LayerSlot("control", self.control),
            LayerSlot("uav_nav", self.uav_nav),
            LayerSlot("state", self.state_layer),
            LayerSlot("chain", self.chain_layer),
            LayerSlot("defense", self.defense_layer),
            LayerSlot("task", self.task),
            LayerSlot("edge", self.edge if self.scene.streams.graph else None),
        )
        return tuple(slot for slot in ordered if slot.layer is not None)

    def start(self) -> None:
        if self.state in ("running", "paused"):
            return
        from ..world.sumo_backend import SumoBackend

        need_sumo = (self.scene.profile in ("iov", "mixed")
                     or (self.scene.profile == "lowalt" and self.scene.world.sumo.enabled))
        if need_sumo:
            net = self.scene.asset(self.scene.net)
            route = self.scene.asset(self.scene.route)
            if not net.exists():
                raise FileNotFoundError(f"路网不存在：{net}（先运行 scripts/build_net.sh）")
            if not route.exists():
                raise FileNotFoundError(f"路径文件不存在：{route}")
            self.sumo = SumoBackend(net, route, seed=self.scene.seed, step_s=self.scene.step_s,
                                    log_dir=(self.out_dir / "log") if self.out_dir else None,
                                    stats=self.stats)
            self.sumo.start()
            self._net_json = self.sumo.net_json()
            tls_ids = [t["id"] for t in self._net_json.get("traffic_lights", [])]
            if tls_ids:
                self.scene.map["signals"] = tls_ids
            else:
                self.scene.map.pop("signals", None)
        if self.airspace is not None:
            self.airspace.start()
        self._started_wall = time.monotonic()
        self.state = "running"
        self.stats.state = "running"
        if self.out_dir:
            self.out_dir.mkdir(parents=True, exist_ok=True)
            (self.out_dir / "scenario.json").write_text(
                json.dumps(_scene_dict(self.scene), ensure_ascii=False, indent=2), encoding="utf-8")
            if self._net_json is not None:
                (self.out_dir / "net.json").write_text(
                    json.dumps(self._net_json, ensure_ascii=False), encoding="utf-8")
            (self.out_dir / "map.json").write_text(
                json.dumps(self.scene.map, ensure_ascii=False, indent=2), encoding="utf-8")
            if self.airspace is not None:
                (self.out_dir / "airspace.json").write_text(
                    json.dumps(self.airspace.airspace_json(), ensure_ascii=False, indent=2),
                    encoding="utf-8")
        self._publish_snapshot()

    # ------------------------------------------------------------------
    def _publish_snapshot(self) -> None:
        """由仿真线程在安全点调用：构建并整体替换只读快照。"""
        self._snap = self._build_snapshot()

    # ------------------------------------------------------------------
    def step_once(self) -> bool:
        if self.sumo is None and self.scene.profile == "iov":
            raise RuntimeError("仿真尚未启动")
        if self.t >= self.scene.duration_s - 1e-9:
            return False
        if self.sumo is not None and not self.sumo.running:
            self.error = self.sumo.tail_log() or "SUMO 已退出"
            return False
        if self.sumo is not None:
            self.sumo.step()
        vehicles = self.sumo.vehicles() if self.sumo is not None else {}
        if self.airspace is not None:
            self.airspace.step(self.t)
            uavs = self.airspace.uavs()
        else:
            uavs = {}
        ctx = SimContext(
            t=self.t, tick=self.tick, step_s=self.scene.step_s,
            run_id=self.run_id, scene=self.scene, sink=self.sink,
            stats=self.stats, hooks=self.hooks, vehicles=vehicles,
            uavs=uavs, airspace=self.airspace, sumo=self.sumo,
            truth=self.truth, detector=self.detector, trace=self.trace,
        )
        self.last_ctx = ctx
        ctx.extras["layers"] = {slot.name: slot.layer for slot in self._layer_slots}
        ctx.extras["airspace"] = self.airspace
        ctx.extras["lowalt"] = self._lowalt_extras
        if self.airspace is not None:
            self._lowalt_extras["conflicts"] = self.airspace.conflicts()
        try:
            # 攻击钩子会直接改核心网/平台状态（A5 注册风暴等），且运行在 scheduler.tick
            # 里、早于 core.tick。这里与层快照用同一把锁，保证 Web/探针直接读层时不并发。
            with contextlib.ExitStack() as stack:
                if self.core is not None:
                    stack.enter_context(self.core.lock)
                if self.platform is not None:
                    stack.enter_context(self.platform.lock)
                self.scheduler.tick(ctx)
                if self.trace is not None:
                    self.trace.after_scheduler(ctx)
            for slot in self._layer_slots:
                slot.layer.tick(ctx)
                if slot.boundary is not None and self.trace is not None:
                    self.trace.after_layer(slot.boundary, ctx)
        finally:
            self._update_flags()
        self.t += self.scene.step_s
        self.tick += 1
        self.stats.sim_time = self.t
        self.stats.vehicles = len(vehicles)
        if self.trace is not None:
            self.trace.after_tick(ctx)
        self._publish_snapshot()
        return True

    def _update_flags(self) -> None:
        flags: dict[str, list[str]] = {}
        for inst in self.scheduler.instances:
            if not inst.started or inst.finished:
                continue
            victim = inst.spec.params.get("victim") or getattr(inst, "veh_id", "")
            if victim:
                flags.setdefault(victim, []).append(inst.atype)
        self.flags = flags

    # ------------------------------------------------------------------
    def run(self) -> None:
        self.start()
        wall0 = time.monotonic()
        try:
            while not self._stop.is_set():
                if self._paused.is_set():
                    self._paused_ack.set()
                    if self.realtime:
                        wall0 = time.monotonic() - self.t / max(0.05, self.speed)
                    time.sleep(0.02)
                    continue
                if not self.step_once():
                    break
                if self._step_budget is not None:
                    self._step_budget -= 1
                    if self._step_budget <= 0:
                        self._step_budget = None
                        self._step_mode = None
                        self.pause("step:tick")
                if self.realtime:
                    target = wall0 + self.t / max(0.05, self.speed)
                    delay = target - time.monotonic()
                    if delay > 0:
                        time.sleep(delay)
        except Exception as exc:  # noqa: BLE001
            self.state = "error"
            self.error = str(exc)
            self.stats.state = "error"
            self.stats.note("error", str(exc))
        finally:
            self.stop()

    # ------------------------------------------------------------------
    def pause(self, reason: str | None = None) -> None:
        self._pause_reason = reason or "manual"
        self._paused_ack.clear()
        self._paused.set()
        self.state = "paused"
        self.stats.state = "paused"

    def pause_at(self, reason: str | None = None) -> bool:
        """在层边界/调度器边界停住仿真线程，直到 resume/step/stop。

        只允许由 TraceService 在安全边界调用；不能在 ctx.emit 或 SUMO 调用中调用。
        返回 False 表示等待期间收到了 stop。
        """
        self.pause(reason)
        # 停在安全边界：先把当前状态发布成只读快照，读侧在暂停期间不碰活状态。
        self._publish_snapshot()
        # 让 API 的 step() 知道线程已经停在边界上。
        self._paused_ack.set()
        with self._pause_gate:
            while self._paused.is_set() and not self._stop.is_set():
                self._pause_gate.wait(0.1)
        return not self._stop.is_set()

    def resume(self) -> None:
        self._step_budget = None
        self._step_mode = None
        self._pause_reason = None
        self._paused_ack.clear()
        self._paused.clear()
        with self._pause_gate:
            self._pause_gate.notify_all()
        self.state = "running"
        self.stats.state = "running"

    def step(self, mode: str = "checkpoint", count: int = 1,
             timeout: float = 5.0) -> dict[str, Any]:
        """从暂停点推进一步；checkpoint 模式由 TraceService 决定停点。"""
        if self.state == "idle":
            raise RuntimeError("仿真尚未启动")
        if self.state == "running":
            self.pause("step:prepare")
        # 等仿真线程真正停在安全边界；最多等一个 tick 量级
        self._paused_ack.wait(0.5)
        prev_step = self.trace.last_step if self.trace is not None else None
        if self.trace is not None:
            self.trace.begin_step(mode)
        self._step_mode = mode
        self._step_budget = max(1, int(count)) if mode == "tick" else None
        self._paused.clear()
        with self._pause_gate:
            self._pause_gate.notify_all()
        self.state = "running"
        self.stats.state = "running"
        deadline = time.monotonic() + float(timeout)
        while time.monotonic() < deadline:
            if self.state in ("stopped", "error"):
                break
            if self.state == "paused":
                if mode == "tick":
                    break
                if self.trace is None or self.trace.last_step is not prev_step:
                    break
            time.sleep(0.02)
        snap = self.snapshot()
        snap["step"] = self.trace.last_step if self.trace is not None else None
        return snap

    def request_stop(self) -> None:
        self._stop.set()
        with self._pause_gate:
            self._pause_gate.notify_all()

    def stop(self) -> None:
        if self.state == "stopped":
            return
        self.state = "stopped"
        self.stats.state = "stopped"
        # 跑到仿真结束还没到 t1 的攻击也要收尾：摘 hook、恢复全局状态、回填 observed
        try:
            if self.last_ctx is not None:
                for inst in list(self.scheduler.instances):
                    if inst.started and not inst.finished:
                        inst.stop(self.last_ctx)
                        self.stats.campaign_finished()
                        self.stats.note("attack", f"{inst.atype} 随运行结束收尾（{inst.id}）")
        except Exception:            # 收尾失败不能阻断落盘
            pass
        try:
            if self.airspace is not None:
                self.airspace.close()
            if self.sumo is not None:
                self.sumo.close()
        finally:
            # 逐个收尾：任何一步失败都不能跳过后面的刷盘/清单，否则会产出"有数据没清单"的 run。
            def _safe(name: str, fn, *args) -> None:
                try:
                    fn(*args)
                except Exception as exc:  # noqa: BLE001
                    self.stats.note("warn", f"{name} 失败：{exc}")

            _safe("sink.close", self.sink.close)
            if self.core is not None:
                _safe("core.close", self.core.close)
            if self.platform is not None:
                _safe("platform.close", self.platform.close)
            _safe("truth.write_manifest", self.truth.write_manifest, {
                "run_id": self.run_id,
                "scene": self.scene.name,
                "seed": self.scene.seed,
                "duration_s": self.scene.duration_s,
                "step_s": self.scene.step_s,
                "records": self.stats.records_total,
                "bytes": self.stats.bytes_total,
                "actuator_errors": self.stats.actuator_errors,
                "attacks": self.stats.attacks.snapshot(),
                "estimate": estimate_scene(self.scene).as_dict(),
            })
            _safe("truth.close", self.truth.close)

    # ------------------------------------------------------------------
    def submit_attack(self, spec) -> list[str]:
        return [i.id for i in self.scheduler.submit(spec)]

    def cancel_attack(self, attack_id: str) -> bool:
        return self.scheduler.cancel(attack_id)

    def _ghosts(self) -> list[dict[str, Any]]:
        """当前被注入到目标列表里的幽灵目标（供 Web 地图叠加）。

        数据源是 sensing 的 last_objects（hook 之后），所以它就是 ADAS
        真正能看到的东西；同一条幽灵若被多个传感器报告，按 (sensor, entity) 去重。
        """
        out: list[dict[str, Any]] = []
        sensing = getattr(self, "sensing", None)
        if sensing is None:
            return out
        seen: set[tuple[str, str]] = set()
        for sid, objs in sensing.last_objects.items():
            for o in objs:
                ent = str(o.get("entity", ""))
                if not ent.startswith("ghost:"):
                    continue
                key = (sid, ent)
                if key in seen:
                    continue
                seen.add(key)
                out.append({
                    "id": ent,
                    "object_id": o.get("object_id"),
                    "cls": o.get("cls"),
                    "x": round(float(o.get("x", 0.0)), 2),
                    "y": round(float(o.get("y", 0.0)), 2),
                    "sensor": sid,
                })
        return out

    def snapshot(self) -> dict[str, Any]:
        """只读快照：返回已发布快照的浅拷贝，只覆盖少量标量活字段。

        列表/字典等复合结构在发布后不再被改写，因此多线程序列化是安全的；
        状态、仿真时间、错误等标量每 tick 变化，读时覆盖可避免暂停/停止时滞后。
        """
        base = self._snap
        if base is None:
            base = self._build_snapshot()
            self._snap = base
        out = dict(base)
        out["state"] = self.state
        out["sim_time"] = round(self.t, 3)
        if self.error:
            out["error"] = self.error
        else:
            out.pop("error", None)
        if self.trace is not None:
            out["trace"] = self._trace_view()
        return out

    def _trace_view(self) -> dict[str, Any]:
        step = (self.trace.last_step or {}) if self.trace is not None else {}
        return {"enabled": True, "cursor": self.trace.seq if self.trace is not None else 0,
                "step_mode": self._step_mode,
                "pause_reason": self._pause_reason,
                "step": ({"step_id": step.get("step_id"),
                          "title": step.get("title"),
                          "reason": step.get("reason")}
                         if step else None)}

    def _build_snapshot(self) -> dict[str, Any]:
        vehicles = []
        if self.sumo is not None:
            for v in self.sumo.vehicles().values():
                vehicles.append({
                    "id": v.vid, "x": round(v.x, 2), "y": round(v.y, 2),
                    "heading": round(v.heading_deg, 1), "speed": round(v.speed, 2),
                    "length": v.length, "width": v.width, "cls": v.cls,
                    "flags": self.flags.get(v.vid, []),
                })
        uavs = []
        if self.airspace is not None:
            for u in self.airspace.uavs().values():
                rt = self.airspace.runtime(u.uav_id)
                plans = (self.utm.plans_for(u.uav_id)
                         if self.utm is not None else [])
                plan = plans[0] if plans else {}
                order = None
                if self.logistics is not None:
                    order = next((o for o in self.logistics.orders.values()
                                  if o.get("uav_id") == u.uav_id), None)
                uavs.append({
                    "id": u.uav_id, "mission_id": u.mission_id,
                    "x": round(u.x, 2), "y": round(u.y, 2), "z": round(u.z, 2),
                    "phase": u.phase, "battery_pct": round(u.battery_pct, 1),
                    "link_state": u.link_state, "rid_state": u.rid_state,
                    "speed": round(u.speed_mps, 2),
                    "flags": self.flags.get(u.uav_id, []),
                    "waypoint_idx": rt.target_idx if rt is not None else None,
                    "plan_id": plan.get("plan_id"),
                    "plan_revision": plan.get("revision"),
                    "order_status": (order or {}).get("status"),
                })
        snap = self.stats.snapshot()
        snap.update({
            "run_id": self.run_id,
            "profile": self.scene.profile,
            "state": self.state,
            "sim_time": round(self.t, 3),
            "duration_s": self.scene.duration_s,
            "vehicles": vehicles,
            "uavs": uavs,
            "intruders": ([{"id": i.uav_id, "x": round(i.x, 2), "y": round(i.y, 2),
                            "z": round(i.z, 2), "rcs_dbsm": i.rcs_dbsm,
                            "rid": i.rid}
                           for i in self.airspace.intruders().values()]
                          if self.airspace is not None else []),
            "attack_instances": self.scheduler.snapshot(),
            "truth_events": len(self.truth.events),
            "infrastructure": [
                {"id": s.id, "kind": s.kind, "x": s.x, "y": s.y,
                 "range": s.range_m, "fov": s.fov_deg, "yaw": s.yaw_deg}
                for s in self.scene.sensors
            ],
            "ghosts": self._ghosts(),
        })
        if self.airspace is not None:
            snap["airspace"] = {
                "bounds": {
                    "xmin": self.scene.airspace.bounds.xmin,
                    "ymin": self.scene.airspace.bounds.ymin,
                    "xmax": self.scene.airspace.bounds.xmax,
                    "ymax": self.scene.airspace.bounds.ymax,
                    "zmax": self.scene.airspace.bounds.zmax,
                },
                "docks": [{"id": d.id, "x": d.x, "y": d.y} for d in self.scene.airspace.docks],
                "corridors": [{"id": c.id, "waypoints": c.waypoints}
                              for c in self.scene.airspace.corridors],
                "delivery_points": [{"id": p.id, "x": p.x, "y": p.y, "z": p.z}
                                    for p in self.scene.airspace.delivery_points],
                "geofences": [{"id": g.id, "polygon": g.polygon}
                              for g in self.scene.airspace.geofences],
            }
            chain_snap = (self.chain_layer.snapshot()
                          if self.chain_layer is not None else None)
            snap["lowalt"] = {
                "conflicts": self.airspace.conflicts(),
                "state": self.state_layer.snapshot() if self.state_layer is not None else None,
                "chain": chain_snap,
                "chains": (chain_snap or {}).get("chains", []),
                "defense": self.defense_layer.snapshot() if self.defense_layer is not None else None,
            }
            if self.utm is not None:
                snap["utm"] = self.utm.snapshot()
            if self.logistics is not None:
                snap["logi"] = self.logistics.snapshot()
        if self.core is not None:
            snap["core"] = self.core.snapshot()
        if self.platform is not None:
            snap["platform"] = self.platform.snapshot()
        if self.detector is not None:
            snap["detector"] = self.detector.snapshot()
        if self.trace is not None:
            snap["trace"] = self._trace_view()
        if self.error:
            snap["error"] = self.error
        return snap

    def net_json(self) -> dict[str, Any] | None:
        return self._net_json

    def wait_done(self, timeout: float | None = None) -> None:
        deadline = None if timeout is None else time.monotonic() + timeout
        while self.state in ("starting", "running", "paused"):
            if deadline and time.monotonic() > deadline:
                return
            time.sleep(0.05)


def _scene_dict(scene: SceneCfg) -> dict[str, Any]:
    d = asdict(scene)
    d["sensors"] = [asdict(s) for s in scene.sensors]
    return d
