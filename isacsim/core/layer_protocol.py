"""层协议与流水线槽位。

目标（docs/17 §U11）：层序、层依赖与 trace 边界集中在一处声明，
新增一层只需要在 `Simulation._build_layer_slots()` 里加一行；
`step_once` 不再维护 17 个 `if layer is not None`。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class Layer(Protocol):
    def tick(self, ctx: Any) -> None: ...

    def close(self) -> None: ...


@dataclass(frozen=True)
class LayerSlot:
    """一个 tick 槽位：名字用于 `ctx.extras["layers"]`，boundary 用于 trace 取样。"""

    name: str
    layer: Layer
    boundary: str | None = None
