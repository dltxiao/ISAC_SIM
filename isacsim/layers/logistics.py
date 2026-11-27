"""物流平台：订单、投放确认与任务状态。"""
from __future__ import annotations

from typing import Any

from ..config import SceneCfg


class LogisticsLayer:
    def __init__(self, scene: SceneCfg) -> None:
        self.scene = scene
        self.orders: dict[str, dict[str, Any]] = {}
        self._created: set[str] = set()
        self._delivered: set[str] = set()
        self._phase_seen: dict[str, str] = {}

    def _mission(self, uav_id: str):
        for m in (self.scene.uavs.missions if self.scene.uavs else []):
            if m.uav == uav_id:
                return m
        return None

    def tick(self, ctx) -> None:
        airspace = getattr(ctx, "airspace", None)
        if airspace is None or self.scene.uavs is None:
            return
        for uav_id, uav in ctx.uavs.items():
            mission = self._mission(uav_id)
            if mission is None:
                continue
            order_id = f"ORD-{mission.id}"
            if order_id not in self._created:
                self._created.add(order_id)
                order = {
                    "order_id": order_id, "uav_id": uav_id,
                    "from": mission.dock, "to": mission.drop,
                    "payload_kg": uav.payload_kg, "priority": mission.priority,
                    "status": "created", "deadline_s": mission.deadline_s,
                    "reason": "",
                }
                self.orders[order_id] = order
                ctx.emit("logi.order", "logi:LOGI-01", f"uav:{uav_id}", order)

            prev = self._phase_seen.get(uav_id)
            if prev == uav.phase:
                continue
            self._phase_seen[uav_id] = uav.phase
            if uav.phase == "HOVER_DROP":
                self.orders[order_id]["status"] = "delivering"
                ctx.emit("logi.order", "logi:LOGI-01", f"uav:{uav_id}", dict(self.orders[order_id]))
                drop = next(d for d in self.scene.airspace.delivery_points if d.id == mission.drop)
                accuracy = max(0.0, ((uav.x - drop.x) ** 2 + (uav.y - drop.y) ** 2) ** 0.5)
                payload = {
                    "order_id": order_id, "uav_id": uav_id, "drop_id": drop.id,
                    "hover_t0": round(ctx.t, 3), "drop_t": round(ctx.t + 0.5, 3),
                    "accuracy_m": round(accuracy, 2), "status": "delivered",
                }
                self._delivered.add(order_id)
                self.orders[order_id]["status"] = "delivered"
                ctx.emit("logi.delivery", "logi:LOGI-01", f"uav:{uav_id}", payload)
                ctx.emit("logi.order", "logi:LOGI-01", f"uav:{uav_id}",
                         dict(self.orders[order_id]))
            elif uav.phase in ("RTL", "ABORT", "EMERGENCY_LAND"):
                self.orders[order_id]["status"] = "delayed"
                self.orders[order_id]["reason"] = uav.phase.lower()
                ctx.emit("logi.order", "logi:LOGI-01", f"uav:{uav_id}", dict(self.orders[order_id]))

    def snapshot(self) -> dict[str, Any]:
        return {"orders": list(self.orders.values())}
