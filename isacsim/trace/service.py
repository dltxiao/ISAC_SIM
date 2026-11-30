"""运行追踪服务：把仿真状态投影成 WatchFrame / TraceEvent / StepFrame。

设计文档见 docs/trace/。本模块只观察，不修改 payload、不改变 RNG、不读取检测器
之外的真值（当前版本不暴露真值）。
"""
from __future__ import annotations

import copy
import threading
import time
from collections import deque
from typing import Any

from .providers import CoreProvider, PlatformProvider
from .profiles import TraceProfile, profile_for


SENSOR_FIELDS = [
    {"name": "object_id", "type": "int", "width": 8},
    {"name": "cls", "type": "enum", "width": 11},
    {"name": "x", "type": "float", "unit": "m", "precision": 1},
    {"name": "y", "type": "float", "unit": "m", "precision": 1},
    {"name": "vx", "type": "float", "unit": "m/s", "precision": 1},
    {"name": "entity", "type": "string", "role": "origin"},
    {"name": "ghost", "type": "bool", "role": "flag"},
]

UAV_FIELDS = [
    {"name": "id", "type": "string", "role": "identity"},
    {"name": "phase", "type": "enum", "width": 14},
    {"name": "x", "type": "float", "unit": "m", "precision": 1},
    {"name": "y", "type": "float", "unit": "m", "precision": 1},
    {"name": "z", "type": "float", "unit": "m", "precision": 1},
    {"name": "battery_pct", "type": "float", "unit": "%", "precision": 1},
    {"name": "link", "type": "enum", "width": 8},
    {"name": "rid", "type": "enum", "width": 7},
    {"name": "flags", "type": "string"},
    {"name": "affected", "type": "bool", "role": "flag"},
]

UAV_STATE_FIELDS = [
    {"name": "id", "type": "string", "role": "identity"},
    {"name": "phase", "type": "enum", "width": 13},
    {"name": "x", "type": "float", "unit": "m", "precision": 1},
    {"name": "y", "type": "float", "unit": "m", "precision": 1},
    {"name": "z", "type": "float", "unit": "m", "precision": 1},
    {"name": "speed", "type": "float", "unit": "m/s", "precision": 2},
    {"name": "battery_pct", "type": "float", "unit": "%", "precision": 1},
    {"name": "link", "type": "enum", "width": 8},
    {"name": "rid", "type": "enum", "width": 7},
    {"name": "mission_id", "type": "string"},
    {"name": "waypoint_idx", "type": "int"},
    {"name": "deviation_m", "type": "float", "unit": "m", "precision": 1},
    {"name": "plan_id", "type": "string"},
    {"name": "plan_revision", "type": "int"},
    {"name": "order_status", "type": "enum", "width": 10},
    {"name": "flags", "type": "string"},
]

UAV_C2_FIELDS = [
    {"name": "t", "type": "float", "unit": "s", "precision": 2},
    {"name": "cmd", "type": "string"},
    {"name": "seq", "type": "int"},
    {"name": "direction", "type": "enum", "width": 3},
    {"name": "status", "type": "enum", "width": 8},
    {"name": "issued_by", "type": "string"},
    {"name": "plan_id", "type": "string"},
    {"name": "reason", "type": "string"},
]

TRACK_FIELDS = [
    {"name": "track_id", "type": "string", "role": "identity"},
    {"name": "entity", "type": "string", "role": "origin"},
    {"name": "state", "type": "enum", "width": 12},
    {"name": "identity", "type": "enum", "width": 12},
    {"name": "x", "type": "float", "unit": "m", "precision": 1},
    {"name": "y", "type": "float", "unit": "m", "precision": 1},
    {"name": "z", "type": "float", "unit": "m", "precision": 1},
    {"name": "quality", "type": "float", "precision": 2},
    {"name": "hits", "type": "int"},
    {"name": "last_t", "type": "float", "unit": "s", "precision": 2},
]

STATE_FIELDS = [
    {"name": "entity", "type": "string", "role": "identity"},
    {"name": "t", "type": "float", "unit": "s", "precision": 2},
    {"name": "seq", "type": "int"},
    {"name": "phase", "type": "enum", "width": 12},
    {"name": "cell_id", "type": "string"},
    {"name": "rsrp_dbm", "type": "float", "unit": "dBm", "precision": 1},
    {"name": "sinr_db", "type": "float", "unit": "dB", "precision": 1},
    {"name": "deviation_m", "type": "float", "unit": "m", "precision": 1},
    {"name": "source_count", "type": "int"},
]

FLEET_FIELDS = [
    {"name": "id", "type": "string", "role": "identity"},
    {"name": "cls", "type": "enum", "width": 9},
    {"name": "speed", "type": "float", "unit": "m/s", "precision": 2},
    {"name": "x", "type": "float", "unit": "m", "precision": 1},
    {"name": "y", "type": "float", "unit": "m", "precision": 1},
    {"name": "flags", "type": "string"},
    {"name": "affected", "type": "bool", "role": "flag"},
]

# CPM 是 10 Hz 广播，逐条进事件环会挤掉攻击证据；这里按 sender 只保留最新摘要。
CPM_FIELDS = [
    {"name": "sender", "type": "string", "role": "identity"},
    {"name": "object_count", "type": "int"},
    {"name": "carried", "type": "int"},
    {"name": "ghost_in_cpm", "type": "int"},
    {"name": "ghosts_sensor", "type": "int"},
    {"name": "attack", "type": "string"},
    {"name": "truncated", "type": "bool", "role": "flag"},
    {"name": "flags", "type": "string"},
    {"name": "delay_ms", "type": "float", "unit": "ms", "precision": 2},
    {"name": "cbr", "type": "float", "precision": 3},
    {"name": "t", "type": "float", "unit": "s", "precision": 2},
]

LOWALT_STREAMS = {
    "sensing.gnss", "uav.telemetry", "uav.rid", "uav.c2", "uav.mission",
    "utm.command", "utm.alert", "utm.flightplan", "utm.deconflict",
    "utm.geofence", "logi.order", "logi.delivery", "chain.event",
}

# 核心网/平台事件到 watch target 的默认映射；后续 TraceProfile 可覆盖。
DOMAIN_EVENT_TARGETS = {
    "core.nas": "core:amf",
    "core.session": "core:smf",
    "core.qos": "core:upf",
    "core.upf": "core:upf",
    "core.handover": "core:gnb",
    "core.nef": "core:nef",
    "app.auth": "platform:summary",
    "app.ingest": "platform:summary",
    "app.subscription": "platform:summary",
    "app.control": "platform:summary",
    "app.audit": "platform:summary",
    "defense.action": "def:actions",
}

DOMAIN_EVENT_STREAMS = ("core.", "app.")


def _now() -> float:
    return time.monotonic()


