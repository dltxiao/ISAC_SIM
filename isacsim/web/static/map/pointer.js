/* 画布指针交互：悬停提示、核心网/低空/车辆/幽灵拾取（docs/17 §U9）。 */
const $ = (id) => document.getElementById(id);

export function initPointer(ctx) {
  const { canvas, getState, setSelected, setSelectedUav,
          pickCore, pickVehicle, pickUav, pickGhost,
          draw, healthOf, statusColor, updateLowaltPanel } = ctx;
  let coreHover = null;
  let hover = null;

    canvas.addEventListener("mousemove", (ev) => {
      const tip = $("tooltip");
      const c = pickCore(ev);
      if (c) {
        coreHover = c;
        const rect = canvas.getBoundingClientRect();
        const h = healthOf(c.node);
        tip.style.display = "block";
        tip.style.left = `${ev.clientX - rect.left + 14}px`;
        tip.style.top = `${ev.clientY - rect.top + 12}px`;
        tip.innerHTML = `<b>${c.id}</b><br>状态：<span style="color:${statusColor(c.node)}">${h.status}</span><br>
          原因：${(h.reasons || []).join("、") || "—"}<br>
          负载：${Math.round((((h.metrics || {}).load) || 0) * 100)}%`;
        canvas.style.cursor = "help";
        return;
      }
      coreHover = null;
      if (getState() && getState().profile === "lowalt") {
        const u = pickUav(ev);
        if (u) {
          hover = null;
          const rect = canvas.getBoundingClientRect();
          const live = (getState().uavs || []).find((x) => x.id === u.id) || {};
          tip.style.display = "block";
          tip.style.left = `${ev.clientX - rect.left + 14}px`;
          tip.style.top = `${ev.clientY - rect.top + 12}px`;
          tip.innerHTML = `<b>${u.id}</b><br>阶段：${live.phase || "—"}<br>
            高度：${(u.z || 0).toFixed(1)} m<br>电量：${(live.battery_pct || 0).toFixed(1)}%<br>
            C2：${live.link_state || "—"} · RID：${live.rid_state || "—"}`;
          canvas.style.cursor = "pointer";
          return;
        }
        hover = null;
      }
      const g = pickGhost(ev);
      if (g) {
        hover = null;
        const rect = canvas.getBoundingClientRect();
        tip.style.display = "block";
        tip.style.left = `${ev.clientX - rect.left + 14}px`;
        tip.style.top = `${ev.clientY - rect.top + 12}px`;
        tip.innerHTML = `<b>${g.id}</b><br>类型：${g.cls}<br>来源：${g.sensor}<br>
          坐标：(${g.x.toFixed(1)}, ${g.y.toFixed(1)})<br>状态：伪造/未确认`;
        canvas.style.cursor = "help";
        return;
      }
      const v = pickVehicle(ev);
      hover = v;
      if (!v) { tip.style.display = "none"; canvas.style.cursor = "crosshair"; return; }
      const rect = canvas.getBoundingClientRect();
      tip.style.display = "block";
      tip.style.left = `${ev.clientX - rect.left + 14}px`;
      tip.style.top = `${ev.clientY - rect.top + 12}px`;
      tip.innerHTML = `<b>${v.id}</b><br>类型：${v.cls}<br>速度：${v.speed.toFixed(1)} m/s<br>
        ${(v.flags || []).length ? `被攻击：${v.flags.join(", ")}` : "状态：正常"}`;
      canvas.style.cursor = "pointer";
    });

    canvas.addEventListener("mouseleave", () => {
      $("tooltip").style.display = "none";
      coreHover = null;
    });
    canvas.addEventListener("click", (ev) => {
      const c = pickCore(ev);
      if (c) {
        const tab = document.querySelector("button[data-tab='infra']");
        if (tab) tab.click();
        return;
      }
      if (getState() && getState().profile === "lowalt") {
        const u = pickUav(ev);
        if (u) {
          setSelectedUav(u.id);
          setSelected(null);
          const tab = document.querySelector("button[data-tab='lowalt']");
          if (tab) tab.click();
          updateLowaltPanel();
          draw();
        } else {
          setSelectedUav(null);
          draw();
        }
        return;
      }
      const v = pickVehicle(ev);
      setSelected(v ? v.id : null);
      draw();
    });
}
