"""机载导航、指令校验与 C2 仲裁。

导航估计只消费 GNSS/INS，不读 AirspaceBackend 真值；控制量写回
``AirspaceBackend.apply_setpoint``，下一 tick 生效。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from ..config import SceneCfg
from ..world.airspace import Setpoint


@dataclass(slots=True)
class NavEstimate:
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0
    vx: float = 0.0
    vy: float = 0.0
    vz: float = 0.0
    quality: float = 0.0
    source: str = "gnss"
    age_s: float = 0.0
    hdop: float = 1.0
    num_sats: int = 12


@dataclass(slots=True)
class UavCommand:
    uav_id: str
    cmd: str
    params: dict[str, Any] = field(default_factory=dict)
    seq: int = 0
    nonce: str = ""
    issued_at: float = 0.0
    issued_by: str = "pilot:unknown"
    plan_id: str = ""
    auth_result: str = "pass"
    direction: str = "ul"

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "UavCommand":
        return cls(
            uav_id=str(d.get("uav_id", "")),
            cmd=str(d.get("cmd", "")),
            params=dict(d.get("params") or {}),
            seq=int(d.get("seq", 0)),
            nonce=str(d.get("nonce", "")),
            issued_at=float(d.get("issued_at", 0.0)),
            issued_by=str(d.get("issued_by", "pilot:unknown")),
            plan_id=str(d.get("plan_id", "")),
            auth_result=str(d.get("auth_result", "pass")),
            direction=str(d.get("direction", "ul")),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "uav_id": self.uav_id, "cmd": self.cmd, "params": self.params,
            "seq": self.seq, "nonce": self.nonce, "issued_at": self.issued_at,
            "issued_by": self.issued_by, "plan_id": self.plan_id,
            "auth_result": self.auth_result, "direction": self.direction,
        }


class CommandVerifier:
    """设备侧可独立完成的校验；计划/围栏由 UTM 侧负责。"""

    REQUIRED = ("uav_id", "cmd", "seq", "nonce", "issued_at", "plan_id")
    TTL_S = 5.0
    REPLAY_WINDOW_S = 60.0

    def __init__(self) -> None:
        self._seen: dict[tuple[str, int], float] = {}

    def verify(self, cmd: UavCommand, ctx, uav=None) -> str:
        for name in self.REQUIRED:
            value = getattr(cmd, name)
            if value is None or value == "":
                return "fail"
        if cmd.auth_result in ("fail", "expired", "replay"):
            return cmd.auth_result
        age = float(ctx.t) - float(cmd.issued_at)
        if age > self.TTL_S:
            return "expired"
        if age < -1.0:
            return "fail"
        key = (cmd.uav_id, cmd.seq)
        last = self._seen.get(key)
        if last is not None and ctx.t - last <= self.REPLAY_WINDOW_S:
            return "replay"
        self._seen[key] = float(ctx.t)
        if len(self._seen) > 5000:
            cutoff = ctx.t - self.REPLAY_WINDOW_S
            self._seen = {k: v for k, v in self._seen.items() if v >= cutoff}
        return "pass"


class UavNavigator:
    """导航估计 + 航路跟随 + C2 指令仲裁。"""

    def __init__(self, scene: SceneCfg) -> None:
        self.scene = scene
        self.estimates: dict[str, NavEstimate] = {}
        self.verifier = CommandVerifier()
        self.inbox: list[UavCommand] = []
        self.active: dict[str, UavCommand] = {}
        self._active_t: dict[str, float] = {}
        self._last_reject: dict[str, str] = {}
        self._cmd_seq: dict[str, int] = {}
        self._verified: set[tuple[str, int]] = set()

    # ------------------------------------------------------------------
    def ingest_gnss(self, uav_id: str, meas: dict[str, Any]) -> None:
        est = self.estimates.get(uav_id)
        if est is None:
            est = NavEstimate(
                x=float(meas.get("x", 0.0)), y=float(meas.get("y", 0.0)),
                z=float(meas.get("z", meas.get("alt_m", 0.0))),
                vx=float(meas.get("vx", 0.0)), vy=float(meas.get("vy", 0.0)),
                vz=float(meas.get("vz", 0.0)), quality=0.7,
                source="gnss", age_s=0.0,
                hdop=float(meas.get("hdop", 1.0)),
                num_sats=int(meas.get("num_sats", 12)),
            )
            self.estimates[uav_id] = est
            return
        hdop = float(meas.get("hdop", 1.0))
        sats = int(meas.get("num_sats", 12))
        alpha = 0.6
        if hdop > 2.0 or sats < 8:
            alpha = 0.3
        if est.quality < 0.2:
            alpha = max(alpha, 0.75)
        est.x = alpha * float(meas.get("x", est.x)) + (1 - alpha) * est.x
        est.y = alpha * float(meas.get("y", est.y)) + (1 - alpha) * est.y
        est.z = alpha * float(meas.get("z", est.z)) + (1 - alpha) * est.z
        est.vx = alpha * float(meas.get("vx", est.vx)) + (1 - alpha) * est.vx
        est.vy = alpha * float(meas.get("vy", est.vy)) + (1 - alpha) * est.vy
        est.vz = alpha * float(meas.get("vz", est.vz)) + (1 - alpha) * est.vz
        est.hdop = hdop
        est.num_sats = sats
        est.age_s = 0.0
        est.quality = min(0.99, est.quality + 0.1 * alpha)
        est.source = "gnss"

    def enqueue(self, cmd: UavCommand, verified: bool = False) -> None:
        if verified:
            self._verified.add((cmd.uav_id, cmd.seq))
        self.inbox.append(cmd)

    def estimate(self, uav_id: str) -> NavEstimate | None:
        return self.estimates.get(uav_id)

    # ------------------------------------------------------------------
    def tick(self, ctx) -> None:
        airspace = ctx.extras.get("airspace")
        if airspace is None:
            airspace = getattr(ctx, "airspace", None)
        if airspace is None:
            return

        for uav_id, uav in ctx.uavs.items():
            est = self.estimates.get(uav_id)
            if est is None:
                continue
            dt = ctx.step_s
            est.x += est.vx * dt
            est.y += est.vy * dt
            est.z += est.vz * dt
            est.age_s += dt
            est.quality = max(0.0, est.quality * (0.98 if est.age_s < 0.5 else 0.9))

            self._apply_commands(ctx, uav_id, airspace)

            sp = self._auto_setpoint(ctx, uav_id, uav, est, airspace)
            airspace.apply_setpoint(uav_id, sp)

    # ------------------------------------------------------------------
    def _apply_commands(self, ctx, uav_id: str, airspace) -> None:
        # C2 指令已由 UavLayer 校验并写入 inbox；这里只仲裁与落地。
        for cmd in [c for c in self.inbox if c.uav_id == uav_id]:
            self.inbox.remove(cmd)
            key = (cmd.uav_id, cmd.seq)
            if key in self._verified:
                self._verified.discard(key)
                result = "pass"
            else:
                result = self.verifier.verify(cmd, ctx)
            if result != "pass":
                self._last_reject[uav_id] = result
                ctx.emit("uav.c2", "uav", f"uav:{uav_id}", {
                    **cmd.to_dict(), "status": result, "delay_ms": 0.0, "lost": False,
                })
                continue
            self._last_reject.pop(uav_id, None)
            self.active[uav_id] = cmd
            self._active_t[uav_id] = float(ctx.t)

        cmd = self.active.get(uav_id)
        if cmd is None:
            return
        ttl = float(cmd.params.get("ttl_s", 30.0) or 30.0)
        if ctx.t - self._active_t.get(uav_id, ctx.t) > ttl:
            self.active.pop(uav_id, None)
            return
        if cmd.cmd == "rtl":
            airspace.set_mode(uav_id, "rtl", "c2")
        elif cmd.cmd in ("abort",):
            airspace.set_mode(uav_id, "rtl", "abort")
        elif cmd.cmd == "land":
            airspace.set_mode(uav_id, "land", "c2")
        elif cmd.cmd == "hover":
            # 保持当前位置：写一个 hover setpoint，由 _auto_setpoint 选择
            pass
        elif cmd.cmd == "goto":
            # 目标点由 _auto_setpoint 读取 active.params
            pass
        elif cmd.cmd == "release":
            # 投放由 LogisticsLayer 消费；导航层只保留指令证据
            pass

    def _auto_setpoint(self, ctx, uav_id: str, uav, est: NavEstimate,
                       airspace) -> Setpoint:
        cmd = self.active.get(uav_id)
        if cmd is not None and cmd.cmd not in ("rtl", "abort", "land"):
            if cmd.cmd == "hover":
                return Setpoint(est.x, est.y, est.z, speed_mps=0.0,
                                climb_mps=0.0, mode="hover", source="nav",
                                reason=cmd.cmd)
            if cmd.cmd == "goto":
                p = cmd.params
                return Setpoint(
                    float(p.get("x", est.x)), float(p.get("y", est.y)),
                    float(p.get("z", est.z)),
                    speed_mps=float(p.get("speed_mps", 10.0)),
                    mode="goto", source="nav", reason=cmd.cmd,
                )

        target = airspace.target_of(uav_id)
        if target is None:
            return Setpoint(est.x, est.y, est.z, speed_mps=0.0,
                            climb_mps=0.0, mode="hover", source="nav")
        speed = 15.0
        climb = 3.0
        rt = airspace.runtime(uav_id)
        if rt is not None:
            speed = rt.type_cfg.max_speed_mps
            climb = rt.type_cfg.climb_mps
        if uav.phase in ("HOLD", "HOVER_DROP", "LANDED", "PARKED", "RECHARGE",
                         "PRECHECK", "ATTACH", "AUTHORIZED", "EMERGENCY_LAND"):
            speed = 0.0
        if uav.phase in ("DESCENT",):
            climb = -2.5
        return Setpoint(target.x, target.y, target.z, speed_mps=speed,
                        climb_mps=climb, mode="auto", source="nav")

    # ------------------------------------------------------------------
    def inject(self, cmd: UavCommand) -> None:
        """攻击/测试：直接投递一条未校验指令。"""
        self.inbox.append(cmd)

    def snapshot(self) -> dict[str, Any]:
        return {
            "estimates": {k: {"x": round(v.x, 2), "y": round(v.y, 2),
                              "z": round(v.z, 2), "quality": round(v.quality, 3),
                              "age_s": round(v.age_s, 2)}
                          for k, v in self.estimates.items()},
            "active_c2": {k: v.to_dict() for k, v in self.active.items()},
        }
