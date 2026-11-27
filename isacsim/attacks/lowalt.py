"""低空 U1–U6 跨层攻击剧本（P0）。

与地面 A1–A10 相同的注入边界：
- 只改观测/指令队列，不直接写 AirspaceBackend 真值；
- 每类攻击都带 truth（节点/域/包络/阶段/预期证据）；
- U2 的“设备侧通过、UTM 侧拒绝”是刻意保留的因果：设备只做字段/TTL/防重放，
  计划/围栏/航路由平台判定。
"""
from __future__ import annotations

import math
from typing import Any

from ..config import SceneCfg
from ..truth.model import TruthEvent
from .base import AttackInstance, AttackSpec, stable_pick


def _pick_uav(ctx, seed: int, salt: str):
    return stable_pick(sorted(ctx.uavs.values(), key=lambda u: u.uav_id), seed, salt)


def _pick_isac(scene: SceneCfg):
    isacs = sorted((s for s in scene.sensors if s.kind == "isac"), key=lambda s: s.id)
    return isacs[0] if isacs else None


class LowAltCampaign(AttackInstance):
    atype = "U?"
    label = "低空攻击"
    domains = ["perception"]
    evidence = ["sensing.gnss", "uav.telemetry", "uav.c2"]
    causal_chain: list[str] = []

    def __init__(self, spec: AttackSpec, scene: SceneCfg, seed: int, attack_id: str):
        super().__init__(spec, scene, seed, attack_id)
        self.victim = ""
        self.isac_id = ""
        self._cmd_seq = 0
        self._last_cmd_t = -1e9

    def ready(self, ctx) -> tuple[bool, str]:
        if not ctx.uavs:
            return False, "no_uav"
        return True, ""

    def start(self, ctx) -> None:
        super().start(ctx)
        uav = _pick_uav(ctx, self.seed, self.atype)
        if uav is None:
            self.finished = True
            return
        self.victim = uav.uav_id
        self.spec.params["victim"] = self.victim
        isac = _pick_isac(self.scene)
        self.isac_id = isac.id if isac is not None else ""

    def _spoof_gnss(self, ctx, dx: float, dy: float, dz: float) -> None:
        victim = self.victim

        def hook(payload, _ctx):
            if payload.get("node_id") != victim:
                return payload
            payload["x"] = round(float(payload.get("x", 0.0)) + dx, 3)
            payload["y"] = round(float(payload.get("y", 0.0)) + dy, 3)
            payload["z"] = round(float(payload.get("z", 0.0)) + dz, 3)
            payload["alt_m"] = payload["z"]
            payload["spoofed"] = True
            return payload

        self.hook(ctx, "sensing.gnss", hook)

    def _offset_telemetry(self, ctx, dx: float, dy: float, dz: float = 0.0) -> None:
        victim = self.victim

        def hook(payload, _ctx):
            if payload.get("uav_id") != victim:
                return payload
            payload["x"] = round(float(payload.get("x", 0.0)) + dx, 3)
            payload["y"] = round(float(payload.get("y", 0.0)) + dy, 3)
            payload["z"] = round(float(payload.get("z", 0.0)) + dz, 3)
            payload["tampered"] = True
            return payload

        self.hook(ctx, "uav.telemetry", hook)

    def _offset_rid(self, ctx, dx: float, dy: float, status: str = "invalid") -> None:
        victim = self.victim

        def hook(payload, _ctx):
            if payload.get("uav_id") != victim:
                return payload
            payload["x"] = round(float(payload.get("x", 0.0)) + dx, 3)
            payload["y"] = round(float(payload.get("y", 0.0)) + dy, 3)
            payload["sig_status"] = status
            payload["operator_id"] = "OP-CLONE"
            return payload

        self.hook(ctx, "uav.rid", hook)

    def _inject_low_alt_command(self, ctx, cmd: str, params: dict[str, Any],
                                seq: int | None = None) -> None:
        self._cmd_seq += 1
        queue = ctx.extras.setdefault("lowalt", {}).setdefault("c2_inbox", [])
        queue.append({
            "uav_id": self.victim,
            "cmd": cmd,
            "params": params,
            "seq": seq if seq is not None else self._cmd_seq,
            "nonce": f"atk-{self.id}-{self._cmd_seq}",
            "issued_at": round(ctx.t, 3),
            "issued_by": f"atk:{self.id}",
            "plan_id": f"PLAN-{self.victim}-ATK",
            "auth_result": "pass",
            "direction": "ul",
            "delay_ms": 8.0,
            "lost": False,
        })

    def truth(self) -> TruthEvent:
        ev = super().truth()
        ev.nodes = [f"uav:{self.victim}", f"isac:{self.isac_id}", "attacker:" + self.atype]
        ev.domains = list(self.domains)
        ev.amplitude = self.spec.amplitude
        ev.params = {"victim": self.victim, "isac": self.isac_id}
        ev.envelope = {"in_envelope": True, "criterion": "lowalt P0"}
        ev.expected_evidence = list(self.evidence)
        ev.causal_chain = list(self.causal_chain)
        ev.stages = [
            {"name": "注入", "t0": round(self.t0, 2), "t1": round(self.t0 + 1.0, 2)},
            {"name": "跨层观测", "t0": round(self.t0 + 1.0, 2), "t1": round(self.t1, 2)},
        ]
        return ev


