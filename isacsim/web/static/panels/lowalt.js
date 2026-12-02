/* 低空面板：UAV 详情、UTM 计划、时序图（docs/17 §U9）。 */
const $ = (id) => document.getElementById(id);

  export function updateLowaltPanel(s, ctx) {
    const pane = $("tab-lowalt");
    if (!pane || !pane.classList.contains("active")) return;  // 隐藏时不画（docs/17 §U5）
    const box = $("uavDetail");
    if (!box) return;
    const uavs = (s && s.uavs) || [];
    if (!uavs.length) {
      box.innerHTML = `<p class="muted small">低空场景启动后，点击地图上的 UAV 查看状态；非低空场景无数据。</p>`;
      $("utmPlans").innerHTML = `<p class="muted small">暂无计划</p>`;
      drawUavChart(null, null, ctx);
      return;
    }
    let u = uavs.find((x) => x.id === ctx.selectedUav);
    if (!u) { u = uavs[0]; ctx.onSelectUav(u.id); }
    const plan = ((s.utm && s.utm.plans) || []).find((p) => p.uav_id === u.id) || {};
    const order = ((s.logi && s.logi.orders) || []).find((o) => o.uav_id === u.id) || {};
    const flags = (u.flags || []).join(", ") || "正常";
    const cls = (u.flags || []).length ? "bad" : "";
    const res = plan.resolution || {};
    box.innerHTML = `<div class="kv">
      <span class="k">UAV</span><span class="v">${u.id}</span>
      <span class="k">阶段</span><span class="v ${cls}">${u.phase} · ${flags}</span>
      <span class="k">位置</span><span class="v">(${u.x.toFixed(1)}, ${u.y.toFixed(1)}) · ${u.z.toFixed(1)} m</span>
      <span class="k">速度</span><span class="v">${(u.speed || 0).toFixed(2)} m/s</span>
      <span class="k">电量</span><span class="v">${(u.battery_pct || 0).toFixed(1)} %</span>
      <span class="k">C2 / RID</span><span class="v">${u.link_state} / ${u.rid_state}</span>
      <span class="k">任务</span><span class="v">${u.mission_id || "—"} · wp ${u.waypoint_idx ?? "—"}</span>
      <span class="k">计划</span><span class="v">${plan.plan_id || "—"} · rev ${plan.revision || 0}</span>
      <span class="k">订单</span><span class="v">${order.order_id || "—"} · ${u.order_status || "—"}</span>
      <span class="k">4D 调配</span><span class="v">${res.maneuver ? `${res.maneuver} · peer ${res.peer || "-"} · ${res.action || ""}` : "无"}</span>
    </div>`;
    const plans = ((s.utm && s.utm.plans) || []).slice().sort((a, b) => String(a.uav_id).localeCompare(String(b.uav_id)));
    $("utmPlans").innerHTML = plans.length ? plans.map((p) => {
      const r = p.resolution || {};
      return `<div class="plan ${p.revision ? "revised" : ""}">
        <div class="head"><b>${p.uav_id} · ${p.plan_id}</b><span>${p.status} · rev ${p.revision || 0}</span></div>
        <div class="meta">${p.corridor_id || ""} · z ${p.z_min_m ?? "—"}–${p.z_max_m ?? "—"} m · ${p.auth_id || ""}</div>
        ${r.maneuver ? `<div class="resolution">${r.action || ""} ${r.maneuver} · peer ${r.peer || "-"} · 间隔 ${r.separation_before_m ?? "-"}→${r.separation_after_m ?? "-"} m</div>` : ""}
      </div>`;
    }).join("") : `<p class="muted small">暂无计划</p>`;
    drawUavChart(s, u.id, ctx);
  }

  export function drawUavChart(s, uid, ctx) {
    const c = $("uavChart");
    if (!c) return;
    const dpr = window.devicePixelRatio || 1;
    const rect = c.getBoundingClientRect();
    c.width = Math.max(1, Math.floor(rect.width * dpr));
    c.height = Math.max(1, Math.floor(rect.height * dpr));
    const g = c.getContext("2d");
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    const w = rect.width, h = rect.height;
    g.clearRect(0, 0, w, h);
    g.fillStyle = "#0b1219"; g.fillRect(0, 0, w, h);
    if (!s || !uid) {
      g.fillStyle = "#7d8fa3"; g.font = "12px sans-serif";
      g.fillText("选中 UAV 后显示高度/电量/速度", 12, h / 2);
      return;
    }
    const now = Number(s.sim_time || 0);
    let hist = ctx.history.filter((x) => x.t <= now + 1e-6 && x.t >= now - 60);
    if (ctx.replay.active) hist = ctx.history.slice(0, ctx.replay.idx + 1).filter((x) => x.t >= now - 60);
    const rows = hist.map((x) => {
      const u = (x.snap.uavs || []).find((v) => v.id === uid);
      return u ? { t: x.t, z: u.z, battery: u.battery_pct, speed: u.speed } : null;
    }).filter(Boolean);
    const padL = 34, padR = 36, padT = 28, padB = 18;
    const plotW = Math.max(10, w - padL - padR);
    const plotH = Math.max(10, h - padT - padB);
    const t0 = rows.length ? rows[0].t : now - 60;
    const t1 = rows.length ? rows[rows.length - 1].t : now;
    const span = Math.max(1, t1 - t0);
    const xOf = (t) => padL + (t - t0) / span * plotW;
    const zmax = Math.max(1.0, Number((s.airspace && s.airspace.bounds && s.airspace.bounds.zmax) || 300));
    const yZ = (v) => padT + plotH - Math.min(1, Math.max(0, v / zmax)) * plotH;
    const yB = (v) => padT + plotH - Math.min(1, Math.max(0, v / 100)) * plotH;
    const yS = (v) => padT + plotH - Math.min(1, Math.max(0, v / 25)) * plotH;
    g.strokeStyle = "rgba(90,120,150,.16)"; g.lineWidth = 1;
    for (let i = 0; i <= 4; i++) {
      const y = padT + plotH * i / 4;
      g.beginPath(); g.moveTo(padL, y); g.lineTo(padL + plotW, y); g.stroke();
    }
    const line = (key, fn, color) => {
      if (!rows.length) return;
      g.strokeStyle = color; g.lineWidth = 1.8; g.beginPath();
      rows.forEach((r, i) => {
        const x = xOf(r.t), y = fn(r[key]);
        if (i === 0) g.moveTo(x, y); else g.lineTo(x, y);
      });
      g.stroke();
    };
    line("z", yZ, "#61d6a5");
    line("battery", yB, "#f0a93b");
    line("speed", yS, "#50b4dc");
    g.fillStyle = "#7d8fa3"; g.font = "10px sans-serif";
    g.fillText(`${Math.round(zmax)}m`, 4, padT + 8);
    g.fillText("0", 4, padT + plotH);
    // 图例单独一行，避免压在 300m 刻度上（docs/17 §U13）
    let lx = padL;
    for (const [label, color] of [["高度", "#61d6a5"], ["电量", "#f0a93b"], ["速度", "#50b4dc"]]) {
      g.fillStyle = color; g.fillRect(lx, 10, 7, 7);
      g.fillStyle = "#7d8fa3"; g.fillText(label, lx + 11, 17);
      lx += 62;
    }
    g.fillStyle = "#7d8fa3";
    g.fillText(`${t0.toFixed(1)}s`, padL, h - 4);
    g.textAlign = "right"; g.fillText(`${t1.toFixed(1)}s`, padL + plotW, h - 4);
    g.textAlign = "left";
  }
