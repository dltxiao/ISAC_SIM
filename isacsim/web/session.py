"""Web 会话管理：单机单会话，后台线程跑仿真，前台只读快照。"""
from __future__ import annotations

import json
import threading
import time
import zipfile
from pathlib import Path
from typing import Any

from ..attacks.base import AttackSpec
from ..config import ROOT, default_scene, load_scene
from ..core.engine import Simulation
from ..core.preflight import hardware_info, estimate_scene
from ..detect.reference import ReferenceDetector


RUN_META = "run_meta.json"


def _scan_run_dir(path: Path) -> dict[str, int]:
    """统计一次运行的事件数与字节数；只在无缓存时调用。"""
    events = 0
    truth = path / "truth" / "events.jsonl"
    try:
        if truth.exists():
            events = sum(1 for line in truth.read_text(encoding="utf-8").splitlines() if line.strip())
    except OSError:
        events = 0
    size = 0
    try:
        size = sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
    except OSError:
        pass
    return {"events": events, "size_bytes": size}


def _read_run_meta(path: Path) -> dict[str, int] | None:
    try:
        data = json.loads((path / RUN_META).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    try:
        return {"events": int(data["events"]), "size_bytes": int(data["size_bytes"])}
    except (KeyError, TypeError, ValueError):
        return None


def _write_run_meta(path: Path, meta: dict[str, int]) -> None:
    try:
        (path / RUN_META).write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


class SessionError(RuntimeError):
    pass


def normalize_scene(scene: str | None) -> str:
    """Web 场景名归一到 road / lowalt。"""
    text = str(scene or "road").lower()
    if text in ("lowalt", "lowalt_logistics", "uav"):
        return "lowalt"
    return "road"


class SessionManager:
    def __init__(self, scene: str = "road", out_root: str | Path | None = None) -> None:
        self.lock = threading.RLock()
        self.scene_name = normalize_scene(scene)
        self.out_root = Path(out_root) if out_root else ROOT / "out" / "web"
        self.sim: Simulation | None = None
        self.thread: threading.Thread | None = None
        self.run_dir: Path | None = None

    # ------------------------------------------------------------------
    def configure(self, scene: str | None) -> None:
        """绑定本进程的场景；一个 Web 进程只服务一个场景。"""
        with self.lock:
            self.scene_name = normalize_scene(scene)

    def start(self, *, seed: int = 11, speed: float = 1.0,
              duration: float = 60.0, scene: str | None = None) -> dict[str, Any]:
        with self.lock:
            if self.thread is not None and self.thread.is_alive():
                raise SessionError("已有会话在运行，请先停止")
            # 进程绑定场景优先，忽略请求体里的 scene，避免一个端口混跑两个场景。
            scene = self.scene_name
            if scene == "lowalt":
                scn = load_scene(ROOT / "configs/scenes/lowalt_logistics.yaml")
                scn.name = "lowalt_logistics"
            else:
                scn = default_scene(seed=seed)
                scn.name = "arterial"
            scn.seed = seed
            scn.duration_s = float(duration)
            scn.streams.jsonl = True
            scn.streams.gzip = False
            run_id = f"web-{scene}-{seed}-{time.strftime('%H%M%S')}"
            out = self.out_root / run_id
            detector = ReferenceDetector(scn)
            sim = Simulation(scn, run_id=run_id, out_dir=out, detector=detector,
                             realtime=True, speed=speed,
                             trace=True)
            self.sim = sim
            self.run_dir = out
            try:
                marker_dir = self.out_root
                marker_dir.mkdir(parents=True, exist_ok=True)
                (marker_dir / f".active-{self.scene_name}").write_text(run_id, encoding="utf-8")
            except OSError:
                pass
            self.thread = threading.Thread(target=sim.run, name="isacsim-sim", daemon=True)
            self.thread.start()
            return self.snapshot()

    def pause(self) -> dict[str, Any]:
        if self.sim is None:
            raise SessionError("没有会话")
        self.sim.pause()
        return self.snapshot()

    def resume(self) -> dict[str, Any]:
        if self.sim is None:
            raise SessionError("没有会话")
        self.sim.resume()
        return self.snapshot()

    def stop(self) -> dict[str, Any]:
        with self.lock:
            if self.sim is None:
                raise SessionError("没有会话")
            self.sim.request_stop()
            if self.thread is not None:
                self.thread.join(timeout=8)
            if self.run_dir is not None and self.run_dir.is_dir():
                _write_run_meta(self.run_dir, _scan_run_dir(self.run_dir))
            try:
                marker = self.out_root / f".active-{self.scene_name}"
                if marker.exists() and marker.read_text(encoding="utf-8").strip() == self.sim.run_id:
                    marker.unlink(missing_ok=True)
            except OSError:
                pass
            return self.snapshot()

    def set_speed(self, speed: float) -> dict[str, Any]:
        if self.sim is None:
            raise SessionError("没有会话")
        self.sim.speed = max(0.25, min(8.0, float(speed)))
        self.sim.stats.speed = self.sim.speed
        return self.snapshot()

    # ------------------------------------------------------------------
    def submit_attack(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.sim is None or self.sim.state not in ("running", "paused"):
            raise SessionError("仿真未运行")
        spec = AttackSpec.from_dict(payload)
        ids = self.sim.submit_attack(spec)
        return {"ids": ids}

    def cancel_attack(self, attack_id: str) -> bool:
        if self.sim is None:
            return False
        return self.sim.cancel_attack(attack_id)

    def note_stream_error(self, exc: BaseException) -> None:
        """SSE/读路径失败上报；不影响仿真状态，只做计数与限频备注。"""
        if self.sim is not None:
            self.sim.stats.note_stream_error(str(exc))

    # ------------------------------------------------------------------
    def snapshot(self) -> dict[str, Any]:
        if self.sim is None:
            return {"state": "idle", "scene": self.scene_name,
                    "profile": "iov" if self.scene_name == "road" else "lowalt",
                    "vehicles": [], "uavs": [], "intruders": [], "ghosts": [],
                    "records_total": 0,
                    "bytes_total": 0, "streams": {}, "attacks": {}, "attack_instances": [],
                    "alerts": {}, "alert_total": 0, "latency_ms": {}, "truth_events": 0,
                    "sim_time": 0.0, "duration_s": 0.0, "run_id": None}
        snap = self.sim.snapshot()
        snap["run_id"] = self.sim.run_id
        snap["speed"] = self.sim.speed
        snap["scene"] = self.scene_name
        if self.thread is not None and self.thread.is_alive() and snap["state"] == "idle":
            snap["state"] = "starting"
        return snap

    def trace_state(self) -> dict[str, Any]:
        if self.sim is None or self.sim.trace is None:
            return {"schema": "isacsim.trace/1", "enabled": False,
                    "targets": [], "frames": {}, "events": [], "steps": [],
                    "last_step": None, "cursor": 0, "state": "idle",
                    "t": 0.0, "tick": 0}
        return self.sim.trace.snapshot()

    def trace_incremental(self, **kwargs: Any) -> dict[str, Any]:
        if self.sim is None or self.sim.trace is None:
            return {"schema": "isacsim.trace/1", "enabled": False, "run_id": None,
                    "cursor": 0, "t": 0.0, "tick": 0, "state": "idle",
                    "resync": True, "targets_rev": 0, "targets": [], "frames": {},
                    "frames_rev": {}, "changed_ids": [], "events_after": 0,
                    "events": [], "steps": [], "last_step": None, "attacks": {},
                    "stage_bar": None, "affected": [], "providers": []}
        return self.sim.trace.incremental_state(**kwargs)

    def trace_targets(self) -> list[dict[str, Any]]:
        if self.sim is None or self.sim.trace is None:
            return []
        return self.sim.trace.target_list()

    def trace_events(self, after: int = 0, limit: int = 200) -> list[dict[str, Any]]:
        if self.sim is None or self.sim.trace is None:
            return []
        return self.sim.trace.events_after(after, limit)

    def trace_step(self, mode: str = "checkpoint", count: int = 1) -> dict[str, Any]:
        if self.sim is None or self.sim.trace is None:
            raise SessionError("追踪未启用")
        if self.sim.state not in ("running", "paused"):
            raise SessionError("仿真未运行或已停止")
        try:
            return self.sim.step(mode=mode, count=count, timeout=5.0)
        except RuntimeError as exc:
            raise SessionError(str(exc)) from exc

    def net(self) -> dict[str, Any] | None:
        return self.sim.net_json() if self.sim is not None else None

    def active_run_dir(self) -> Path | None:
        """正在写入的运行目录；清理历史数据时必须保护。"""
        if self.sim is None or self.run_dir is None:
            return None
        if self.sim.state in ("running", "paused", "starting"):
            return self.run_dir
        return None

    def active_run_dirs(self) -> list[Path]:
        """跨进程保护：本进程 + 另一场景进程正在写入的 Web run 目录。"""
        out: list[Path] = []
        current = self.active_run_dir()
        if current is not None:
            out.append(current)
        base = self.out_root
        try:
            for marker in base.glob(".active-*"):
                run_id = marker.read_text(encoding="utf-8").strip()
                path = base / run_id
                if run_id and path.is_dir() and path not in out:
                    out.append(path)
        except OSError:
            pass
        return out

    def hardware(self) -> dict[str, Any]:
        hw = hardware_info()
        scn = default_scene()
        hw["estimate"] = estimate_scene(scn).as_dict()
        return hw

    def runs(self) -> list[dict[str, Any]]:
        base = self.out_root
        if not base.exists():
            return []
        out = []
        for d in sorted(base.iterdir(), reverse=True):
            if not d.is_dir():
                continue
            meta = _read_run_meta(d)
            if meta is None:
                meta = _scan_run_dir(d)
                _write_run_meta(d, meta)
            out.append({"run_id": d.name, "events": meta["events"],
                        "size_mb": round(meta["size_bytes"] / 2**20, 2)})
        return out[:50]

    def download(self, run_id: str) -> Path:
        base = self.out_root
        src = base / run_id
        if not src.is_dir() or base not in src.parents:
            raise SessionError("运行目录不存在")
        target = base / f"{run_id}.zip"
        if not target.exists():
            with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zf:
                for f in src.rglob("*"):
                    if f.is_file():
                        zf.write(f, f.relative_to(src))
        return target