class CampaignU1(LowAltCampaign):
    """U1：GNSS 欺骗 → 遥测/ISAC 位置分裂 → UTM 告警。"""
    atype = "U1"
    label = "GNSS欺骗"
    domains = ["gnss", "perception", "task"]
    evidence = ["sensing.gnss", "uav.telemetry", "sensing.radar.track", "utm.alert"]
    causal_chain = ["sensing.gnss:spoof", "uav.telemetry:offset",
                    "sensing.radar.track:mismatch", "utm.alert:nav_mismatch"]

    def start(self, ctx) -> None:
        super().start(ctx)
        if self.finished:
            return
        dx = 15.0 + 55.0 * max(0.0, min(1.0, self.spec.amplitude))
        dy = 8.0 + 25.0 * max(0.0, min(1.0, self.spec.amplitude))
        self._spoof_gnss(ctx, dx, dy, 2.0)
        ctx.stats.note("attack", f"U1 GNSS 偏移 {dx:.1f}/{dy:.1f} m → {self.victim}")


class CampaignU2(LowAltCampaign):
    """U2：签名有效但不在计划内的 C2 指令；设备通过，UTM 拒绝。"""
    atype = "U2"
    label = "C2越权指令"
    domains = ["c2", "task", "platform"]
    evidence = ["uav.c2", "utm.command", "uav.mission", "link.c2"]
    causal_chain = ["uav.c2:inject", "utm.command:reject",
                    "uav.mission:deviation", "defense.action:hold"]

    def start(self, ctx) -> None:
        super().start(ctx)
        if self.finished:
            return
        self._inject_low_alt_command(ctx, "goto", {
            "x": 1700.0, "y": 1000.0, "z": 110.0, "speed_mps": 12.0,
        })
        self._last_cmd_t = ctx.t
        ctx.stats.note("attack", f"U2 越权 goto → {self.victim}")

    def tick(self, ctx) -> None:
        if not self.started or self.finished:
            return
        if ctx.t - self._last_cmd_t >= 4.0:
            self._last_cmd_t = ctx.t
            self._inject_low_alt_command(ctx, "goto", {
                "x": 1750.0, "y": 1050.0, "z": 105.0, "speed_mps": 12.0,
            })


class CampaignU3(LowAltCampaign):
    """U3：遥测/RID 偏移 + RID 失效，制造身份/位置不一致。"""
    atype = "U3"
    label = "遥测/RID篡改"
    domains = ["device", "rid", "task"]
    evidence = ["uav.telemetry", "uav.rid", "sensing.radar.track", "utm.alert"]
    causal_chain = ["uav.telemetry:offset", "uav.rid:invalid", "utm.alert:nav_mismatch"]

    def start(self, ctx) -> None:
        super().start(ctx)
        if self.finished:
            return
        self._offset_telemetry(ctx, 30.0 + 20.0 * self.spec.amplitude, 8.0)
        self._offset_rid(ctx, 25.0, 5.0, status="invalid")
        ctx.stats.note("attack", f"U3 遥测/RID 偏移 → {self.victim}")


