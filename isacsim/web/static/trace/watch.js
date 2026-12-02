/* 追踪页顶栏与 watch 树（docs/17 §U9）。 */
import { escapeHtml as esc, fmtNumber as fmt } from "../core/format.js";
import { stateLabel } from "../core/status.js";

const $ = (id) => document.getElementById(id);

export function createWatchView({ getState, targetMatches, summaryOf, focusTarget, getStepBusy }) {
    function renderHeader() {
      const state = getState();
      const stepBusy = getStepBusy();
      const s = state.snap || {};
    const [text, cls] = stateLabel(s.state);
    const badge = $("stateBadge");
    badge.textContent = text;
    badge.className = `badge ${cls}`;
    $("simTime").textContent = `${fmt(s.t, 2)} s`;
    $("tickNo").textContent = fmt(s.tick, 0);
    $("cursorNo").textContent = fmt(s.cursor, 0);
    $("modeLabel").textContent = s.step_mode || (s.state === "paused" ? "paused" : "live");
    const run = s.attacks && Object.keys(s.attacks).length
      ? `run: ${Object.keys(s.attacks).join(", ")}` : "无活动攻击";
    $("runInfo").textContent = `${run} · ${s.pause_reason || "运行中"}`;
    $("btnStep").disabled = stepBusy || !(s.state === "paused" || s.state === "running");
    $("btnTick").disabled = $("btnStep").disabled;
    $("btnPause").disabled = s.state !== "running";
    $("btnResume").disabled = s.state !== "paused";
    const active = s.state === "running" || s.state === "paused";
    $("btnStart").disabled = !(s.state === "idle" || s.state === "stopped" || s.state === "error");
    $("btnStop").disabled = !active;
    $("btnInject").disabled = !active;
    $("btnInject").title = active ? "注入后自动暂停，点“下一步”走检查点" : "请先开始仿真";
    $("connInfo").textContent = s.enabled === false ? "追踪未启用" : "实时连接";
  }

  // ------------------------------------------------------------- tree

    function renderTree() {
      const state = getState();
      const s = state.snap || {};
    const q = state.filter.toLowerCase();
    const targets = (s.targets || []).filter((t) => targetMatches(t, q));
    $("watchCount").textContent = String(targets.length);
    const groups = {};
    for (const t of targets) (groups[t.group] = groups[t.group] || []).push(t);
    let html = "";
    for (const [g, items] of Object.entries(groups)) {
      html += `<div class="watch-group">${esc(g)}</div>`;
      for (const t of items) {
        const f = (s.frames || {})[t.id];
        const dotCls = f && f.status === "changed" ? "changed" : "";
        const att = (t.group === "Attacks") ? "attack" : "";
        const active = state.selectedTarget === t.id ? "active" : "";
        html += `<div class="watch-item ${active}" data-target="${esc(t.id)}" title="${esc(t.description || t.id)}">
          <span class="dot ${dotCls} ${att}"></span>
          <span class="wid">${esc(t.id)}</span>
          <span class="wsum">${esc(summaryOf(f))}</span>
        </div>`;
      }
    }
    $("watchTree").innerHTML = html || `<p class="muted small">没有匹配的 target</p>`;
    $("watchTree").querySelectorAll(".watch-item").forEach((el) => {
      el.onclick = () => focusTarget(el.dataset.target);
    });
  }

  // ------------------------------------------------------------ cards
  // ----------------------------------------------------------- events

  return { renderHeader, renderTree };
}