def _safe(value: Any) -> Any:
    """把常见 numpy 标量/嵌套结构转成 JSON 友好值。"""
    if isinstance(value, dict):
        return {str(k): _safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_safe(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    try:
        return float(value)
    except Exception:  # noqa: BLE001
        return str(value)


def _diff_rows(prev: list[dict], rows: list[dict], key: str) -> dict[str, Any]:
    before = {str(r.get(key)): r for r in prev}
    after = {str(r.get(key)): r for r in rows}
    added = [r[key] for k, r in after.items() if k not in before]
    removed = [r[key] for k, r in before.items() if k not in after]
    changed = []
    for k, r in after.items():
        if k not in before:
            continue
        old = before[k]
        fields = {}
        for f, v in r.items():
            if f in ("x", "y", "vx", "vy", "speed"):
                if abs(float(v) - float(old.get(f, v))) > 0.2:
                    fields[f] = {"before": old.get(f), "after": v}
            elif old.get(f) != v:
                fields[f] = {"before": old.get(f), "after": v}
        if fields:
            changed.append({"key": r.get(key), "fields": fields})
    return {"added": added, "removed": removed, "changed": changed}


def _diff_struct(prev: dict | None, cur: dict) -> dict[str, Any]:
    if not prev:
        return {"added": [], "removed": [], "changed": []}
    added = [k for k in cur if k not in prev]
    removed = [k for k in prev if k not in cur]
    changed = []
    for k, v in cur.items():
        if k in prev and prev[k] != v:
            changed.append({"key": k, "before": prev[k], "after": v})
    return {"added": added, "removed": removed, "changed": changed}


AFFECTED_WINDOW_S = 5.0   # “受影响”的时间窗：最后一次制动指令之后的可见期


class TraceService:
    """单会话、单写者（仿真线程）、多读者（Web）。"""

    def __init__(self, sim) -> None:
        self.sim = sim
        self.lock = threading.RLock()
        self.enabled = True
        self.seq = 0
        self._t = 0.0
        self._tick = 0
        self.targets: dict[str, dict[str, Any]] = {}
        self.frames: dict[str, dict[str, Any]] = {}
        self.events: deque[dict[str, Any]] = deque(maxlen=3000)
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
        if tid in self.targets:
            return
        self.targets[tid] = {
            "id": tid, "kind": kind, "group": group, "label": label,
            "description": description, "fields": fields or [],
            "key_field": key_field, "order": order,
        }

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

    def _build_lowalt_targets(self) -> None:
        if self.sim.scene.profile not in ("lowalt", "mixed"):
            return
        uavs = getattr(self.sim.scene, "uavs", None)
        missions = getattr(uavs, "missions", []) or []
        uav_ids = sorted({str(m.uav) for m in missions})
        for i, uid in enumerate(uav_ids):
            self._target(f"uav:{uid}.state", "struct", "UAV", f"{uid} · state",
                         description="位置/阶段/电量/C2 链路/任务/计划",
                         fields=UAV_STATE_FIELDS, order=30 + i * 3)
            self._target(f"uav:{uid}.c2", "table", "UAV", f"{uid} · C2",
                         description="最近上行指令与校验结果",
                         fields=UAV_C2_FIELDS, key_field="seq",
                         order=31 + i * 3)
        for i, sensor in enumerate(self.sim.scene.sensors):
            if sensor.kind != "isac":
                continue
            self._target(f"isac:{sensor.id}.tracks", "table", "UAV",
                         f"{sensor.id} · ISAC tracks",
                         description="3D 航迹/关联状态/质量",
                         fields=TRACK_FIELDS, key_field="track_id",
                         order=32 + i * 3)
        self._target("utm:plan", "struct", "UAV", "UTM · plans",
                     description="飞行计划/授权/4D 调配修订", order=46)
        self._target("logi:order", "struct", "UAV", "Logistics · orders",
                     description="订单/投放/状态", order=47)
        self._target("state:snapshots", "table", "UAV", "State · snapshots",
                     description="device/network/task 三层状态",
                     fields=STATE_FIELDS, key_field="entity", order=48)
        self._target("chain:events", "event", "UAV", "Chain · events",
                     description="链/根因/阶段/证据", order=49)
        self._target("def:actions", "event", "UAV", "Defense · low-alt actions",
                     description="低空分层防御动作", order=50)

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
        self.frames[tid] = f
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

    def _on_lowalt_record(self, rec) -> None:
        """把低空 UAV/UTM/链/物流记录投影成 TraceEvent。

        高频流只投影“异常/指令/状态变化”：10 Hz GNSS 仅在 spoofed 时按 0.5 s
        节流，心跳 C2 不入事件环，避免挤掉攻击阶段证据。
        """
        p = rec.payload or {}
        stream = rec.stream
        uid = str(p.get("uav_id") or p.get("node_id")
                  or rec.entity.split(":", 1)[-1])
        target = f"uav:{uid}.state" if uid else None
        attack = self._attack_for_entity(f"uav:{uid}")
        t = self._t

        if stream == "uav.c2":
            if p.get("direction") != "ul":
                return
            self._record_uav_c2(uid, p, t)
            status = str(p.get("status") or "pass")
            issued_by = str(p.get("issued_by") or "")
            if status == "pass" and not issued_by.startswith("atk:"):
                return
            kind = "uav.c2.inject" if status == "pass" else "uav.c2.reject"
            self._event(
                kind,
                f"{uid} {p.get('cmd')} seq={p.get('seq')} status={status}"
                f" by={issued_by}",
                data=self._lowalt_data(p), target_id=target,
                attack_id=attack, severity="attack", t=t,
            )
            return

        if stream == "sensing.gnss":
            if not (p.get("spoofed") or p.get("tampered")):
                return
            if t - self._last_uav_state_t.get(f"gnss:{uid}", -1e9) < 0.5:
                return
            self._last_uav_state_t[f"gnss:{uid}"] = t
            self._event(
                "uav.gnss.spoof", f"{uid} GNSS 偏移",
                data=self._lowalt_data(p), target_id=target,
                attack_id=attack, severity="attack", t=t,
            )
            return

        if stream == "uav.telemetry":
            if not p.get("tampered"):
                return
            if t - self._last_uav_state_t.get(f"tel:{uid}", -1e9) < 0.5:
                return
            self._last_uav_state_t[f"tel:{uid}"] = t
            self._event(
                "uav.telemetry.tampered", f"{uid} 遥测位置被篡改",
                data=self._lowalt_data(p), target_id=target,
                attack_id=attack, severity="attack", t=t,
            )
            return

        if stream == "uav.rid":
            sig = str(p.get("sig_status") or "")
            op = str(p.get("operator_id") or "")
            if sig in ("", "valid") and op != "OP-CLONE":
                return
            kind = "uav.rid.spoof" if op == "OP-CLONE" else "uav.rid.invalid"
            if t - self._last_uav_state_t.get(f"rid:{uid}", -1e9) < 1.0:
                return
            self._last_uav_state_t[f"rid:{uid}"] = t
            self._event(
                kind, f"{uid} RID {kind.split('.')[-1]} · op={op or '-'}",
                data=self._lowalt_data(p), target_id=target,
                attack_id=attack, severity="attack", t=t,
            )
            return

        if stream == "uav.mission":
            dev = float(p.get("deviation_m") or 0.0)
            if dev < 40.0:
                return
            if t - self._last_uav_state_t.get(f"dev:{uid}", -1e9) < 1.0:
                return
            self._last_uav_state_t[f"dev:{uid}"] = t
            self._event(
                "uav.mission.deviation", f"{uid} 任务偏差 {dev:.1f} m",
                data=self._lowalt_data(p), target_id=target,
                attack_id=attack, severity="effect", t=t,
            )
            return

        if stream == "utm.command":
            action = str(p.get("action") or "")
            if action == "reject":
                kind = "utm.command.reject"
            elif action in ("deconflict", "renew", "release", "speed"):
                kind = "utm.command.deconflict"
            else:
                kind = "utm.command"
            self._event(
                kind, f"UTM {action or p.get('cmd')} @ {uid}",
                data=self._lowalt_data(p), target_id=target,
                attack_id=attack, t=t,
            )
            return

        if stream == "utm.alert":
            self._event(
                "utm.alert", f"{p.get('kind')} @ {uid}",
                data=self._lowalt_data(p), target_id=target,
                attack_id=attack, severity="effect", t=t,
            )
            return

        if stream == "utm.flightplan":
            if not p.get("revision") and p.get("status") not in ("rejected", "revoked"):
                return
            self._event(
                "utm.flightplan.revised",
                f"plan {p.get('plan_id')} rev={p.get('revision')} "
                f"{p.get('status')}",
                data=self._lowalt_data(p), target_id="utm:plan",
                t=t,
            )
            return

        if stream == "utm.deconflict":
            self._event(
                "utm.deconflict",
                f"{p.get('action')} {p.get('maneuver') or ''} @ {uid}"
                f" peer={p.get('peer') or '-'}",
                data=self._lowalt_data(p), target_id="utm:plan",
                severity="effect", t=t,
            )
            return

        if stream == "utm.geofence":
            self._event(
                "utm.geofence", f"{p.get('event')} {p.get('geofence_id')} @ {uid}",
                data=self._lowalt_data(p), target_id=target,
                attack_id=attack, severity="effect", t=t,
            )
            return

        if stream == "logi.order":
            self._event(
                "logi.order", f"{p.get('order_id')} {p.get('status')} @ {uid}",
                data=self._lowalt_data(p), target_id="logi:order", t=t,
            )
            return

        if stream == "logi.delivery":
            self._event(
                "logi.delivery", f"{p.get('order_id')} delivered @ {uid}",
                data=self._lowalt_data(p), target_id="logi:order", t=t,
            )
            return

        if stream == "chain.event":
            self._event(
                "chain.event",
                f"{p.get('template')} {p.get('status')} "
                f"{p.get('chain_id')} root={p.get('root_cause')}",
                data=self._lowalt_data(p), target_id="chain:events",
                severity="effect", t=t,
            )
            return

    def _record_uav_c2(self, uid: str, p: dict[str, Any], t: float) -> None:
        if not uid:
            return
        rows = self._uav_cmds.setdefault(uid, [])
        row = {
            "t": round(t, 2), "cmd": p.get("cmd"), "seq": p.get("seq"),
            "direction": p.get("direction"), "status": p.get("status"),
            "issued_by": p.get("issued_by"), "plan_id": p.get("plan_id"),
            "reason": p.get("params", {}).get("reason") if isinstance(
                p.get("params"), dict) else None,
        }
        for i, old in enumerate(rows):
            if old.get("seq") == row["seq"]:
                rows[i] = row
                return
        rows.append(row)
        del rows[:-20]

    @staticmethod
    def _lowalt_data(p: dict[str, Any]) -> dict[str, Any]:
        keys = (
            "uav_id", "entity", "kind", "rule", "action", "reason", "status",
            "cmd", "seq", "plan_id", "peer", "mission_id", "phase",
            "deviation_m", "spoofed", "tampered", "sig_status", "operator_id",
            "gap_m", "track_id", "chain_id", "template", "root_cause",
            "t0", "t1", "stages", "nodes", "revision", "maneuver",
            "t_loss_s", "separation_before_m", "separation_after_m",
            "altitude_m", "speed_mps", "valid_until",
        )
        return {k: p[k] for k in keys if k in p}

    def _on_domain_record(self, rec) -> None:
        """把 core.*/app.*/defense.* 投影成 TraceEvent，并按 100 ms 聚合。

        A5 每秒可产生约 2000 条 core.nas；若逐条入 ring，几秒内就会挤掉
        A1/A4 的关键事件。这里按 (stream,msg_type,result,cause,provenance,
        action,target) 聚合并保留首条时间与关键字段，data.count 累加。
        """
        p = rec.payload
        stream = rec.stream
        msg_type = str(p.get("msg_type") or p.get("action") or stream)
        result = p.get("result") or p.get("status") or p.get("auth_result")
        cause = p.get("cause")
        target = DOMAIN_EVENT_TARGETS.get(stream)
        if target not in self.targets:
            target = None
        summary = f"{msg_type} {result or ''}".strip()
        if rec.entity:
            summary = f"{summary} @ {rec.entity}"
        if cause:
            summary = f"{summary} ({cause})"

        # 每 100 ms 一个聚合窗口；窗口内同 key 只出一条事件。
        if self._t - self._agg_start_t >= 0.1 - 1e-9:
            self._agg.clear()
            self._agg_start_t = self._t
        key = (stream, msg_type, str(result), str(cause),
               str(p.get("provenance")), str(p.get("action")), target or "")
        entry = self._agg.get(key)
        if entry is not None:
            entry["count"] += 1
            event = entry["event"]
            event["data"]["count"] = entry["count"]
            event["summary"] = f"{entry['summary']} ×{entry['count']}"
            return

        data = {
            "stream": stream, "source": rec.source, "entity": rec.entity,
            "msg_type": msg_type, "result": result, "cause": cause,
            "latency_ms": p.get("latency_ms"), "count": 1,
        }
        # profile 判定所需的语义字段；保持白名单，避免把整条 payload 塞进 ring。
        for field in ("provenance", "token_id", "tenant", "vehicle_ids",
                      "command", "action", "subscription_id", "event_types", "remaining",
                      "actor", "5qi", "old_5qi", "route", "bot", "ue_id"):
            if field in p:
                data[field] = p[field]
        event = self._event(
            stream, summary, data=data, target_id=target, severity="effect",
        )
        self._agg[key] = {"event": event, "count": 1, "summary": summary}

    def _profile_watches(self, *kinds: str) -> bool:
        """当前 profile 是否声明了这些事件类型；用于雷达等高频流门控。"""
        profile = self._profile
        if profile is None:
            return False
        wanted = set(kinds)
        return any(wanted.intersection(stage.kinds) for stage in profile.stages)

    def _on_radar_record(self, rec) -> None:
        """把 A3/A10 受害者车的雷达样本低频投影成事件。

        雷达每帧、每传感器都会产生 echo/track；只保留当前 tick 的第一条，
        避免 4 个传感器 × 多车 × 10 Hz 淹没事件 ring，也不改变原始流。
        """
        payload = rec.payload or {}
        entity = str(payload.get("entity") or rec.entity)
        if not entity.startswith("veh:"):
            return
        vid = entity.split(":", 1)[-1]
        if not self._profile_watches("radar.echo", "radar.track"):
            return
        attack_id = self._attack_for_vehicle(vid)
        if attack_id is None:
            return
        key = (rec.stream, vid)
        if self._radar_last_tick.get(key) == self._tick:
            return
        self._radar_last_tick[key] = self._tick
        kind = "radar.echo" if rec.stream.endswith("echo") else "radar.track"
        self._event(
            kind,
            f"{kind} {payload.get('range_m')} m @ {vid}",
            data={
                "sensor_id": payload.get("sensor_id"),
                "entity": entity,
                "range_m": payload.get("range_m"),
                "radial_vel_mps": payload.get("radial_vel_mps"),
                "frame_seq": payload.get("frame_seq"),
                "source_stream": rec.stream,
            },
            attack_id=attack_id, severity="effect", t=self.sim.t,
        )

    def _on_cpm_rx_event(self, rec, p: dict, t: float) -> None:
        """按 UE 的 CPM 接收降级：每个 receiver 每秒最多一条事件。"""
        if not (p.get("degraded") or p.get("lost")):
            return
        vid = str(p.get("receiver") or rec.entity.split(":")[-1])
        last = self._cpm_rx_seen.get(vid, -1e9)
        if t - last < 0.5:
            return
        self._cpm_rx_seen[vid] = t
        self._event(
            "v2x.cpm.degraded",
            f"CPM 接收降级 @ {vid} (5QI {p.get('5qi')}, lost={bool(p.get('lost'))})",
            data={"receiver": vid, "5qi": p.get("5qi"),
                  "lost": bool(p.get("lost")),
                  "loss_p": p.get("loss_p"),
                  "delay_ms": p.get("delay_ms"),
                  "sender": p.get("sender")},
            target_id=f"veh:{vid}",
            attack_id=self._attack_for_vehicle(vid),
            severity="effect", t=t,
        )

    # ------------------------------------------------------------------
    # CPM 摘要（v2x:cpm）
    def _cpm_ghost_ids(self, sender: str) -> set[int]:
        """CPM 摘要不含 entity，只能按 object_id 回查传感器目标列表里的幽灵。"""
        if self.sim.sensing is None:
            return set()
        sensor_objects = self.sim.sensing.last_objects.get(sender) or []
        return {
            o.get("object_id") for o in sensor_objects
            if str(o.get("entity", "")).startswith("ghost:")
        }

    def _cpm_ghost_count(self, sender: str, objects: list) -> int:
        ghost_ids = self._cpm_ghost_ids(sender)
        if not ghost_ids:
            return 0
        return sum(1 for o in objects if o.get("object_id") in ghost_ids)

    def _attack_for_cpm(self, sender: str, ghost_count: int) -> str | None:
        """攻击者 CPM 用 ATK-* 标记；RSU 带幽灵时按 rsu_id 反查活动攻击。"""
        attack_id = self._attack_for_marker(sender)
        if attack_id is not None or not ghost_count:
            return attack_id
        for inst in self.sim.scheduler.instances:
            if getattr(inst, "finished", False):
                continue
            if getattr(inst, "rsu_id", None) == sender:
                return inst.id
        return None

    def _on_cpm(self, rec) -> None:
        """每个 sender 只保留最新一条 CPM 摘要（不逐条进事件环）。"""
        payload = rec.payload or {}
        sender = str(payload.get("sender") or payload.get("sender_pseudo")
                     or rec.source or "unknown")
        objects = payload.get("objects") or []
        total = int(payload.get("object_count") or len(objects))
        carried = len(objects)
        ghost_ids = self._cpm_ghost_ids(sender)
        ghosts = sum(1 for o in objects if o.get("object_id") in ghost_ids)
        forged = bool(payload.get("forged"))
        degraded = bool(payload.get("degraded"))
        lost = bool(payload.get("lost"))
        flags = [name for name, on in (("FORGED", forged), ("DEGRADED", degraded),
                                       ("LOST", lost)) if on]
        attack_id = self._attack_for_cpm(sender, ghosts)
        self._cpm[sender] = {
            "sender": sender,
            "object_count": total,
            "carried": carried,
            "truncated": total > carried,
            "ghost_in_cpm": ghosts,
            "ghosts_sensor": len(ghost_ids),
            "attack": attack_id.rsplit("-", 1)[-1] if attack_id else "",
            "flags": ",".join(flags),
            "forged": forged,
            "degraded": degraded,
            "lost": lost,
            "delay_ms": payload.get("delay_ms"),
            "cbr": payload.get("cbr"),
            "t": round(float(self.sim.t), 2),
            "attack_id": attack_id,
        }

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
    def begin_step(self, mode: str) -> None:
        with self.lock:
            self._step_mode = mode
            self._step_from_seq = self.seq
            self._step_from_t = self.sim.t
            self._step_from_tick = self.sim.tick
            self._step_before = copy.deepcopy(self.frames)
            self._step_started = _now()
            self._pause_reason = None

    def after_scheduler(self, ctx) -> None:
        """攻击启动之后、各层之前：先登记攻击/受害车，保证事件顺序。"""
        if not self.enabled:
            return
        with self.lock:
            self._t = ctx.t
            self._tick = ctx.tick
            self._update_attacks()
        self._handle_checkpoint("after_scheduler", ctx, allow_max=False)

    def after_layer(self, name: str, ctx) -> None:
        """层边界：刷新 provider；A5 的 S1/S2/S3 可在这里暂停。"""
        if not self.enabled:
            return
        with self.lock:
            self._layer = name
            if name in ("core", "platform"):
                self._update_providers(ctx)
        boundary = f"after_layer:{name}"
        while self._handle_checkpoint(boundary, ctx, allow_max=False):
            # 同一层边界可能有多个检查点（A5 的 S1/S2 都在 core 后）。
            # 每次 step 只放行一个 StageFrame，再回到本层边界继续求值。
            pass

    def after_tick(self, ctx) -> None:
        if not self.enabled:
            return
        with self.lock:
            self._t = self.sim.t
            self._tick = ctx.tick
            self._update_attacks()
            self._collect_live_evidence()
            self._update_sensors()
            self._update_vehicles(ctx)
            self._update_uavs(ctx)
            self._update_lowalt_targets(ctx)
            self._update_pc5(ctx)
            self._update_v2x()
            self._update_detector()
            self._update_scene()
            self._update_providers(ctx)
        self._handle_checkpoint("after_tick", ctx, allow_max=True)

    # ------------------------------------------------------------------
    def _activate_profile(self, inst) -> None:
        self._profile = profile_for(getattr(inst, "atype", None))
        self._profile_attack_id = getattr(inst, "id", None)
        self._profile_start_t = float(getattr(inst, "t0", self.sim.t) or self.sim.t)

    def _reset_attack_state(self) -> None:
        self._stage_done.clear()
        self._evidence.clear()
        self._evidence_floor = self.seq
        self._ghost_seen.clear()
        self._cbr_rise_reported = False
        # 注意：_commanded/_affected/_speed_drop/_drop_reported/_last_cmd 是“本次运行内
        # 按车累计”的遥测。不能在这里清空，否则第二起攻击开始后，第一辆受害车的
        # state 卡片会突然变成 ttc=null / speed_drop=0，看起来像“状态丢了”。
        self._radar_last_tick.clear()
        # 攻击 start() 内同步发出的记录（如 U4 克隆证书）发生在
        # trace 激活 profile 之前；回扫最近事件，避免丢掉 S1/S2 证据。
        self._live_scan_seq = max(0, self.seq - 200)
        pc5 = self.frames.get("net:pc5")
        if pc5:
            vals = pc5.get("values") or {}
            self._cbr_base = vals.get("cbr")
            self._offered_base = vals.get("offered")

    def _update_attacks(self) -> None:
        for inst in list(self.sim.scheduler.instances):
            aid = inst.id
            snap = inst.snapshot()
            new = aid not in self._attacks
            ended = bool(snap.get("finished"))
            info = {
                "id": aid, "type": snap.get("type"), "label": snap.get("label"),
                "kind": snap.get("kind"), "t0": snap.get("t0"),
                "t1": snap.get("t1"), "started": snap.get("started"),
                "finished": ended, "amplitude": snap.get("amplitude"),
                "target": snap.get("target"),
                "params": snap.get("params") or {},
                "rsu": getattr(inst, "rsu_id", None),
                "victim": self._victim_of(inst),
                "ghost_count": len(getattr(inst, "ghosts", []) or []),
                "extra_load": getattr(inst, "extra_load", None),
            }
            old = self._attacks.get(aid)
            was_started = bool(old.get("started")) if old else False
            if new:
                self._attacks[aid] = dict(info, started=bool(snap.get("started")),
                                          finished=ended)
                self._add_attack_targets(inst)
                if snap.get("started"):
                    self._activate_profile(inst)
                    self._reset_attack_state()
                if snap.get("started"):
                    self._event(
                        "attack.start",
                        f"{info['type']} {aid} · rsu={info['rsu'] or '-'} victim={info['victim'] or '-'}",
                        data=info, attack_id=aid, target_id=f"atk:{aid}",
                        severity="attack",
                    )
            elif old:
                self._attacks[aid].update(info)
                if old["finished"] != ended:
                    self._attacks[aid]["finished"] = ended
                if ended:
                    self._event("attack.end", f"{info['type']} {aid} 结束",
                                data=info, attack_id=aid, target_id=f"atk:{aid}",
                                severity="attack")
            if old is not None and not was_started and snap.get("started"):
                self._activate_profile(inst)
                self._reset_attack_state()
                self._attacks[aid]["started"] = True
                self._add_attack_targets(inst)
                self._event(
                    "attack.start",
                    f"{info['type']} {aid} · rsu={info['rsu'] or '-'} victim={info['victim'] or '-'}",
                    data=info, attack_id=aid, target_id=f"atk:{aid}",
                    severity="attack",
                )
            self._frame(f"atk:{aid}", info,
                        summary=f"{info['type']} · {'结束' if ended else ('进行' if info['started'] else '等待')}")
            if info["victim"]:
                self._ensure_state_target(info["victim"])

    def _update_sensors(self) -> None:
        if self.sim.sensing is None:
            return
        for sensor in self.sim.scene.sensors:
            tid = f"sensor:{sensor.id}.objects"
            ft = self.sim.sensing.last_frame_t.get(sensor.id)
            if ft is None:
                continue
            if abs(float(ft) - self._last_sensor_t.get(sensor.id, -1.0)) < 1e-9:
                continue
            self._last_sensor_t[sensor.id] = float(ft)
            objs = self.sim.sensing.last_objects.get(sensor.id, []) or []
            rows = [{
                "object_id": o.get("object_id"),
                "cls": o.get("cls"),
                "x": o.get("x"),
                "y": o.get("y"),
                "vx": o.get("vx"),
                "vy": o.get("vy"),
                "entity": o.get("entity"),
                "ghost": str(o.get("entity", "")).startswith("ghost:"),
            } for o in objs]
            rows.sort(key=lambda r: (str(r.get("entity", "")), r.get("object_id") or 0))
            prev = self._prev_rows.get(tid, [])
            delta = _diff_rows(prev, rows, "object_id")
            ghost_count = sum(1 for r in rows if r["ghost"])
            self._prev_rows[tid] = rows
            self._frame(tid, {"rows": rows[:80], "object_count": len(rows),
                              "ghost_count": ghost_count, "frame_t": round(float(ft), 3)},
                        summary=f"{len(rows)} objects / {ghost_count} ghosts",
                        delta=delta,
                        t=float(ft))
            added_ghosts = [r for r in rows if r["ghost"] and
                            str(r["object_id"]) in {str(x) for x in delta["added"]}]
            if added_ghosts and tid not in self._ghost_seen:
                self._ghost_seen.add(tid)
                self._event(
                    "ghost.added",
                    f"{sensor.id} +{len(added_ghosts)} ghost target(s)",
                    data={"sensor": sensor.id, "ghosts": [
                        {"object_id": r["object_id"], "cls": r["cls"],
                         "x": r["x"], "y": r["y"]} for r in added_ghosts]},
                    target_id=tid, attack_id=self._attack_for_entity(f"rsu:{sensor.id}"),
                    severity="attack",
                )


    def _update_uavs(self, ctx) -> None:
        uavs = ctx.uavs or {}
        if not uavs:
            return
        rows = []
        for u in uavs.values():
            flags = list(self.sim.flags.get(u.uav_id, []))
            rows.append({
                "id": u.uav_id, "phase": u.phase,
                "x": round(float(u.x), 1), "y": round(float(u.y), 1),
                "z": round(float(u.z), 1),
                "battery_pct": round(float(u.battery_pct), 1),
                "link": u.link_state, "rid": u.rid_state,
                "flags": ",".join(flags), "affected": bool(flags),
            })
        rows.sort(key=lambda r: (not r["affected"], r["id"]))
        prev = self._prev_rows.get("uav:fleet", [])
        delta = _diff_rows(prev, rows, "id")
        self._prev_rows["uav:fleet"] = rows
        self._frame("uav:fleet", {"rows": rows[:40], "total": len(rows),
                                  "affected": sum(1 for r in rows if r["affected"])},
                    summary=f"{len(rows)} UAVs · {sum(1 for r in rows if r['affected'])} affected",
                    delta=delta)

    def _update_lowalt_targets(self, ctx) -> None:
        if self.sim.scene.profile not in ("lowalt", "mixed"):
            return
        uavs = ctx.uavs or {}
        if not uavs:
            return
        uav_layer = getattr(self.sim, "uav", None)
        nav = getattr(self.sim, "uav_nav", None)
        utm = getattr(self.sim, "utm", None)
        logi = getattr(self.sim, "logistics", None)

        for uid, u in sorted(uavs.items()):
            if self._t - self._last_uav_frame_t.get(uid, -1e9) < 0.1:
                continue
            self._last_uav_frame_t[uid] = self._t
            tel = (uav_layer.last_telemetry.get(uid, {})
                   if uav_layer is not None else {})
            mission = (uav_layer.last_mission.get(uid, {})
                       if uav_layer is not None else {})
            rt = ctx.airspace.runtime(uid) if ctx.airspace is not None else None
            plans = utm.plans_for(uid) if utm is not None else []
            plan = plans[0] if plans else {}
            order = None
            if logi is not None:
                order = next((o for o in logi.orders.values()
                              if o.get("uav_id") == uid), None)
            active = nav.active.get(uid) if nav is not None else None
            values = {
                "id": uid,
                "phase": u.phase,
                "x": round(float(u.x), 2), "y": round(float(u.y), 2),
                "z": round(float(u.z), 2),
                "speed": round(float(u.speed_mps), 2),
                "battery_pct": round(float(u.battery_pct), 1),
                "link": u.link_state, "rid": u.rid_state,
                "mission_id": u.mission_id,
                "waypoint_idx": int(rt.target_idx) if rt is not None else None,
                "deviation_m": (round(float(mission.get("deviation_m")), 2)
                                if mission.get("deviation_m") is not None else None),
                "plan_id": plan.get("plan_id"),
                "plan_revision": plan.get("revision"),
                "order_status": (order or {}).get("status"),
                "flags": ",".join(self.sim.flags.get(uid, [])),
                "active_c2": ({"cmd": active.cmd, "seq": active.seq,
                               "issued_by": active.issued_by}
                              if active is not None else None),
            }
            tid = f"uav:{uid}.state"
            prev = self._prev_struct.get(tid)
            delta = _diff_struct(prev, values)
            self._prev_struct[tid] = values
            self._frame(tid, values,
                        summary=(f"{values['phase']} · {values['z']:.0f} m · "
                                 f"{values['speed']:.1f} m/s"),
                        delta=delta)
            self._frame(f"uav:{uid}.c2",
                        {"rows": list(self._uav_cmds.get(uid, []))},
                        summary=f"{len(self._uav_cmds.get(uid, []))} 条上行指令")

        lsa = getattr(self.sim, "lowalt_sensing", None)
        if lsa is not None:
            for i, sensor in enumerate(self.sim.scene.sensors):
                if sensor.kind != "isac":
                    continue
                if self._t - self._last_isac_t.get(sensor.id, -1e9) < 1.0:
                    continue
                self._last_isac_t[sensor.id] = self._t
                rows = []
                for (sid, entity), tr in lsa.tracks.tracks.items():
                    if sid != sensor.id:
                        continue
                    rows.append({
                        "track_id": tr.track_id, "entity": entity,
                        "state": tr.state, "identity": tr.identity_state,
                        "x": round(tr.x, 1), "y": round(tr.y, 1),
                        "z": round(tr.z, 1), "quality": round(tr.quality, 2),
                        "hits": tr.hits, "last_t": round(tr.last_t, 2),
                    })
                rows.sort(key=lambda r: str(r["track_id"]))
                tid = f"isac:{sensor.id}.tracks"
                prev = self._prev_rows.get(tid, [])
                delta = _diff_rows(prev, rows, "track_id")
                self._prev_rows[tid] = rows
                self._frame(tid, {"rows": rows[:40], "total": len(rows)},
                            summary=f"{len(rows)} tracks", delta=delta)

        if utm is not None and self._t - self._last_utm_t >= 0.5:
            self._last_utm_t = self._t
            plans = list(utm.plans.values())
            active = [p for p in plans if p.get("revision")]
            self._frame("utm:plan", {
                "count": len(plans), "revised": len(active),
                "plans": plans[-8:],
            }, summary=f"{len(plans)} plans · {len(active)} revised")
        if logi is not None and self._t - self._last_logi_t >= 0.5:
            self._last_logi_t = self._t
            orders = list(logi.orders.values())
            self._frame("logi:order", {
                "count": len(orders), "orders": orders[-8:],
            }, summary=f"{len(orders)} orders")
        if self._t - self._last_state_table_t >= 0.5:
            self._last_state_table_t = self._t
            rows = []
            for entity, snap in sorted(self._state_snaps.items()):
                device = snap.get("device") or {}
                network = snap.get("network") or {}
                task = snap.get("task") or {}
                rows.append({
                    "entity": entity,
                    "t": round(float(snap.get("_t", self._t)), 2),
                    "seq": snap.get("seq"),
                    "phase": device.get("phase"),
                    "cell_id": network.get("cell_id"),
                    "rsrp_dbm": network.get("rsrp_dbm"),
                    "sinr_db": network.get("sinr_db"),
                    "deviation_m": task.get("deviation_m"),
                    "source_count": (snap.get("quality") or {}).get("source_count"),
                })
            self._frame("state:snapshots", {"rows": rows[-80:], "total": len(rows)},
                        summary=f"{len(rows)} entities")

        chain = getattr(self.sim, "chain_layer", None)
        if chain is not None and self._t - self._last_chain_t >= 0.5:
            self._last_chain_t = self._t
            chains = chain.snapshot().get("chains", [])
            self._frame("chain:events", {
                "alerts": [{"t": self._t, "rule": c.get("template"),
                            "entity": c.get("chain_id")} for c in chains[-8:]],
                "count": len(chains),
            }, summary=f"{len(chains)} open chains")
        if self._t - self._last_def_t >= 0.5:
            self._last_def_t = self._t
            actions = [e for e in self.events if e["kind"] == "defense.action"][-8:]
            self._frame("def:actions", {
                "alerts": [{"t": e["t"],
                            "rule": (e.get("data") or {}).get("action"),
                            "entity": (e.get("data") or {}).get("target")}
                           for e in actions],
            }, summary=f"{len(actions)} actions")

    def _update_vehicles(self, ctx) -> None:
        vehicles = ctx.vehicles or {}
        rows = []
        for v in vehicles.values():
            hist = self._speed_hist.setdefault(v.vid, deque(maxlen=40))
            hist.append((self._t, float(v.speed)))
            while hist and self._t - hist[0][0] > 0.5:
                hist.popleft()
            drop = float(hist[0][1]) - float(v.speed) if hist else 0.0
            if drop > self._speed_drop.get(v.vid, 0.0):
                self._speed_drop[v.vid] = drop
            flags = list(self.sim.flags.get(v.vid, []))
            last_cmd_t = (self._last_cmd.get(v.vid) or {}).get("t")
            recent = last_cmd_t is not None and (self._t - float(last_cmd_t)) <= AFFECTED_WINDOW_S
            # “受影响”= 当前仍处于影响窗口（有攻击 flag，或最近 5 s 内被下过制动指令）。
            # 再叠加“本轮有攻击在跑”：否则攻击结束后，正常交通的 ADAS 制动也会被误标成受影响，
            # 表现为计数只增不减。累计口径单独保存在 _affected 里，供状态卡片与攻击归因使用。
            attacking = any(not i.finished for i in self.sim.scheduler.instances)
            affected = bool(flags) or (attacking and recent)
            if affected:
                self._affected.add(v.vid)
            rows.append({
                "id": v.vid, "cls": v.cls, "speed": round(float(v.speed), 2),
                "x": round(float(v.x), 1), "y": round(float(v.y), 1),
                "flags": ",".join(flags), "affected": affected,
            })
            if drop >= 0.5 and v.vid in self._commanded and v.vid not in self._drop_reported:
                self._drop_reported.add(v.vid)
                # drop 是 0.5 s 滑窗的“首次越线”值（0.5–0.8），不是本次制动总降幅；
                # 把指令减速度一起带上，避免把 -0.6 误读成“只减了 0.6 m/s”。
                cmd = self._last_cmd.get(v.vid) or {}
                self._event(
                    "vehicle.speed_drop",
                    f"{v.vid} speed -{drop:.2f} m/s · cmd {cmd.get('decel')} m/s²",
                    data={"id": v.vid, "drop": round(drop, 3),
                          "speed": round(float(v.speed), 3),
                          "decel": cmd.get("decel"), "ttc": cmd.get("ttc")},
                    target_id=f"veh:{v.vid}.state",
                    attack_id=self._attack_for_vehicle(v.vid),
                    severity="effect",
                )
        rows.sort(key=lambda r: (not r["affected"], r["id"]))
        changed = set(r["id"] for r in rows if r["affected"]) != set(
            r["id"] for r in self._prev_rows.get("veh:fleet", []) if r.get("affected"))
        if self._t - self._last_fleet_t >= 0.1 or changed:
            self._last_fleet_t = self._t
            prev = self._prev_rows.get("veh:fleet", [])
            delta = _diff_rows(prev, rows, "id")
            self._prev_rows["veh:fleet"] = rows
            self._frame("veh:fleet", {"rows": rows[:40], "total": len(rows),
                                      "affected": sum(1 for r in rows if r["affected"]),
                                      "truncated": len(rows) > 40},
                        summary=f"{len(rows)} vehicles · {sum(1 for r in rows if r['affected'])} affected",
                        delta=delta)

        # 每辆受影响的车各自一张 state 卡片；不再只跟第一个 victim。
        for victim in sorted(self._state_ids):
            v = vehicles.get(victim)
            if v is None:
                continue
            if self._t - self._last_state_t.get(victim, -1.0) < 0.1:
                continue
            self._last_state_t[victim] = self._t
            cmd = self._last_cmd.get(victim)
            values = {
                "id": victim, "speed": round(float(v.speed), 3),
                "x": round(float(v.x), 2), "y": round(float(v.y), 2),
                "heading": round(float(v.heading_deg), 1),
                "flags": self.sim.flags.get(victim, []),
                "affected": bool(self.sim.flags.get(victim)) or (
                    (cmd or {}).get("t") is not None
                    and self._t - float(cmd["t"]) <= AFFECTED_WINDOW_S),
                "affected_ever": victim in self._affected,
                "ttc": (cmd or {}).get("ttc"),
                "last_command": cmd,
                "speed_drop": round(self._speed_drop.get(victim, 0.0), 3),
            }
            prev = self._prev_struct.get(f"veh:{victim}.state")
            delta = _diff_struct(prev, values)
            self._prev_struct[f"veh:{victim}.state"] = values
            self._frame(f"veh:{victim}.state", values,
                        summary=f"{values['speed']:.2f} m/s", delta=delta)

    def _update_pc5(self, ctx) -> None:
        v = self.sim.v2x
        if v is None:
            return
        v2x = (ctx.extras.get("layers") or {}).get("v2x")
        extra = float(getattr(v2x, "extra_load", 0.0) or 0.0)
        values = {
            "cbr": round(float(v.cbr), 3), "offered": round(float(v.offered), 1),
            "per": round(float(v.per), 4), "delay_ms": round(float(v.delay_ms), 2),
            "dcc": round(float(v.dcc_factor), 2),
            "jam": round(float(ctx.extras.get("link_jam", 0.0) or 0.0), 3),
            "extra_load": round(extra, 1),
        }
        if self._cbr_base is None:
            self._cbr_base = values["cbr"]
            self._offered_base = values["offered"]
            values["cbr_base"] = self._cbr_base
            values["offered_base"] = self._offered_base
        else:
            values["cbr_base"] = self._cbr_base
            values["offered_base"] = self._offered_base
        if self._t - self._last_pc5_t >= 0.1:
            self._last_pc5_t = self._t
            prev = self._prev_struct.get("net:pc5")
            delta = _diff_struct(prev, values)
            self._prev_struct["net:pc5"] = values
            self._frame("net:pc5", values,
                        summary=f"CBR {values['cbr']:.3f} · offered {values['offered']:.0f}",
                        delta=delta)
            if not self._cbr_rise_reported and (
                    values["cbr"] - (prev or {}).get("cbr", values["cbr"]) > 0.1 or
                    values["offered"] - (prev or {}).get("offered", values["offered"]) > 100):
                self._cbr_rise_reported = True
                self._event("pc5.rise", "PC5 offered/CBR 上升",
                            data={"cbr": values["cbr"], "offered": values["offered"],
                                  "extra_load": extra},
                            target_id="net:pc5", severity="effect")

    def _update_v2x(self) -> None:
        """把每 sender 的最新 CPM 摘要投影成 v2x:cpm 表（10 Hz 节流）。"""
        if not self._cpm or self._t - self._last_cpm_t < 0.1 - 1e-9:
            return
        self._last_cpm_t = self._t
        rows = [dict(r) for r in sorted(self._cpm.values(),
                                        key=lambda r: str(r.get("sender")))]
        prev = self._prev_rows.get("v2x:cpm", [])
        delta = _diff_rows(prev, rows, "sender")
        self._prev_rows["v2x:cpm"] = rows
        ghosts = sum(int(r.get("ghost_in_cpm") or 0) for r in rows)
        ghosts_sensor = sum(int(r.get("ghosts_sensor") or 0) for r in rows)
        trunc = sum(1 for r in rows if r.get("truncated"))
        forged = sum(1 for r in rows if r.get("forged") or r.get("degraded"))
        summary = f"{len(rows)} senders · {ghosts} ghost in CPM"
        if ghosts_sensor > ghosts:
            summary += f"（传感器侧 {ghosts_sensor}）"
        if trunc:
            summary += f" · {trunc} trunc"
        if forged:
            summary += f" · {forged} forged"
        self._frame(
            "v2x:cpm",
            {"rows": rows[:20], "total": len(rows), "ghosts": ghosts,
             "ghosts_sensor": ghosts_sensor, "truncated": trunc, "forged": forged},
            summary=summary, delta=delta,
        )

    def _update_detector(self) -> None:
        det = self.sim.detector
        if det is None:
            return
        alerts = getattr(det, "alerts", []) or []
        if len(alerts) <= self._alerts_seen:
            return
        new = alerts[self._alerts_seen:]
        self._alerts_seen = len(alerts)
        for a in new:
            d = a.to_dict() if hasattr(a, "to_dict") else dict(a)
            self._event("alert", f"{d.get('rule')} @ {d.get('entity')}",
                        data=d, target_id="det:alerts",
                        attack_id=self._attack_for_entity(str(d.get("entity", ""))),
                        severity="alert", t=float(d.get("t", self._t)))
        vals = [a.to_dict() if hasattr(a, "to_dict") else dict(a) for a in alerts[-30:]]
        self._frame("det:alerts", {"alerts": vals, "total": len(alerts)},
                    summary=f"{len(alerts)} alerts")

    def _update_scene(self) -> None:
        if self._t - self._last_scene_t < 0.1:
            return
        self._last_scene_t = self._t
        values = {
            "t": round(self._t, 3), "tick": self._tick,
            "state": self.sim.state,
            "vehicles": len(self.sim.sumo.vehicles()) if self.sim.sumo is not None else 0,
            "uavs": len(self.sim.airspace.uavs()) if self.sim.airspace is not None else 0,
            "attacks": len(self.sim.scheduler.instances),
            "active_attacks": len([i for i in self.sim.scheduler.instances
                                   if i.started and not i.finished]),
            "alerts": (len(self.sim.detector.alerts) if self.sim.detector else 0),
        }
        self._frame("scene:summary", values,
                    summary=(f"{values['vehicles']} veh · {values['uavs']} uav · t={values['t']:.2f}"))

    # ------------------------------------------------------------------
    # stepping
    def _collect_live_evidence(self) -> None:
        """实时模式下的阶段匹配：只扫新增事件，单步模式仍用 _collect_evidence。"""
        profile = self._profile
        if profile is None or len(self._evidence) >= len(profile.stages):
            return
        for ev in list(self.events):
            seq = int(ev.get("seq", 0))
            if seq <= self._live_scan_seq:
                continue
            self._live_scan_seq = seq
            if (seq <= self._evidence_floor
                    and float(ev.get("t", 0.0)) < self._profile_start_t - 1e-9):
                continue
            event_attack = ev.get("attack_id")
            if (event_attack and self._profile_attack_id
                    and event_attack != self._profile_attack_id):
                continue
            for stage in profile.stages:
                if stage.id in self._evidence:
                    continue
                if stage.matches(ev):
                    self._evidence[stage.id] = ev
                    break

    def _collect_evidence(self) -> None:
        """把“已经发生过”的关键事件按当前 profile 的阶段归档。"""
        profile = self._profile
        if profile is None:
            return
        for ev in self.events:
            if (ev.get("seq", 0) <= self._evidence_floor
                    and float(ev.get("t", 0.0)) < self._profile_start_t - 1e-9):
                continue
            # 多攻击并存时，只把当前 profile 的攻击事件归到本 profile；
            # core/app 事件的 attack_id 可能为空，仍允许匹配。
            event_attack = ev.get("attack_id")
            if (event_attack and self._profile_attack_id
                    and event_attack != self._profile_attack_id):
                continue
            for stage in profile.stages:
                if stage.id in self._evidence:
                    continue
                if stage.matches(ev):
                    self._evidence[stage.id] = ev
                    break

    def _maybe_finish_step(self, ctx, boundary: str,
                           allow_max: bool = True) -> str | None:
        """在指定边界求值；命中时生成 StepFrame 并返回 stage id。"""
        self._collect_evidence()
        profile = self._profile
        if profile is None:
            return None
        reason = None
        title = None
        narrative = None
        attack_id = None
        evidence = None
        for stage in profile.stages:
            if stage.id in self._stage_done:
                continue
            if stage.pause_at != boundary:
                continue
            ev = self._evidence.get(stage.id)
            if ev is None:
                continue
            if stage.wait_for:
                missing = [x for x in stage.wait_for if x not in self._stage_done]
                if missing:
                    ref = self._evidence.get(stage.wait_ref or "")
                    # 参考阶段尚未出现时必须等待，不能用 None 绕过顺序约束。
                    if ref is None:
                        continue
                    if self._t - float(ref.get("t", 0.0)) < stage.wait_s:
                        continue
            reason = stage.id
            title = stage.title
            evidence = ev
            attack_id = ev.get("attack_id") or self._profile_attack_id
            narrative = ev.get("summary")
            break
        if reason is None:
            if allow_max and ctx.t - self._step_from_t >= 2.0:
                reason, title = "MAX", "继续推进"
                narrative = "本段没有命中新的检查点，已推进 2 s"
            else:
                return None
        if reason != "MAX":
            self._stage_done.add(reason)
        events = [e for e in self.events if e["seq"] > self._step_from_seq]
        if evidence and evidence["seq"] <= self._step_from_seq:
            events = [evidence] + events
        seen = set()
        uniq = []
        for e in events:
            if e["seq"] in seen:
                continue
            seen.add(e["seq"])
            uniq.append(e)
        uniq.sort(key=lambda e: e["seq"])
        self._step_index += 1
        after = copy.deepcopy(self.frames)
        prefix = attack_id or profile.id
        step = {
            "schema": "isacsim.step/1",
            "step_id": f"{prefix}:{reason}:{self._step_index}",
            "index": self._step_index,
            "title": title,
            "reason": reason,
            "from": {"seq": self._step_from_seq, "tick": self._step_from_tick,
                     "t": round(self._step_from_t, 3)},
            "to": {"seq": self.seq, "tick": self._tick, "t": round(self._t, 3)},
            "attack_id": attack_id,
            "profile_id": profile.id,
            "stage_id": reason,
            "narrative": narrative,
            "before": self._step_before,
            "after": after,
            "events": uniq[-80:],
            "alerts": [e for e in uniq if e["kind"] == "alert"],
        }
        self.steps.append(step)
        self.last_step = step
        self._step_mode = None
        self._pause_reason = f"checkpoint:{reason}"
        return reason

    def _handle_checkpoint(self, boundary: str, ctx,
                           *, allow_max: bool = True) -> bool:
        if self._step_mode != "checkpoint":
            return False
        with self.lock:
            reason = self._maybe_finish_step(ctx, boundary, allow_max)
            pause_reason = self._pause_reason
        if reason is None:
            return False
        if boundary == "after_tick":
            self.sim.pause(pause_reason)
        else:
            # 在层边界真正停住仿真线程；resume/step/stop 负责唤醒。
            self.sim.pause_at(pause_reason)
        return True

    # ------------------------------------------------------------------
    # read API
    # ------------------------------------------------------------------
    # 攻击阶段指示栏
    def _stage_bar(self) -> dict | None:
        profile = self._profile
        aid = self._profile_attack_id
        info = self._attacks.get(aid) if aid else None
        if profile is None or not aid:
            # 已注入但还没开始的剧本（延迟启动）：用 scheduler 里的实例占位
            for inst in list(self.sim.scheduler.instances):
                if getattr(inst, "started", False) or getattr(inst, "finished", False):
                    continue
                p = profile_for(getattr(inst, "atype", None))
                if not p.stages:
                    continue
                snap = inst.snapshot()
                spec = getattr(inst, "spec", None)
                planned = getattr(spec, "start", None)
                profile, aid = p, getattr(inst, "id", None)
                # 未启动时 t0 还是 0，不能拿来算相对时间；有显式 start 就用计划值。
                info = {"id": aid, "type": snap.get("type"),
                        "label": snap.get("label"),
                        "t0": planned, "t1": None,
                        "started": False, "finished": False}
                break
        if profile is None or not profile.stages or not aid:
            return None

        info = info or {}
        t0 = info.get("t0")
        t1 = info.get("t1")
        now = float(self.sim.t)
        stages = list(profile.stages)
        matched = [st.id for st in stages if st.id in self._evidence]
        matched_set = set(matched)
        frontier = next((i for i, st in enumerate(stages)
                         if st.id not in matched_set), None)
        finished = bool(info.get("finished")) or "END" in matched_set
        if finished:
            state = "finished"
        elif info.get("started"):
            state = "active"
        else:
            state = "waiting"

        def rel(t):
            if t is None or t0 is None:
                return None
            return round(float(t) - float(t0), 3)

        items = []
        for idx, st in enumerate(stages):
            ev = self._evidence.get(st.id)
            # 证据可能乱序到达（A2 的 PC5/减速早于注入制动），
            # 因此“已匹配即 done”，未匹配的：
            #   已结束 → skipped；profile 顺序上下一个待匹配 → active；其余 pending。
            if st.id in matched_set:
                status = "done"
            elif finished:
                status = "skipped"
            elif frontier == idx and st.id != "END" and state == "active":
                status = "active"
            else:
                status = "pending"
            t_exit = None
            if ev is not None:
                for nxt in stages[idx + 1:]:
                    if nxt.id in matched_set:
                        nt = rel((self._evidence[nxt.id] or {}).get("t"))
                        if nt is not None and rel(ev.get("t")) is not None \
                                and nt > rel(ev.get("t")) + 1e-6:
                            t_exit = nt
                        break
            evidence = None
            if ev is not None:
                data = ev.get("data") or {}
                evidence = {
                    "kind": ev.get("kind"),
                    "summary": ev.get("summary"),
                    "target_id": ev.get("target_id"),
                    "attack_id": ev.get("attack_id"),
                    "severity": ev.get("severity"),
                    "t": round(float(ev.get("t", now)), 3),
                    # 完整 stage 证据：保留该事件的关键字段（不含大数组）。
                    "data": {k: v for k, v in data.items()
                             if k not in ("nodes", "stages")},
                }
            items.append({
                "id": st.id, "title": st.title, "status": status,
                "t_enter": rel((ev or {}).get("t")),
                "t_exit": t_exit,
                "evidence": evidence,
            })

        others = []
        for inst in list(self.sim.scheduler.instances):
            if getattr(inst, "id", None) == aid or getattr(inst, "finished", False):
                continue
            if getattr(inst, "started", False):
                others.append({"id": inst.id, "type": getattr(inst, "atype", None)})

        return {
            "attack_id": aid,
            "type": info.get("type"),
            "label": info.get("label"),
            "t0": t0, "t1": t1, "now": round(now, 3),
            "state": state,
            "current": (stages[frontier].id
                        if frontier is not None and not finished
                        and stages[frontier].id != "END"
                        else (matched[-1] if matched else None)),
            "stages": items,
            "others": others,
        }

    @staticmethod
    def _step_public(step: dict | None) -> dict | None:
        if not step:
            return None
        out = {k: v for k, v in step.items()
               if k not in ("before", "after", "events", "alerts")}
        out["event_count"] = len(step.get("events", []))
        out["alert_count"] = len(step.get("alerts", []))
        return out

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            targets = sorted(self.targets.values(), key=lambda t: (t["order"], t["id"]))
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
            return copy.deepcopy(sorted(self.targets.values(),
                                        key=lambda t: (t["order"], t["id"])))