class CampaignU4(LowAltCampaign):
    """U4：证书/指纹克隆证据 + RID 身份仿冒；任务1指标不在范围。"""
    atype = "U4"
    label = "身份仿冒"
    domains = ["auth", "rid", "platform"]
    evidence = ["auth.cert", "auth.fingerprint", "uav.rid", "uav.c2"]
    causal_chain = ["auth.cert:clone", "auth.fingerprint:clone", "uav.rid:spoof"]

    def start(self, ctx) -> None:
        super().start(ctx)
        if self.finished:
            return
        ctx.emit("auth.cert", "ATK", f"uav:{self.victim}", {
            "node_id": self.victim, "event": "clone",
            "cert_id": f"CERT-{self.victim}-CLONE",
            "pseudonym": f"PN-{self.victim}-CLONE",
            "status": "valid", "cloned": True,
        })
        ctx.emit("auth.fingerprint", "ATK", f"uav:{self.victim}", {
            "node_id": self.victim, "cfo_ppm": 2.317, "iq_gain_db": 0.284,
            "iq_phase_deg": -2.15, "rssi_dbm": -71.2, "auth_result": "pass",
            "cloned": True,
        })
        self._offset_rid(ctx, 4.0, 3.0, status="valid")

        def rid_hook(payload, _ctx):
            if payload.get("uav_id") == self.victim:
                payload["operator_id"] = "OP-CLONE"
                payload["sig_status"] = "valid"
            return payload

        self.hook(ctx, "uav.rid", rid_hook)
        ctx.stats.note("attack", f"U4 克隆证书/RID → {self.victim}")


class CampaignU5(LowAltCampaign):
    """U5：复合——GNSS 欺骗 + C2 越权，制造导航/任务双重异常。"""
    atype = "U5"
    label = "GNSS+C2复合"
    domains = ["gnss", "c2", "task", "platform"]
    evidence = ["sensing.gnss", "uav.c2", "utm.command", "uav.mission", "utm.alert"]
    causal_chain = ["sensing.gnss:spoof", "uav.c2:inject", "utm.command:reject",
                    "uav.mission:deviation", "defense.action:hold"]

    def start(self, ctx) -> None:
        super().start(ctx)
        if self.finished:
            return
        self._spoof_gnss(ctx, 30.0, 10.0, 2.0)
        self._inject_low_alt_command(ctx, "goto", {
            "x": 1680.0, "y": 980.0, "z": 110.0, "speed_mps": 12.0,
        })
        self._last_cmd_t = ctx.t
        ctx.stats.note("attack", f"U5 复合 GNSS+C2 → {self.victim}")

    def tick(self, ctx) -> None:
        if not self.started or self.finished:
            return
        if ctx.t - self._last_cmd_t >= 5.0:
            self._last_cmd_t = ctx.t
            self._inject_low_alt_command(ctx, "goto", {
                "x": 1720.0, "y": 1020.0, "z": 105.0, "speed_mps": 12.0,
            })


class CampaignU6(LowAltCampaign):
    """U6：复合——遥测/RID 篡改 + 身份仿冒 + C2 越权。"""
    atype = "U6"
    label = "遥测+RID+C2复合"
    domains = ["device", "rid", "c2", "auth", "task"]
    evidence = ["uav.telemetry", "uav.rid", "auth.cert", "uav.c2", "utm.command"]
    causal_chain = ["uav.telemetry:offset", "uav.rid:invalid", "auth.cert:clone",
                    "uav.c2:inject", "utm.command:reject"]

    def start(self, ctx) -> None:
        super().start(ctx)
        if self.finished:
            return
        self._offset_telemetry(ctx, 35.0, 10.0)
        self._offset_rid(ctx, 30.0, 8.0, status="invalid")
        ctx.emit("auth.cert", "ATK", f"uav:{self.victim}", {
            "node_id": self.victim, "event": "clone",
            "cert_id": f"CERT-{self.victim}-CLONE",
            "pseudonym": f"PN-{self.victim}-CLONE",
            "status": "valid", "cloned": True,
        })
        self._inject_low_alt_command(ctx, "goto", {
            "x": 1750.0, "y": 1050.0, "z": 105.0, "speed_mps": 12.0,
        })
        self._last_cmd_t = ctx.t

    def tick(self, ctx) -> None:
        if not self.started or self.finished:
            return
        if ctx.t - self._last_cmd_t >= 6.0:
            self._last_cmd_t = ctx.t
            self._inject_low_alt_command(ctx, "goto", {
                "x": 1720.0, "y": 1020.0, "z": 100.0, "speed_mps": 12.0,
            })


LOWALT_CAMPAIGNS = {
    "U1": CampaignU1, "U2": CampaignU2, "U3": CampaignU3,
    "U4": CampaignU4, "U5": CampaignU5, "U6": CampaignU6,
}
