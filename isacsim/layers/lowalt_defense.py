"""低空分层协同防御：把告警/链转成合法 C2/平台动作。

原则：
- 不直接改 AirspaceBackend 真值；RTL/HOLD 通过 ``lowalt.c2_inbox`` 走设备侧校验；
- 身份类动作走平台隔离/撤权（P0 只发 defense.action 证据，不实现真实吊销）；
- 每个动作带响应时延、附带损伤、恢复方式。
"""
from __future__ import annotations

from typing import Any

from ..config import SceneCfg
from .defense import emit_defense


class LowAltDefenseLayer:
    def __init__(self, scene: SceneCfg) -> None:
        self.scene = scene
        self.enabled = scene.defense.enabled
        self._last: dict[tuple[str, str], float] = {}
        self._seq = 0

    def tick(self, ctx) -> None:
        if not self.enabled:
            return
        detector = getattr(ctx, "detector", None)
        if detector is None:
            return
        alerts = getattr(detector, "alerts", [])
        # 只看最近 2 s 的新告警；P0 不做持久队列。
        recent = [a for a in alerts if 0.0 <= ctx.t - float(a.t) <= 2.0]
        for a in recent[-20:]:
            rule = str(getattr(a, "rule", ""))
            entity = str(getattr(a, "entity", ""))
            if not entity.startswith("uav:"):
                continue
            uid = entity.split(":")[-1]
            key = (rule, uid)
            if ctx.t - self._last.get(key, -1e9) < 5.0:
                continue
            action = self._action_for(rule)
            if action is None:
                continue
            self._last[key] = ctx.t
            latency = max(0.0, (ctx.t - float(a.t)) * 1000.0)
            collateral = {"uavs": 0, "missions": 1 if action["action"] in ("rtl", "hold") else 0}
            emit_defense(
                ctx, layer=action["layer"], action=action["action"],
                target=f"uav:{uid}",
                result="applied",
                params={"rule": rule, "chain_template": action.get("template", "UX"),
                        "reason": rule, "recovery": self.scene.defense.recovery},
                latency_ms=latency,
                collateral=collateral,
            )
            if action["action"] in ("hold", "rtl"):
                self._inject_c2(ctx, uid, action["action"])
            if action["action"] == "quarantine_identity":
                ctx.extras.setdefault("lowalt", {}).setdefault("quarantined", set()).add(uid)

    def _action_for(self, rule: str) -> dict[str, Any] | None:
        if rule == "c2_out_of_plan":
            return {"layer": "c2", "action": "hold", "template": "U2"}
        if rule in ("cert_clone", "rid_identity_anomaly"):
            return {"layer": "platform", "action": "quarantine_identity", "template": "U4"}
        if rule in ("uav_gnss_mismatch", "utm_nav_mismatch",
                    "uav_telemetry_isac_mismatch"):
            return {"layer": "nav", "action": "switch_nav", "template": "U1"}
        if rule == "air_ghost_track":
            return {"layer": "ran", "action": "isolate_sensor", "template": "U5"}
        return None

    def _inject_c2(self, ctx, uid: str, action: str) -> None:
        self._seq += 1
        queue = ctx.extras.setdefault("lowalt", {}).setdefault("c2_inbox", [])
        queue.append({
            "uav_id": uid, "cmd": action, "params": {},
            "seq": 900000 + self._seq, "nonce": f"def-{self._seq}",
            "issued_at": round(ctx.t, 3), "issued_by": "utm:defense",
            "plan_id": f"PLAN-DEF-{uid}", "auth_result": "pass",
            "direction": "ul",
        })

    def snapshot(self) -> dict[str, Any]:
        return {"enabled": self.enabled, "actions": self._seq,
                "quarantined": sorted(self._last)}
