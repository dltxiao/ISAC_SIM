"""UTM 4D 航迹调配：短时轨迹预测、4D 间隔检测与机动选择。

设计边界：
- 只做语义级 4D（位置 + 时间），不做气动/性能包线优化；
- 预测使用当前速度、剩余航路与固定步长，不读墙钟；
- 输出“机动建议”，由 ``UtmLayer`` 转成合法 C2 指令与计划修订；
- 不改 ``AirspaceBackend`` 真值，不直接写 UAV 状态。
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Iterable

from ..world.airspace import RoutePoint, UavState

# 冲突门限与 AirspaceBackend 保持一致；这里独立定义，便于 UTM 侧解释。
H_SEP_M = 30.0
V_SEP_M = 10.0
ARRIVE_RADIUS_M = 5.0


@dataclass(frozen=True)
class TrajPoint:
    t: float
    x: float
    y: float
    z: float

    def as_dict(self) -> dict[str, float]:
        return {"t": round(self.t, 2), "x": round(self.x, 2),
                "y": round(self.y, 2), "z": round(self.z, 2)}


@dataclass(frozen=True)
class Separation:
    min_h: float
    min_v: float
    min_3d: float
    t_min: float
    conflict: bool


@dataclass(frozen=True)
class Conflict4D:
    a: str
    b: str
    t_loss: float
    horizontal_m: float
    vertical_m: float
    distance_m: float


@dataclass(frozen=True)
class Maneuver:
    uav_id: str
    peer: str
    kind: str                  # speed / altitude / hold
    speed_mps: float
    altitude_m: float
    hold_s: float
    t_loss: float
    before_m: float
    after_m: float
    reason: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "uav_id": self.uav_id, "peer": self.peer, "maneuver": self.kind,
            "speed_mps": round(self.speed_mps, 2),
            "altitude_m": round(self.altitude_m, 2),
            "hold_s": self.hold_s,
            "t_loss_s": round(self.t_loss, 2),
            "separation_before_m": round(self.before_m, 2),
            "separation_after_m": round(self.after_m, 2),
            "reason": self.reason,
        }


# ---------------------------------------------------------------------------
# 预测
# ---------------------------------------------------------------------------
def predict_trajectory(state: UavState, route: Iterable[RoutePoint], *,
                       horizon_s: float = 20.0, dt: float = 1.0,
                       speed_mps: float | None = None,
                       climb_mps: float | None = None,
                       z_offset: float = 0.0,
                       hold_s: float = 0.0) -> list[TrajPoint]:
    """按剩余航路预测 ``horizon_s`` 内的 4D 位置。

    ``hold_s > 0`` 时先在当前位置悬停，再继续航路；用于评估“等待”机动是否
    能在时间上错开冲突。预测不引入风/随机量，保证同输入同输出。
    """
    route_list = list(route)
    if not route_list:
        return []
    x, y, z = float(state.x), float(state.y), float(state.z)
    speed = max(0.5, float(speed_mps if speed_mps is not None else state.speed_mps))
    climb = float(climb_mps if climb_mps is not None else state.vz)
    if abs(climb) < 1e-6:
        climb = 0.0
    idx = 0
    out: list[TrajPoint] = [TrajPoint(0.0, x, y, z + z_offset)]
    steps = max(1, int(math.ceil(horizon_s / dt)))
    hold_steps = max(0, int(math.ceil(max(0.0, hold_s) / dt)))
    for step in range(1, steps + 1):
        t = step * dt
        if step <= hold_steps:
            out.append(TrajPoint(t, x, y, z + z_offset))
            continue
        if idx >= len(route_list):
            out.append(TrajPoint(t, x, y, z + z_offset))
            continue
        rp = route_list[idx]
        tx, ty, tz = float(rp.x), float(rp.y), float(rp.z)
        dx, dy = tx - x, ty - y
        dh = math.hypot(dx, dy)
        if dh <= ARRIVE_RADIUS_M:
            idx += 1
            out.append(TrajPoint(t, x, y, z + z_offset))
            continue
        vh = min(speed, dh / dt)
        x += dx / dh * vh * dt
        y += dy / dh * vh * dt
        dv = tz - z
        if abs(dv) <= 0.5:
            z = tz
        elif climb == 0.0:
            z += max(-3.0, min(3.0, dv)) * dt
        else:
            z += max(-abs(climb), min(abs(climb), dv)) * dt
        if math.hypot(x - tx, y - ty) <= ARRIVE_RADIUS_M and abs(z - tz) <= 0.5:
            idx += 1
        out.append(TrajPoint(t, x, y, z + z_offset))
    return out


# ---------------------------------------------------------------------------
# 间隔检测
# ---------------------------------------------------------------------------
def separation(a: list[TrajPoint], b: list[TrajPoint]) -> Separation:
    min_h = min_v = min_3d = float("inf")
    t_min = 0.0
    for pa, pb in zip(a, b):
        h = math.hypot(pa.x - pb.x, pa.y - pb.y)
        v = abs(pa.z - pb.z)
        d = math.sqrt(h * h + v * v)
        if d < min_3d:
            min_3d, min_h, min_v, t_min = d, h, v, pa.t
    conflict = min_h < H_SEP_M and min_v < V_SEP_M
    return Separation(min_h=min_h, min_v=min_v, min_3d=min_3d,
                      t_min=t_min, conflict=conflict)


def find_conflicts(trajs: dict[str, list[TrajPoint]]) -> list[Conflict4D]:
    ids = sorted(trajs)
    out: list[Conflict4D] = []
    for i, a in enumerate(ids):
        if not trajs[a] or trajs[a][0].z <= 1.0:
            continue
        for b in ids[i + 1:]:
            if not trajs[b] or trajs[b][0].z <= 1.0:
                continue
            sep = separation(trajs[a], trajs[b])
            if not sep.conflict:
                continue
            out.append(Conflict4D(
                a=a, b=b, t_loss=sep.t_min,
                horizontal_m=sep.min_h, vertical_m=sep.min_v,
                distance_m=sep.min_3d,
            ))
    out.sort(key=lambda c: (c.t_loss, c.a, c.b))
    return out


# ---------------------------------------------------------------------------
# 机动选择
# ---------------------------------------------------------------------------
_PHASE_RANK = {
    "EMERGENCY_LAND": 0, "RTL": 1, "APPROACH": 2, "HOVER_DROP": 2,
    "CRUISE": 3, "RETURN": 3, "DESCENT": 4, "HOLD": 4,
    "TAKEOFF": 5, "CLIMB": 5,
}


def _priority(state: UavState) -> tuple[int, str]:
    """值越大越“可让行”；紧急/返航保持优先。"""
    return (_PHASE_RANK.get(state.phase, 3), str(state.uav_id))


def _other(c: Conflict4D, uid: str) -> str:
    return c.b if c.a == uid else c.a


def _max_offset_ok(traj: list[TrajPoint], z_off: float,
                   z_min: float, z_max: float) -> bool:
    if abs(z_off) < 1e-6:
        return True
    return all(z_min <= p.z <= z_max for p in traj)


def choose_maneuver(conflict: Conflict4D, states: dict[str, UavState],
                    routes: dict[str, list[RoutePoint]],
                    corridor: dict[str, tuple[float, float]] | None = None,
                    *, dt: float = 1.0) -> Maneuver | None:
    """为一对冲突选一个机动；优先调速，其次高度，最后悬停。"""
    a, b = states.get(conflict.a), states.get(conflict.b)
    if a is None or b is None:
        return None
    # 让“优先级低”的一方机动；双方同优先级时按 ID 稳定选择。
    uid = max((conflict.a, conflict.b), key=lambda u: _priority(states[u]))
    peer = _other(conflict, uid)
    me, other = states[uid], states[peer]
    route = routes.get(uid) or []
    other_route = routes.get(peer) or []
    if not route or not other_route:
        return None
    zmin, zmax = (corridor or {}).get(uid, (0.0, 1e9))
    base_other = predict_trajectory(other, other_route, dt=dt)
    base_me = predict_trajectory(me, route, dt=dt)

    # 1) 调速：降低本机速度，让出时间窗。
    for factor in ((0.5, 0.35, 0.2) if me.speed_mps > 1.0 else ()):
        cand = predict_trajectory(me, route, dt=dt, speed_mps=me.speed_mps * factor)
        sep = separation(cand, base_other)
        if not sep.conflict:
            return Maneuver(
                uav_id=uid, peer=peer, kind="speed",
                speed_mps=me.speed_mps * factor, altitude_m=me.z,
                hold_s=0.0, t_loss=conflict.t_loss,
                before_m=conflict.distance_m, after_m=sep.min_3d,
                reason=f"speed×{factor:.2f}",
            )

    # 2) 高度：爬升/下降一个间隔层，保持水平航路。
    for off in (20.0, -20.0, 30.0, -30.0):
        if not _max_offset_ok(base_me, off, zmin, zmax):
            continue
        cand = predict_trajectory(me, route, dt=dt, z_offset=off)
        sep = separation(cand, base_other)
        if not sep.conflict:
            return Maneuver(
                uav_id=uid, peer=peer, kind="altitude",
                speed_mps=me.speed_mps, altitude_m=me.z + off,
                hold_s=0.0, t_loss=conflict.t_loss,
                before_m=conflict.distance_m, after_m=sep.min_3d,
                reason=f"alt{off:+.0f}m",
            )

    # 3) 悬停等待：在当前位置等一个时间片，再继续航路。
    for hold in (8.0, 5.0):
        cand = predict_trajectory(me, route, dt=dt, hold_s=hold)
        sep = separation(cand, base_other)
        if not sep.conflict:
            return Maneuver(
                uav_id=uid, peer=peer, kind="hold",
                speed_mps=0.0, altitude_m=me.z, hold_s=hold,
                t_loss=conflict.t_loss,
                before_m=conflict.distance_m, after_m=sep.min_3d,
                reason=f"hold{hold:.0f}s",
            )

    # 4) 兜底：选最大垂直间隔层，至少降低碰撞概率。
    best = None
    for off in (30.0, -30.0, 20.0, -20.0):
        if not _max_offset_ok(base_me, off, zmin, zmax):
            continue
        cand = predict_trajectory(me, route, dt=dt, z_offset=off)
        sep = separation(cand, base_other)
        if best is None or sep.min_3d > best[0]:
            best = (sep.min_3d, off, sep)
    if best is not None:
        d, off, sep = best
        return Maneuver(
            uav_id=uid, peer=peer, kind="altitude",
            speed_mps=me.speed_mps, altitude_m=me.z + off,
            hold_s=0.0, t_loss=conflict.t_loss,
            before_m=conflict.distance_m, after_m=sep.min_3d,
            reason=f"fallback alt{off:+.0f}m",
        )
    return None


def choose_maneuvers(conflicts: list[Conflict4D],
                     states: dict[str, UavState],
                     routes: dict[str, list[RoutePoint]],
                     corridors: dict[str, tuple[float, float]] | None = None,
                     *, limit: int = 2, dt: float = 1.0) -> list[Maneuver]:
    """按时间排序选最多 ``limit`` 个机动；同一 UAV 只机动一次。"""
    out: list[Maneuver] = []
    used: set[str] = set()
    for c in conflicts:
        if len(out) >= limit:
            break
        if c.a in used or c.b in used:
            continue
        m = choose_maneuver(c, states, routes, corridors, dt=dt)
        if m is None:
            continue
        out.append(m)
        used.add(m.uav_id)
    return out
