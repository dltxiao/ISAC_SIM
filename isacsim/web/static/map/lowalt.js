/* 低空 2.5D 空域绘制（docs/17 §U9）：纯绘制，返回可拾取的 UAV 屏幕坐标。 */
  // ---- 低空 2.5D：直接按 airspace.bounds 建局部变换，不依赖 SUMO 路网 ----
  export function drawLowAlt({ canvas, ctx, state, lowaltFlags, history, replay, selectedUav }) {
    const w = canvas.clientWidth, h = canvas.clientHeight;
    const air = state.airspace || {};
    const b = air.bounds || {xmin: 0, ymin: 0, xmax: 2000, ymax: 1500};
    const pad = 34;
    const scale = Math.min((w - pad * 2) / Math.max(1, b.xmax - b.xmin),
                           (h - pad * 2) / Math.max(1, b.ymax - b.ymin));
    const ox = (w - (b.xmax - b.xmin) * scale) / 2;
    const oy = (h - (b.ymax - b.ymin) * scale) / 2;
    const pt = (x, y) => [ox + (x - b.xmin) * scale, oy + (b.ymax - y) * scale];
    const zmax = Math.max(1.0, Number(b.zmax) || 300.0);
    const altScale = Math.min(0.95, (h * 0.34) / zmax);
    const pt3 = (x, y, z) => {
      const [sx, sy] = pt(x, y);
      return [sx, sy - Math.max(0, Number(z) || 0) * altScale];
    };
    const lowaltPick = [];
    ctx.save();
    ctx.strokeStyle = "rgba(90,140,170,.35)";
    ctx.lineWidth = 1;
    ctx.strokeRect(ox, oy, (b.xmax - b.xmin) * scale, (b.ymax - b.ymin) * scale);

    // 高度刻度（右侧，0–150 m）
    ctx.fillStyle = "rgba(125,143,163,.75)";
    ctx.font = "9px sans-serif";
    for (let z = 0; z <= zmax + 1e-6; z += 50) {
      const y = oy + (b.ymax - b.ymin) * scale - z * altScale;
      ctx.strokeStyle = "rgba(90,140,170,.12)";
      ctx.beginPath(); ctx.moveTo(ox, y); ctx.lineTo(ox + (b.xmax - b.xmin) * scale, y); ctx.stroke();
      ctx.fillText(`${z}m`, ox + (b.xmax - b.xmin) * scale + 4, y + 3);
    }
    ctx.fillStyle = "rgba(125,143,163,.75)";
    ctx.font = "9px sans-serif";
    ctx.fillText("高度 z / m", ox + (b.xmax - b.xmin) * scale + 4, oy - 4);

    if (lowaltFlags.corridors) {
      for (const c of air.corridors || []) {
        const wps = c.waypoints || [];
        if (wps.length < 2) continue;
        ctx.strokeStyle = "rgba(80,180,220,.30)";
        ctx.lineWidth = Math.max(4, (c.width_m || 80) * scale);
        ctx.lineCap = "round";
        ctx.beginPath();
        for (let i = 0; i < wps.length; i++) {
          const [sx, sy] = pt(wps[i][0], wps[i][1]);
          if (i === 0) ctx.moveTo(sx, sy); else ctx.lineTo(sx, sy);
        }
        ctx.stroke();
        ctx.fillStyle = "rgba(80,180,220,.65)";
        ctx.font = "10px sans-serif";
        ctx.fillText(c.id, ...pt(wps[0][0], wps[0][1]));
      }
    }
    if (lowaltFlags.geofences) {
      for (const g of air.geofences || []) {
        const poly = g.polygon || [];
        if (poly.length < 3) continue;
        ctx.fillStyle = "rgba(224,90,90,.13)";
        ctx.strokeStyle = "rgba(224,90,90,.7)";
        ctx.lineWidth = 1.2;
        ctx.beginPath();
        poly.forEach(([x, y], i) => {
          const [sx, sy] = pt(x, y);
          if (i === 0) ctx.moveTo(sx, sy); else ctx.lineTo(sx, sy);
        });
        ctx.closePath();
        ctx.fill();
        ctx.stroke();
      }
    }
    if (lowaltFlags.docks) {
      for (const d of air.docks || []) {
        const [sx, sy] = pt(d.x, d.y);
        ctx.fillStyle = "#54d18a";
        ctx.fillRect(sx - 4, sy - 4, 8, 8);
        if (lowaltFlags.labels) {
          ctx.fillStyle = "rgba(180,220,240,.85)";
          ctx.font = "10px sans-serif";
          ctx.fillText(d.id, sx + 6, sy + 3);
        }
      }
      for (const p of air.delivery_points || []) {
        const [sx, sy] = pt(p.x, p.y);
        ctx.strokeStyle = "#f0a93b";
        ctx.lineWidth = 1.6;
        ctx.beginPath(); ctx.arc(sx, sy, 6, 0, Math.PI * 2); ctx.stroke();
        if (lowaltFlags.labels) {
          ctx.fillStyle = "rgba(240,169,59,.9)";
          ctx.font = "10px sans-serif";
          ctx.fillText(p.id, sx + 8, sy + 3);
        }
      }
    }
    if (lowaltFlags.sensors) {
      for (const s of state.infrastructure || []) {
        const [sx, sy] = pt(s.x, s.y);
        ctx.strokeStyle = s.kind === "isac" ? "rgba(80,180,220,.35)" : "rgba(120,160,200,.3)";
        ctx.lineWidth = 1;
        ctx.beginPath(); ctx.arc(sx, sy, Math.max(10, (s.range || 500) * scale), 0, Math.PI * 2); ctx.stroke();
        ctx.fillStyle = s.kind === "isac" ? "#50b4dc" : "#7aa0c8";
        ctx.beginPath(); ctx.arc(sx, sy, 3, 0, Math.PI * 2); ctx.fill();
        if (lowaltFlags.labels) {
          ctx.fillStyle = "rgba(150,175,200,.7)";
          ctx.font = "10px sans-serif";
          ctx.fillText(`${s.id} · 覆盖 ${((s.range || 0) / 1000).toFixed(1)} km`, sx + 5, sy - 5);
        }
      }
    }

    // 历史轨迹：保留 60 s，抽稀到 3 s 一点，避免 2 Hz 快照拖慢绘制。
    const now = Number(state.sim_time || 0);
    const trailSnaps = replay.active
      ? history.slice(0, replay.idx + 1)
      : history.slice(-Math.min(history.length, 240));
    const trails = new Map();
    for (const item of trailSnaps) {
      if (item.t < now - 60 || item.t > now + 1e-6) continue;
      for (const u of item.snap.uavs || []) {
        if (!trails.has(u.id)) trails.set(u.id, []);
        const arr = trails.get(u.id);
        if (!arr.length || item.t - arr[arr.length - 1].t >= 3.0) {
          arr.push({ t: item.t, x: u.x, y: u.y, z: u.z });
        }
      }
    }
    ctx.lineWidth = 1.2;
    for (const [uid, pts] of trails) {
      if (pts.length < 2) continue;
      ctx.strokeStyle = uid === selectedUav ? "rgba(255,255,255,.55)"
        : "rgba(97,214,165,.20)";
      ctx.beginPath();
      pts.forEach((p, i) => {
        const [sx, sy] = pt3(p.x, p.y, p.z);
        if (i === 0) ctx.moveTo(sx, sy); else ctx.lineTo(sx, sy);
      });
      ctx.stroke();
    }

    if (lowaltFlags.intruders) {
      for (const it of state.intruders || []) {
        const [gx, gy] = pt(it.x, it.y);
        const [sx, sy] = pt3(it.x, it.y, it.z);
        ctx.strokeStyle = "rgba(224,90,90,.35)";
        ctx.setLineDash([2, 3]);
        ctx.beginPath(); ctx.moveTo(gx, gy); ctx.lineTo(sx, sy); ctx.stroke();
        ctx.setLineDash([]);
        ctx.save();
        ctx.translate(sx, sy);
        ctx.rotate(Math.PI / 4);
        ctx.fillStyle = "#e05a5a";
        ctx.fillRect(-5, -5, 10, 10);
        ctx.restore();
        if (lowaltFlags.labels) {
          ctx.fillStyle = "rgba(240,120,120,.9)";
          ctx.font = "10px sans-serif";
          ctx.fillText(`${it.id} · 非合作`, sx + 9, sy - 6);
        }
      }
    }

    for (const u of state.uavs || []) {
      const [gx, gy] = pt(u.x, u.y);
      const [sx, sy] = pt3(u.x, u.y, u.z);
      lowaltPick.push({ id: u.id, sx, sy, x: u.x, y: u.y, z: u.z });
      const color = u.phase === "EMERGENCY_LAND" ? "#e05a5a"
        : (u.link_state === "lost" ? "#f0a93b" : "#61d6a5");
      ctx.strokeStyle = "rgba(97,214,165,.22)";
      ctx.setLineDash([2, 4]);
      ctx.beginPath(); ctx.moveTo(gx, gy); ctx.lineTo(sx, sy); ctx.stroke();
      ctx.setLineDash([]);
      ctx.fillStyle = "rgba(97,214,165,.12)";
      ctx.beginPath(); ctx.arc(gx, gy, 2.5, 0, Math.PI * 2); ctx.fill();
      if (u.id === selectedUav) {
        ctx.strokeStyle = "#ffffff";
        ctx.lineWidth = 1.6;
        ctx.beginPath(); ctx.arc(sx, sy, 13, 0, Math.PI * 2); ctx.stroke();
      }
      ctx.fillStyle = color;
      ctx.strokeStyle = "rgba(6,12,18,.85)";
      ctx.lineWidth = 1.5;
      ctx.beginPath(); ctx.arc(sx, sy, 7, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
      if (u.flags && u.flags.length) {
        ctx.strokeStyle = "#f0a93b";
        ctx.lineWidth = 1.5;
        ctx.beginPath(); ctx.arc(sx, sy, 11, 0, Math.PI * 2); ctx.stroke();
      }
      if (lowaltFlags.labels) {
        ctx.fillStyle = "rgba(210,230,245,.9)";
        ctx.font = "10px sans-serif";
        ctx.fillText(`${u.id} · ${Math.round(u.z)}m`, sx + 9, sy - 6);
      }
    }
    ctx.restore();
    canvas.dataset.lowaltPick = String(lowaltPick.length);
    return lowaltPick;
  }
