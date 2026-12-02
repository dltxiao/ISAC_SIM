"""单步检查点状态机 + 攻击叙事（mixin）。

从 TraceService 拆出（docs/17 §U10）：begin_step / after_* 边界、
checkpoint 判定、阶段条与证据收集；方法直接使用 self 状态。
"""
from __future__ import annotations

import copy
import time
from typing import Any

from .profiles import profile_for
from .common import (
    AFFECTED_WINDOW_S, DOMAIN_EVENT_STREAMS, LOWALT_STREAMS, STATE_FIELDS,
    _now, _safe,
)


class StepperMixin:
    def begin_step(self, mode: str) -> None:
        with self.lock:
            self._step_mode = mode
            self._step_from_seq = self.seq
            self._step_from_t = self.sim.t
            self._step_from_tick = self.sim.tick
            self._step_before = copy.deepcopy(self.frames)
            self._step_started = _now()
            self._pause_reason = None

    def after_scheduler(self, ctx) -> None:
        """攻击启动之后、各层之前：先登记攻击/受害车，保证事件顺序。"""
        if not self.enabled:
            return
        with self.lock:
            self._t = ctx.t
            self._tick = ctx.tick
            self._update_attacks()
        self._handle_checkpoint("after_scheduler", ctx, allow_max=False)

    def after_layer(self, name: str, ctx) -> None:
        """层边界：刷新 provider；A5 的 S1/S2/S3 可在这里暂停。"""
        if not self.enabled:
            return
        with self.lock:
            self._layer = name
            if name in ("core", "platform"):
                self._update_providers(ctx)
        boundary = f"after_layer:{name}"
        while self._handle_checkpoint(boundary, ctx, allow_max=False):
            # 同一层边界可能有多个检查点（A5 的 S1/S2 都在 core 后）。
            # 每次 step 只放行一个 StageFrame，再回到本层边界继续求值。
            pass

    def after_tick(self, ctx) -> None:
        if not self.enabled:
            return
        with self.lock:
            self._t = self.sim.t
            self._tick = ctx.tick
            self._update_attacks()
            self._collect_live_evidence()
            self._update_sensors()
            self._update_vehicles(ctx)
            self._update_uavs(ctx)
            self._update_lowalt_targets(ctx)
            self._update_pc5(ctx)
            self._update_v2x()
            self._update_detector()
            self._update_scene()
            self._update_providers(ctx)
        self._handle_checkpoint("after_tick", ctx, allow_max=True)

    # ------------------------------------------------------------------

    def _activate_profile(self, inst) -> None:
        self._profile = profile_for(getattr(inst, "atype", None))
        self._profile_attack_id = getattr(inst, "id", None)
        self._profile_start_t = float(getattr(inst, "t0", self.sim.t) or self.sim.t)

    def _reset_attack_state(self) -> None:
        self._stage_done.clear()
        self._evidence.clear()
        self._evidence_floor = self.seq
        self._ghost_seen.clear()
        self._cbr_rise_reported = False
        # 注意：_commanded/_affected/_speed_drop/_drop_reported/_last_cmd 是“本次运行内
        # 按车累计”的遥测。不能在这里清空，否则第二起攻击开始后，第一辆受害车的
        # state 卡片会突然变成 ttc=null / speed_drop=0，看起来像“状态丢了”。
        self._radar_last_tick.clear()
        # 攻击 start() 内同步发出的记录（如 U4 克隆证书）发生在
        # trace 激活 profile 之前；回扫最近事件，避免丢掉 S1/S2 证据。
        self._live_scan_seq = max(0, self.seq - 200)
        pc5 = self.frames.get("net:pc5")
        if pc5:
            vals = pc5.get("values") or {}
            self._cbr_base = vals.get("cbr")
            self._offered_base = vals.get("offered")

    def _update_attacks(self) -> None:
        for inst in list(self.sim.scheduler.instances):
            aid = inst.id
            snap = inst.snapshot()
            new = aid not in self._attacks
            ended = bool(snap.get("finished"))
            info = {
                "id": aid, "type": snap.get("type"), "label": snap.get("label"),
                "kind": snap.get("kind"), "t0": snap.get("t0"),
                "t1": snap.get("t1"), "started": snap.get("started"),
                "finished": ended, "amplitude": snap.get("amplitude"),
                "target": snap.get("target"),
                "params": snap.get("params") or {},
                "rsu": getattr(inst, "rsu_id", None),
                "victim": self._victim_of(inst),
                "ghost_count": len(getattr(inst, "ghosts", []) or []),
                "extra_load": getattr(inst, "extra_load", None),
            }
            old = self._attacks.get(aid)
            was_started = bool(old.get("started")) if old else False
            if new:
                self._attacks[aid] = dict(info, started=bool(snap.get("started")),
                                          finished=ended)
                self._add_attack_targets(inst)
                if snap.get("started"):
                    self._activate_profile(inst)
                    self._reset_attack_state()
                if snap.get("started"):
                    self._event(
                        "attack.start",
                        f"{info['type']} {aid} · rsu={info['rsu'] or '-'} victim={info['victim'] or '-'}",
                        data=info, attack_id=aid, target_id=f"atk:{aid}",
                        severity="attack",
                    )
            elif old:
                self._attacks[aid].update(info)
                if old["finished"] != ended:
                    self._attacks[aid]["finished"] = ended
                if ended:
                    self._event("attack.end", f"{info['type']} {aid} 结束",
                                data=info, attack_id=aid, target_id=f"atk:{aid}",
                                severity="attack")
            if old is not None and not was_started and snap.get("started"):
                self._activate_profile(inst)
                self._reset_attack_state()
                self._attacks[aid]["started"] = True
                self._add_attack_targets(inst)
                self._event(
                    "attack.start",
                    f"{info['type']} {aid} · rsu={info['rsu'] or '-'} victim={info['victim'] or '-'}",
                    data=info, attack_id=aid, target_id=f"atk:{aid}",
                    severity="attack",
                )
            self._frame(f"atk:{aid}", info,
                        summary=f"{info['type']} · {'结束' if ended else ('进行' if info['started'] else '等待')}")
            if info["victim"]:
                self._ensure_state_target(info["victim"])

    def _collect_live_evidence(self) -> None:
        """实时模式下的阶段匹配：只扫新增事件，单步模式仍用 _collect_evidence。"""
        profile = self._profile
        if profile is None or len(self._evidence) >= len(profile.stages):
            return
        for ev in list(self.events):
            seq = int(ev.get("seq", 0))
            if seq <= self._live_scan_seq:
                continue
            self._live_scan_seq = seq
            if (seq <= self._evidence_floor
                    and float(ev.get("t", 0.0)) < self._profile_start_t - 1e-9):
                continue
            event_attack = ev.get("attack_id")
            if (event_attack and self._profile_attack_id
                    and event_attack != self._profile_attack_id):
                continue
            for stage in profile.stages:
                if stage.id in self._evidence:
                    continue
                if stage.matches(ev):
                    self._evidence[stage.id] = ev
                    break

    def _collect_evidence(self) -> None:
        """把“已经发生过”的关键事件按当前 profile 的阶段归档。"""
        profile = self._profile
        if profile is None:
            return
        for ev in self.events:
            if (ev.get("seq", 0) <= self._evidence_floor
                    and float(ev.get("t", 0.0)) < self._profile_start_t - 1e-9):
                continue
            # 多攻击并存时，只把当前 profile 的攻击事件归到本 profile；
            # core/app 事件的 attack_id 可能为空，仍允许匹配。
            event_attack = ev.get("attack_id")
            if (event_attack and self._profile_attack_id
                    and event_attack != self._profile_attack_id):
                continue
            for stage in profile.stages:
                if stage.id in self._evidence:
                    continue
                if stage.matches(ev):
                    self._evidence[stage.id] = ev
                    break

    def _maybe_finish_step(self, ctx, boundary: str,
                           allow_max: bool = True) -> str | None:
        """在指定边界求值；命中时生成 StepFrame 并返回 stage id。"""
        self._collect_evidence()
        profile = self._profile
        if profile is None:
            return None
        reason = None
        title = None
        narrative = None
        attack_id = None
        evidence = None
        for stage in profile.stages:
            if stage.id in self._stage_done:
                continue
            if stage.pause_at != boundary:
                continue
            ev = self._evidence.get(stage.id)
            if ev is None:
                continue
            if stage.wait_for:
                missing = [x for x in stage.wait_for if x not in self._stage_done]
                if missing:
                    ref = self._evidence.get(stage.wait_ref or "")
                    # 参考阶段尚未出现时必须等待，不能用 None 绕过顺序约束。
                    if ref is None:
                        continue
                    if self._t - float(ref.get("t", 0.0)) < stage.wait_s:
                        continue
            reason = stage.id
            title = stage.title
            evidence = ev
            attack_id = ev.get("attack_id") or self._profile_attack_id
            narrative = ev.get("summary")
            break
        if reason is None:
            if allow_max and ctx.t - self._step_from_t >= 2.0:
                reason, title = "MAX", "继续推进"
                narrative = "本段没有命中新的检查点，已推进 2 s"
            else:
                return None
        if reason != "MAX":
            self._stage_done.add(reason)
        events = [e for e in self.events if e["seq"] > self._step_from_seq]
        if evidence and evidence["seq"] <= self._step_from_seq:
            events = [evidence] + events
        seen = set()
        uniq = []
        for e in events:
            if e["seq"] in seen:
                continue
            seen.add(e["seq"])
            uniq.append(e)
        uniq.sort(key=lambda e: e["seq"])
        self._step_index += 1
        after = copy.deepcopy(self.frames)
        prefix = attack_id or profile.id
        step = {
            "schema": "isacsim.step/1",
            "step_id": f"{prefix}:{reason}:{self._step_index}",
            "index": self._step_index,
            "title": title,
            "reason": reason,
            "from": {"seq": self._step_from_seq, "tick": self._step_from_tick,
                     "t": round(self._step_from_t, 3)},
            "to": {"seq": self.seq, "tick": self._tick, "t": round(self._t, 3)},
            "attack_id": attack_id,
            "profile_id": profile.id,
            "stage_id": reason,
            "narrative": narrative,
            "before": self._step_before,
            "after": after,
            "events": uniq[-80:],
            "alerts": [e for e in uniq if e["kind"] == "alert"],
        }
        self.steps.append(step)
        self.last_step = step
        self._step_mode = None
        self._pause_reason = f"checkpoint:{reason}"
        return reason

    def _handle_checkpoint(self, boundary: str, ctx,
                           *, allow_max: bool = True) -> bool:
        if self._step_mode != "checkpoint":
            return False
        with self.lock:
            reason = self._maybe_finish_step(ctx, boundary, allow_max)
            pause_reason = self._pause_reason
        if reason is None:
            return False
        if boundary == "after_tick":
            self.sim.pause(pause_reason)
        else:
            # 在层边界真正停住仿真线程；resume/step/stop 负责唤醒。
            self.sim.pause_at(pause_reason)
        return True

    # ------------------------------------------------------------------
    # read API
    # ------------------------------------------------------------------
    # 攻击阶段指示栏

    def _stage_bar(self) -> dict | None:
        profile = self._profile
        aid = self._profile_attack_id
        info = self._attacks.get(aid) if aid else None
        if profile is None or not aid:
            # 已注入但还没开始的剧本（延迟启动）：用 scheduler 里的实例占位
            for inst in list(self.sim.scheduler.instances):
                if getattr(inst, "started", False) or getattr(inst, "finished", False):
                    continue
                p = profile_for(getattr(inst, "atype", None))
                if not p.stages:
                    continue
                snap = inst.snapshot()
                spec = getattr(inst, "spec", None)
                planned = getattr(spec, "start", None)
                profile, aid = p, getattr(inst, "id", None)
                # 未启动时 t0 还是 0，不能拿来算相对时间；有显式 start 就用计划值。
                info = {"id": aid, "type": snap.get("type"),
                        "label": snap.get("label"),
                        "t0": planned, "t1": None,
                        "started": False, "finished": False}
                break
        if profile is None or not profile.stages or not aid:
            return None

        info = info or {}
        t0 = info.get("t0")
        t1 = info.get("t1")
        now = float(self.sim.t)
        stages = list(profile.stages)
        matched = [st.id for st in stages if st.id in self._evidence]
        matched_set = set(matched)
        frontier = next((i for i, st in enumerate(stages)
                         if st.id not in matched_set), None)
        finished = bool(info.get("finished")) or "END" in matched_set
        if finished:
            state = "finished"
        elif info.get("started"):
            state = "active"
        else:
            state = "waiting"

        def rel(t):
            if t is None or t0 is None:
                return None
            return round(float(t) - float(t0), 3)

        items = []
        for idx, st in enumerate(stages):
            ev = self._evidence.get(st.id)
            # 证据可能乱序到达（A2 的 PC5/减速早于注入制动），
            # 因此“已匹配即 done”，未匹配的：
            #   已结束 → skipped；profile 顺序上下一个待匹配 → active；其余 pending。
            if st.id in matched_set:
                status = "done"
            elif finished:
                status = "skipped"
            elif frontier == idx and st.id != "END" and state == "active":
                status = "active"
            else:
                status = "pending"
            t_exit = None
            if ev is not None:
                for nxt in stages[idx + 1:]:
                    if nxt.id in matched_set:
                        nt = rel((self._evidence[nxt.id] or {}).get("t"))
                        if nt is not None and rel(ev.get("t")) is not None \
                                and nt > rel(ev.get("t")) + 1e-6:
                            t_exit = nt
                        break
            evidence = None
            if ev is not None:
                data = ev.get("data") or {}
                evidence = {
                    "kind": ev.get("kind"),
                    "summary": ev.get("summary"),
                    "target_id": ev.get("target_id"),
                    "attack_id": ev.get("attack_id"),
                    "severity": ev.get("severity"),
                    "t": round(float(ev.get("t", now)), 3),
                    # 完整 stage 证据：保留该事件的关键字段（不含大数组）。
                    "data": {k: v for k, v in data.items()
                             if k not in ("nodes", "stages")},
                }
            items.append({
                "id": st.id, "title": st.title, "status": status,
                "t_enter": rel((ev or {}).get("t")),
                "t_exit": t_exit,
                "evidence": evidence,
            })

        others = []
        for inst in list(self.sim.scheduler.instances):
            if getattr(inst, "id", None) == aid or getattr(inst, "finished", False):
                continue
            if getattr(inst, "started", False):
                others.append({"id": inst.id, "type": getattr(inst, "atype", None)})

        return {
            "attack_id": aid,
            "type": info.get("type"),
            "label": info.get("label"),
            "t0": t0, "t1": t1, "now": round(now, 3),
            "state": state,
            "current": (stages[frontier].id
                        if frontier is not None and not finished
                        and stages[frontier].id != "END"
                        else (matched[-1] if matched else None)),
            "stages": items,
            "others": others,
        }

    @staticmethod
    def _step_public(step: dict | None) -> dict | None:
        if not step:
            return None
        out = {k: v for k, v in step.items()
               if k not in ("before", "after", "events", "alerts")}
        out["event_count"] = len(step.get("events", []))
        out["alert_count"] = len(step.get("alerts", []))
        return out
