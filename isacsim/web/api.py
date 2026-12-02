"""FastAPI 应用：REST 控制 + SSE 状态推送 + 静态前端。"""
from __future__ import annotations

import asyncio
import json
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, HTTPException
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .. import __version__
from ..config import ROOT
from ..trace.profiles import profile_ids
from .session import SessionError, SessionManager, normalize_scene
from .sse_gzip import SSEGZipMiddleware
from .storage import StorageBusy, StorageError, StorageService

STATIC = Path(__file__).resolve().parent / "static"


class _SSEState:
    """SSE 错误/恢复状态机：把"构建失败"显式告诉客户端，而不是静默继续。

    错误帧带 `stale=true`，下一次构建成功后先发一帧 `recover`，客户端据此
    解除"数据过期"提示（见 docs/17 §2.1 / §6.1）。
    """

    def __init__(self) -> None:
        self.seq = 0
        self.stale = False

    def ok(self, payload: Any) -> list[tuple[str | None, Any]]:
        self.seq += 1
        frames: list[tuple[str | None, Any]] = []
        if self.stale:
            self.stale = False
            frames.append(("recover", {"seq": self.seq}))
        frames.append((None, payload))
        return frames

    def fail(self, exc: BaseException) -> list[tuple[str, Any]]:
        self.stale = True
        return [("error", {"error": str(exc), "seq": self.seq, "stale": True})]


def _sse_frame(event: str | None, data: Any, *, seq: int | None = None) -> str:
    lines: list[str] = []
    if seq is not None:
        lines.append(f"id: {seq}")
    if event:
        lines.append(f"event: {event}")
    lines.append(f"data: {json.dumps(data, ensure_ascii=False)}")
    return "\n".join(lines) + "\n\n"


