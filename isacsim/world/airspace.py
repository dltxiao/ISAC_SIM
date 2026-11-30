"""低空三维世界模型：UAV 真值、任务状态机、运动学、能量与静态几何。

设计边界：
- 本模块只维护“真值”，不发射记录、不判决攻击；
- 观测由 ``LowAltSensingLayer`` / ``UavLayer`` / ``UtmLayer`` 产生；
- 固定步长、按 UAV 派生 RNG，不使用墙钟，保证同 seed 可复现。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from ..config import (AirspaceCfg, CorridorCfg, DeliveryPointCfg, DockCfg,
                      GeofenceCfg, MissionCfg, SceneCfg, UavFleetCfg,
                      UavTypeCfg, ConfigError)
from ..core.rng import gauss, rng_for
from .geometry import bearing_deg, distance, wrap180


# ---------------------------------------------------------------------------
# 状态与运行时
# ---------------------------------------------------------------------------
@dataclass(slots=True)
class UavState:
    uav_id: str
    mission_id: str
    phase: str
    t: float
    x: float
    y: float
    z: float
    vx: float
    vy: float
    vz: float
    heading_deg: float
    pitch_deg: float
    roll_deg: float
    battery_pct: float
    energy_wh: float
    flight_mode: str
    link_state: str
    rid_state: str
    payload_kg: float
    seq: int = 0

    @property
    def alt_agl_m(self) -> float:
        return max(0.0, self.z)

    @property
    def speed_mps(self) -> float:
        return math.sqrt(self.vx * self.vx + self.vy * self.vy + self.vz * self.vz)


@dataclass(slots=True)
class IntruderState:
    """非合作目标：无 C2/RID，仅作为 ISAC 真值/监管告警源。"""
    uav_id: str
    x: float
    y: float
    z: float
    vx: float
    vy: float
    vz: float
    heading_deg: float
    rcs_dbsm: float
    rid: bool = False
    target_cls: str = "intruder"
    cooperative: bool = False
    seq: int = 0


@dataclass(slots=True)
class Setpoint:
    target_x: float | None = None
    target_y: float | None = None
    target_z: float | None = None
    speed_mps: float | None = None
    climb_mps: float | None = None
    mode: str | None = None          # auto/goto/hover/rtl/land/...
    source: str = "nav"
    reason: str = ""


@dataclass(slots=True)
class RoutePoint:
    x: float
    y: float
    z: float
    phase: str


@dataclass
class UavRuntime:
    state: UavState
    type_cfg: UavTypeCfg
    mission: MissionCfg
    dock: DockCfg
    corridor: CorridorCfg
    drop: DeliveryPointCfg
    route: list[RoutePoint]
    target_idx: int = 0
    phase_t0: float = 0.0
    setpoint: Setpoint | None = None
    rng: Any = None
    attached: bool = False
    authorized: bool = False
    hover_until: float | None = None
    landed_at: float | None = None
    last_target: tuple[float, float, float] | None = None
    notes: list[str] = field(default_factory=list)
    completed: bool = False


# ---------------------------------------------------------------------------
# 几何辅助
# ---------------------------------------------------------------------------
def _point_in_polygon(px: float, py: float, poly: list[list[float]]) -> bool:
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = float(poly[i][0]), float(poly[i][1])
        x2, y2 = float(poly[(i + 1) % n][0]), float(poly[(i + 1) % n][1])
        if (y1 > py) != (y2 > py):
            xin = (x2 - x1) * (py - y1) / (y2 - y1 + 1e-12) + x1
            if px < xin:
                inside = not inside
    return inside


def _segment_aabb_intersect(p0, p1, b: dict[str, float]) -> bool:
    """3D 线段与轴对齐长方体求交（slab 法）；建筑按 yaw=0 的 AABB 近似。"""
    tmin, tmax = 0.0, 1.0
    for axis, (lo, hi) in enumerate((
            (b["x"] - b["w"] / 2, b["x"] + b["w"] / 2),
            (b["y"] - b["d"] / 2, b["y"] + b["d"] / 2),
            (0.0, b["h"]))):
        a, c = p0[axis], p1[axis]
        if abs(c - a) < 1e-9:
            if a < lo or a > hi:
                return False
            continue
        t1, t2 = (lo - a) / (c - a), (hi - a) / (c - a)
        if t1 > t2:
            t1, t2 = t2, t1
        tmin, tmax = max(tmin, t1), min(tmax, t2)
        if tmin > tmax:
            return False
    return True


# ---------------------------------------------------------------------------
# AirspaceBackend
# ---------------------------------------------------------------------------
class AirspaceBackend:
    ARRIVE_RADIUS_M = 8.0
    HOVER_RADIUS_M = 2.0
    WIND_DRIFT_GAIN = 0.2
    CONFLICT_H_M = 30.0
    CONFLICT_V_M = 10.0

    def __init__(self, scene: SceneCfg) -> None:
        if scene.airspace is None or scene.uavs is None:
            raise ConfigError("AirspaceBackend 需要 airspace 与 uavs 配置")
        self.scene = scene
        self.cfg: AirspaceCfg = scene.airspace
        self.fleet: UavFleetCfg = scene.uavs
        self.t = 0.0
        self.started = False
        self.notes: list[str] = []
        self._runtimes: dict[str, UavRuntime] = {}
        self._docks: dict[str, DockCfg] = {d.id: d for d in self.cfg.docks}
        self._corridors: dict[str, CorridorCfg] = {c.id: c for c in self.cfg.corridors}
        self._drops: dict[str, DeliveryPointCfg] = {d.id: d for d in self.cfg.delivery_points}
        self._fences: dict[str, GeofenceCfg] = {g.id: g for g in self.cfg.geofences}
        self._conflicts: list[dict[str, Any]] = []
        self._intruders: dict[str, IntruderState] = {}

    # ------------------------------------------------------------------
    def start(self) -> None:
        if self.started:
            return
        types = {t.id: t for t in self.fleet.types}
        items = {u.id: u for u in self.fleet.fleet}
        missions = {m.uav: m for m in self.fleet.missions}
        for uav_id, item in items.items():
            mission = missions.get(uav_id)
            if mission is None:
                raise ConfigError(f"UAV {uav_id} 没有分配任务")
            dock = self._docks[mission.dock]
            corridor = self._corridors[mission.corridor]
            drop = self._drops[mission.drop]
            type_cfg = types[item.type]
            route = self._build_route(dock, corridor, drop)
            z0 = dock.z
            phase = "PARKED"
            target_idx = 0
            energy = type_cfg.battery_wh
            x, y = dock.x, dock.y
            if mission.initial == "airborne" or self.fleet.initial == "airborne":
                wp = corridor.waypoints[0]
                x, y, z0 = float(wp[0]), float(wp[1]), float(wp[2])
                phase = "CRUISE"
                target_idx = next((i for i, p in enumerate(route) if p.phase == "CRUISE"), 0)
                energy = type_cfg.battery_wh * 0.8
            st = UavState(
                uav_id=uav_id, mission_id=mission.id, phase=phase, t=self.t,
                x=x, y=y, z=z0, vx=0.0, vy=0.0, vz=0.0,
                heading_deg=0.0, pitch_deg=0.0, roll_deg=0.0,
                battery_pct=100.0 * energy / type_cfg.battery_wh,
                energy_wh=energy, flight_mode="auto", link_state="ok",
                rid_state="on", payload_kg=(mission.payload_kg
                                            if mission.payload_kg is not None
                                            else drop.payload_kg),
            )
            self._runtimes[uav_id] = UavRuntime(
                state=st, type_cfg=type_cfg, mission=mission, dock=dock,
                corridor=corridor, drop=drop, route=route, target_idx=target_idx,
                phase_t0=self.t, rng=rng_for(self.scene.seed, f"airspace:{uav_id}"),
                last_target=(x, y, z0),
            )
        for cfg in self.cfg.intruders:
            if cfg.id in self._intruders:
                raise ConfigError(f"非合作目标 id 重复：{cfg.id}")
            h = math.radians(cfg.heading_deg)
            self._intruders[cfg.id] = IntruderState(
                uav_id=cfg.id, x=cfg.x, y=cfg.y, z=cfg.z,
                vx=math.cos(h) * cfg.speed_mps,
                vy=math.sin(h) * cfg.speed_mps, vz=0.0,
                heading_deg=cfg.heading_deg, rcs_dbsm=cfg.rcs_dbsm,
                rid=cfg.rid,
            )
        self.started = True

    def close(self) -> None:
        self.started = False

    # ------------------------------------------------------------------
    def _build_route(self, dock: DockCfg, corridor: CorridorCfg,
                     drop: DeliveryPointCfg) -> list[RoutePoint]:
        """按“dock → 走廊入口 → 沿走廊到投放点 → 反向返航”生成航路。

        同一走廊可能从两端使用：先找离 dock / drop 最近的航路点，再按方向
        截取走廊段，避免 DOCK-02 的 UAV 反向飞回走廊起点。
        """
        wps = list(corridor.waypoints)
        if not wps:
            return []
        def nearest(x: float, y: float) -> int:
            return min(range(len(wps)), key=lambda i: math.hypot(
                float(wps[i][0]) - x, float(wps[i][1]) - y))
        i_dock = nearest(dock.x, dock.y)
        i_drop = nearest(drop.x, drop.y)
        if i_dock <= i_drop:
            leg = wps[i_dock:i_drop + 1]
        else:
            leg = list(reversed(wps[i_drop:i_dock + 1]))
        route = [RoutePoint(dock.x, dock.y, max(5.0, dock.z), "TAKEOFF")]
        for j, wp in enumerate(leg):
            route.append(RoutePoint(
                float(wp[0]), float(wp[1]), float(wp[2]),
                "CLIMB" if j == 0 else "CRUISE"))
        route.append(RoutePoint(drop.x, drop.y, drop.z, "APPROACH"))
        route.append(RoutePoint(drop.x, drop.y, drop.z, "HOVER_DROP"))
        for wp in reversed(leg):
            route.append(RoutePoint(float(wp[0]), float(wp[1]), float(wp[2]), "RETURN"))
        route.append(RoutePoint(dock.x, dock.y, max(5.0, dock.z), "DESCENT"))
        route.append(RoutePoint(dock.x, dock.y, dock.z, "DESCENT"))
        return route

    @property
    def bounds(self):
        return self.cfg.bounds

    # ------------------------------------------------------------------
    def uavs(self) -> dict[str, UavState]:
        return {k: r.state for k, r in self._runtimes.items()}

    def runtime(self, uav_id: str) -> UavRuntime | None:
        return self._runtimes.get(uav_id)

    def intruders(self) -> dict[str, IntruderState]:
        return {k: v for k, v in self._intruders.items()}

    def docks(self) -> dict[str, DockCfg]:
        return dict(self._docks)

    def apply_setpoint(self, uav_id: str, sp: Setpoint) -> None:
        rt = self._runtimes.get(uav_id)
        if rt is None:
            return
        rt.setpoint = sp

    def set_mode(self, uav_id: str, mode: str, reason: str = "") -> None:
        rt = self._runtimes.get(uav_id)
        if rt is None:
            return
        mode = mode.lower()
        if mode in ("rtl", "return"):
            rt.state.phase = "RTL"
            rt.state.flight_mode = "rtl"
            rt.phase_t0 = self.t
        elif mode in ("emergency", "emergency_land", "land"):
            rt.state.phase = "EMERGENCY_LAND" if mode != "land" else "DESCENT"
            rt.state.flight_mode = "emergency"
            rt.phase_t0 = self.t
        elif mode in ("hold", "hover"):
            if rt.state.phase not in ("PARKED", "LANDED", "EMERGENCY_LAND"):
                rt.state.phase = "HOLD"
            rt.state.flight_mode = "manual"
            rt.phase_t0 = self.t
        if reason:
            rt.notes.append(f"{self.t:.2f}:{mode}:{reason}")

    def mark_attached(self, uav_id: str) -> None:
        rt = self._runtimes.get(uav_id)
        if rt is not None:
            rt.attached = True

    def authorize(self, uav_id: str) -> None:
        rt = self._runtimes.get(uav_id)
        if rt is not None:
            rt.authorized = True

    def set_link(self, uav_id: str, state: str) -> None:
        rt = self._runtimes.get(uav_id)
        if rt is not None:
            rt.state.link_state = state

    def set_rid(self, uav_id: str, state: str) -> None:
        rt = self._runtimes.get(uav_id)
        if rt is not None:
            rt.state.rid_state = state

    # ------------------------------------------------------------------
    def target_of(self, uav_id: str) -> RoutePoint | None:
        rt = self._runtimes.get(uav_id)
        if rt is None or not rt.route:
            return None
        if rt.target_idx >= len(rt.route):
            return rt.route[-1]
        return rt.route[rt.target_idx]

    def remaining_route(self, uav_id: str) -> list[RoutePoint]:
        """当前航路点及之后的航路；供 UTM 4D 预测/调配只读使用。"""
        rt = self._runtimes.get(uav_id)
        if rt is None or not rt.route:
            return []
        idx = min(max(0, rt.target_idx), len(rt.route) - 1)
        return list(rt.route[idx:])

    def corridor_of(self, uav_id: str) -> CorridorCfg | None:
        rt = self._runtimes.get(uav_id)
        return rt.corridor if rt is not None else None

    # ------------------------------------------------------------------
    def step(self, t: float | None = None) -> None:
        if not self.started:
            self.start()
        if t is not None:
            self.t = float(t)
        dt = self.scene.step_s
        for rt in self._runtimes.values():
            self._transition(rt)
            self._integrate(rt, dt)
            self._advance(rt)
            self._safety(rt)
            rt.state.t = self.t
            rt.state.seq += 1
        for intr in self._intruders.values():
            intr.x += intr.vx * dt
            intr.y += intr.vy * dt
            intr.z += intr.vz * dt
            b = self.cfg.bounds
            if intr.x < b.xmin or intr.x > b.xmax:
                intr.vx = -intr.vx
                intr.x = min(b.xmax, max(b.xmin, intr.x))
                intr.heading_deg = math.degrees(math.atan2(intr.vy, intr.vx)) % 360.0
            if intr.y < b.ymin or intr.y > b.ymax:
                intr.vy = -intr.vy
                intr.y = min(b.ymax, max(b.ymin, intr.y))
                intr.heading_deg = math.degrees(math.atan2(intr.vy, intr.vx)) % 360.0
            intr.seq += 1
        self._conflicts = self._find_conflicts()

    # ------------------------------------------------------------------
    def _transition(self, rt: UavRuntime) -> None:
        st = rt.state
        if st.phase == "PARKED" and not rt.completed:
            st.phase = "PRECHECK"
            rt.phase_t0 = self.t
        elif st.phase == "PRECHECK" and self.t - rt.phase_t0 >= 0.3:
            st.phase = "ATTACH"
            rt.phase_t0 = self.t
        elif st.phase == "ATTACH" and rt.attached:
            st.phase = "AUTHORIZED"
            rt.phase_t0 = self.t
        elif st.phase == "AUTHORIZED" and rt.authorized:
            st.phase = "TAKEOFF"
            rt.target_idx = 0
            rt.phase_t0 = self.t
        elif st.phase == "LANDED":
            if rt.landed_at is None:
                rt.landed_at = self.t
            if self.t - rt.landed_at >= 5.0:
                st.phase = "RECHARGE"
                rt.phase_t0 = self.t
        elif st.phase == "RECHARGE":
            # 简化：充电 10 s 回满；P0 主要用于事件闭环。
            frac = min(1.0, (self.t - rt.phase_t0) / 10.0)
            st.energy_wh = min(rt.type_cfg.battery_wh,
                               st.energy_wh + rt.type_cfg.battery_wh * frac * 0.2)
            st.battery_pct = 100.0 * st.energy_wh / rt.type_cfg.battery_wh
            if frac >= 1.0:
                st.phase = "PARKED"
                rt.phase_t0 = self.t
                rt.landed_at = None

    # ------------------------------------------------------------------
    def _target(self, rt: UavRuntime) -> tuple[float, float, float, str]:
        st = rt.state
        if st.phase == "RTL":
            return rt.dock.x, rt.dock.y, max(5.0, rt.dock.z), "RTL"
        if st.phase == "EMERGENCY_LAND":
            return st.x, st.y, max(0.0, rt.dock.z), "EMERGENCY_LAND"
        if st.phase == "HOLD":
            return st.x, st.y, st.z, "HOLD"
        if st.phase in ("PARKED", "PRECHECK", "ATTACH", "AUTHORIZED",
                        "LANDED", "RECHARGE"):
            return st.x, st.y, st.z, st.phase
        rp = self.target_of(st.uav_id)
        if rp is None:
            return rt.dock.x, rt.dock.y, rt.dock.z, "RTL"
        return rp.x, rp.y, rp.z, rp.phase

    # ------------------------------------------------------------------
    def _integrate(self, rt: UavRuntime, dt: float) -> None:
        st, tc = rt.state, rt.type_cfg
        tx, ty, tz, phase = self._target(rt)
        sp = rt.setpoint
        if sp is not None:
            if sp.target_x is not None:
                tx = sp.target_x
            if sp.target_y is not None:
                ty = sp.target_y
            if sp.target_z is not None:
                tz = sp.target_z

        dx, dy = tx - st.x, ty - st.y
        dh = math.hypot(dx, dy)
        vmax = tc.max_speed_mps
        if sp is not None and sp.speed_mps is not None:
            vmax = min(vmax, max(0.0, sp.speed_mps))
        if phase in ("HOLD", "HOVER_DROP", "LANDED", "PARKED", "RECHARGE",
                     "PRECHECK", "ATTACH", "AUTHORIZED"):
            vh = 0.0
        elif phase == "EMERGENCY_LAND":
            vh = 0.0
        else:
            vh = min(vmax, 0.6 * dh)
        ux, uy = (dx / dh, dy / dh) if dh > 1e-6 else (0.0, 0.0)
        vx_des, vy_des = ux * vh, uy * vh

        if sp is not None and sp.climb_mps is not None:
            vz_des = sp.climb_mps
            err_z = tz - st.z
            if abs(err_z) <= 0.5:
                vz_des = 0.0
            elif err_z * vz_des < 0:
                vz_des = max(-tc.descent_mps, min(tc.climb_mps, 0.8 * err_z))
            elif abs(vz_des) > abs(0.8 * err_z):
                vz_des = 0.8 * err_z
        elif phase == "EMERGENCY_LAND":
            vz_des = -tc.descent_mps
        elif phase in ("HOLD", "HOVER_DROP", "LANDED", "PARKED", "RECHARGE"):
            vz_des = 0.0
        else:
            vz_des = max(-tc.descent_mps, min(tc.climb_mps, 0.8 * (tz - st.z)))

        # 速度限幅 + 一阶加速度限制
        def approach(cur: float, des: float, limit: float) -> float:
            step = limit * dt
            if des > cur + step:
                return cur + step
            if des < cur - step:
                return cur - step
            return des

        st.vx = approach(st.vx, vx_des, tc.a_max_mps2)
        st.vy = approach(st.vy, vy_des, tc.a_max_mps2)
        st.vz = approach(st.vz, vz_des, tc.a_max_mps2)

        # 风：气象风向为“来向”，漂移取反；阵风按 UAV 固定 RNG。
        w = self.cfg.weather
        gust = gauss(rt.rng, max(0.0, w.gust_mps))
        wdir = math.radians(w.wind_dir_deg + 180.0)
        wind_x = math.cos(wdir) * (w.wind_speed_mps + gust) * self.WIND_DRIFT_GAIN
        wind_y = math.sin(wdir) * (w.wind_speed_mps + gust) * self.WIND_DRIFT_GAIN

        st.x += (st.vx + wind_x) * dt
        st.y += (st.vy + wind_y) * dt
        st.z += st.vz * dt
        st.z = max(0.0, st.z)

        # 空域边界：越界夹紧并记录，不静默丢状态。
        b = self.cfg.bounds
        if not (b.xmin <= st.x <= b.xmax and b.ymin <= st.y <= b.ymax):
            st.x = min(b.xmax, max(b.xmin, st.x))
            st.y = min(b.ymax, max(b.ymin, st.y))
            if "bounds_clamp" not in rt.notes:
                rt.notes.append("bounds_clamp")
        st.z = min(st.z, b.zmax)

        if dh > 0.2 or math.hypot(st.vx, st.vy) > 0.2:
            st.heading_deg = math.degrees(math.atan2(st.vy, st.vx)) % 360.0
        speed_h = math.hypot(st.vx, st.vy)
        st.pitch_deg = math.degrees(math.atan2(st.vz, max(0.1, speed_h)))
        st.roll_deg = 0.0

        power = {
            "TAKEOFF": 400.0, "CLIMB": 400.0, "CRUISE": 250.0,
            "APPROACH": 220.0, "HOVER_DROP": 300.0, "RETURN": 250.0,
            "DESCENT": 120.0, "HOLD": 300.0, "RTL": 260.0,
            "EMERGENCY_LAND": 180.0,
        }.get(st.phase, 120.0)
        payload_factor = 1.0 + 0.05 * max(0.0, st.payload_kg - 2.0)
        st.energy_wh = max(0.0, st.energy_wh - power * payload_factor * dt / 3600.0)
        st.battery_pct = 100.0 * st.energy_wh / tc.battery_wh

    # ------------------------------------------------------------------
    def _advance(self, rt: UavRuntime) -> None:
        st = rt.state
        if st.phase in ("PARKED", "PRECHECK", "ATTACH", "AUTHORIZED",
                        "LANDED", "RECHARGE", "HOLD", "RTL", "EMERGENCY_LAND"):
            if st.phase == "RTL" and math.hypot(st.x - rt.dock.x, st.y - rt.dock.y) < 10.0 \
                    and st.z <= max(6.0, rt.dock.z + 1.0):
                st.phase = "DESCENT"
                rt.target_idx = len(rt.route) - 2
            return
        if rt.target_idx >= len(rt.route):
            return
        rp = rt.route[rt.target_idx]
        dh = math.hypot(st.x - rp.x, st.y - rp.y)
        dv = abs(st.z - rp.z)
        if rp.phase == "HOVER_DROP":
            if rt.hover_until is None:
                rt.hover_until = self.t + rt.drop.hover_s
            if self.t < rt.hover_until:
                return
            # 悬停窗口结束即返航；风漂移不应把状态机卡在投放点。
            rt.hover_until = None
            rt.target_idx += 1
            if rt.target_idx >= len(rt.route):
                st.phase = "LANDED"
                st.flight_mode = "auto"
                rt.landed_at = self.t
                rt.completed = True
                return
            nxt = rt.route[rt.target_idx]
            st.phase = nxt.phase
            rt.phase_t0 = self.t
            return
        if dh > self.ARRIVE_RADIUS_M or dv > self.ARRIVE_RADIUS_M:
            return
        rt.hover_until = None
        rt.target_idx += 1
        if rt.target_idx >= len(rt.route):
            st.phase = "LANDED"
            st.flight_mode = "auto"
            rt.landed_at = self.t
            rt.completed = True
            return
        nxt = rt.route[rt.target_idx]
        st.phase = nxt.phase
        rt.phase_t0 = self.t

    # ------------------------------------------------------------------
    def _safety(self, rt: UavRuntime) -> None:
        st = rt.state
        if st.phase in ("PARKED", "PRECHECK", "ATTACH", "AUTHORIZED", "LANDED",
                        "RECHARGE", "EMERGENCY_LAND"):
            return
        if st.battery_pct <= 5.0:
            st.phase = "EMERGENCY_LAND"
            st.flight_mode = "emergency"
            rt.phase_t0 = self.t
            rt.notes.append(f"{self.t:.2f}:battery_emergency")
        elif st.battery_pct <= rt.type_cfg.reserve_pct and st.phase not in ("RTL",):
            st.phase = "RTL"
            st.flight_mode = "rtl"
            rt.phase_t0 = self.t
            rt.notes.append(f"{self.t:.2f}:battery_rtl")
        if st.link_state == "lost" and st.phase in ("CRUISE", "APPROACH", "RETURN"):
            st.phase = "RTL"
            st.flight_mode = "rtl"
            rt.phase_t0 = self.t
            rt.notes.append(f"{self.t:.2f}:link_lost_rtl")

    # ------------------------------------------------------------------
    def _find_conflicts(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        ids = list(self._runtimes)
        for i, a_id in enumerate(ids):
            a = self._runtimes[a_id].state
            if a.z <= 0.5:
                continue
            for b_id in ids[i + 1:]:
                b = self._runtimes[b_id].state
                if b.z <= 0.5:
                    continue
                dh = distance(a.x, a.y, b.x, b.y)
                dv = abs(a.z - b.z)
                if dh < self.CONFLICT_H_M and dv < self.CONFLICT_V_M:
                    out.append({"a": a_id, "b": b_id, "horizontal_m": round(dh, 2),
                                "vertical_m": round(dv, 2)})
        return out

    def conflicts(self) -> list[dict[str, Any]]:
        return list(self._conflicts)

    # ------------------------------------------------------------------
    def in_geofence(self, x: float, y: float, z: float) -> GeofenceCfg | None:
        for gf in self.cfg.geofences:
            if gf.z_min_m <= z <= gf.z_max_m and _point_in_polygon(x, y, gf.polygon):
                return gf
        return None

    def in_corridor(self, x: float, y: float, z: float,
                    corridor: CorridorCfg | None = None) -> bool:
        corridors = [corridor] if corridor is not None else list(self.cfg.corridors)
        for c in corridors:
            if not (c.z_min_m <= z <= c.z_max_m):
                continue
            for p0, p1 in zip(c.waypoints, c.waypoints[1:]):
                # 2D 点到线段距离
                vx, vy = p1[0] - p0[0], p1[1] - p0[1]
                seg2 = vx * vx + vy * vy
                t = 0.0 if seg2 < 1e-9 else max(
                    0.0, min(1.0, ((x - p0[0]) * vx + (y - p0[1]) * vy) / seg2))
                cx, cy = p0[0] + t * vx, p0[1] + t * vy
                if math.hypot(x - cx, y - cy) <= c.width_m / 2.0:
                    return True
        return False

    def building_los(self, p0: tuple[float, float, float],
                     p1: tuple[float, float, float]) -> bool:
        """True 表示视线被建筑遮挡。"""
        for b in self.cfg.buildings:
            if _segment_aabb_intersect(p0, p1, {
                    "x": b.x, "y": b.y, "w": b.w, "d": b.d, "h": b.h}):
                return True
        return False

    def nearest_dock(self, x: float, y: float) -> DockCfg | None:
        if not self._docks:
            return None
        return min(self._docks.values(), key=lambda d: math.hypot(d.x - x, d.y - y))

    def airspace_json(self) -> dict[str, Any]:
        return {
            "bounds": {
                "xmin": self.cfg.bounds.xmin, "ymin": self.cfg.bounds.ymin,
                "xmax": self.cfg.bounds.xmax, "ymax": self.cfg.bounds.ymax,
                "zmax": self.cfg.bounds.zmax,
            },
            "z_datum": self.cfg.z_datum,
            "weather": {
                "wind_speed_mps": self.cfg.weather.wind_speed_mps,
                "wind_dir_deg": self.cfg.weather.wind_dir_deg,
                "gust_mps": self.cfg.weather.gust_mps,
            },
            "docks": [{"id": d.id, "x": d.x, "y": d.y, "z": d.z,
                       "capacity": d.capacity, "charge_kw": d.charge_kw}
                      for d in self.cfg.docks],
            "corridors": [{"id": c.id, "width_m": c.width_m,
                           "z_min_m": c.z_min_m, "z_max_m": c.z_max_m,
                           "waypoints": c.waypoints} for c in self.cfg.corridors],
            "delivery_points": [{"id": d.id, "x": d.x, "y": d.y, "z": d.z,
                                 "hover_s": d.hover_s} for d in self.cfg.delivery_points],
            "geofences": [{"id": g.id, "type": g.type, "polygon": g.polygon,
                           "z_min_m": g.z_min_m, "z_max_m": g.z_max_m,
                           "auth_required": g.auth_required} for g in self.cfg.geofences],
            "buildings": [{"id": b.id, "x": b.x, "y": b.y, "w": b.w,
                           "d": b.d, "h": b.h, "yaw_deg": b.yaw_deg}
                          for b in self.cfg.buildings],
            "intruders": [{"id": i.uav_id, "x": i.x, "y": i.y, "z": i.z,
                           "rcs_dbsm": i.rcs_dbsm, "rid": i.rid}
                          for i in self._intruders.values()],
        }
