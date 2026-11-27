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
        self._cmd_seq = 0
        self._last_conflict_cmd: dict[str, float] = {}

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

        uav_layer = ctx.extras.get("layers", {}).get("uav")
        lsa = ctx.extras.get("layers", {}).get("lowalt_sensing")
        if uav_layer is not None and lsa is not None:
            for uav_id, uav in ctx.uavs.items():
                track = lsa.last_tracks.get(f"uav:{uav_id}")
                if not track:
                    continue
                detect_t = float(track.get("detect_ts_ns", 0)) / 1e9
                hist = uav_layer.telemetry_history.get(uav_id, [])
                tel = None
                if hist:
                    t_tel, p_tel = min(hist, key=lambda x: abs(x[0] - detect_t))
                    if abs(t_tel - detect_t) <= 1.5:
                        tel = p_tel
                if not tel:
                    continue
                dx = float(tel.get("x", 0.0)) - float(track.get("pos_x", 0.0))
                dy = float(tel.get("y", 0.0)) - float(track.get("pos_y", 0.0))
                dz = float(tel.get("z", 0.0)) - float(track.get("pos_z", 0.0))
                gap = (dx * dx + dy * dy + dz * dz) ** 0.5
                key = f"nav_mismatch:{uav_id}"
                if gap > 25.0 and ctx.t - self._last_alert.get(key, -1e9) >= 2.0:
                    self._last_alert[key] = ctx.t
                    ctx.emit("utm.alert", "utm:UTM-01", f"uav:{uav_id}", {
                        "kind": "nav_mismatch", "uav_id": uav_id,
                        "confidence": 0.85, "sources": ["uav.telemetry", "isac"],
                        "action": "monitor", "gap_m": round(gap, 2),
                        "track_id": track.get("target_id"),
                    })

        if lsa is not None:
            for entity, track in lsa.last_tracks.items():
                if not entity.startswith("uav:INTR"):
                    continue
                key = f"intruder:{entity}"
                if ctx.t - self._last_alert.get(key, -1e9) < 5.0:
                    continue
                self._last_alert[key] = ctx.t
                ctx.emit("utm.alert", "utm:UTM-01", entity, {
                    "kind": "intruder", "track_id": track.get("target_id"),
                    "uav_id": entity.split(":")[-1],
                    "confidence": track.get("confidence", 0.8),
                    "sources": ["isac"], "action": "monitor",
                    "pos_x": track.get("pos_x"), "pos_y": track.get("pos_y"),
                    "pos_z": track.get("pos_z"),
                })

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
            self._speed_advisory(ctx, c)



    def _speed_advisory(self, ctx, c: dict[str, Any]) -> None:
        """简单 4D 调配：冲突对中选一架，发“保持航路、降速”C2。

        只在前一阶段生效（TTL 8 s），不更改计划/航路；P0 不做完整 4D 航迹重规划。
        """
        airspace = getattr(ctx, "airspace", None)
        if airspace is None:
            return
        pair = tuple(sorted((str(c["a"]), str(c["b"]))))
        key = f"speed:{pair[0]}:{pair[1]}"
        if ctx.t - self._last_conflict_cmd.get(key, -1e9) < 10.0:
            return
        uid = None
        for cand in pair:
            u = ctx.uavs.get(cand)
            if u is not None and u.phase in ("CRUISE", "APPROACH", "RETURN"):
                uid = cand
                break
        if uid is None:
            return
        target = airspace.target_of(uid)
        plan = self.plans_for(uid)
        if target is None or not plan:
            return
        self._last_conflict_cmd[key] = ctx.t
        self._cmd_seq += 1
        u = ctx.uavs[uid]
        speed = max(5.0, min(12.0, u.speed_mps * 0.6))
        queue = ctx.extras.setdefault("lowalt", {}).setdefault("commands", [])
        queue.append({
            "uav_id": uid, "cmd": "goto",
            "params": {"x": round(target.x, 2), "y": round(target.y, 2),
                       "z": round(target.z, 2), "speed_mps": round(speed, 2),
                       "ttl_s": 8.0},
            "seq": 700000 + self._cmd_seq, "nonce": f"utm-spd-{self._cmd_seq}",
            "issued_at": round(ctx.t, 3), "issued_by": "utm:UTM-01",
            "plan_id": plan[0]["plan_id"], "auth_result": "pass",
            "direction": "ul",
        })
        ctx.emit("utm.command", "utm:UTM-01", f"uav:{uid}", {
            "uav_id": uid, "plan_id": plan[0]["plan_id"], "cmd": "goto",
            "seq": 700000 + self._cmd_seq, "action": "speed",
            "reason": "conflict", "peer": pair[1] if pair[0] == uid else pair[0],
            "speed_mps": round(speed, 2), "issued_by": "utm:UTM-01",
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
            air = getattr(ctx, "airspace", None) or self.scene.airspace
            b = air.cfg.bounds
            x, y = float(p["x"]), float(p["y"])
            z = float(p.get("z", 60.0))
            if not (b.xmin <= x <= b.xmax and b.ymin <= y <= b.ymax and 0 <= z <= b.zmax):
                return False, "outside_bounds"
            if not air.in_corridor(x, y, z):
                return False, "outside_corridor"
            gf = air.in_geofence(x, y, z)
            if gf is not None and gf.auth_required:
                return False, "geofence_unauthorized"
        return True, "ok"

    def snapshot(self) -> dict[str, Any]:
        return {"plans": list(self.plans.values()),
                "authorized": sorted(self.authorized)}
