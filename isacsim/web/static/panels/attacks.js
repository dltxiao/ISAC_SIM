/* 攻击编排面板（docs/17 §U9）。 */
const $ = (id) => document.getElementById(id);

export function updateAttacks(s) {
    const list = s.attack_instances || [];
    const box = $("attackList");
    box.innerHTML = "";
    if (!list.length) {
      box.innerHTML = `<p class="muted small">本次运行尚未注入攻击</p>`;
      return;
    }
    const t = s.sim_time || 0;
    for (const a of list.slice().reverse()) {
      const dur = Math.max(0.1, (a.t1 || 0) - (a.t0 || 0));
      const pct = Math.max(0, Math.min(100, ((t - a.t0) / dur) * 100));
      const status = a.finished ? "已结束" : (a.started ? "进行中" : "等待中");
      const div = document.createElement("div");
      div.className = "attack";
      div.innerHTML = `
        <header><b>${a.type}</b><span class="tag">${a.kind === "campaign" ? "跨层" : "单体"} · ${status}</span></header>
        <div class="meta"><span>${a.label || ""}</span><span>${(a.t0 || 0).toFixed(1)}s → ${(a.t1 || 0).toFixed(1)}s</span></div>
        <div class="bar"><i style="width:${pct}%"></i></div>`;
      box.appendChild(div);
    }
  }
