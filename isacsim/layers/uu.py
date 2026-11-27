"""Uu（蜂窝）层：gNB 覆盖驱动的附着、切换与会话。

兼容两类终端：
- 地面车辆：2D 距离 + 水平 FOV（原逻辑不变）；
- 低空 UAV：3D 距离 + 俯仰 FOV + RSRP/SINR 选小区，3 dB 迟滞，切换中断 30–35 ms。
"""
from __future__ import annotations

import math
import zlib
from dataclasses import dataclass

from ..config import SceneCfg, SensorCfg
from ..core.rng import gauss, rng_for
from ..world.geometry import bearing_deg, distance, in_fov, wrap180
from .common import is_equipped


@dataclass(slots=True)
class ServingCell:
    cell_id: str
    gnb_id: str
    pci: int
    sector: int
    rsrp_dbm: float
    sinr_db: float
    distance_m: float
    rtt_ms: float = 25.0
    jitter_ms: float = 2.0
    loss: float = 0.01
    ul_kbps: float = 2000.0
    dl_kbps: float = 8000.0
    handover: bool = False
    node_kind: str = "uav"


class UuLayer:
    def __init__(self, scene: SceneCfg) -> None:
        self.scene = scene
        self.rng = rng_for(scene.seed, "uu:events")
        self.gnbs: list[SensorCfg] = [s for s in scene.sensors if s.kind == "gnb"]
        # vid/uav_id -> serving gNB id；CoreLayer 读取该映射做注册/切换
        self.attached: dict[str, str] = {}
        self.serving: dict[str, ServingCell] = {}
        self.just_handover: set[str] = set()
        self._last_session: dict[str, float] = {}
        self._session_seq: dict[str, int] = {}
        self._shadow: dict[tuple[str, str], float] = {}

    # ------------------------------------------------------------------
    def serving_gnb(self, veh) -> SensorCfg | None:
        best: tuple[float, SensorCfg] | None = None
        for gnb in self.gnbs:
            d = distance(veh.x, veh.y, gnb.x, gnb.y)
            if d > gnb.range_m:
                continue
            if not in_fov(bearing_deg(veh.x - gnb.x, veh.y - gnb.y),
                          gnb.yaw_deg, gnb.fov_deg):
                continue
            if best is None or d < best[0]:
                best = (d, gnb)
        return best[1] if best else None

    # ------------------------------------------------------------------
    def _shadow_db(self, node_id: str, gnb_id: str) -> float:
        key = (node_id, gnb_id)
        if key not in self._shadow:
            self._shadow[key] = gauss(self.rng, 6.0)
        return self._shadow[key]

    def _candidate(self, ctx, uav, gnb: SensorCfg) -> ServingCell | None:
        dx, dy, dz = uav.x - gnb.x, uav.y - gnb.y, uav.z - gnb.z
        d3 = math.sqrt(dx * dx + dy * dy + dz * dz)
        if d3 > gnb.range_m or d3 < 1.0:
            return None
        if not in_fov(bearing_deg(dx, dy), gnb.yaw_deg, gnb.fov_deg):
            return None
        el = math.degrees(math.atan2(dz, max(1e-6, math.hypot(dx, dy)))) - gnb.tilt_deg
        if gnb.el_fov_deg is not None and abs(el) > gnb.el_fov_deg / 2.0:
            return None

        f = max(0.1, gnb.freq_ghz)
        path_loss = 32.4 + 20.0 * math.log10(f) + 20.0 * math.log10(max(1.0, d3))
        shadow = self._shadow_db(uav.uav_id, gnb.id)
        building = 0.0
        airspace = getattr(ctx, "airspace", None)
        if airspace is not None and airspace.building_los(
                (gnb.x, gnb.y, gnb.z), (uav.x, uav.y, uav.z)):
            building = 18.0
        rsrp = 30.0 - path_loss - shadow - building
        noise = -101.0
        interference = 3.0 + 2.0 * min(1.0, len(self.attached) / 32.0)
        sinr = rsrp - noise - interference

        load = min(1.0, len(self.attached) / 32.0)
        loss = max(0.001, min(0.5,
                            0.001 + 0.4 * max(0.0, (2.0 - sinr) / 20.0) + 0.3 * load * load))
        rtt = 18.0 + 2.0 * (d3 / 3e8 * 1000.0) + 8.0 * load + abs(gauss(self.rng, 3.0))
        jitter = abs(gauss(self.rng, 1.5)) + load * 4.0
        pci = (zlib.crc32(gnb.id.encode("utf-8")) + 1) % 1008
        return ServingCell(
            cell_id=f"{gnb.id}-CELL", gnb_id=gnb.id, pci=pci, sector=0,
            rsrp_dbm=rsrp, sinr_db=sinr, distance_m=d3,
            rtt_ms=rtt, jitter_ms=jitter, loss=loss,
            ul_kbps=2000.0 * (1.0 - loss) * (1.0 - 0.5 * load),
            dl_kbps=8000.0 * (1.0 - loss) * (1.0 - 0.5 * load),
        )

    # ------------------------------------------------------------------
    def _tick_uav(self, ctx, uav) -> None:
        candidates = [c for g in self.gnbs if (c := self._candidate(ctx, uav, g)) is not None]
        if not candidates:
            old = self.attached.pop(uav.uav_id, None)
            self.serving.pop(uav.uav_id, None)
            if old is not None:
                ctx.emit("uu.attach", uav.uav_id, f"uav:{uav.uav_id}", {
                    "node_id": uav.uav_id, "node_kind": "uav", "event": "detach",
                    "gnb_id": old, "cell_id": f"{old}-CELL", "rrc_state": "idle",
                })
            return

        best = max(candidates, key=lambda c: c.rsrp_dbm)
        old = self.serving.get(uav.uav_id)
        if old is not None and old.gnb_id != best.gnb_id \
                and old.rsrp_dbm + 3.0 >= best.rsrp_dbm:
            # 3 dB 迟滞：避免乒乓切换，但保留旧小区的最新测量。
            best = old

        changed = old is None or old.cell_id != best.cell_id
        if old is not None and not changed:
            # 同小区：刷新测量值，不触发切换；handover 只在本周期为真。
            old.rsrp_dbm, old.sinr_db = best.rsrp_dbm, best.sinr_db
            old.distance_m = best.distance_m
            old.rtt_ms, old.jitter_ms, old.loss = best.rtt_ms, best.jitter_ms, best.loss
            old.ul_kbps, old.dl_kbps = best.ul_kbps, best.dl_kbps
            old.handover = False
            best = old
        best.handover = bool(changed and old is not None)
        if changed:
            self.serving[uav.uav_id] = best
            self.attached[uav.uav_id] = best.gnb_id
            airspace = getattr(ctx, "airspace", None)
            if airspace is not None:
                airspace.mark_attached(uav.uav_id)
            if old is None:
                ctx.emit("uu.attach", uav.uav_id, f"uav:{uav.uav_id}", {
                    "node_id": uav.uav_id, "node_kind": "uav", "event": "attach",
                    "gnb_id": best.gnb_id, "cell_id": best.cell_id,
                    "pci": best.pci, "rrc_state": "connected",
                    "rsrp_dbm": round(best.rsrp_dbm, 2), "sinr_db": round(best.sinr_db, 2),
                })
            else:
                self.just_handover.add(uav.uav_id)
                ctx.emit("uu.handover", uav.uav_id, f"uav:{uav.uav_id}", {
                    "node_id": uav.uav_id, "node_kind": "uav",
                    "from_gnb": old.gnb_id, "to_gnb": best.gnb_id,
                    "from_cell": old.cell_id, "to_cell": best.cell_id,
                    "event": "handover",
                    "interruption_ms": round(32.0 + abs(gauss(self.rng, 2.0)), 2),
                })

        if ctx.t - self._last_session.get(uav.uav_id, -1e9) >= 0.5:
            self._last_session[uav.uav_id] = ctx.t
            seq = self._session_seq.get(uav.uav_id, 0)
            self._session_seq[uav.uav_id] = seq + 1
            ctx.emit("uu.session", uav.uav_id, f"uav:{uav.uav_id}", {
                "node_id": uav.uav_id, "node_kind": "uav",
                "gnb_id": best.gnb_id, "cell_id": best.cell_id,
                "pdu_session_id": f"PS-{uav.uav_id}",
                "session_seq": seq, "5qi": 82, "dnn": "uav-c2",
                "latency_ms": round(best.rtt_ms, 2),
                "rsrp_dbm": round(best.rsrp_dbm, 2),
                "sinr_db": round(best.sinr_db, 2),
                "loss": round(best.loss, 4),
                "attached": len(self.attached),
            })

    # ------------------------------------------------------------------
    def tick(self, ctx) -> None:
        t = ctx.t
        self.just_handover.clear()
        for v in ctx.vehicles.values():
            if not is_equipped(v.vid, self.scene.vehicles.equipped_ratio):
                continue
            gnb = self.serving_gnb(v)
            if gnb is None:
                old = self.attached.pop(v.vid, None)
                if old is not None:
                    ctx.emit("uu.attach", v.vid, f"veh:{v.vid}", {
                        "node_id": v.vid, "event": "detach", "gnb_id": old,
                        "cell_id": f"{old}-CELL", "rrc_state": "idle",
                    })
                continue

            old = self.attached.get(v.vid)
            if old is None:
                self.attached[v.vid] = gnb.id
                self._session_seq[v.vid] = 1
                self._last_session[v.vid] = -1e9
                ctx.emit("uu.attach", v.vid, f"veh:{v.vid}", {
                    "node_id": v.vid, "event": "attach", "gnb_id": gnb.id,
                    "cell_id": f"{gnb.id}-CELL", "rrc_state": "connected",
                })
            elif old != gnb.id:
                self.attached[v.vid] = gnb.id
                ctx.emit("uu.handover", v.vid, f"veh:{v.vid}", {
                    "node_id": v.vid, "from_gnb": old, "to_gnb": gnb.id,
                    "from_cell": f"{old}-CELL", "to_cell": f"{gnb.id}-CELL",
                    "event": "handover",
                    "interruption_ms": round(float(self.rng.uniform(8.0, 25.0)), 2),
                })

            if t - self._last_session.get(v.vid, -1e9) >= 2.0:
                self._last_session[v.vid] = t
                seq = self._session_seq.get(v.vid, 0)
                self._session_seq[v.vid] = seq + 1
                d = distance(v.x, v.y, gnb.x, gnb.y)
                ctx.emit("uu.session", v.vid, f"veh:{v.vid}", {
                    "node_id": v.vid, "gnb_id": gnb.id,
                    "cell_id": f"{gnb.id}-CELL",
                    "pdu_session_id": f"PS-{v.vid}", "session_seq": seq,
                    "5qi": 79, "latency_ms": round(2.0 + d / 100.0, 2),
                    "attached": len(self.attached),
                })
        for uav in ctx.uavs.values():
            self._tick_uav(ctx, uav)
