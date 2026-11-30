"""场景配置：数据类 + YAML 载入 + 校验。"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent


class ConfigError(ValueError):
    """配置不合法。"""


@dataclass
class SensorCfg:
    id: str
    kind: str = "rsu"            # rsu / gnb
    x: float = 0.0
    y: float = 0.0
    z: float = 6.0
    yaw_deg: float = 0.0         # 数学约定：0=+x 方向，逆时针为正
    fov_deg: float = 120.0
    range_m: float = 220.0
    rate_hz: float = 10.0
    offset_ms: float = 0.0       # 时钟偏移
    drift_ppm: float = 0.0       # 时钟漂移
    bias_m: float = 0.0          # 标定残差
    coverage_id: str | None = None
    sensing: bool = True         # 是否参与感知
    el_fov_deg: float | None = None  # 俯仰视场；isac 必填
    tilt_deg: float = 0.0        # 俯仰下倾/上仰
    freq_ghz: float = 3.5
    rcs_ref_dbsm: float = -13.0
    output_hz: float | None = None   # 对外航迹率；None=rate_hz
    clutter_rate: float = 0.0       # 每输出帧的杂波目标数（Poisson 均值）
    bird_rate: float = 0.0          # 每输出帧的鸟目标数（Poisson 均值）

    def __post_init__(self) -> None:
        if self.rate_hz <= 0:
            raise ConfigError(f"传感器 {self.id} 的 rate_hz 必须为正")
        if self.range_m <= 0:
            raise ConfigError(f"传感器 {self.id} 的 range_m 必须为正")
        if self.kind == "isac" and self.el_fov_deg is None:
            raise ConfigError(f"isac 传感器 {self.id} 必须配置 el_fov_deg")
        if self.el_fov_deg is not None and not (0 < self.el_fov_deg <= 180):
            raise ConfigError(f"传感器 {self.id} 的 el_fov_deg 必须在 (0,180] 内")
        if not (-90.0 <= self.tilt_deg <= 90.0):
            raise ConfigError(f"传感器 {self.id} 的 tilt_deg 必须在 [-90,90] 内")
        if self.freq_ghz <= 0:
            raise ConfigError(f"传感器 {self.id} 的 freq_ghz 必须为正")
        if self.clutter_rate < 0 or self.bird_rate < 0:
            raise ConfigError(f"传感器 {self.id} 的 clutter_rate/bird_rate 不能为负")
        if self.output_hz is not None:
            if self.output_hz <= 0:
                raise ConfigError(f"传感器 {self.id} 的 output_hz 必须为正")
            if self.output_hz > self.rate_hz + 1e-9:
                raise ConfigError(f"传感器 {self.id} 的 output_hz 不能大于 rate_hz")
        if self.coverage_id is None:
            self.coverage_id = f"{self.id}-COV"


@dataclass
class StreamCfg:
    jsonl: bool = True
    gzip: bool = False
    parquet: bool = False
    graph: bool = True
    rdm: bool = False
    echo: bool = True
    lowalt: bool = True


@dataclass
class VehicleCfg:
    max: int = 80
    equipped_ratio: float = 0.9
    adas_ratio: float = 0.6


@dataclass
class CoreCfg:
    """语义级核心网配置；不依赖 Open5GS/UERANSIM。"""

    enabled: bool = True
    plmn: str = "00101"
    dnn: str = "v2x"
    snssai: str = "01-000001"
    ip_pool: str = "10.45.0.0/16"
    # 按“单路口边缘切片”标定：一辆车一次注册、正常背景 <1 注册/s，
    # 因此 800/s 已足够宽裕，同时让 A5 的信令风暴能在 3 s 内打满。
    amf_capacity_tps: float = 800.0
    smf_capacity_sps: float = 600.0
    upf_capacity_mbps: float = 10000.0
    nef_capacity_qps: float = 1000.0
    auth_capacity_tps: float = 3000.0
    queue_capacity: int = 300        # 每 NF 的排队深度（消息数）
    # N6 可路由的数据网络白名单：合法割接（DN-02）不算攻击，EVIL 也不在名单里。
    allowed_dns: list[str] = field(default_factory=lambda: ["dn:DN-01", "dn:DN-02"])

    def __post_init__(self) -> None:
        if self.amf_capacity_tps <= 0 or self.smf_capacity_sps <= 0:
            raise ConfigError("核心网容量必须为正")
        if self.queue_capacity <= 0:
            raise ConfigError("core.queue_capacity 必须为正")
        if not self.plmn or not self.dnn or not self.snssai:
            raise ConfigError("core 的 plmn/dnn/snssai 不能为空")


@dataclass
class PlatformCfg:
    """语义级 V2X 平台配置；不接真实平台。"""

    enabled: bool = True
    api_qps: float = 1000.0
    token_ttl_s: float = 3600.0
    tenants: list[str] = field(default_factory=lambda: ["city-a"])
    audit: bool = True
    dispatch: bool = True

    def __post_init__(self) -> None:
        if self.api_qps <= 0:
            raise ConfigError("platform.api_qps 必须为正")
        if self.token_ttl_s <= 0:
            raise ConfigError("platform.token_ttl_s 必须为正")
        if not self.tenants:
            raise ConfigError("platform.tenants 不能为空")


@dataclass
class SumoCfg:
    enabled: bool = True


@dataclass
class WorldCfg:
    sumo: SumoCfg = field(default_factory=SumoCfg)


@dataclass
class BoundsCfg:
    xmin: float = 0.0
    ymin: float = 0.0
    xmax: float = 2000.0
    ymax: float = 1500.0
    zmax: float = 300.0

    def __post_init__(self) -> None:
        if not (self.xmin < self.xmax and self.ymin < self.ymax and self.zmax > 0):
            raise ConfigError("airspace.bounds 必须满足 xmin<xmax、ymin<ymax、zmax>0")


@dataclass
class WeatherCfg:
    wind_speed_mps: float = 5.0
    wind_dir_deg: float = 225.0
    gust_mps: float = 2.0
    rain_mm_h: float = 0.0
    visibility_m: float = 8000.0

    def __post_init__(self) -> None:
        if self.wind_speed_mps < 0 or self.gust_mps < 0:
            raise ConfigError("weather 风速/阵风不能为负")


@dataclass
class BuildingCfg:
    id: str
    x: float
    y: float
    w: float
    d: float
    h: float
    yaw_deg: float = 0.0

    def __post_init__(self) -> None:
        if self.w <= 0 or self.d <= 0 or self.h <= 0:
            raise ConfigError(f"建筑 {self.id} 的 w/d/h 必须为正")


@dataclass
class DockCfg:
    id: str
    x: float
    y: float
    z: float = 0.0
    capacity: int = 4
    charge_kw: float = 20.0

    def __post_init__(self) -> None:
        if self.capacity <= 0:
            raise ConfigError(f"起降场 {self.id} 的 capacity 必须为正")


@dataclass
class CorridorCfg:
    id: str
    width_m: float = 80.0
    z_min_m: float = 50.0
    z_max_m: float = 120.0
    bidirectional: bool = True
    waypoints: list[list[float]] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.width_m <= 0:
            raise ConfigError(f"航路 {self.id} 的 width_m 必须为正")
        if self.z_min_m >= self.z_max_m:
            raise ConfigError(f"航路 {self.id} 的 z_min_m 必须小于 z_max_m")
        if len(self.waypoints) < 2:
            raise ConfigError(f"航路 {self.id} 至少需要 2 个航路点")
        for wp in self.waypoints:
            if len(wp) != 3:
                raise ConfigError(f"航路 {self.id} 的航路点必须是 [x,y,z]")


@dataclass
class DeliveryPointCfg:
    id: str
    x: float
    y: float
    z: float = 15.0
    hover_s: float = 20.0
    payload_kg: float = 2.5
    geofence_id: str | None = None

    def __post_init__(self) -> None:
        if self.hover_s < 0:
            raise ConfigError(f"投放点 {self.id} 的 hover_s 不能为负")


@dataclass
class GeofenceCfg:
    id: str
    type: str = "no_fly"
    polygon: list[list[float]] = field(default_factory=list)
    z_min_m: float = 0.0
    z_max_m: float = 150.0
    auth_required: bool = True

    def __post_init__(self) -> None:
        if len(self.polygon) < 3:
            raise ConfigError(f"围栏 {self.id} 至少需要 3 个点")
        for pt in self.polygon:
            if len(pt) < 2:
                raise ConfigError(f"围栏 {self.id} 的点必须是 [x,y]")
        if self.z_min_m >= self.z_max_m:
            raise ConfigError(f"围栏 {self.id} 的 z_min_m 必须小于 z_max_m")


@dataclass
class IntruderCfg:
    id: str
    x: float
    y: float
    z: float = 60.0
    speed_mps: float = 8.0
    heading_deg: float = 0.0
    rcs_dbsm: float = -18.0
    rid: bool = False

    def __post_init__(self) -> None:
        if self.speed_mps < 0:
            raise ConfigError(f"非合作目标 {self.id} 的 speed_mps 不能为负")


@dataclass
class UavTypeCfg:
    id: str
    cls: str = "multirotor"
    max_speed_mps: float = 15.0
    climb_mps: float = 3.0
    descent_mps: float = 2.5
    rcs_dbsm: float = -18.0
    rotor_rpm: float = 5400.0
    blades: int = 2
    battery_wh: float = 500.0
    payload_kg: float = 3.0
    reserve_pct: float = 20.0
    a_max_mps2: float = 1.5

    def __post_init__(self) -> None:
        if self.max_speed_mps <= 0 or self.climb_mps <= 0 or self.descent_mps <= 0:
            raise ConfigError(f"机型 {self.id} 的速度必须为正")
        if self.battery_wh <= 0:
            raise ConfigError(f"机型 {self.id} 的 battery_wh 必须为正")
        if not (0 <= self.reserve_pct < 100):
            raise ConfigError(f"机型 {self.id} 的 reserve_pct 必须在 [0,100) 内")


@dataclass
class FleetItemCfg:
    id: str
    type: str = "LOGI-M350"
    dock: str = ""
    initial: str = "parked"


@dataclass
class MissionCfg:
    id: str
    uav: str
    dock: str
    corridor: str
    drop: str
    priority: int = 1
    deadline_s: float = 420.0
    initial: str = "parked"
    payload_kg: float | None = None


@dataclass
class UavFleetCfg:
    max: int = 8
    types: list[UavTypeCfg] = field(default_factory=list)
    fleet: list[FleetItemCfg] = field(default_factory=list)
    missions: list[MissionCfg] = field(default_factory=list)
    initial: str = "parked"

    def __post_init__(self) -> None:
        if self.max <= 0:
            raise ConfigError("uavs.max 必须为正")
        if self.max > 32:
            raise ConfigError("uavs.max 不能超过 32")


@dataclass
class AirspaceCfg:
    bounds: BoundsCfg = field(default_factory=BoundsCfg)
    z_datum: str = "ground"
    weather: WeatherCfg = field(default_factory=WeatherCfg)
    buildings: list[BuildingCfg] = field(default_factory=list)
    docks: list[DockCfg] = field(default_factory=list)
    corridors: list[CorridorCfg] = field(default_factory=list)
    delivery_points: list[DeliveryPointCfg] = field(default_factory=list)
    geofences: list[GeofenceCfg] = field(default_factory=list)
    intruders: list[IntruderCfg] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.z_datum not in ("ground", "ellipsoid"):
            raise ConfigError("airspace.z_datum 必须是 ground/ellipsoid")


@dataclass
class StateCfg:
    snapshot_hz: float = 2.0
    window_s: float = 5.0
    feature_set: str = "v1"
    normalize: str = "robust"

    def __post_init__(self) -> None:
        if not (0.5 <= self.snapshot_hz <= 10.0):
            raise ConfigError("state.snapshot_hz 必须在 [0.5,10] 内")
        if self.window_s <= 0:
            raise ConfigError("state.window_s 必须为正")


@dataclass
class ChainCfg:
    templates: list[str] = field(default_factory=lambda: ["U1", "U2", "U3", "U4", "U5", "U6"])
    max_hops: int = 5
    window_s: float = 10.0
    root_cause: str = "earliest_explainable"

    def __post_init__(self) -> None:
        if not (2 <= self.max_hops <= 10):
            raise ConfigError("chain.max_hops 必须在 [2,10] 内")
        if self.window_s <= 0:
            raise ConfigError("chain.window_s 必须为正")


@dataclass
class DefenseCfg:
    enabled: bool = True
    policy: str = "chain_then_rule"
    collateral_limit: int = 3
    recovery: str = "auto"
    response_budget_ms: float = 2000.0

    def __post_init__(self) -> None:
        if self.collateral_limit < 0:
            raise ConfigError("defense.collateral_limit 不能为负")
        if self.response_budget_ms <= 0:
            raise ConfigError("defense.response_budget_ms 必须为正")


@dataclass
class SceneCfg:
    name: str = "arterial"
    seed: int = 11
    duration_s: float = 60.0
    step_s: float = 0.05
    net: str = "assets/nets/arterial/net.net.xml"
    route: str = "assets/routes/arterial.rou.xml"
    sensors: list[SensorCfg] = field(default_factory=list)
    static_objects: list[dict[str, Any]] = field(default_factory=list)
    map: dict[str, Any] = field(default_factory=dict)
    vehicles: VehicleCfg = field(default_factory=VehicleCfg)
    streams: StreamCfg = field(default_factory=StreamCfg)
    core: CoreCfg = field(default_factory=CoreCfg)
    platform: PlatformCfg = field(default_factory=PlatformCfg)
    profile: str = "iov"          # iov / lowalt / mixed
    world: WorldCfg = field(default_factory=WorldCfg)
    airspace: AirspaceCfg | None = None
    uavs: UavFleetCfg | None = None
    state: StateCfg = field(default_factory=StateCfg)
    chain: ChainCfg = field(default_factory=ChainCfg)
    defense: DefenseCfg = field(default_factory=DefenseCfg)
    attacks: list[dict[str, Any]] = field(default_factory=list)
    publish: str | None = None    # 例如 udp://127.0.0.1:9001（可选）

    def asset(self, rel: str) -> Path:
        p = Path(rel)
        return p if p.is_absolute() else ROOT / p

    def validate(self) -> None:
        if self.step_s <= 0 or self.step_s > 0.1:
            raise ConfigError("step_s 必须在 (0, 0.1] 内")
        if self.duration_s <= 0:
            raise ConfigError("duration_s 必须为正")
        if not self.sensors:
            raise ConfigError("场景必须至少配置一个传感器")
        for s in self.sensors:
            if s.rate_hz > 1.0 / self.step_s + 1e-9:
                raise ConfigError(
                    f"传感器 {s.id} 的 rate_hz={s.rate_hz} 超过步长允许的 {1 / self.step_s:.0f} Hz"
                )
        if self.vehicles.max <= 0:
            raise ConfigError("vehicles.max 必须为正")
        if self.profile not in ("iov", "lowalt", "mixed"):
            raise ConfigError("profile 必须是 iov/lowalt/mixed")
        if self.profile == "iov":
            if self.airspace is not None or self.uavs is not None:
                raise ConfigError("iov 场景不能配置 airspace/uavs")
            return
        if self.airspace is None or self.uavs is None:
            raise ConfigError(f"{self.profile} 场景必须配置 airspace 与 uavs")
        if self.profile == "mixed" and not self.world.sumo.enabled:
            raise ConfigError("mixed 场景必须启用 world.sumo")
        self._validate_lowalt()

    def _validate_lowalt(self) -> None:
        air, fleet = self.airspace, self.uavs
        assert air is not None and fleet is not None
        b = air.bounds
        if not air.docks:
            raise ConfigError("低空场景至少配置一个 dock")
        if not air.corridors:
            raise ConfigError("低空场景至少配置一条 corridor")
        if not air.delivery_points:
            raise ConfigError("低空场景至少配置一个 delivery_point")
        dock_ids = {d.id for d in air.docks}
        corridor_ids = {c.id for c in air.corridors}
        drop_ids = {d.id for d in air.delivery_points}
        fence_ids = {g.id for g in air.geofences}
        if len(dock_ids) != len(air.docks) or len(corridor_ids) != len(air.corridors):
            raise ConfigError("dock/corridor id 不能重复")
        for d in air.docks:
            if not (b.xmin <= d.x <= b.xmax and b.ymin <= d.y <= b.ymax):
                raise ConfigError(f"dock {d.id} 不在空域边界内")
        for c in air.corridors:
            if c.z_max_m > b.zmax:
                raise ConfigError(f"corridor {c.id} 的高度带超出空域 zmax")
            for x, y, z in c.waypoints:
                if not (b.xmin <= x <= b.xmax and b.ymin <= y <= b.ymax and 0 <= z <= b.zmax):
                    raise ConfigError(f"corridor {c.id} 的航路点超出空域")
        intruder_ids: set[str] = set()
        for i in air.intruders:
            if i.id in intruder_ids:
                raise ConfigError(f"intruder id 重复：{i.id}")
            intruder_ids.add(i.id)
            if not (b.xmin <= i.x <= b.xmax and b.ymin <= i.y <= b.ymax and 0 <= i.z <= b.zmax):
                raise ConfigError(f"intruder {i.id} 不在空域内")
        for d in air.delivery_points:
            if not (b.xmin <= d.x <= b.xmax and b.ymin <= d.y <= b.ymax and d.z <= b.zmax):
                raise ConfigError(f"delivery_point {d.id} 不在空域内")
            if d.geofence_id and d.geofence_id not in fence_ids:
                raise ConfigError(f"delivery_point {d.id} 引用不存在的围栏 {d.geofence_id}")
        types = {t.id for t in fleet.types}
        if not types:
            raise ConfigError("uavs.types 不能为空")
        uav_ids = {u.id for u in fleet.fleet}
        if not uav_ids:
            raise ConfigError("uavs.fleet 不能为空")
        if len(uav_ids) != len(fleet.fleet):
            raise ConfigError("uavs.fleet 的 id 不能重复")
        for u in fleet.fleet:
            if u.type not in types:
                raise ConfigError(f"UAV {u.id} 引用不存在的机型 {u.type}")
            if u.dock and u.dock not in dock_ids:
                raise ConfigError(f"UAV {u.id} 引用不存在的 dock {u.dock}")
        mission_ids: set[str] = set()
        for m in fleet.missions:
            if m.id in mission_ids:
                raise ConfigError(f"任务 id 重复：{m.id}")
            mission_ids.add(m.id)
            if m.uav not in uav_ids:
                raise ConfigError(f"任务 {m.id} 引用不存在的 UAV {m.uav}")
            if m.dock not in dock_ids or m.corridor not in corridor_ids or m.drop not in drop_ids:
                raise ConfigError(f"任务 {m.id} 引用了不存在的 dock/corridor/drop")
            if m.initial not in ("parked", "airborne"):
                raise ConfigError(f"任务 {m.id} 的 initial 必须是 parked/airborne")
        if len([s for s in self.sensors if s.kind == "isac"]) > 4:
            raise ConfigError("isac 传感器数量不能超过 4")


def _sensor_from_dict(d: dict[str, Any]) -> SensorCfg:
    known = {f for f in SensorCfg.__dataclass_fields__}
    unknown = set(d) - known
    if unknown:
        raise ConfigError(f"传感器配置含未知字段：{sorted(unknown)}")
    return SensorCfg(**d)


def load_scene(path: str | Path) -> SceneCfg:
    p = Path(path)
    if not p.exists():
        raise ConfigError(f"场景文件不存在：{p}")
    raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    return scene_from_dict(raw)


def _dc(cls, raw: dict[str, Any] | None, where: str):
    if raw is None:
        return cls()
    if not isinstance(raw, dict):
        raise ConfigError(f"{where} 必须是对象")
    known = {f.name for f in fields(cls)}
    unknown = set(raw) - known
    if unknown:
        raise ConfigError(f"{where} 含未知字段：{sorted(unknown)}")
    return cls(**raw)


def _list_dc(cls, rows: list[dict[str, Any]] | None, where: str):
    return [_dc(cls, row, f"{where}[{i}]") for i, row in enumerate(rows or [])]


def _world_from_dict(raw: dict[str, Any] | None) -> WorldCfg:
    raw = raw or {}
    if not isinstance(raw, dict):
        raise ConfigError("world 必须是对象")
    unknown = set(raw) - {"sumo"}
    if unknown:
        raise ConfigError(f"world 含未知字段：{sorted(unknown)}")
    return WorldCfg(sumo=_dc(SumoCfg, raw.get("sumo"), "world.sumo"))


def _airspace_from_dict(raw: dict[str, Any] | None) -> AirspaceCfg | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ConfigError("airspace 必须是对象")
    known = {"bounds", "z_datum", "weather", "buildings", "docks", "corridors",
             "delivery_points", "geofences", "intruders"}
    unknown = set(raw) - known
    if unknown:
        raise ConfigError(f"airspace 含未知字段：{sorted(unknown)}")
    return AirspaceCfg(
        bounds=_dc(BoundsCfg, raw.get("bounds"), "airspace.bounds"),
        z_datum=raw.get("z_datum", "ground"),
        weather=_dc(WeatherCfg, raw.get("weather"), "airspace.weather"),
        buildings=_list_dc(BuildingCfg, raw.get("buildings"), "airspace.buildings"),
        docks=_list_dc(DockCfg, raw.get("docks"), "airspace.docks"),
        corridors=_list_dc(CorridorCfg, raw.get("corridors"), "airspace.corridors"),
        delivery_points=_list_dc(DeliveryPointCfg, raw.get("delivery_points"),
                                 "airspace.delivery_points"),
        geofences=_list_dc(GeofenceCfg, raw.get("geofences"), "airspace.geofences"),
        intruders=_list_dc(IntruderCfg, raw.get("intruders"), "airspace.intruders"),
    )


def _uavs_from_dict(raw: dict[str, Any] | None) -> UavFleetCfg | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ConfigError("uavs 必须是对象")
    known = {"max", "types", "fleet", "missions", "initial"}
    unknown = set(raw) - known
    if unknown:
        raise ConfigError(f"uavs 含未知字段：{sorted(unknown)}")
    return UavFleetCfg(
        max=int(raw.get("max", 8)),
        types=_list_dc(UavTypeCfg, raw.get("types"), "uavs.types"),
        fleet=_list_dc(FleetItemCfg, raw.get("fleet"), "uavs.fleet"),
        missions=_list_dc(MissionCfg, raw.get("missions"), "uavs.missions"),
        initial=raw.get("initial", "parked"),
    )


def scene_from_dict(raw: dict[str, Any]) -> SceneCfg:
    data = dict(raw)
    sensors = [_sensor_from_dict(s) for s in data.pop("sensors", [])]
    vehicles = (_dc(VehicleCfg, data.pop("vehicles"), "vehicles")
                if isinstance(data.get("vehicles"), dict) else VehicleCfg())
    streams = (_dc(StreamCfg, data.pop("streams"), "streams")
               if isinstance(data.get("streams"), dict) else StreamCfg())
    core = (_dc(CoreCfg, data.pop("core"), "core")
            if isinstance(data.get("core"), dict) else CoreCfg())
    platform = (_dc(PlatformCfg, data.pop("platform"), "platform")
                if isinstance(data.get("platform"), dict) else PlatformCfg())
    world = _world_from_dict(data.pop("world", None))
    airspace = _airspace_from_dict(data.pop("airspace", None))
    uavs = _uavs_from_dict(data.pop("uavs", None))
    state = _dc(StateCfg, data.pop("state", None), "state")
    chain = _dc(ChainCfg, data.pop("chain", None), "chain")
    defense = _dc(DefenseCfg, data.pop("defense", None), "defense")
    known = {f for f in SceneCfg.__dataclass_fields__}
    unknown = set(data) - known
    if unknown:
        raise ConfigError(f"场景配置含未知字段：{sorted(unknown)}")
    cfg = SceneCfg(sensors=sensors, vehicles=vehicles, streams=streams,
                   core=core, platform=platform, world=world, airspace=airspace,
                   uavs=uavs, state=state, chain=chain, defense=defense, **data)
    cfg.validate()
    return cfg

def default_scene(seed: int = 11) -> SceneCfg:
    """内置默认场景：400 m 三车道干道 + 1 个信号路口 + 3 RSU + 1 个通感基站。"""
    sensors = [
        SensorCfg(id="RSU-01", kind="rsu", x=60.0, y=6.0, z=6.0, yaw_deg=0.0,
                  fov_deg=120.0, range_m=220.0, rate_hz=10.0, bias_m=0.25),
        SensorCfg(id="RSU-02", kind="rsu", x=200.0, y=6.0, z=6.0, yaw_deg=0.0,
                  fov_deg=120.0, range_m=220.0, rate_hz=10.0, offset_ms=2.5, bias_m=-0.15),
        SensorCfg(id="RSU-03", kind="rsu", x=340.0, y=6.0, z=6.0, yaw_deg=180.0,
                  fov_deg=120.0, range_m=220.0, rate_hz=10.0, offset_ms=1.0),
        SensorCfg(id="GNB-01", kind="gnb", x=200.0, y=-40.0, z=25.0, yaw_deg=30.0,
                  fov_deg=140.0, range_m=400.0, rate_hz=20.0, offset_ms=-1.2, drift_ppm=12.0),
    ]
    return SceneCfg(
        name="arterial",
        seed=seed,
        duration_s=60.0,
        step_s=0.05,
        sensors=sensors,
        static_objects=[
            {"object_id": 500, "cls": "stop_sign", "x": 199.0, "y": 10.0, "z": 1.2},
            {"object_id": 501, "cls": "obstacle", "x": 330.0, "y": -5.5, "z": 0.5},
        ],
        map={"signals": ["C1"], "stop_lines": [{"x": 200.0, "y_low": -6.0, "y_high": 6.0}]},
        vehicles=VehicleCfg(max=80, equipped_ratio=0.9, adas_ratio=0.6),
    )
