"""UTM/空域管理：飞行计划、授权、围栏与 4D 冲突调配。

4D 调配只输出计划修订与合法 C2 指令；不直接改 UAV 真值航路。
"""
from __future__ import annotations

import math
from dataclasses import replace
from typing import Any

from ..config import SceneCfg

from .utm_deconflict import (choose_maneuvers, find_conflicts,
                              predict_trajectory, separation)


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
        # 4D 调配状态：每架 UAV 至多一个在执行的机动。
        self._maneuvers: dict[str, dict[str, Any]] = {}
        self._last_4d_check = -1e9
        self._deconflict_seq = 0
        self._last_4d_conflicts: list[Any] = []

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

        self._deconflict(ctx, airspace)
        self._monitor_maneuvers(ctx, airspace)

    # ------------------------------------------------------------------
    # 4D 调配
    def _deconflict(self, ctx, airspace) -> None:
        """短时 4D 预测 → 间隔冲突 → 计划修订/C2 机动。

        预测周期 0.5 s、视界 20 s；同一 UAV 同时只执行一个机动，避免指令抖动。
        """
        if ctx.t - self._last_4d_check < 0.5:
            return
        self._last_4d_check = ctx.t
        self._last_4d_conflicts = []
        states = {uid: u for uid, u in ctx.uavs.items()
                  if u.z > 1.0 and u.phase not in ("PARKED", "LANDED", "RECHARGE",
                                                   "EMERGENCY_LAND")}
        if len(states) < 2:
            return
        routes = {uid: airspace.remaining_route(uid) for uid in states}
        routes = {uid: rp for uid, rp in routes.items() if rp}
        if len(routes) < 2:
            return
        corridors: dict[str, tuple[float, float]] = {}
        for uid in routes:
            c = airspace.corridor_of(uid)
            if c is not None:
                corridors[uid] = (float(c.z_min_m), float(c.z_max_m))
        trajs = {uid: predict_trajectory(states[uid], routes[uid],
                                         horizon_s=20.0, dt=1.0)
                 for uid in routes}
        conflicts = find_conflicts(trajs)
        self._last_4d_conflicts = conflicts
        if not conflicts:
            return
        for m in choose_maneuvers(conflicts, states, routes, corridors, limit=2):
            if m.uav_id in self._maneuvers:
                continue
            if ctx.t - self._last_conflict_cmd.get(m.uav_id, -1e9) < 5.0:
                continue
            self._apply_maneuver(ctx, airspace, m, trajs.get(m.uav_id, []))

    def _apply_maneuver(self, ctx, airspace, m, traj) -> None:
        plans = self.plans_for(m.uav_id)
        if not plans:
            return
        plan = dict(plans[0])
        u = ctx.uavs[m.uav_id]
        if m.kind == "hold":
            z = float(u.z)
        else:
            z = max(0.0, float(m.altitude_m))
        if not self._send_maneuver_cmd(
                ctx, airspace, m.uav_id, plan, m.kind, z, m.speed_mps,
                m.hold_s, reason=m.kind, action="deconflict",
                peer=m.peer, t_loss=m.t_loss, before_m=m.before_m,
                after_m=m.after_m):
            return

        revision = int(plan.get("revision", 0)) + 1
        valid_until = round(ctx.t + (max(4.0, m.hold_s) if m.kind == "hold" else 10.0), 3)
        # 计划修订附 4D 航路增量：首个航点换高度层，其余保持标称高度；
        # ETA 由剩余航路距离/机动速度估算，供监管/回放核对。
        route = airspace.remaining_route(m.uav_id)
        waypoints = []
        eta = 0.0
        prev = (u.x, u.y, u.z)
        for i, rp in enumerate(route[:5]):
            eta += math.hypot(rp.x - prev[0], rp.y - prev[1]) / max(1.0, m.speed_mps)
            waypoints.append({
                "x": round(rp.x, 2), "y": round(rp.y, 2),
                "z": round(z if i == 0 else rp.z, 2),
                "eta_s": round(ctx.t + eta, 2),
            })
            prev = (rp.x, rp.y, rp.z)
        plan.update({
            "revision": revision,
            "status": "active",
            "resolution": {
                **m.as_dict(), "issued_at": round(ctx.t, 3),
                "valid_until": valid_until, "action": "apply",
            },
            "waypoints": waypoints,
            "slot": {
                "uav_id": m.uav_id, "peer": m.peer,
                "t_enter": round(ctx.t + m.t_loss, 2),
                "t_exit": round(ctx.t + m.t_loss + 4.0, 2),
                "z_m": round(z, 2), "speed_mps": round(m.speed_mps, 2),
            },
            "trajectory": [p.as_dict() for p in traj[:6]],
        })
        self._store_plan(plan)
        ctx.emit("utm.flightplan", "utm:UTM-01", f"uav:{m.uav_id}", dict(plan))
        self._deconflict_seq += 1
        ctx.emit("utm.deconflict", "utm:UTM-01", f"uav:{m.uav_id}", {
            "action": "apply", "deconflict_id": f"4D-{self._deconflict_seq:03d}",
            **m.as_dict(), "plan_id": plan["plan_id"], "revision": revision,
            "valid_until": valid_until,
        })
        self._last_conflict_cmd[m.uav_id] = ctx.t
        self._maneuvers[m.uav_id] = {
            "peer": m.peer, "kind": m.kind, "issued_at": ctx.t,
            "first_issued_at": ctx.t,
            "altitude_m": z, "speed_mps": m.speed_mps, "hold_s": m.hold_s,
            "until": valid_until, "plan_id": plan["plan_id"],
            "revision": revision,
        }

    def _send_maneuver_cmd(self, ctx, airspace, uid: str, plan: dict[str, Any],
                           kind: str, altitude_m: float, speed_mps: float,
                           hold_s: float, *, reason: str, action: str,
                           peer: str, t_loss: float, before_m: float,
                           after_m: float) -> bool:
        ahead = self._ahead_point(airspace, uid)
        if ahead is None:
            return False
        u = ctx.uavs.get(uid)
        if u is None:
            return False
        if kind == "hold":
            cmd, params = "hover", {"ttl_s": round(max(4.0, hold_s), 2)}
            alt = float(u.z)
        else:
            cmd = "goto"
            alt = max(0.0, float(altitude_m))
            params = {
                "x": round(float(ahead.x), 2), "y": round(float(ahead.y), 2),
                "z": round(alt, 2), "speed_mps": round(max(2.0, speed_mps), 2),
                "ttl_s": 10.0,
            }
        self._cmd_seq += 1
        seq = 700000 + self._cmd_seq
        queue = ctx.extras.setdefault("lowalt", {}).setdefault("commands", [])
        queue.append({
            "uav_id": uid, "cmd": cmd, "params": params,
            "seq": seq, "nonce": f"utm-4d-{self._cmd_seq}",
            "issued_at": round(ctx.t, 3), "issued_by": "utm:UTM-01",
            "plan_id": plan["plan_id"], "auth_result": "pass",
            "direction": "ul",
        })
        ctx.emit("utm.command", "utm:UTM-01", f"uav:{uid}", {
            "uav_id": uid, "plan_id": plan["plan_id"], "cmd": cmd,
            "seq": seq, "action": action, "reason": reason,
            "maneuver": kind, "peer": peer,
            "t_loss_s": round(t_loss, 2),
            "separation_before_m": round(before_m, 2),
            "separation_after_m": round(after_m, 2),
            "speed_mps": round(speed_mps, 2), "altitude_m": round(alt, 2),
            "issued_by": "utm:UTM-01",
        })
        return True

    def _nominal_traj(self, ctx, airspace, uid: str):
        u = ctx.uavs.get(uid)
        route = airspace.remaining_route(uid)
        if u is None or not route:
            return None
        rt = airspace.runtime(uid)
        speed = rt.type_cfg.max_speed_mps if rt is not None else max(1.0, u.speed_mps)
        nominal = replace(u, z=float(route[0].z), vz=0.0)
        return predict_trajectory(nominal, route, speed_mps=speed)

    def _release_is_safe(self, ctx, airspace, uid: str, peer: str) -> bool:
        a = self._nominal_traj(ctx, airspace, uid)
        b = self._nominal_traj(ctx, airspace, peer)
        if a is None or b is None:
            return False
        return not separation(a, b).conflict

    def _monitor_maneuvers(self, ctx, airspace) -> None:
        active = {uid for c in self._last_4d_conflicts for uid in (c.a, c.b)}
        for uid, m in list(self._maneuvers.items()):
            age = ctx.t - float(m.get("first_issued_at", m["issued_at"]))
            if age < 6.0:
                continue
            if uid not in active and self._release_is_safe(
                    ctx, airspace, uid, str(m["peer"])):
                self._release_maneuver(ctx, airspace, uid, "clear")
                continue
            if ctx.t < float(m["until"]):
                continue
            # 冲突仍在（或恢复标称后会再次冲突）：延长机动，避免抖动。
            plans = self.plans_for(uid)
            if not plans:
                self._release_maneuver(ctx, airspace, uid, "no_plan")
                continue
            plan = dict(plans[0])
            if not self._send_maneuver_cmd(
                    ctx, airspace, uid, plan, m["kind"], float(m["altitude_m"]),
                    float(m["speed_mps"]), float(m["hold_s"]),
                    reason="renew", action="renew", peer=m["peer"],
                    t_loss=0.0, before_m=0.0, after_m=0.0):
                continue
            m["until"] = ctx.t + 10.0
            m["revision"] = int(m.get("revision", 0)) + 1
            plan["revision"] = m["revision"]
            plan["status"] = "active"
            plan["resolution"] = {
                **plan.get("resolution", {}),
                "action": "renew", "valid_until": round(m["until"], 3),
                "renewed_at": round(ctx.t, 3),
            }
            self._store_plan(plan)
            ctx.emit("utm.flightplan", "utm:UTM-01", f"uav:{uid}", dict(plan))
            self._deconflict_seq += 1
            ctx.emit("utm.deconflict", "utm:UTM-01", f"uav:{uid}", {
                "action": "renew", "deconflict_id": f"4D-{self._deconflict_seq:03d}",
                "uav_id": uid, "peer": m["peer"], "maneuver": m["kind"],
                "reason": "conflict_persists",
                "valid_until": round(m["until"], 3),
                "revision": m["revision"],
            })

    def _release_maneuver(self, ctx, airspace, uid: str, reason: str) -> None:
        m = self._maneuvers.pop(uid, None)
        if m is None:
            return
        self._last_conflict_cmd[uid] = ctx.t
        plans = self.plans_for(uid)
        plan = dict(plans[0]) if plans else None
        ahead = self._ahead_point(airspace, uid)
        u = ctx.uavs.get(uid)
        if plan is not None and ahead is not None and u is not None:
            self._cmd_seq += 1
            seq = 700000 + self._cmd_seq
            queue = ctx.extras.setdefault("lowalt", {}).setdefault("commands", [])
            queue.append({
                "uav_id": uid, "cmd": "goto",
                "params": {"x": round(float(ahead.x), 2),
                           "y": round(float(ahead.y), 2),
                           "z": round(float(ahead.z), 2),
                           "speed_mps": round(float(u.speed_mps), 2),
                           "ttl_s": 6.0},
                "seq": seq, "nonce": f"utm-rel-{self._cmd_seq}",
                "issued_at": round(ctx.t, 3), "issued_by": "utm:UTM-01",
                "plan_id": plan["plan_id"], "auth_result": "pass",
                "direction": "ul",
            })
            revision = int(plan.get("revision", 0)) + 1
            plan["revision"] = revision
            plan["resolution"] = {**plan.get("resolution", {}),
                                  "action": "released",
                                  "released_at": round(ctx.t, 3),
                                  "reason": reason}
            self._store_plan(plan)
            ctx.emit("utm.flightplan", "utm:UTM-01", f"uav:{uid}", dict(plan))
            ctx.emit("utm.command", "utm:UTM-01", f"uav:{uid}", {
                "uav_id": uid, "plan_id": plan["plan_id"], "cmd": "goto",
                "seq": seq, "action": "release", "reason": reason,
                "issued_by": "utm:UTM-01",
            })
        self._deconflict_seq += 1
        ctx.emit("utm.deconflict", "utm:UTM-01", f"uav:{uid}", {
            "action": "release", "deconflict_id": f"4D-{self._deconflict_seq:03d}",
            "uav_id": uid, "peer": m["peer"], "maneuver": m["kind"],
            "reason": reason, "issued_at": round(ctx.t, 3),
            "revision": int(plan.get("revision", 0)) if plan else m["revision"],
        })

    @staticmethod
    def _ahead_point(airspace, uid: str):
        route = airspace.remaining_route(uid)
        if not route:
            return None
        u = airspace.uavs().get(uid)
        # 取当前目标之后的一个点，避免把“起降场/刚经过的航点”当作机动目标；
        # 这保证 C2 是沿航路前推，而不是让 UAV 掉头。
        idx = min(1, len(route) - 1)
        if len(route) >= 3 and u is not None:
            if math.hypot(route[idx].x - u.x, route[idx].y - u.y) < 10.0:
                idx += 1
        return route[idx]

    def _store_plan(self, plan: dict[str, Any]) -> None:
        for key, item in self.plans.items():
            if item.get("plan_id") == plan.get("plan_id"):
                self.plans[key] = plan
                return
        for mission in (self.scene.uavs.missions if self.scene.uavs else []):
            if f"PLAN-{mission.id}" == plan.get("plan_id"):
                self.plans[mission.id] = plan
                return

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
                "authorized": sorted(self.authorized),
                "maneuvers": [dict(m) for m in self._maneuvers.values()],
                "conflicts": [{"a": c.a, "b": c.b, "t_loss_s": c.t_loss,
                               "horizontal_m": c.horizontal_m,
                               "vertical_m": c.vertical_m}
                              for c in self._last_4d_conflicts]}
