"""trace 投影共享常量与工具（从 service.py 拆出，docs/17 §U10）。"""
from __future__ import annotations

import time
from typing import Any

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
