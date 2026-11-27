"""低空告警级链构建：把 detector 的告警按 UAV/窗口聚成 chain.event。

P0 不做事后图推理；只提供：
- 稳定 chain_id；
- 根因（最早可解释告警）；
- 阶段（规则/实体/层）；
- 模板（U1–U6 的启发式匹配，供溯源/防御消费）。
"""
from __future__ import annotations

import math
from typing import Any

from ..config import SceneCfg
from ..core.ids import SpanContext


def _layer(entity: str) -> str:
    if entity.startswith("uav:"):
        return "device"
    if entity.startswith(("isac:", "gnb:", "rsu:")):
        return "ran"
    if entity.startswith(("utm:", "logi:", "auth")):
        return "platform"
    return "edge"


def _template(rules: set[str]) -> str:
    if {"c2_out_of_plan"} & rules and {"uav_gnss_mismatch", "utm_nav_mismatch"} & rules:
        return "U5"
    if "c2_out_of_plan" in rules:
        return "U2"
    if "cert_clone" in rules and "rid_identity_anomaly" in rules:
        return "U4"
    if "rid_identity_anomaly" in rules:
        return "U3"
    if {"uav_gnss_mismatch", "utm_nav_mismatch"} & rules:
        return "U1"
    return "UX"


class LowAltChainBuilder:
    def __init__(self, scene: SceneCfg) -> None:
        self.scene = scene
        self._cursor = 0
        self._chains: dict[str, dict[str, Any]] = {}
        self._last_emit: dict[str, float] = {}
        self._closed: list[dict[str, Any]] = []
        self._seq = 0

    def tick(self, ctx) -> None:
        detector = getattr(ctx, "detector", None)
        if detector is None:
            return
        alerts = getattr(detector, "alerts", [])
        new = alerts[self._cursor:]
        self._cursor = len(alerts)
        for a in new:
            entity = str(getattr(a, "entity", ""))
            if not entity.startswith(("uav:", "utm:", "isac:")):
                continue
            uid = entity.split(":")[-1]
            chain = self._chains.get(uid)
            if chain is None:
                self._seq += 1
                chain = {
                    "chain_id": f"LCHAIN-{self._seq:04d}",
                    "uav_id": uid,
                    "t0": float(a.t),
                    "t1": float(a.t),
                    "stages": [],
                    "rules": set(),
                    "nodes": {entity},
                    "root_cause": entity,
                    "status": "open",
                }
                self._chains[uid] = chain
            chain["t1"] = float(a.t)
            chain["rules"].add(a.rule)
            chain["nodes"].add(entity)
            stage = {
                "name": a.rule, "t0": round(float(a.t), 3), "t1": round(float(a.t), 3),
                "layer": _layer(entity), "entity": entity,
            }
            last = chain["stages"][-1] if chain["stages"] else None
            if (last is None or last["name"] != a.rule
                    or float(a.t) - float(last["t1"]) >= 1.0):
                chain["stages"].append(stage)
            if len(chain["stages"]) >= 2:
                chain["status"] = "open"

        now = float(ctx.t)
        for uid, chain in list(self._chains.items()):
            if chain["status"] == "closed":
                continue
            closing = now - chain["t1"] > self.scene.chain.window_s
            if len(chain["stages"]) < 2 and not closing:
                continue
            # 只在阶段数变化或关闭时发，避免每秒重复同一条 update。
            changed = len(chain["stages"]) != chain.get("_last_n", 0)
            if not changed and not closing:
                continue
            if closing:
                chain["status"] = "closed"
            elif chain.get("_emitted"):
                chain["status"] = "update"
            else:
                chain["status"] = "open"
            payload = self._payload(chain)
            span = SpanContext(trace_id=f"tr-{chain['chain_id']}",
                               span_id=f"sp-{chain['chain_id']}",
                               chain_id=chain["chain_id"])
            ctx.emit("chain.event", "CHAIN", f"chain:{chain['chain_id']}",
                     payload, span=span)
            chain["_last_n"] = len(chain["stages"])
            chain["_emitted"] = True
            if closing:
                self._closed.append(payload)
                self._chains.pop(uid, None)

    def _payload(self, chain: dict[str, Any]) -> dict[str, Any]:
        rules = set(chain["rules"])
        template = _template(rules)
        conf = min(0.98, 0.5 + 0.1 * len(chain["stages"]))
        nodes = [{"id": n, "layer": _layer(n),
                  "role": "root" if n == chain["root_cause"] else "observed"}
                 for n in sorted(chain["nodes"])]
        return {
            "chain_id": chain["chain_id"],
            "uav_id": chain["uav_id"],
            "status": chain["status"],
            "template": template,
            "root_cause": chain["root_cause"],
            "t0": round(chain["t0"], 3),
            "t1": round(chain["t1"], 3),
            "nodes": nodes,
            "stages": list(chain["stages"]),
            "confidence": round(conf, 3),
        }

    def export_chains(self) -> list[dict[str, Any]]:
        """批量/CLI 的最终链列表：已关闭 + 仍打开的当前链。"""
        return list(self._closed) + [self._payload(c) for c in self._chains.values()]

    def snapshot(self) -> dict[str, Any]:
        return {"open": len(self._chains), "closed": len(self._closed), "seq": self._seq,
                "chains": [self._payload(c) for c in self._chains.values()]}
