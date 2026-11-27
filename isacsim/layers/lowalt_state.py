"""低空多层状态空间：device / network / task。

只消费本 tick 的观测/上报值，不读真值；缺测用 ``None`` + quality 标记，
不用 0 填充。
"""
from __future__ import annotations

import math
from typing import Any

from ..config import SceneCfg


class LowAltStateLayer:
    def __init__(self, scene: SceneCfg) -> None:
        self.scene = scene
        self.hz = float(scene.state.snapshot_hz)
        self._last_seq = -1
        self.seq = 0

    def _due(self, t: float) -> bool:
        seq = int(math.floor(t * self.hz + 1e-9))
        if seq <= self._last_seq:
            return False
        self._last_seq = seq
        return True

    # ------------------------------------------------------------------
    def tick(self, ctx) -> None:
        if not self._due(ctx.t):
            return
        layers = ctx.extras.get("layers", {})
        uav_layer = layers.get("uav")
        uu = layers.get("uu")
        logistics = layers.get("logistics")
        if uav_layer is None or not ctx.uavs:
            return
        for uav_id in sorted(ctx.uavs):
            uav = ctx.uavs[uav_id]
            tel = uav_layer.last_telemetry.get(uav_id)
            link = uav_layer.last_link.get(uav_id)
            mission = uav_layer.last_mission.get(uav_id)
            cell = getattr(uu, "serving", {}).get(uav_id) if uu is not None else None
            order = None
            if logistics is not None:
                order = next((o for o in logistics.orders.values()
                              if o.get("uav_id") == uav_id), None)
            missing: list[str] = []
            if tel is None:
                missing.append("device")
            if link is None:
                missing.append("network")
            if mission is None:
                missing.append("task")

            device = {
                "x": tel.get("x") if tel else None,
                "y": tel.get("y") if tel else None,
                "z": tel.get("z") if tel else None,
                "alt_agl_m": tel.get("alt_agl_m") if tel else None,
                "vx": tel.get("vx") if tel else None,
                "vy": tel.get("vy") if tel else None,
                "vz": tel.get("vz") if tel else None,
                "heading_deg": tel.get("heading_deg") if tel else None,
                "battery_pct": tel.get("battery_pct") if tel else None,
                "phase": tel.get("phase") if tel else None,
                "flight_mode": tel.get("flight_mode") if tel else None,
                "link_state": tel.get("link_state") if tel else None,
                "rid_state": tel.get("rid_state") if tel else None,
                "payload_kg": tel.get("payload_kg") if tel else None,
                "energy_wh": round(uav.energy_wh, 2) if tel else None,
            }
            network = {
                "cell_id": link.get("cell_id") if link else None,
                "rsrp_dbm": link.get("rsrp_dbm") if link else None,
                "sinr_db": link.get("sinr_db") if link else None,
                "rtt_ms": link.get("rtt_ms") if link else None,
                "jitter_ms": link.get("jitter_ms") if link else None,
                "loss": link.get("loss") if link else None,
                "qos_5qi": link.get("qos_5qi") if link else None,
                "ul_kbps": link.get("ul_kbps") if link else None,
                "dl_kbps": link.get("dl_kbps") if link else None,
                "session_state": "connected" if link and not link.get("lost") else "lost",
                "signaling_rate": 0.0,
                "serving_pci": cell.pci if cell is not None else None,
                "handover": bool(cell.handover) if cell is not None else False,
            }
            task = {
                "mission_id": mission.get("mission_id") if mission else uav.mission_id,
                "phase": mission.get("phase") if mission else None,
                "waypoint_idx": mission.get("waypoint_idx") if mission else None,
                "deviation_m": mission.get("deviation_m") if mission else None,
                "cross_track_m": mission.get("cross_track_m") if mission else None,
                "along_track_m": mission.get("along_track_m") if mission else None,
                "deadline_s": mission.get("deadline_s") if mission else None,
                "progress": mission.get("progress") if mission else None,
                "delivery_status": order.get("status") if order else None,
            }
            source_count = sum(x is not None for x in (tel, link, mission))
            payload = {
                "entity": f"uav:{uav_id}",
                "entity_kind": "uav",
                "layer_mask": ["device", "network", "task"],
                "device": device,
                "network": network,
                "task": task,
                "quality": {
                    "source_count": source_count,
                    "age_ms": 0.0 if tel is not None else None,
                    "missing": missing,
                },
                "seq": self.seq,
            }
            ctx.emit("state.snapshot", "STATE", f"uav:{uav_id}", payload)

        if self.scene.profile == "mixed" and ctx.vehicles:
            v2x = layers.get("v2x")
            task_layer = layers.get("task")
            for vid, v in sorted(ctx.vehicles.items()):
                cam = getattr(v2x, "last_cam", {}).get(vid) if v2x is not None else None
                task = getattr(task_layer, "last_state", {}).get(vid) if task_layer is not None else None
                gnb = getattr(uu, "attached", {}).get(vid) if uu is not None else None
                missing = []
                if cam is None:
                    missing.append("device")
                if gnb is None:
                    missing.append("network")
                if task is None:
                    missing.append("task")
                device = {
                    "x": cam.get("posx") if cam else None,
                    "y": cam.get("posy") if cam else None,
                    "z": 0.0 if cam else None,
                    "alt_agl_m": 0.0 if cam else None,
                    "vx": cam.get("spdx") if cam else None,
                    "vy": cam.get("spdy") if cam else None,
                    "vz": 0.0 if cam else None,
                    "heading_deg": cam.get("heading_deg") if cam else None,
                    "battery_pct": None,
                    "phase": "driving" if cam else None,
                    "flight_mode": None,
                    "link_state": "ok" if cam and not cam.get("lost") else ("lost" if cam else None),
                    "rid_state": None,
                    "payload_kg": None,
                    "energy_wh": None,
                }
                network = {
                    "cell_id": f"{gnb}-CELL" if gnb else None,
                    "rsrp_dbm": None, "sinr_db": None, "rtt_ms": None,
                    "jitter_ms": None, "loss": None, "qos_5qi": None,
                    "ul_kbps": None, "dl_kbps": None,
                    "session_state": "connected" if gnb else "idle",
                    "signaling_rate": 0.0, "serving_pci": None, "handover": False,
                }
                task_payload = {
                    "mission_id": task.get("task_id") if task else None,
                    "phase": task.get("phase") if task else None,
                    "waypoint_idx": task.get("waypoint_idx") if task else None,
                    "deviation_m": task.get("deviation_m") if task else None,
                    "cross_track_m": None,
                    "along_track_m": None,
                    "deadline_s": task.get("deadline_s") if task else None,
                    "progress": None,
                    "delivery_status": None,
                }
                source_count = sum(x is not None for x in (cam, gnb, task))
                ctx.emit("state.snapshot", "STATE", f"veh:{vid}", {
                    "entity": f"veh:{vid}", "entity_kind": "vehicle",
                    "layer_mask": ["device", "network", "task"],
                    "device": device, "network": network, "task": task_payload,
                    "quality": {"source_count": source_count,
                                "age_ms": 0.0 if cam is not None else None,
                                "missing": missing},
                    "seq": self.seq,
                })
        self.seq += 1

    def snapshot(self) -> dict[str, Any]:
        return {"seq": self.seq, "hz": self.hz}
