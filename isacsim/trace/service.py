"""运行追踪服务：把仿真状态投影成 WatchFrame / TraceEvent / StepFrame。

设计文档见 docs/trace/。本模块只观察，不修改 payload、不改变 RNG、不读取检测器
之外的真值（当前版本不暴露真值）。
"""
from __future__ import annotations

import copy
import threading
from collections import deque
from typing import Any

from .providers import CoreProvider, PlatformProvider
from .projectors.iov import IovProjector
from .projectors.lowalt import LowAltProjector
from .stepper import StepperMixin
from .store import EventRing, FrameStore, TargetStore
from .profiles import TraceProfile, profile_for


from .common import (
    CPM_FIELDS, DOMAIN_EVENT_STREAMS, FLEET_FIELDS, LOWALT_STREAMS,
    SENSOR_FIELDS, UAV_FIELDS, _safe,
)


class TraceService(LowAltProjector, IovProjector, StepperMixin):
    """单会话、单写者（仿真线程）、多读者（Web）。"""

    def __init__(self, sim) -> None:
        self.sim = sim
        self.lock = threading.RLock()
        self.enabled = True
        self.seq = 0
        self._t = 0.0
        self._tick = 0
        self.targets = TargetStore()
        self.frames = FrameStore()
        self.events = EventRing(maxlen=3000)
        self.steps: deque[dict[str, Any]] = deque(maxlen=50)

        self._prev_rows: dict[str, list[dict]] = {}
        self._prev_struct: dict[str, dict] = {}
        self._last_sensor_t: dict[str, float] = {}
        self._last_fleet_t = -1.0
        self._last_pc5_t = -1.0
        self._last_scene_t = -1.0
        self._last_cpm_t = -1.0
        # CPM 按 sender 只保留最新一条：10 Hz × 3 RSU，逐条进事件环会淹没攻击事件。
        self._cpm: dict[str, dict[str, Any]] = {}

        self._attacks: dict[str, dict[str, Any]] = {}
        # 所有需要单独跟踪 state 的车辆（攻击 victim + 被 ADAS 波及的车辆）。
        # 旧实现只保留第一个 victim，导致第二个受害车的卡片永远“等待数据…”。
        self._state_ids: set[str] = set()
        self._last_state_t: dict[str, float] = {}
        self._affected: set[str] = set()
        self._commanded: set[str] = set()
        self._last_cmd: dict[str, dict[str, Any]] = {}
        self._speed_hist: dict[str, deque] = {}
        self._speed_drop: dict[str, float] = {}
        self._drop_reported: set[str] = set()
        self._alerts_seen = 0
        self._ghost_seen: set[str] = set()
        self._live_scan_seq = 0          # 实时阶段扫描游标（只向前）
        self._cpm_rx_seen: dict[str, float] = {}
        self._stage_done: set[str] = set()
        self._evidence: dict[str, dict] = {}
        self._evidence_floor = 0
        self._profile: TraceProfile | None = None
        self._profile_attack_id: str | None = None
        self._profile_start_t = 0.0
        self._cbr_base: float | None = None
        self._offered_base: float | None = None
        self._cbr_rise_reported = False

        self._step_mode: str | None = None
        self._step_from_seq = 0
        self._step_from_t = 0.0
        self._step_from_tick = 0
        self._step_before: dict[str, dict] = {}
        self._step_started = 0.0
        self._step_index = 0
        self.last_step: dict[str, Any] | None = None
        self._pause_reason: str | None = None
        self._layer = "init"
        self._agg: dict[tuple, dict[str, Any]] = {}
        self._agg_start_t = -1.0
        self._radar_last_tick: dict[tuple[str, str], int] = {}
        # 低空专用：逐 UAV C2、ISAC 航迹、状态快照与帧节流。
        self._uav_cmds: dict[str, list[dict[str, Any]]] = {}
        self._state_snaps: dict[str, dict[str, Any]] = {}
        self._last_uav_state_t: dict[str, float] = {}
        self._last_uav_frame_t: dict[str, float] = {}
        self._last_uav_c2_t: dict[str, float] = {}
        self._last_isac_t: dict[str, float] = {}
        self._last_utm_t = -1.0
        self._last_logi_t = -1.0
        self._last_state_table_t = -1.0
        self._last_chain_t = -1.0
        self._last_def_t = -1.0
        self._lowalt_events: deque[dict[str, Any]] = deque(maxlen=200)

        self.providers: list[Any] = []
        self._build_global_targets()
        self._build_providers()

    # ------------------------------------------------------------------
    # targets
    def _target(self, tid: str, kind: str, group: str, label: str,
                *, description: str = "", fields=None, key_field=None,
                order: int = 100) -> None:
        if not self.targets.add(tid, {
            "id": tid, "kind": kind, "group": group, "label": label,
            "description": description, "fields": fields or [],
            "key_field": key_field, "order": order,
        }):
            return

    def _build_global_targets(self) -> None:
        self._target("scene:summary", "struct", "Scene", "Scene · summary",
                     description="仿真时间、车辆、攻击、告警总览", order=0)
        profile = self.sim.scene.profile
        if profile != "lowalt":
            for i, sensor in enumerate(self.sim.scene.sensors):
                self._target(f"sensor:{sensor.id}.objects", "table", "Sensors",
                             f"{sensor.id} · sensing.objects",
                             description=f"{sensor.id} 输出的目标列表（post-hook）",
                             fields=SENSOR_FIELDS, key_field="object_id",
                             order=10 + i)
            self._target("veh:fleet", "table", "Vehicles", "Fleet · vehicles",
                         description="在线车辆；默认按受影响/ID 排序",
                         fields=FLEET_FIELDS, key_field="id", order=30)
            self._target("net:pc5", "struct", "Network", "PC5 · link metrics",
                         description="信道负载与链路质量", order=40)
            self._target("v2x:cpm", "table", "V2X", "CPM · broadcast summary",
                         description="每个 sender 的最近一条 CPM 摘要；objects 最多 12 条，"
                                     "object_count 是全量条数",
                         fields=CPM_FIELDS, key_field="sender", order=42)
        if profile != "road":
            self._target("uav:fleet", "table", "UAV", "Fleet · UAVs",
                         description="低空 UAV 真值/上报状态；与 state.snapshot 分开",
                         fields=UAV_FIELDS, key_field="id", order=32)
        self._target("det:alerts", "event", "Detection", "Detector · alerts",
                     description="参考检测器的最近告警", order=50)
        self._target("defense:actions", "event", "Defense", "Defense · actions",
                     description="防御动作（限流/释放/回切/吊销/隔离）", order=55)
        self._target("def:actions", "event", "Defense", "Defense · actions",
                     description="防御动作（低空分层）", order=56)
        self._build_lowalt_targets()

    def _build_providers(self) -> None:
        """注册与攻击无关的全局域 provider（当前为 Core/Platform）。"""
        for cls in (CoreProvider, PlatformProvider):
            provider = cls(self.sim)
            if not provider.available():
                continue
            self.providers.append(provider)
            for item in provider.targets():
                self._target(
                    item.id, item.kind, item.group, item.label,
                    description=item.description, fields=item.fields,
                    key_field=item.key_field, order=item.order,
                )

    def _update_providers(self, ctx) -> None:
        for provider in self.providers:
            for frame in provider.poll(ctx):
                self._frame(
                    frame.target_id, frame.values,
                    summary=frame.summary, status=frame.status,
                )

    @staticmethod
    def _victim_of(inst) -> str | None:
        """A1/A2/A3/A5… 用 veh_id，A4 用 victim，A9 取首个 victims。"""
        victim = getattr(inst, "veh_id", None) or getattr(inst, "victim", None)
        if victim:
            return victim
        victims = getattr(inst, "victims", None) or []
        return victims[0] if victims else None

    def _add_attack_targets(self, inst) -> None:
        aid = inst.id
        self._target(f"atk:{aid}", "struct", "Attacks",
                     f"{inst.atype} · {aid}",
                     description=getattr(inst, "label", ""), order=60)
        victim = self._victim_of(inst)
        if victim:
            if str(getattr(inst, "atype", "")).startswith("U"):
                self._target(f"uav:{victim}.state", "struct", "UAV",
                             f"{victim} · state",
                             description="低空 UAV 状态/任务/计划", order=70)
            else:
                self._ensure_state_target(victim)

    def _ensure_state_target(self, vid: str) -> None:
        """为一个受影响的车辆登记 state 卡片；同一辆车重复调用是幂等的。"""
        self._state_ids.add(vid)
        self._target(f"veh:{vid}.state", "struct", "Vehicles",
                     f"{vid} · state",
                     description="被攻击/受影响车辆的状态", order=70)

    # ------------------------------------------------------------------
    # primitives
    def _next(self) -> int:
        self.seq += 1
        return self.seq

    def _event(self, kind: str, summary: str, *, data: dict | None = None,
               target_id: str | None = None, attack_id: str | None = None,
               severity: str = "info", t: float | None = None) -> dict:
        ev = {
            "seq": self._next(),
            "t": round(self._t if t is None else t, 3),
            "tick": self._tick,
            "kind": kind,
            "summary": summary,
            "severity": severity,
            "target_id": target_id,
            "attack_id": attack_id,
            "data": _safe(data or {}),
        }
        self.events.append(ev)
        return ev

    def _frame(self, tid: str, values: dict, *, summary: str = "",
               delta: dict | None = None, status: str = "changed",
               t: float | None = None) -> dict | None:
        if tid not in self.targets:
            return None
        prev = self.frames.get(tid)
        prev_values = prev.get("values") if prev else None
        if prev_values == values:
            return prev
        f = {
            "seq": self._next(),
            "t": round(self._t if t is None else t, 3),
            "tick": self._tick,
            "target_id": tid,
            "status": status if prev else "new",
            "summary": summary,
            "values": _safe(values),
            "delta": delta or {"added": [], "removed": [], "changed": []},
        }
        self.frames.put(tid, f)
        return f

    # ------------------------------------------------------------------
    # record observer
    def on_record(self, rec) -> None:
        if not self.enabled:
            return
        p = rec.payload
        t = self.sim.t
        with self.lock:
            if rec.stream == "control.command":
                vid = p.get("dst", rec.entity.split(":", 1)[-1])
                if not vid:
                    return
                self._affected.add(vid)
                self._commanded.add(vid)
                # A1 的幽灵会让多辆车依次 ADAS 制动；这些“波及车”也要有 state 卡片，
                # 否则事件指向一个不存在的 target，或在卡片里永远“等待数据…”。
                # 但只在“有攻击在跑”或“该车可归因到攻击”时建卡：否则攻击结束后
                # 正常交通的 ADAS 制动也会不断新建卡片，看起来像受影响车辆一直增加。
                attacking = any(not i.finished for i in self.sim.scheduler.instances)
                if attacking or self._attack_for_vehicle(vid) is not None:
                    self._ensure_state_target(vid)
                self._last_cmd[vid] = {
                    "seq": p.get("seq"), "reason": p.get("reason"),
                    "decel": (p.get("params") or {}).get("decel_mps2"),
                    "ttc": (p.get("params") or {}).get("ttc_s"),
                    "src": p.get("src"), "t": round(t, 3),
                }
                self._event(
                    "control.command",
                    f"{vid} brake · ttc={self._last_cmd[vid]['ttc']}",
                    data=self._last_cmd[vid], target_id=f"veh:{vid}.state",
                    attack_id=self._attack_for_vehicle(vid), t=t,
                )
            elif rec.stream == "telemetry.mask":
                # A3 的“掩盖”动作：把受影响的回波记成弱信号
                self._event(
                    "telemetry.mask",
                    f"masked {p.get('masked_echoes')} echo(es) → {p.get('target')}",
                    data={"marked": p.get("masked_echoes"), "snr_drop_db": p.get("snr_drop_db"),
                          "target": p.get("target"), "sensor": p.get("sensor"),
                          "reason": p.get("reason")},
                    attack_id=self._attack_for_entity(f"veh:{p.get('target')}"),
                    severity="attack", t=t,
                )
            elif rec.stream == "v2x.denm" and p.get("forged"):
                # A1 会以数百条/秒灌 DENM；事件环只留 1 条/秒摘要，避免把别的证据挤掉
                if t - getattr(self, "_forged_denm_t", -1e9) < 1.0:
                    return
                self._forged_denm_t = t
                self._event(
                    "record.forged_denm",
                    f"forged DENM @ {p.get('posx')}, {p.get('posy')}",
                    data={"sender": p.get("sender_pseudo"), "cause": p.get("cause")},
                    t=t,
                )
            elif rec.stream in ("auth.cert", "auth.fingerprint") and (p.get("cloned") or p.get("event") == "clone"):
                uid = str(rec.entity.split(":", 1)[-1])
                self._event(
                    "record.clone", f"{rec.stream} cloned @ {rec.entity}",
                    data={"stream": rec.stream, "entity": rec.entity,
                          "cloned": True, "uav_id": uid},
                    target_id=(f"uav:{uid}.state"
                               if p.get("node_id") or rec.entity.startswith("uav:")
                               else None),
                    attack_id=(self._attack_for_entity(rec.entity)
                               or self._attack_for_vehicle(uid)),
                    t=t,
                )
            elif rec.stream in ("sensing.radar.echo", "sensing.radar.track"):
                self._on_radar_record(rec)
            elif rec.stream == "v2x.cam" and p.get("cloned"):
                vid = str(rec.entity.split(":", 1)[-1])
                self._event(
                    "v2x.cam.clone",
                    f"cloned CAM @ {vid} ({p.get('posx')}, {p.get('posy')})",
                    data={
                        "sender": p.get("sender_pseudo") or vid,
                        "pseudonym": p.get("pseudonym"),
                        "posx": p.get("posx"), "posy": p.get("posy"),
                        "msg_id": p.get("msg_id"),
                    },
                    attack_id=self._attack_for_vehicle(vid),
                    severity="effect", t=t,
                )
            elif rec.stream == "v2x.cpm.rx":
                self._on_cpm_rx_event(rec, p, t)
            elif rec.stream == "v2x.cpm":
                # 只更新“每 sender 最新摘要”（v2x:cpm 表），不逐条入事件环。
                self._on_cpm(rec)
                if p.get("forged") or p.get("degraded"):
                    sender = p.get("sender") or p.get("sender_pseudo")
                    self._event(
                        "v2x.cpm.forged",
                        f"forged/degraded CPM @ {sender or rec.entity}",
                        data={
                            "sender": sender,
                            "forged": bool(p.get("forged")),
                            "degraded": bool(p.get("degraded")),
                            "object_count": p.get("object_count"),
                            "delay_ms": p.get("delay_ms"),
                            "lost": p.get("lost"),
                            "qos": p.get("qos"),
                        },
                        attack_id=self._attack_for_marker(sender),
                        severity="effect", t=t,
                    )
            elif rec.stream == "state.snapshot":
                self._state_snaps[str(rec.entity)] = dict(rec.payload or {}, _t=self._t)
            elif rec.stream in LOWALT_STREAMS:
                self._on_lowalt_record(rec)
            elif rec.stream == "defense.action" or rec.stream.startswith(DOMAIN_EVENT_STREAMS):
                self._on_domain_record(rec)

    def _attack_for_marker(self, marker) -> str | None:
        """按 ATK-A6 / attacker:A6 / A6 之类的标记找活动攻击。"""
        text = str(marker or "")
        if not text:
            return None
        for inst in self.sim.scheduler.instances:
            if getattr(inst, "finished", False):
                continue
            atype = str(getattr(inst, "atype", ""))
            if text in (atype, f"ATK-{atype}", f"attacker:{atype}"):
                return inst.id
        return None

    @staticmethod
    def _is_attack_vehicle(inst, vid: str) -> bool:
        """受害车，或被篡改回波的前车（A3 的 lead 也是攻击节点）。"""
        return (inst.veh_id == vid if getattr(inst, "veh_id", None) else False) \
            or vid == getattr(inst, "lead_id", None) \
            or vid in (getattr(inst, "victims", None) or [])

    def _attack_for_vehicle(self, vid: str) -> str | None:
        for inst in self.sim.scheduler.instances:
            if getattr(inst, "finished", False):
                continue
            if self._is_attack_vehicle(inst, vid):
                return inst.id
        return None

    def _attack_for_entity(self, entity: str) -> str | None:
        for inst in self.sim.scheduler.instances:
            if getattr(inst, "finished", False):
                continue
            if entity.startswith("rsu:") and getattr(inst, "rsu_id", None) == entity[4:]:
                return inst.id
            if entity.startswith("veh:") and self._is_attack_vehicle(inst, entity[4:]):
                return inst.id
            if entity.startswith("uav:") and entity[4:] == getattr(inst, "victim", None):
                return inst.id
        return None

    # ------------------------------------------------------------------
    # tick observer
    def _target_list_locked(self) -> list[dict[str, Any]]:
        return self.targets.as_list()

    def incremental_state(self, *, after_seq: int = 0,
                          sent_revs: dict[str, int] | None = None,
                          targets_rev: int = -1,
                          resync: bool = False) -> dict[str, Any]:
        """增量 trace 快照：targets 只在版本变化时下发，frames 只带变化 id。

        协议见 docs/17 §6.2；调用方按 payload["frames_rev"] 更新已发送版本，
        并把 after_seq 推进到 payload["cursor"]。
        """
        with self.lock:
            sent = sent_revs or {}
            changed = self.frames.changed(sent)
            frames = {tid: copy.deepcopy(self.frames[tid]) for tid in changed}
            frames_rev = self.frames.changed_revs(changed)
            new_events = [copy.deepcopy(e) for e in self.events if e["seq"] > after_seq]
            # 首帧/重同步只带最近 120 条（与全量快照一致）；增量最多 500 条。
            cap = 120 if resync else 500
            if len(new_events) > cap:
                new_events = new_events[-cap:]
            send_targets = bool(resync) or targets_rev != self.targets.rev
            return {
                "schema": "isacsim.trace/1",
                "enabled": self.enabled,
                "run_id": self.sim.run_id,
                "cursor": self.seq,
                "t": round(self._t, 3),
                "tick": self._tick,
                "duration_s": self.sim.scene.duration_s,
                "state": self.sim.state,
                "pause_reason": self._pause_reason,
                "step_mode": self._step_mode,
                "last_layer": self._layer,
                "resync": bool(resync),
                "targets_rev": self.targets.rev,
                "targets": self._target_list_locked() if send_targets else [],
                "frames": frames,
                "frames_rev": frames_rev,
                "changed_ids": changed,
                "events_after": after_seq,
                "events": new_events,
                "steps": [self._step_public(s) for s in list(self.steps)[-10:]],
                "last_step": self._step_public(self.last_step),
                "attacks": copy.deepcopy(self._attacks),
                "stage_bar": self._stage_bar(),
                "affected": sorted(self._affected),
                "providers": [p.id for p in self.providers],
            }

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            targets = self._target_list_locked()
            return {
                "schema": "isacsim.trace/1",
                "enabled": self.enabled,
                "cursor": self.seq,
                "t": round(self._t, 3),
                "tick": self._tick,
                "duration_s": self.sim.scene.duration_s,
                "state": self.sim.state,
                "pause_reason": self._pause_reason,
                "step_mode": self._step_mode,
                "last_layer": self._layer,
                "targets": targets,
                "frames": copy.deepcopy(self.frames),
                "events": [copy.deepcopy(e) for e in list(self.events)[-120:]],
                "steps": [self._step_public(s) for s in list(self.steps)[-10:]],
                "last_step": self._step_public(self.last_step),
                "attacks": copy.deepcopy(self._attacks),
                "stage_bar": self._stage_bar(),
                "affected": sorted(self._affected),
                "providers": [p.id for p in self.providers],
            }

    def events_after(self, after: int = 0, limit: int = 200) -> list[dict]:
        with self.lock:
            evs = [copy.deepcopy(e) for e in self.events if e["seq"] > after]
            return evs[-limit:]

    def target_list(self) -> list[dict]:
        with self.lock:
            return self._target_list_locked()
