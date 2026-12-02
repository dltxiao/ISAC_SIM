"""低空投影（mixin）：UAV/UTM/物流/链路/状态等 watch target 的更新。

方法直接使用 TraceService 的 self 状态，只是从 God class 里搬出来（docs/17 §U10）。
"""
from __future__ import annotations

import copy
from typing import Any

from ..common import (
    AFFECTED_WINDOW_S, DOMAIN_EVENT_TARGETS, FLEET_FIELDS, LOWALT_STREAMS,
    STATE_FIELDS, TRACK_FIELDS, UAV_C2_FIELDS, UAV_FIELDS, UAV_STATE_FIELDS,
    _diff_rows, _diff_struct, _safe,
)


class LowAltProjector:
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
