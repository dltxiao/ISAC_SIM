/* 追踪页事件列表 / 时间轴 / 步骤横幅（docs/17 §U9）。 */
import { escapeHtml as esc, fmtNumber as fmt } from "../core/format.js";

const $ = (id) => document.getElementById(id);

  export function renderBanner(s) {
    const step = s.last_step;
    const b = $("stepBanner");
    if (step) {
      const from = step.from || {};
      const to = step.to || {};
      b.innerHTML = `
        <div class="step-title">${esc(step.title || step.reason)}
          <span class="step-reason">${esc(step.reason)} · ${esc(fmt(from.t, 2))}s → ${esc(fmt(to.t, 2))}s</span>
        </div>
        <div class="step-sub">${esc(step.narrative || "—")}</div>`;
    } else if (s.state === "paused") {
      b.innerHTML = `<div class="step-title">已暂停</div>
        <div class="step-sub muted">${esc(s.pause_reason || "manual")} · 点“下一步”推进到下一个检查点</div>`;
    } else {
      b.innerHTML = `<div class="step-title">连续运行</div>
        <div class="step-sub muted">注入攻击后，点“下一步”会在检查点暂停。</div>`;
    }
  }

  export function renderEvents(s, cache, selectedSeq) {
    const events = (s.events || []).slice(-50).reverse();
    $("eventCount").textContent = String((s.events || []).length);
    if (!events.length) {
      $("traceEvents").innerHTML = `<p class="muted small">暂无事件</p>`;
      return;
    }
    // 缓存最近事件，避免选中项被快照窗口挤掉后 Detail 失效。
    for (const e of events) cache.set(e.seq, e);
    if (cache.size > 300) {
      const drop = cache.size - 300;
      let i = 0;
      for (const k of cache.keys()) {
        if (i++ >= drop) break;
        cache.delete(k);
      }
    }
    $("traceEvents").innerHTML = `<div class="event-list">` + events.map((e) => {
      const cls = e.kind.startsWith("attack") ? "attack"
        : e.kind === "alert" ? "alert"
        : e.kind.includes("speed") || e.kind.includes("rise") ? "effect" : "";
      const active = selectedSeq === e.seq ? "active" : "";
      const forged = e.data && e.data.forged ? " forged" : "";
      return `<div class="event-item ${cls} ${active}${forged}" data-seq="${e.seq}" tabindex="0">
        <span class="et">${esc(fmt(e.t, 2))}s</span>
        <span class="ek">${esc(e.kind)}</span>
        <span class="es">${esc(e.summary)}</span>
      </div>`;
    }).join("") + `</div>`;
  }

  export function renderTimeline(s) {
    const dur = Number(s.duration_s || 60);
    const t = Number(s.t || 0);
    $("timelineFill").style.width = `${Math.max(0, Math.min(100, (t / dur) * 100))}%`;
    const marks = [];
    for (const [aid, a] of Object.entries(s.attacks || {})) {
      const t0 = Number(a.t0 || 0);
      const t1 = Number(a.t1 || t0);
      if (t0 > 0) marks.push(`<span class="timeline-mark attack" style="left:${(t0 / dur) * 100}%"
        title="${esc(aid)} start ${t0}s"></span>`);
      if (t1 > t0) marks.push(`<span class="timeline-mark attack" style="left:${(t1 / dur) * 100}%"
        title="${esc(aid)} end ${t1}s"></span>`);
    }
    for (const e of (s.events || [])) {
      if (e.kind === "alert") {
        marks.push(`<span class="timeline-mark alert" style="left:${(Number(e.t || 0) / dur) * 100}%"
          title="${esc(e.summary)}"></span>`);
      }
    }
    $("timelineMarks").innerHTML = marks.join("");
  }
