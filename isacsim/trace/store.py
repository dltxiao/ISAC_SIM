"""trace 存储原语：targets / frames / events 的版本化容器。

从 `TraceService` 拆出的第一块（docs/17 §U10）：
- `TargetStore` 记录 targets 版本，供增量协议判断是否需要重发列表；
- `FrameStore` 记录每个 target 的内容 revision，供 `/api/trace/stream` 只推变化帧；
- `EventRing` 是带 `seq` 查询的有界事件环。

容器本身不加锁：调用方（TraceService）已有 RLock。
"""
from __future__ import annotations

import copy
from collections import deque
from typing import Any, Iterable


class TargetStore(dict):
    def __init__(self) -> None:
        super().__init__()
        self.rev = 0

    def add(self, tid: str, item: dict[str, Any]) -> bool:
        if tid in self:
            return False
        self[tid] = item
        self.rev += 1
        return True

    def as_list(self) -> list[dict[str, Any]]:
        return copy.deepcopy(sorted(self.values(), key=lambda t: (t["order"], t["id"])))


class FrameStore(dict):
    def __init__(self) -> None:
        super().__init__()
        self.rev: dict[str, int] = {}
        self._counter = 0

    def put(self, tid: str, frame: dict[str, Any]) -> dict[str, Any]:
        self[tid] = frame
        self._counter += 1
        self.rev[tid] = self._counter
        return frame

    def changed(self, sent: dict[str, int] | None = None) -> list[str]:
        sent = sent or {}
        return [tid for tid, rev in self.rev.items() if sent.get(tid, -1) != rev]

    def changed_revs(self, tids: Iterable[str]) -> dict[str, int]:
        return {tid: self.rev[tid] for tid in tids}


class EventRing(deque):
    def __init__(self, maxlen: int = 3000) -> None:
        super().__init__(maxlen=maxlen)

    def newer_than(self, after_seq: int, limit: int | None = None) -> list[dict[str, Any]]:
        events = [copy.deepcopy(e) for e in self if e["seq"] > after_seq]
        return events[-limit:] if limit else events
