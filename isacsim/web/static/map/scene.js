/* 路网/车辆/幽灵/选中态绘制（docs/17 §U9）：纯绘制，上下文显式注入。 */

  export function drawLanes({ ctx, net, toScreen, transform }) {
    for (const lane of net.lanes || []) {
      if (!lane.shape || lane.shape.length < 2) continue;
      ctx.beginPath();
      lane.shape.forEach((p, i) => {
        const [sx, sy] = toScreen(p.x, p.y);
        if (i === 0) ctx.moveTo(sx, sy); else ctx.lineTo(sx, sy);
      });
      ctx.strokeStyle = "#22303f";
      ctx.lineWidth = Math.max(2, (lane.width || 3.2) * transform.scale);
      ctx.lineCap = "butt";
      ctx.stroke();
      ctx.strokeStyle = "rgba(120,160,200,.10)";
      ctx.lineWidth = 1;
      ctx.setLineDash([6, 10]);
      ctx.stroke();
      ctx.setLineDash([]);
    }
    for (const j of net.junctions || []) {
      const [sx, sy] = toScreen(j.x, j.y);
      ctx.fillStyle = "rgba(40,56,72,.6)";
      ctx.beginPath(); ctx.arc(sx, sy, 5, 0, Math.PI * 2); ctx.fill();
    }
    if (net.traffic_lights && net.traffic_lights.length) {
      for (const t of net.traffic_lights) {
        const [sx, sy] = toScreen(t.x, t.y);
        ctx.fillStyle = "#f0a93b";
        ctx.beginPath(); ctx.arc(sx, sy, 4, 0, Math.PI * 2); ctx.fill();
      }
    }
  }


  export function drawSensors({ ctx, state, toScreen, transform }) {
    const sensors = (state && state.infrastructure) || [
      { id: "RSU-01", x: 60, y: 6, kind: "rsu", range: 220, fov: 120, yaw: 0 },
      { id: "RSU-02", x: 200, y: 6, kind: "rsu", range: 220, fov: 120, yaw: 0 },
      { id: "RSU-03", x: 340, y: 6, kind: "rsu", range: 220, fov: 120, yaw: 180 },
      { id: "GNB-01", x: 200, y: -40, kind: "gnb", range: 400, fov: 140, yaw: 30 },
    ];
    for (const s of sensors) {
      const [sx, sy] = toScreen(s.x, s.y);
      const color = s.kind === "rsu" ? "#3ba7ff" : "#35c48a";
      if (s.kind === "rsu") {
        ctx.beginPath();
        ctx.arc(sx, sy, s.range * transform.scale, 0, Math.PI * 2);
        ctx.strokeStyle = "rgba(59,167,255,.10)";
        ctx.lineWidth = 1;
        ctx.stroke();
      }
      ctx.beginPath();
      ctx.arc(sx, sy, s.kind === "rsu" ? 5 : 7, 0, Math.PI * 2);
      ctx.fillStyle = color;
      ctx.fill();
      ctx.strokeStyle = "rgba(255,255,255,.5)";
      ctx.lineWidth = 1;
      ctx.stroke();
      ctx.fillStyle = "rgba(150,175,200,.75)";
      ctx.font = "10px sans-serif";
      ctx.fillText(s.id, sx + 8, sy - 6);
    }
  }


  export function vehicleColor(v) {
    if (v.flags && v.flags.length) return "#f0a93b";
    if (v.cls === "truck") return "#6b7f95";
    return "#b8c8da";
  }

export function drawVehicles({ ctx, state, toScreen, transform, selected }) {
  const list = state.vehicles || [];
  for (const v of list) {
    const [sx, sy] = toScreen(v.x, v.y);
    const l = Math.max(6, (v.length || 4.5) * transform.scale);
    const w = Math.max(3, (v.width || 1.8) * transform.scale);
    ctx.save();
    ctx.translate(sx, sy);
    ctx.rotate(-(v.heading || 0) * Math.PI / 180);
    ctx.fillStyle = vehicleColor(v);
    ctx.strokeStyle = v.id === selected ? "#ffffff" : "rgba(6,12,18,.8)";
    ctx.lineWidth = v.id === selected ? 2 : 1;
    ctx.beginPath();
    ctx.roundRect(-l / 2, -w / 2, l, w, 2);
    ctx.fill();
    ctx.stroke();
    if (v.flags && v.flags.length) {
      ctx.strokeStyle = "#f0a93b";
      ctx.lineWidth = 1.2;
      ctx.beginPath();
      ctx.arc(0, 0, Math.max(l, w) * 0.85, 0, Math.PI * 2);
      ctx.stroke();
    }
    ctx.restore();
  }
}

const GHOST_COLOR = "#e05a5a";

  // 它们是静止世界坐标，所以按快照里的 x/y 直接画，不跟车走。
  export function drawGhosts({ ctx, state, toScreen }) {
    const list = (state && state.ghosts) || [];
    for (const g of list) {
      const [sx, sy] = toScreen(g.x, g.y);
      ctx.save();
      // 虚线圈 = 单传感器确认、未经多 RSU 互证（与 detector 的 ghost_object 规则同义）
      ctx.strokeStyle = "rgba(224,90,90,.5)";
      ctx.lineWidth = 1;
      ctx.setLineDash([3, 3]);
      ctx.beginPath();
      ctx.arc(sx, sy, 13, 0, Math.PI * 2);
      ctx.stroke();
      ctx.setLineDash([]);
      if (g.cls === "stop_sign") {
        const r = 9;
        ctx.beginPath();
        for (let i = 0; i < 8; i++) {
          const a = Math.PI / 8 + (i * Math.PI) / 4;
          const px = sx + r * Math.cos(a), py = sy + r * Math.sin(a);
          if (i === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
        }
        ctx.closePath();
        ctx.fillStyle = GHOST_COLOR;
        ctx.fill();
        ctx.strokeStyle = "rgba(255,255,255,.9)";
        ctx.lineWidth = 1.2;
        ctx.stroke();
        ctx.fillStyle = "#fff";
        ctx.font = "bold 9px sans-serif";
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText("停", sx, sy + 0.5);
      } else {
        ctx.translate(sx, sy);
        ctx.rotate(Math.PI / 4);
        ctx.fillStyle = GHOST_COLOR;
        ctx.fillRect(-5, -5, 10, 10);
      }
      ctx.restore();
    }
  }


  export function drawSelection({ ctx, state, selected, toScreen }) {
    const v = (state.vehicles || []).find((x) => x.id === selected);
    if (!v) return;
    const [sx, sy] = toScreen(v.x, v.y);
    ctx.strokeStyle = "#ffffff";
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.arc(sx, sy, 16, 0, Math.PI * 2);
    ctx.stroke();
  }
