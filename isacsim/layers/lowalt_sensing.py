"""低空 ISAC 三维感知：检测、航迹生命周期、1 Hz 输出与延迟上报。

P0 边界：
- 每站独立检测/噪声，不做集中融合；
- 建筑遮挡用 AABB 近似；
- 输出帧默认 1 Hz，内部检测率由 ``rate_hz`` 控制（P0 仍按输出帧计算）。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from ..config import SceneCfg, SensorCfg
from ..core.rng import gauss, rng_for
from ..world.geometry import bearing_deg, wrap180


@dataclass
class Track:
    sensor_id: str
    entity: str
    track_id: str
    first_t: float
    last_t: float
    hits: int = 1
    misses: int = 0
    state: str = "recognizing"
    identity_state: str = "unassociated"
    sn: str | None = None
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0
    quality: float = 0.5


@dataclass
class IntruderView:
    """把 IntruderState 适配成 ISAC 检测循环需要的目标接口。"""
    uav_id: str
    x: float
    y: float
    z: float
    vx: float
    vy: float
    vz: float
    rcs_dbsm: float
    rotor_rpm: float = 0.0
    blades: int = 0
    cooperative: bool = False
    target_cls: str = "intruder"


@dataclass
class PendingEmit:
    due_t: float
    stream: str
    source: str
    entity: str
    payload: dict[str, Any]
    detect_t: float


class TrackManager:
    def __init__(self) -> None:
        self.tracks: dict[tuple[str, str], Track] = {}
        self._by_sensor: dict[str, set[str]] = {}

    def update(self, sensor_id: str, entity: str, obs: dict[str, Any], t: float,
               associate: bool = True) -> Track:
        key = (sensor_id, entity)
        tr = self.tracks.get(key)
        if tr is None:
            tr = Track(sensor_id=sensor_id, entity=entity,
                       track_id=f"TRK-{sensor_id}-{entity.replace(':', '-')}",
                       first_t=t, last_t=t, x=obs["pos_x"], y=obs["pos_y"], z=obs["pos_z"])
            self.tracks[key] = tr
            self._by_sensor.setdefault(sensor_id, set()).add(entity)
        tr.last_t = t
        tr.hits += 1
        tr.misses = 0
        tr.x, tr.y, tr.z = obs["pos_x"], obs["pos_y"], obs["pos_z"]
        tr.quality = min(0.99, 0.4 + 0.1 * min(5, tr.hits))
        if tr.hits >= 7 and tr.state == "recognizing":
            tr.state = "confirmed"
        if associate and t - tr.first_t >= 6.5 and tr.identity_state != "associated":
            tr.identity_state = "associated"
            tr.sn = f"SN-{entity.split(':')[-1]}"
        return tr

    def mark_missed(self, sensor_id: str, seen: set[str], t: float) -> list[Track]:
        lost: list[Track] = []
        for entity in self._by_sensor.get(sensor_id, set()):
            if entity in seen:
                continue
            tr = self.tracks.get((sensor_id, entity))
            if tr is None:
                continue
            tr.misses += 1
            if tr.misses >= 3 and tr.state != "lost":
                tr.state = "lost"
                lost.append(tr)
        return lost

    def state_of(self, sensor_id: str, entity: str) -> Track | None:
        return self.tracks.get((sensor_id, entity))


class LowAltSensingLayer:
    def __init__(self, scene: SceneCfg, report_delay_ms: float = 6580.0) -> None:
        self.scene = scene
        self.sensors: list[SensorCfg] = [
            s for s in scene.sensors
            if s.kind == "isac" and s.sensing and s.rate_hz > 0
        ]
        self.tracks = TrackManager()
        self.pending: list[PendingEmit] = []
        self.report_delay_ms = float(report_delay_ms)
        self._last_seq: dict[str, int] = {}
        self._frame_seq: dict[str, int] = {}
        self._rng: dict[str, Any] = {
            s.id: rng_for(scene.seed, f"isac:{s.id}") for s in self.sensors
        }
        self.last_objects: dict[str, list[dict[str, Any]]] = {}
        self.last_tracks: dict[str, dict[str, Any]] = {}

    # ------------------------------------------------------------------
    def _out_hz(self, sensor: SensorCfg) -> float:
        return float(sensor.output_hz or sensor.rate_hz)

    def _visible(self, ctx, sensor: SensorCfg, uav) -> bool:
        dx, dy, dz = uav.x - sensor.x, uav.y - sensor.y, uav.z - sensor.z
        r = math.sqrt(dx * dx + dy * dy + dz * dz)
        if r > sensor.range_m or r < 1.0:
            return False
        if not (-sensor.fov_deg / 2.0 <= wrap180(bearing_deg(dx, dy) - sensor.yaw_deg)
                <= sensor.fov_deg / 2.0):
            return False
        el = math.degrees(math.atan2(dz, max(1e-6, math.hypot(dx, dy)))) - sensor.tilt_deg
        if sensor.el_fov_deg is not None and abs(el) > sensor.el_fov_deg / 2.0:
            return False
        airspace = getattr(ctx, "airspace", None)
        if airspace is not None and airspace.building_los(
                (sensor.x, sensor.y, sensor.z), (uav.x, uav.y, uav.z)):
            return False
        return True

    def _measure(self, ctx, sensor: SensorCfg, uav, rng) -> tuple[dict[str, Any], float]:
        dx, dy, dz = uav.x - sensor.x, uav.y - sensor.y, uav.z - sensor.z
        rng_m = math.sqrt(dx * dx + dy * dy + dz * dz)
        az = wrap180(bearing_deg(dx, dy) - sensor.yaw_deg)
        el = math.degrees(math.atan2(dz, max(1e-6, math.hypot(dx, dy))))
        rcs = getattr(uav, "rcs_dbsm", None)
        if rcs is None:
            rt = getattr(ctx, "airspace", None).runtime(uav.uav_id) if getattr(ctx, "airspace", None) else None
            rcs = rt.type_cfg.rcs_dbsm if rt is not None else -18.0
        snr = (35.0 + 10.0 * math.log10(max(1e-4, 10 ** (rcs / 10.0)) / 0.05)
               - 40.0 * math.log10(max(1.0, rng_m) / 300.0)
               - self.scene.airspace.weather.rain_mm_h * rng_m / 1000.0
               + gauss(rng, 1.5))
        p_det = 1.0 / (1.0 + math.exp(-(snr - 6.0) / 2.5))

        sigma_h = 3.0 if rng.random() > 0.1 else 8.0
        nx = gauss(rng, sigma_h)
        ny = gauss(rng, sigma_h)
        nz = gauss(rng, 1.2)
        # 观测位置在真值基础上加噪声；航迹/objects 都用这个值。
        px, py, pz = uav.x + nx, uav.y + ny, uav.z + nz
        obs = {
            "pos_x": px, "pos_y": py, "pos_z": pz,
            "range_m": rng_m, "ground_range_m": math.hypot(dx, dy),
            "azimuth_deg": az, "elevation_deg": el, "snr_db": snr,
            "target_kind": "air", "alt_agl_m": max(0.0, pz),
            "rcs_dbsm": rcs,
        }
        return obs, p_det

    def _echo(self, ctx, sensor: SensorCfg, uav, obs: dict[str, Any], tr: Track,
              frame_seq: int, rng) -> dict[str, Any]:
        rt = None
        airspace = getattr(ctx, "airspace", None)
        if airspace is not None:
            rt = airspace.runtime(uav.uav_id)
        rpm = getattr(uav, "rotor_rpm", None)
        if rpm is None:
            rpm = rt.type_cfg.rotor_rpm if rt is not None else 5400.0
        blades = getattr(uav, "blades", None)
        if blades is None:
            blades = rt.type_cfg.blades if rt is not None else 2
        f_blade = rpm / 60.0 * blades
        micro = f_blade * (1.0 + 0.08 * math.sin(math.radians(obs["azimuth_deg"]))) + gauss(rng, 8.0)
        return {
            "sensor_id": sensor.id,
            "entity": f"uav:{uav.uav_id}",
            "frame_seq": frame_seq,
            "target_id": tr.track_id,
            "range_m": round(obs["range_m"], 2),
            "ground_range_m": round(obs["ground_range_m"], 2),
            "radial_vel_mps": round(uav.vx * math.cos(math.radians(obs["azimuth_deg"]))
                                    + uav.vy * math.sin(math.radians(obs["azimuth_deg"])), 2),
            "azimuth_deg": round(obs["azimuth_deg"], 2),
            "elevation_deg": round(obs["elevation_deg"], 2),
            "rcs_dbsm": round(obs["rcs_dbsm"], 2),
            "snr_db": round(obs["snr_db"], 2),
            "amplitude": round(0.2 + 0.8 / (1.0 + math.exp(-(obs["snr_db"] - 5.0))), 3),
            "phase_rad": round(float(rng.uniform(0, 2 * math.pi)), 3),
            "ts_offset_ms": round(float(sensor.offset_ms), 2),
            "target_kind": "air",
            "z": round(obs["pos_z"], 2),
            "alt_agl_m": round(obs["alt_agl_m"], 2),
            "micro_doppler_hz": round(micro, 1),
            "blade_flash": bool(blades > 0 and rng.random() < 0.35),
        }

    def _track_payload(self, sensor: SensorCfg, uav, obs, tr: Track,
                       frame_seq: int, detect_t: float) -> dict[str, Any]:
        return {
            "sensor_id": sensor.id,
            "entity": f"uav:{uav.uav_id}",
            "frame_seq": frame_seq,
            "target_id": tr.track_id,
            "pos_x": round(obs["pos_x"], 2), "pos_y": round(obs["pos_y"], 2),
            "pos_z": round(obs["pos_z"], 2),
            "x": round(obs["pos_x"], 2), "y": round(obs["pos_y"], 2),
            "range_m": round(obs["range_m"], 2),
            "azimuth_deg": round(obs["azimuth_deg"], 2),
            "elevation_deg": round(obs["elevation_deg"], 2),
            "target_kind": "air",
            "alt_agl_m": round(obs["alt_agl_m"], 2),
            "confidence": round(tr.quality, 3),
            "track_state": tr.state,
            "identity_state": tr.identity_state,
            "sn": tr.sn,
            "assoc_delay_ms": 6500 if tr.identity_state == "associated" else 0,
            "report_latency_ms": self.report_delay_ms,
            "detect_ts_ns": int(round(detect_t * 1e9)),
        }

    def _clutter_objects(self, sensor: SensorCfg, frame_seq: int, rng) -> tuple[list[dict[str, Any]], int, int]:
        """低仰角杂波与鸟：只进入 objects，不生成 UAV 航迹/身份。"""
        out: list[dict[str, Any]] = []
        n_clutter = int(rng.poisson(sensor.clutter_rate)) if sensor.clutter_rate > 0 else 0
        n_bird = int(rng.poisson(sensor.bird_rate)) if sensor.bird_rate > 0 else 0
        for i in range(n_clutter):
            r = float(rng.uniform(30.0, min(sensor.range_m, 500.0)))
            az = float(rng.uniform(-sensor.fov_deg / 2.0, sensor.fov_deg / 2.0))
            h = math.radians(sensor.yaw_deg + az)
            x = sensor.x + r * math.cos(h)
            y = sensor.y + r * math.sin(h)
            out.append({
                "entity": f"clutter:{sensor.id}:{frame_seq}:{i}",
                "object_id": f"CLT-{sensor.id}-{frame_seq}-{i}",
                "cls": "clutter", "target_kind": "clutter",
                "x": round(x, 2), "y": round(y, 2), "z": round(float(rng.uniform(0.0, 5.0)), 2),
                "alt_agl_m": round(float(rng.uniform(0.0, 5.0)), 2),
                "vx": 0.0, "vy": 0.0, "rcs_dbsm": -30.0,
                "micro_doppler_hz": 0.0, "term_id": None, "confidence": 0.1,
            })
        for i in range(n_bird):
            r = float(rng.uniform(50.0, min(sensor.range_m, 600.0)))
            az = float(rng.uniform(-sensor.fov_deg / 2.0, sensor.fov_deg / 2.0))
            h = math.radians(sensor.yaw_deg + az)
            x = sensor.x + r * math.cos(h)
            y = sensor.y + r * math.sin(h)
            vx, vy = float(rng.uniform(-8.0, 8.0)), float(rng.uniform(-8.0, 8.0))
            out.append({
                "entity": f"bird:{sensor.id}:{frame_seq}:{i}",
                "object_id": f"BRD-{sensor.id}-{frame_seq}-{i}",
                "cls": "bird", "target_kind": "bird",
                "x": round(x, 2), "y": round(y, 2),
                "z": round(float(rng.uniform(20.0, 80.0)), 2),
                "alt_agl_m": round(float(rng.uniform(20.0, 80.0)), 2),
                "vx": round(vx, 2), "vy": round(vy, 2), "rcs_dbsm": -30.0,
                "micro_doppler_hz": 0.0, "term_id": None, "confidence": 0.2,
            })
        return out, n_bird, n_clutter

    def _objects_entry(self, uav, obs, tr: Track) -> dict[str, Any]:
        return {
            "entity": f"uav:{uav.uav_id}",
            "object_id": tr.track_id,
            "cls": getattr(uav, "target_cls", "uav"),
            "target_kind": "air",
            "x": round(obs["pos_x"], 2), "y": round(obs["pos_y"], 2),
            "z": round(obs["pos_z"], 2),
            "alt_agl_m": round(obs["alt_agl_m"], 2),
            "vx": round(uav.vx, 2), "vy": round(uav.vy, 2),
            "rcs_dbsm": round(obs["rcs_dbsm"], 2),
            "micro_doppler_hz": round(
                (float(getattr(uav, "rotor_rpm", 0.0)) / 60.0
                 * int(getattr(uav, "blades", 0))), 1),
            "term_id": tr.sn,
        }

    # ------------------------------------------------------------------
    def tick(self, ctx) -> None:
        for sensor in self.sensors:
            hz = self._out_hz(sensor)
            seq = int(math.floor(ctx.t * hz + 1e-9))
            if seq <= self._last_seq.get(sensor.id, -1):
                continue
            self._last_seq[sensor.id] = seq
            detect_t = seq / hz
            frame_seq = self._frame_seq.get(sensor.id, 0)
            self._frame_seq[sensor.id] = frame_seq + 1
            rng = self._rng[sensor.id]
            objects: list[dict[str, Any]] = []
            echoes: list[tuple[dict[str, Any], Track, Any, dict[str, Any]]] = []
            seen: set[str] = set()
            targets = list(ctx.uavs.values())
            airspace = getattr(ctx, "airspace", None)
            if airspace is not None:
                for intr in airspace.intruders().values():
                    targets.append(IntruderView(
                        uav_id=intr.uav_id, x=intr.x, y=intr.y, z=intr.z,
                        vx=intr.vx, vy=intr.vy, vz=intr.vz,
                        rcs_dbsm=intr.rcs_dbsm, rotor_rpm=0.0, blades=0,
                        cooperative=False, target_cls="intruder",
                    ))
            for uav in targets:
                if not self._visible(ctx, sensor, uav):
                    continue
                obs, p_det = self._measure(ctx, sensor, uav, rng)
                if rng.random() > p_det:
                    continue
                entity = f"uav:{uav.uav_id}"
                seen.add(entity)
                tr = self.tracks.update(sensor.id, entity, obs, detect_t,
                                        associate=bool(getattr(uav, "cooperative", True)))
                echoes.append((self._echo(ctx, sensor, uav, obs, tr, frame_seq, rng),
                                tr, uav, obs))
                objects.append(self._objects_entry(uav, obs, tr))
            lost = self.tracks.mark_missed(sensor.id, seen, detect_t)
            for tr in lost:
                self.pending.append(PendingEmit(
                    due_t=ctx.t, stream="sensing.radar.track",
                    source=f"isac:{sensor.id}", entity=tr.entity,
                    payload={"target_id": tr.track_id, "track_state": "lost",
                             "entity": tr.entity, "report_latency_ms": self.report_delay_ms},
                    detect_t=detect_t,
                ))

            for echo, tr, uav, obs in echoes:
                self.pending.append(PendingEmit(
                    due_t=ctx.t + self.report_delay_ms / 1000.0,
                    stream="sensing.radar.echo", source=f"isac:{sensor.id}",
                    entity=echo["entity"], payload=echo, detect_t=detect_t,
                ))
                self.pending.append(PendingEmit(
                    due_t=ctx.t + self.report_delay_ms / 1000.0,
                    stream="sensing.radar.track", source=f"isac:{sensor.id}",
                    entity=echo["entity"],
                    payload=self._track_payload(sensor, uav, obs, tr, frame_seq, detect_t),
                    detect_t=detect_t,
                ))

            extra, n_bird, n_clutter = self._clutter_objects(sensor, frame_seq, rng)
            objects.extend(extra)
            self.last_objects[sensor.id] = objects
            frame_payload = {
                "sensor_id": sensor.id, "coverage_id": sensor.coverage_id,
                "frame_seq": frame_seq, "source_kind": "isac",
                "object_count": len(objects),
                "air_count": sum(1 for o in objects if o.get("target_kind") == "air"),
                "bird_count": n_bird, "clutter_count": n_clutter,
                "ground_count": 0,
                "clock_offset_ms": sensor.offset_ms, "drift_ppm": sensor.drift_ppm,
            }
            self.pending.append(PendingEmit(
                due_t=ctx.t + self.report_delay_ms / 1000.0,
                stream="sensing.frame", source=f"isac:{sensor.id}",
                entity=f"isac:{sensor.id}", payload=frame_payload, detect_t=detect_t,
            ))
            self.pending.append(PendingEmit(
                due_t=ctx.t + self.report_delay_ms / 1000.0,
                stream="sensing.objects", source=f"isac:{sensor.id}",
                entity=f"isac:{sensor.id}",
                payload={"sensor_id": sensor.id, "coverage_id": sensor.coverage_id,
                         "frame_seq": frame_seq, "source_kind": "isac",
                         "objects": objects},
                detect_t=detect_t,
            ))
        self.flush_due(ctx)

    # ------------------------------------------------------------------
    def flush_due(self, ctx) -> None:
        if not self.pending:
            return
        due = [p for p in self.pending if p.due_t <= ctx.t + 1e-9]
        if not due:
            return
        self.pending = [p for p in self.pending if p.due_t > ctx.t + 1e-9]
        for item in due:
            payload = dict(item.payload)
            payload.setdefault("detect_ts_ns", int(round(item.detect_t * 1e9)))
            payload.setdefault("report_latency_ms", self.report_delay_ms)
            ctx.emit(item.stream, item.source, item.entity, payload, t=item.detect_t)
            if item.stream == "sensing.radar.track" and payload.get("track_state") != "lost":
                self.last_tracks[item.entity] = payload
        if len(self.pending) > 5000:
            self.pending = self.pending[-5000:]
            if hasattr(ctx, "stats"):
                ctx.stats.note("lowalt.isac", "pending queue overflow")
