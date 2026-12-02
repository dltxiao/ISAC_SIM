"""车联网投影（mixin）：感知/车辆/V2X/PC5/检测器/场景 watch target 更新。

方法直接使用 TraceService 的 self 状态，从 God class 里搬出（docs/17 §U10）。
"""
from __future__ import annotations

import copy
from collections import deque
from typing import Any

from ..common import (
    AFFECTED_WINDOW_S, CPM_FIELDS, DOMAIN_EVENT_STREAMS, DOMAIN_EVENT_TARGETS,
    FLEET_FIELDS, SENSOR_FIELDS, STATE_FIELDS, TRACK_FIELDS,
    _diff_rows, _diff_struct, _safe,
)


class IovProjector:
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
        v2x = ctx.layer("v2x")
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
