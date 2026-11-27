"""UTM/空域管理：飞行计划、授权、围栏与冲突告警。

P0 只做监管语义，不做完整 4D 调配；冲突只告警，不直接改 UAV 航路。
"""
from __future__ import annotations

import math
from typing import Any

from ..config import SceneCfg


class UtmLayer:
    def __init__(self, scene: SceneCfg) -> None:
        self.scene = scene
        self.plans: dict[str, dict[str, Any]] = {}
        self.authorized: set[str] = set()
        self._submitted: set[str] = set()
        self._approved_t: dict[str, float] = {}
        self._geofence_state: dict[tuple[str, str], str] = {}
        self._last_alert: dict[str, float] = {}
        self._orders: dict[str, str] = {}

    # ------------------------------------------------------------------
    def _plan_payload(self, mission, status: str, reason: str = "") -> dict[str, Any]:
        corridor = next(c for c in self.scene.airspace.corridors if c.id == mission.corridor)
        return {
            "plan_id": f"PLAN-{mission.id}",
            "uav_id": mission.uav,
            "corridor_id": mission.corridor,
            "z_min_m": corridor.z_min_m,
            "z_max_m": corridor.z_max_m,
            "t0": 0.0,
            "t1": float(self.scene.duration_s),
            "status": status,
            "auth_id": f"AUTH-{mission.id}",
            "reason": reason,
        }

    def plans_for(self, uav_id: str) -> list[dict[str, Any]]:
        return [p for p in self.plans.values() if p["uav_id"] == uav_id]

    # ------------------------------------------------------------------
    def tick(self, ctx) -> None:
        airspace = getattr(ctx, "airspace", None)
        if airspace is None or self.scene.uavs is None:
            return
        for mission in self.scene.uavs.missions:
            plan = self.plans.get(mission.id)
            if plan is None:
                plan = self._plan_payload(mission, "submitted")
                self.plans[mission.id] = plan
                ctx.emit("utm.flightplan", "utm:UTM-01", f"uav:{mission.uav}", plan)
            if mission.id not in self._submitted:
                self._submitted.add(mission.id)
                approved = self._plan_payload(mission, "approved")
                self.plans[mission.id] = approved
                self._approved_t[mission.id] = ctx.t
                self.authorized.add(mission.uav)
                airspace.authorize(mission.uav)
                ctx.emit("utm.flightplan", "utm:UTM-01", f"uav:{mission.uav}", approved)
            elif plan["status"] == "approved" and ctx.t - self._approved_t.get(mission.id, 0.0) >= 1.0:
                active = self._plan_payload(mission, "active")
                self.plans[mission.id] = active
                ctx.emit("utm.flightplan", "utm:UTM-01", f"uav:{mission.uav}", active)

            uav = ctx.uavs.get(mission.uav)
            if uav is None:
                continue
            gf = airspace.in_geofence(uav.x, uav.y, uav.z)
            key = (mission.uav, gf.id if gf else "")
            prev = self._geofence_state.get(key)
            if gf is not None and prev is None:
                self._geofence_state[key] = "inside"
                self._emit_geofence(ctx, uav, gf, "warning", plan)
            elif gf is None and prev == "inside":
                self._geofence_state.pop(key, None)
                self._emit_geofence(ctx, uav, None, "exit", plan)

        conflicts = airspace.conflicts()
        for c in conflicts:
            key = f"conflict:{c['a']}:{c['b']}"
            if ctx.t - self._last_alert.get(key, -1e9) < 2.0:
                continue
            self._last_alert[key] = ctx.t
            ctx.emit("utm.alert", "utm:UTM-01", f"uav:{c['a']}", {
                "kind": "conflict", "uav_id": c["a"], "peer": c["b"],
                "confidence": 0.9,
                "sources": ["isac", "telemetry"],
                "action": "monitor",
                "horizontal_m": c["horizontal_m"], "vertical_m": c["vertical_m"],
            })

    def _emit_geofence(self, ctx, uav, gf, event: str, plan: dict[str, Any]) -> None:
        ctx.emit("utm.geofence", "utm:UTM-01", f"uav:{uav.uav_id}", {
            "uav_id": uav.uav_id,
            "geofence_id": gf.id if gf is not None else "",
            "event": event, "x": round(uav.x, 2), "y": round(uav.y, 2),
            "z": round(uav.z, 2),
            "authorized": bool(plan.get("status") == "active"),
            "plan_id": plan.get("plan_id", ""),
            "action": "monitor" if event == "warning" else "none",
        })

    # ------------------------------------------------------------------
    def check_command(self, cmd, ctx) -> tuple[bool, str]:
        plans = self.plans_for(cmd.uav_id)
        if not plans:
            return False, "no_plan"
        plan = plans[0]
        if plan.get("status") not in ("approved", "active"):
            return False, "plan_not_active"
        p = cmd.params or {}
        if cmd.cmd == "goto" and all(k in p for k in ("x", "y")):
            air = self.scene.airspace
            b = air.bounds
            x, y = float(p["x"]), float(p["y"])
            z = float(p.get("z", 60.0))
            if not (b.xmin <= x <= b.xmax and b.ymin <= y <= b.ymax and 0 <= z <= b.zmax):
                return False, "outside_bounds"
        return True, "ok"

    def snapshot(self) -> dict[str, Any]:
        return {"plans": list(self.plans.values()),
                "authorized": sorted(self.authorized)}
