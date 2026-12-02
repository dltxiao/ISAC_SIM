"""SSE 流式 gzip：按帧 flush，避免 Starlette 默认排除 text/event-stream。

浏览器/EventSource 对 `Content-Encoding: gzip` 是透明解压的；这里用
`Z_SYNC_FLUSH` 保证每个 SSE 帧立即到达，不会像普通 gzip 中间件那样攒缓冲。
只对 `text/event-stream` 生效，其余响应原样透传（交给 GZipMiddleware）。
"""
from __future__ import annotations

import zlib
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send


class SSEGZipMiddleware:
    def __init__(self, app: ASGIApp, compresslevel: int = 6) -> None:
        self.app = app
        self.compresslevel = compresslevel

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        if b"gzip" not in headers.get(b"accept-encoding", b"").lower():
            await self.app(scope, receive, send)
            return

        enabled = False
        comp: Any = None

        async def wrapped(message: Message) -> None:
            nonlocal enabled, comp
            if message["type"] == "http.response.start":
                ctype = next((v for k, v in message["headers"]
                              if k.lower() == b"content-type"), b"")
                if not ctype.startswith(b"text/event-stream"):
                    await send(message)          # 非 SSE 原样透传（含 GZip 的压缩头）
                    return
                enabled = True
                comp = zlib.compressobj(self.compresslevel, zlib.DEFLATED, 31)
                raw = [(k, v) for k, v in message["headers"]
                       if k.lower() not in (b"content-length", b"content-encoding")]
                raw.append((b"content-encoding", b"gzip"))
                raw.append((b"vary", b"accept-encoding"))
                raw.append((b"x-accel-buffering", b"no"))
                await send({**message, "headers": raw})
                return
            if message["type"] == "http.response.body" and enabled:
                body = message.get("body", b"")
                more = bool(message.get("more_body", False))
                chunk = comp.compress(body) if body else b""
                chunk += comp.flush(zlib.Z_SYNC_FLUSH if more else zlib.Z_FINISH)
                await send({**message, "body": chunk})
                return
            await send(message)

        await self.app(scope, receive, wrapped)