def create_app(storage_root: str | Path | None = None,
               scene_name: str = "road", peer_port: int | None = None,
               out_root: str | Path | None = None) -> FastAPI:
    scene = normalize_scene(scene_name)
    web_out = Path(out_root) if out_root else (ROOT / "out" / "web")
    sessions = SessionManager(scene=scene, out_root=web_out)
    if peer_port is None:
        peer_port = 8081 if scene == "road" else 8080
    system_name = "5GA通感一体跨层攻击模拟演示平台"
    app = FastAPI(title=system_name, version=__version__)
    app.state.sessions = sessions
    app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")
    # 全站压缩：主页面快照 21%、追踪页 12%，SSE 也受益（见 docs/17 §D3）。
    app.add_middleware(GZipMiddleware, minimum_size=1024)
    # SSE 需要逐帧 flush，普通 gzip 中间件会排除 text/event-stream。
    app.add_middleware(SSEGZipMiddleware)
    storage = StorageService(storage_root or (web_out.parent if out_root else (ROOT / "out")))

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    @app.get("/trace")
    def trace_page() -> FileResponse:
        return FileResponse(STATIC / "trace.html")

    @app.get("/api/config")
    def web_config() -> dict[str, Any]:
        return {
            "system": system_name,
            "scene": scene,
            "scene_name": "车联网" if scene == "road" else "低空无人机",
            "peer_port": int(peer_port),
            "profile": "iov" if scene == "road" else "lowalt",
        }

    @app.get("/api/hardware")
    def hardware() -> dict[str, Any]:
        return sessions.hardware()

    @app.get("/api/scenes")
    def scenes() -> list[dict[str, Any]]:
        return [
            {"id": "road", "name": "车联网（城市干道，RSU + gNB）",
             "active": scene == "road"},
            {"id": "lowalt", "name": "低空无人机（物流空域，UAV + ISAC）",
             "active": scene == "lowalt"},
        ]

    @app.get("/api/trace/capabilities")
    def trace_capabilities() -> dict[str, Any]:
        state = sessions.trace_state()
        return {
            "schema": "isacsim.trace/1",
            "enabled": bool(state.get("enabled")),
            "modes": ["live", "step_tick", "step_checkpoint"],
            "can_control": bool(state.get("enabled")),
            "session": {"state": state.get("state"),
                        "t": state.get("t"), "tick": state.get("tick"),
                        "cursor": state.get("cursor")},
            "profiles": [*profile_ids(), "default"],
            "providers": list(state.get("providers") or []),
        }

    @app.get("/api/trace/state")
    def trace_state() -> dict[str, Any]:
        return sessions.trace_state()

    @app.get("/api/trace/targets")
    def trace_targets() -> list[dict[str, Any]]:
        return sessions.trace_targets()

    @app.get("/api/trace/events")
    def trace_events(after: int = 0, limit: int = 200) -> list[dict[str, Any]]:
        return sessions.trace_events(after, min(1000, max(1, limit)))

    @app.post("/api/trace/step")
    def trace_step(body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        try:
            mode = str(body.get("mode", "checkpoint"))
            if mode not in ("checkpoint", "tick"):
                raise HTTPException(400, "mode 必须是 checkpoint 或 tick")
            count = int(body.get("count", 1))
            snap = sessions.trace_step(mode=mode, count=count)
            return {"snapshot": snap, "trace": sessions.trace_state()}
        except SessionError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/api/trace/stream")
    async def trace_stream() -> StreamingResponse:
        async def gen():
            state = _SSEState()
            last_sig = None
            last_ping = 0.0
            run_id = None
            after_seq = 0
            sent_revs: dict[str, int] = {}
            targets_rev = -1
            resync = True
            heavy_at: dict[str, float] = {}
            while True:
                try:
                    payload = sessions.trace_incremental(
                        after_seq=after_seq, sent_revs=sent_revs,
                        targets_rev=targets_rev, resync=resync)
                    if payload.get("run_id") != run_id:
                        # 新会话：seq/revision 归零，必须整包重同步
                        run_id = payload.get("run_id")
                        after_seq = 0
                        sent_revs = {}
                        targets_rev = -1
                        heavy_at = {}
                        payload = sessions.trace_incremental(
                            after_seq=0, sent_revs={}, targets_rev=-1, resync=True)
                    now = time.monotonic()
                    frames = payload.get("frames") or {}
                    # 大帧（车辆/会话/流表/传感对象等）降到 2 Hz，避免 10 Hz 全量重发；
                    # 小帧（状态/汇总/事件）仍按 10 Hz，保持追踪页的实时感。
                    if frames and not payload.get("resync"):
                        kept: dict[str, Any] = {}
                        for tid, frame in frames.items():
                            heavy = len(json.dumps(frame, ensure_ascii=False)) >= 1200
                            if not heavy or now - heavy_at.get(tid, 0.0) >= 0.5:
                                kept[tid] = frame
                        payload["frames"] = kept
                        payload["frames_rev"] = {
                            tid: (payload.get("frames_rev") or {})[tid] for tid in kept}
                        payload["changed_ids"] = list(kept)
                    step = payload.get("last_step") or {}
                    sig = (payload.get("state"), step.get("step_id"),
                           payload.get("pause_reason"), payload.get("targets_rev"))
                    delta = bool(payload.get("changed_ids") or payload.get("events")
                                 or payload.get("targets"))
                    if delta or sig != last_sig or state.stale:
                        last_sig = sig
                        last_ping = now
                        for event, data in state.ok(payload):
                            yield _sse_frame(event or "trace", data,
                                             seq=payload.get("cursor", 0))
                        after_seq = int(payload.get("cursor", after_seq))
                        sent_revs.update(payload.get("frames_rev") or {})
                        for tid in payload.get("frames") or {}:
                            heavy_at[tid] = now
                        targets_rev = int(payload.get("targets_rev", -1))
                        resync = False
                    elif now - last_ping >= 5.0:
                        # 暂停/无变化时只发心跳，避免前端反复重建列表
                        last_ping = now
                        yield ": ping\n\n"
                except Exception as exc:  # noqa: BLE001
                    sessions.note_stream_error(exc)
                    for event, data in state.fail(exc):
                        yield _sse_frame(event, data)
                await asyncio.sleep(0.1)

        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache",
                                          "X-Accel-Buffering": "no"})

    @app.get("/api/state")
    def state() -> dict[str, Any]:
        return sessions.snapshot()

    @app.get("/api/net")
    def net() -> dict[str, Any]:
        return sessions.net() or {}

    @app.get("/api/core")
    def core() -> dict[str, Any]:
        return sessions.snapshot().get("core") or {}

    @app.get("/api/platform")
    def platform() -> dict[str, Any]:
        return sessions.snapshot().get("platform") or {}

    @app.get("/api/chain")
    def chain() -> dict[str, Any]:
        det = sessions.snapshot().get("detector") or {}
        return {"chain_count": det.get("chain_count", 0),
                "chains": det.get("chains", [])}

    @app.get("/api/defense")
    def defense() -> dict[str, Any]:
        return {"actions": sessions.snapshot().get("defense_actions", [])}

    @app.get("/api/runs")
    def runs() -> list[dict[str, Any]]:
        return sessions.runs()

    def _protect() -> list[Path]:
        return sessions.active_run_dirs()

    @app.get("/api/storage")
    def storage_summary() -> dict[str, Any]:
        return storage.summary()

    @app.post("/api/storage/plan")
    def storage_plan(body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        try:
            return storage.plan(body, protect=_protect())
        except StorageError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/storage/cleanup")
    def storage_cleanup(body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        if body.get("confirm") is not True:
            raise HTTPException(400, "需要显式确认后才能删除")
        try:
            return storage.start(body, protect=_protect())
        except StorageBusy as exc:
            raise HTTPException(409, str(exc)) from exc
        except StorageError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/api/storage/cleanup")
    def storage_cleanup_status() -> dict[str, Any]:
        return storage.status()

    @app.get("/api/runs/{run_id}/download")
    def download(run_id: str) -> FileResponse:
        try:
            path = sessions.download(run_id)
        except SessionError as exc:
            raise HTTPException(404, str(exc)) from exc
        return FileResponse(path, filename=path.name)

    @app.post("/api/session/start")
    def start(body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        try:
            return sessions.start(
                seed=int(body.get("seed", 11)),
                speed=float(body.get("speed", 1.0)),
                duration=float(body.get("duration", 60.0)),
                scene=scene,
            )
        except SessionError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/api/session/pause")
    def pause() -> dict[str, Any]:
        return _guard(sessions.pause)

    @app.post("/api/session/resume")
    def resume() -> dict[str, Any]:
        return _guard(sessions.resume)

    @app.post("/api/session/stop")
    def stop() -> dict[str, Any]:
        return _guard(sessions.stop)

    @app.post("/api/session/speed")
    def speed(body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        return _guard(lambda: sessions.set_speed(float(body.get("speed", 1.0))))

    @app.post("/api/attacks")
    def attack(body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        try:
            return sessions.submit_attack(body)
        except SessionError as exc:
            raise HTTPException(409, str(exc)) from exc
        except (ValueError, TypeError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.delete("/api/attacks/{attack_id}")
    def cancel(attack_id: str) -> dict[str, Any]:
        return {"cancelled": sessions.cancel_attack(attack_id)}

    @app.get("/api/stream")
    async def stream() -> StreamingResponse:
        async def gen():
            state = _SSEState()
            last_sig: tuple | None = None
            last_ping = 0.0
            while True:
                try:
                    payload = sessions.snapshot()
                    # 内容签名：空闲（停止/暂停无变化）时不推全量，只发心跳。
                    sig = (payload.get("state"), payload.get("sim_time"),
                           payload.get("records_total"), payload.get("speed"),
                           len(payload.get("attack_instances") or []),
                           payload.get("alert_total"), payload.get("stream_errors"),
                           payload.get("error"))
                    now = time.monotonic()
                    if sig != last_sig or state.stale:
                        last_sig = sig
                        last_ping = now
                        frames = state.ok(payload)
                    else:
                        frames = []
                        if now - last_ping >= 5.0:
                            last_ping = now
                            yield ": ping\n\n"
                except Exception as exc:  # noqa: BLE001
                    sessions.note_stream_error(exc)
                    frames = state.fail(exc)
                for event, data in frames:
                    try:
                        chunk = _sse_frame(event, data, seq=state.seq)
                    except Exception as exc:  # noqa: BLE001 - 序列化失败也要可见
                        sessions.note_stream_error(exc)
                        chunk = _sse_frame("error", {"error": str(exc),
                                                     "seq": state.seq, "stale": True})
                    yield chunk
                await asyncio.sleep(0.15)

        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache",
                                          "X-Accel-Buffering": "no"})

    return app


def _guard(fn):
    try:
        return fn()
    except SessionError as exc:
        raise HTTPException(409, str(exc)) from exc


def serve(host: str = "127.0.0.1", port: int = 8080, scene_name: str = "road",
          peer_port: int | None = None, open_browser: bool = False) -> None:
    import uvicorn

    scene = normalize_scene(scene_name)
    if peer_port is None:
        peer_port = 8081 if scene == "road" else 8080
    url = f"http://{host}:{port}"
    print(f"[isacsim] {scene} 控制台：{url}（另一场景端口 {peer_port}）")
    if open_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    uvicorn.run(create_app(scene_name=scene, peer_port=peer_port),
                host=host, port=port, log_level="warning")
