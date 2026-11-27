"""UAV 应用层：GNSS、遥测、RID、C2 与 C2 链路记录。

这一层产生的是“上报值/观测值”，不是真值：
- ``sensing.gnss`` 先经过 HookBus，再喂给导航，U2 欺骗才能生效；
- ``uav.telemetry`` / ``uav.rid`` 来自导航估计，可被污染；
- ``link.c2`` 由 UuLayer 的 3D 服务小区驱动。
"""
from __future__ import annotations

import math
from typing import Any

from ..config import SceneCfg
from ..core.rng import gauss, rng_for
from .uav_nav import UavCommand


class UavLayer:
    def __init__(self, scene: SceneCfg) -> None:
        self.scene = scene
        self.rng = rng_for(scene.seed, "uav:obs")
        self._last_seq: dict[tuple[str, str], int] = {}
        self.last_telemetry: dict[str, dict[str, Any]] = {}
        self.last_rid: dict[str, dict[str, Any]] = {}
        self.last_link: dict[str, dict[str, Any]] = {}
        self.last_mission: dict[str, dict[str, Any]] = {}
        self.last_gnss: dict[str, dict[str, Any]] = {}
        self._last_phase: dict[str, str] = {}
        self.telemetry_history: dict[str, list[tuple[float, dict[str, Any]]]] = {}

    # ------------------------------------------------------------------
    def _due(self, t: float, uav_id: str, key: str, hz: float) -> bool:
        seq = int(math.floor(t * hz + 1e-9))
        if seq <= self._last_seq.get((uav_id, key), -1):
            return False
        self._last_seq[(uav_id, key)] = seq
        return True

    # ------------------------------------------------------------------
    def tick(self, ctx) -> None:
        airspace = ctx.extras.get("airspace")
        nav = ctx.extras.get("layers", {}).get("uav_nav")
        uu = ctx.extras.get("layers", {}).get("uu")
        if airspace is None or nav is None:
            return
        for uav_id in sorted(ctx.uavs):
            uav = ctx.uavs[uav_id]
            if self._due(ctx.t, uav_id, "gnss", 10.0):
                self._emit_gnss(ctx, uav_id, uav, nav)
            est = nav.estimate(uav_id)
            if est is None:
                continue
            if self._due(ctx.t, uav_id, "telemetry", 10.0):
                self._emit_telemetry(ctx, uav_id, uav, est)
            if self._due(ctx.t, uav_id, "rid", 1.0):
                self._emit_rid(ctx, uav_id, uav, est)
            if self._due(ctx.t, uav_id, "mission", 1.0):
                self._emit_mission(ctx, uav_id, uav, airspace)
            if self._due(ctx.t, uav_id, "link", 2.0):
                self._emit_link(ctx, uav_id, uav, uu)
            if self._due(ctx.t, uav_id, "c2hb", 2.0):
                self._emit_heartbeat(ctx, uav_id, uav)
            self._emit_dock_event(ctx, uav_id, uav, airspace)
            self._drain_commands(ctx, uav_id, nav)


    def _emit_heartbeat(self, ctx, uav_id: str, uav) -> None:
        """下行 C2 心跳/遥测回执，保证良性与攻击场景都有 2 Hz C2 基线。"""
        link = self.last_link.get(uav_id, {})
        ctx.emit("uav.c2", "uav", f"uav:{uav_id}", {
            "uav_id": uav_id, "direction": "dl", "cmd": "heartbeat",
            "params": {"phase": uav.phase, "battery_pct": round(uav.battery_pct, 2),
                       "link_state": uav.link_state},
            "seq": uav.seq, "nonce": f"hb-{uav_id}-{uav.seq}",
            "issued_at": round(ctx.t, 3), "issued_by": "uav",
            "plan_id": "", "auth_result": "pass", "status": "pass",
            "delay_ms": float(link.get("rtt_ms", 0.0)),
            "lost": bool(link.get("lost", False)),
        })

    def _emit_dock_event(self, ctx, uav_id: str, uav, airspace) -> None:
        prev = self._last_phase.get(uav_id)
        if prev == uav.phase:
            return
        self._last_phase[uav_id] = uav.phase
        if uav.phase not in ("TAKEOFF", "LANDED"):
            return
        rt = airspace.runtime(uav_id)
        dock = rt.dock if rt is not None else None
        ctx.emit("uav.dock", "uav", f"uav:{uav_id}", {
            "uav_id": uav_id, "dock_id": dock.id if dock is not None else "",
            "event": "takeoff" if uav.phase == "TAKEOFF" else "landed",
            "slot": 1, "charge_kw": dock.charge_kw if dock is not None else 0.0,
        })
    # ------------------------------------------------------------------
    def _emit_gnss(self, ctx, uav_id: str, uav, nav) -> None:
        payload = {
            "node_id": uav_id,
            "uav_id": uav_id,
            "x": uav.x + gauss(self.rng, 2.0),
            "y": uav.y + gauss(self.rng, 2.0),
            "z": uav.z,
            "alt_m": uav.z,
            "vx": uav.vx + gauss(self.rng, 0.15),
            "vy": uav.vy + gauss(self.rng, 0.15),
            "vz": uav.vz + gauss(self.rng, 0.1),
            "v_up": uav.vz,
            "hdop": round(abs(gauss(self.rng, 0.35)) + 0.8, 2),
            "num_sats": 12 + int(self.rng.integers(-2, 3)),
            "age_s": 0.0,
            "constellation": "bds+gps",
        }
        out = ctx.emit("sensing.gnss", "gnss", f"uav:{uav_id}", payload)
        if out is None:
            return
        self.last_gnss[uav_id] = out
        nav.ingest_gnss(uav_id, out)

    def _emit_telemetry(self, ctx, uav_id: str, uav, est) -> None:
        payload = {
            "uav_id": uav_id,
            "mission_id": uav.mission_id,
            "phase": uav.phase,
            "x": round(est.x, 3), "y": round(est.y, 3), "z": round(est.z, 3),
            "alt_agl_m": round(max(0.0, est.z), 3),
            "vx": round(est.vx, 3), "vy": round(est.vy, 3), "vz": round(est.vz, 3),
            "ground_speed_mps": round(math.hypot(est.vx, est.vy), 3),
            "heading_deg": round(uav.heading_deg, 2),
            "pitch_deg": round(uav.pitch_deg, 2),
            "roll_deg": round(uav.roll_deg, 2),
            "battery_pct": round(uav.battery_pct, 2),
            "flight_mode": uav.flight_mode,
            "link_state": uav.link_state,
            "rid_state": uav.rid_state,
            "payload_kg": round(uav.payload_kg, 2),
            "quality": round(est.quality, 3),
            "seq": uav.seq,
        }
        out = ctx.emit("uav.telemetry", "uav", f"uav:{uav_id}", payload)
        if out is not None:
            self.last_telemetry[uav_id] = out
            hist = self.telemetry_history.setdefault(uav_id, [])
            hist.append((ctx.t, out))
            if len(hist) > 200:
                del hist[:-200]

    def _emit_rid(self, ctx, uav_id: str, uav, est) -> None:
        link = self.last_link.get(uav_id, {})
        rt = ctx.extras.get("airspace").runtime(uav_id) if ctx.extras.get("airspace") else None
        home = (rt.dock.x, rt.dock.y) if rt is not None else (est.x, est.y)
        payload = {
            "uav_id": uav_id,
            "operator_id": f"OP-{uav_id[-2:]}" if len(uav_id) >= 2 else "OP-01",
            "x": round(est.x, 3), "y": round(est.y, 3), "z": round(est.z, 3),
            "alt_agl_m": round(max(0.0, est.z), 3),
            "vx": round(est.vx, 3), "vy": round(est.vy, 3),
            "heading_deg": round(uav.heading_deg, 2),
            "takeoff_point": [round(home[0], 1), round(home[1], 1)],
            "emergency": uav.phase == "EMERGENCY_LAND",
            "sig_status": "valid" if uav.rid_state == "on" else "missing",
            "delay_ms": float(link.get("rtt_ms", 0.0)),
            "lost": bool(link.get("lost", False)),
        }
        out = ctx.emit("uav.rid", "uav", f"uav:{uav_id}", payload)
        if out is not None:
            self.last_rid[uav_id] = out

    def _emit_mission(self, ctx, uav_id: str, uav, airspace) -> None:
        logistics = ctx.extras.get("layers", {}).get("logistics")
        order = None
        if logistics is not None:
            order = next((o for o in logistics.orders.values()
                          if o.get("uav_id") == uav_id), None)
        rt = airspace.runtime(uav_id)
        target = airspace.target_of(uav_id)
        deviation = 0.0
        cross = 0.0
        along = 0.0
        idx = rt.target_idx if rt is not None else 0
        progress = idx / max(1, len(rt.route)) if rt is not None else 0.0
        if rt is not None and len(rt.route) >= 2:
            # 3D 点到计划折线的最小距离；比“到下一航路点距离”更接近任务偏差语义。
            best = 1e18
            for p0, p1 in zip(rt.route, rt.route[1:]):
                vx, vy, vz = p1.x - p0.x, p1.y - p0.y, p1.z - p0.z
                wx, wy, wz = uav.x - p0.x, uav.y - p0.y, uav.z - p0.z
                seg2 = vx * vx + vy * vy + vz * vz
                t = 0.0 if seg2 < 1e-9 else max(0.0, min(1.0, (wx * vx + wy * vy + wz * vz) / seg2))
                d = math.sqrt((wx - t * vx) ** 2 + (wy - t * vy) ** 2 + (wz - t * vz) ** 2)
                best = min(best, d)
            deviation = best
            along = 1.0 - min(1.0, deviation / 100.0)
        payload = {
            "uav_id": uav_id,
            "mission_id": uav.mission_id,
            "phase": uav.phase,
            "waypoint_idx": idx,
            "deviation_m": round(deviation, 2),
            "cross_track_m": round(cross, 2),
            "along_track_m": round(along, 2),
            "deadline_s": rt.mission.deadline_s if rt is not None else 0.0,
            "progress": round(min(1.0, progress), 3),
            "battery_pct": round(uav.battery_pct, 2),
            "delivery_status": (order or {}).get("status", "pending"),
        }
        out = ctx.emit("uav.mission", "uav", f"uav:{uav_id}", payload)
        if out is not None:
            self.last_mission[uav_id] = out

    def _emit_link(self, ctx, uav_id: str, uav, uu) -> None:
        cell = None
        if uu is not None:
            cell = getattr(uu, "serving", {}).get(uav_id)
        if cell is None:
            payload = {
                "uav_id": uav_id, "cell_id": "", "gnb_id": "",
                "rsrp_dbm": -140.0, "sinr_db": -10.0, "rtt_ms": 500.0,
                "jitter_ms": 50.0, "loss": 1.0, "ul_kbps": 0.0, "dl_kbps": 0.0,
                "qos_5qi": 82, "state": "lost", "lost": True, "handover": False,
            }
            uav.link_state = "lost"
            if hasattr(ctx, "airspace") and ctx.airspace is not None:
                ctx.airspace.set_link(uav_id, "lost")
            out = ctx.emit("link.c2", "ran", f"uav:{uav_id}", payload)
            if out is not None:
                self.last_link[uav_id] = out
            return

        loss = cell.loss if hasattr(cell, "loss") else 0.01
        state = "ok" if loss < 0.05 and cell.sinr_db > 2.0 else "degraded"
        payload = {
            "uav_id": uav_id,
            "cell_id": cell.cell_id,
            "gnb_id": cell.gnb_id,
            "rsrp_dbm": round(cell.rsrp_dbm, 2),
            "sinr_db": round(cell.sinr_db, 2),
            "rtt_ms": round(cell.rtt_ms, 2),
            "jitter_ms": round(cell.jitter_ms, 2),
            "loss": round(loss, 4),
            "ul_kbps": round(cell.ul_kbps, 1),
            "dl_kbps": round(cell.dl_kbps, 1),
            "qos_5qi": 82,
            "state": state,
            "lost": False,
            "handover": bool(getattr(cell, "handover", False)),
        }
        uav.link_state = state
        if hasattr(ctx, "airspace") and ctx.airspace is not None:
            ctx.airspace.set_link(uav_id, state)
        out = ctx.emit("link.c2", "ran", f"uav:{uav_id}", payload)
        if out is not None:
            self.last_link[uav_id] = out

    # ------------------------------------------------------------------
    def _drain_commands(self, ctx, uav_id: str, nav) -> None:
        low = ctx.extras.setdefault("lowalt", {})
        sources = [low.get("commands", []), low.get("c2_inbox", [])]
        for queue in sources:
            for raw in list(queue):
                if not isinstance(raw, dict):
                    continue
                target = raw.get("uav_id")
                if target and target != uav_id:
                    continue
                if "uav_id" not in raw:
                    raw = dict(raw, uav_id=uav_id)
                    queue.remove(raw)
                else:
                    queue.remove(raw)
                cmd = UavCommand.from_dict(raw)
                status = nav.verifier.verify(cmd, ctx)
                if status == "pass":
                    utm = ctx.extras.get("layers", {}).get("utm")
                    if utm is not None:
                        ok, reason = utm.check_command(cmd, ctx)
                        if not ok:
                            ctx.emit("utm.command", "utm:UTM-01", f"uav:{uav_id}", {
                                "uav_id": uav_id, "plan_id": cmd.plan_id,
                                "cmd": cmd.cmd, "seq": cmd.seq,
                                "action": "reject", "reason": reason,
                                "issued_by": cmd.issued_by,
                            })
                payload = {**cmd.to_dict(), "status": status,
                           "delay_ms": float(raw.get("delay_ms", 0.0)),
                           "lost": bool(raw.get("lost", False)),
                           "auth_result": status}
                ctx.emit("uav.c2", "uav", f"uav:{uav_id}", payload)
                if status == "pass":
                    nav.enqueue(cmd, verified=True)

    # ------------------------------------------------------------------
    def snapshot(self) -> dict[str, Any]:
        return {
            "telemetry": {k: dict(v) for k, v in self.last_telemetry.items()},
            "rid": {k: dict(v) for k, v in self.last_rid.items()},
            "link": {k: dict(v) for k, v in self.last_link.items()},
        }
