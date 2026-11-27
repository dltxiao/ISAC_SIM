/* ISAC-SIM 控制台前端：Canvas 渲染 + SSE 状态 + REST 控制 */
(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const canvas = $("map");
  const ctx = canvas.getContext("2d");

  let state = null;
  let net = null;
  let netRequested = false;
  let transform = { scale: 1, ox: 0, oy: 0, xmin: 0, ymax: 0 };
  let selected = null;
  let hover = null;
  let logKeys = new Set();
  let viewMode = "overlay";
  let coreBoxes = [];
  let coreHover = null;

  const CORE_LABELS = {
    gnb: "gNB", amf: "AMF", smf: "SMF", upf: "UPF", nef: "NEF",
    udm: "UDM", ausf: "AUSF", dn: "DN", platform: "V2X 平台",
  };
  const HEALTH_COLORS = {
    green: "#35c48a", orange: "#f0a93b", red: "#e05a5a",
    unknown: "#7d8fa3", disabled: "#4b5a6a",
  };
  const CORE_EDGES = [
    ["gnb", "amf", "N2"], ["amf", "smf", "N11"], ["smf", "upf", "N4"],
    ["upf", "dn", "N6"], ["dn", "platform", "API"],
    ["amf", "nef", "SBI"], ["amf", "ausf", "N12"],
    ["ausf", "udm", "N13"], ["nef", "udm", "N8"],
  ];
  const CORE_SLOTS = {
    amf: [0.12, 0.28], smf: [0.33, 0.28], upf: [0.54, 0.28],
    dn: [0.73, 0.28], platform: [0.87, 0.52],
    nef: [0.20, 0.70], udm: [0.43, 0.70], ausf: [0.62, 0.70],
  };

  const CAMPAIGN_NAMES = {
    A1: "感知篡改→通信拥塞",
    A2: "物理欺骗+控制误导",
    A3: "跨层隐蔽",
    A4: "双因素仿冒",
    A5: "信令风暴→远控失控",
    A6: "切片/QoS 抢占",
    A7: "UPF/N6 劫持",
    A8: "NEF/订阅篡改",
    A9: "平台越权/云控注入",
    A10: "跨层隐蔽组合",
    U1: "GNSS欺骗",
    U2: "C2越权",
    U3: "遥测/RID篡改",
    U4: "身份仿冒",
    U5: "GNSS+C2复合",
    U6: "遥测+RID+C2复合",
  };
  const CAMPAIGN_COLORS = { A1: "#e05a5a", A2: "#f0a93b", A3: "#b07ae0", A4: "#3fc8e0",
    U1: "#61d6a5", U2: "#50b4dc", U3: "#f0a93b", U4: "#b07ae0", U5: "#e05a5a", U6: "#3fc8e0" };

  // ---------------------------------------------------------------- utils
  const fmtInt = (n) => (n || 0).toLocaleString("zh-CN");
  const fmtMB = (b) => `${((b || 0) / 1048576).toFixed(2)} MB`;
  const fmtBytes = (b) => {
    let v = Number(b) || 0;
    const units = ["B", "KiB", "MiB", "GiB", "TiB"];
    let i = 0;
    while (v >= 1024 && i < units.length - 1) { v /= 1024; i += 1; }
    return i === 0 ? `${Math.round(v)} B` : `${v.toFixed(1)} ${units[i]}`;
  };
  const fmtClock = (sec) => (sec ? new Date(sec * 1000).toLocaleString("zh-CN", { hour12: false }) : "—");
  const fmtTime = (t) => `${(t || 0).toFixed(1)} s`;

  async function api(path, method = "GET", body = null) {
    const opts = { method, headers: {} };
    if (body !== null) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    const res = await fetch(path, opts);
    if (!res.ok) {
      let detail = res.statusText;
      try { detail = (await res.json()).detail || detail; } catch (e) { /* ignore */ }
      throw new Error(detail);
    }
    const type = res.headers.get("content-type") || "";
    return type.includes("application/json") ? res.json() : res;
  }

  // ------------------------------------------------------------- canvas
  function resize() {
    const rect = canvas.parentElement.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.max(1, Math.floor(rect.width * dpr));
    canvas.height = Math.max(1, Math.floor(rect.height * dpr));
    canvas.style.width = `${rect.width}px`;
    canvas.style.height = `${rect.height}px`;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    computeTransform();
    draw();
  }

  function computeTransform() {
    if (!net || !net.bounds) return;
    const b = net.bounds;
    const w = canvas.clientWidth, h = canvas.clientHeight;
    const pad = 28;
    const scale = Math.min((w - pad * 2) / Math.max(1, b.xmax - b.xmin),
                           (h - pad * 2) / Math.max(1, b.ymax - b.ymin));
    transform = {
      scale, xmin: b.xmin, ymax: b.ymax,
      ox: (w - (b.xmax - b.xmin) * scale) / 2,
      oy: (h - (b.ymax - b.ymin) * scale) / 2,
    };
  }

  function toScreen(x, y) {
    return [transform.ox + (x - transform.xmin) * transform.scale,
            transform.oy + (transform.ymax - y) * transform.scale];
  }

  function draw() {
    const w = canvas.clientWidth, h = canvas.clientHeight;
    ctx.clearRect(0, 0, w, h);
    drawBackground();
    if (viewMode === "core") {
      drawCoreOverlay(true);
      return;
    }
    if (state && state.profile === "lowalt") {
      drawLowAlt();
      return;
    }
    if (!net) {
      if (viewMode === "overlay") drawCoreOverlay(false);
      else drawHint("等待路网数据…");
      return;
    }
    drawLanes();
    drawSensors();
    if (state) drawGhosts();
    if (state) drawVehicles();
    if (selected) drawSelection();
    if (viewMode === "overlay") {
      ctx.fillStyle = "rgba(6,12,18,.48)";
      ctx.fillRect(0, 0, w, h);
      drawCoreOverlay(false);
    } else {
      coreBoxes = [];
    }
  }

  function drawBackground() {
    const w = canvas.clientWidth, h = canvas.clientHeight;
    const g = ctx.createLinearGradient(0, 0, 0, h);
    g.addColorStop(0, "#0a1017");
    g.addColorStop(1, "#0c141d");
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, w, h);
    ctx.strokeStyle = "rgba(70,90,110,.08)";
    ctx.lineWidth = 1;
    for (let x = 0; x < w; x += 40) {
      ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, h); ctx.stroke();
    }
    for (let y = 0; y < h; y += 40) {
      ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(w, y); ctx.stroke();
    }
  }

  function drawLanes() {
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


  // ---- 低空 2.5D：直接按 airspace.bounds 建局部变换，不依赖 SUMO 路网 ----
  function drawLowAlt() {
    const w = canvas.clientWidth, h = canvas.clientHeight;
    const air = state.airspace || {};
    const b = air.bounds || {xmin: 0, ymin: 0, xmax: 2000, ymax: 1500};
    const pad = 34;
    const scale = Math.min((w - pad * 2) / Math.max(1, b.xmax - b.xmin),
                           (h - pad * 2) / Math.max(1, b.ymax - b.ymin));
    const ox = (w - (b.xmax - b.xmin) * scale) / 2;
    const oy = (h - (b.ymax - b.ymin) * scale) / 2;
    const pt = (x, y) => [ox + (x - b.xmin) * scale, oy + (b.ymax - y) * scale];
    ctx.save();
    ctx.strokeStyle = "rgba(90,140,170,.35)";
    ctx.lineWidth = 1;
    ctx.strokeRect(ox, oy, (b.xmax - b.xmin) * scale, (b.ymax - b.ymin) * scale);

    for (const c of air.corridors || []) {
      const wps = c.waypoints || [];
      if (wps.length < 2) continue;
      ctx.strokeStyle = "rgba(80,180,220,.35)";
      ctx.lineWidth = Math.max(4, (c.width_m || 80) * scale);
      ctx.lineCap = "round";
      ctx.beginPath();
      for (let i = 0; i < wps.length; i++) {
        const [sx, sy] = pt(wps[i][0], wps[i][1]);
        if (i === 0) ctx.moveTo(sx, sy); else ctx.lineTo(sx, sy);
      }
      ctx.stroke();
    }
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
    for (const d of air.docks || []) {
      const [sx, sy] = pt(d.x, d.y);
      ctx.fillStyle = "#54d18a";
      ctx.fillRect(sx - 4, sy - 4, 8, 8);
      ctx.fillStyle = "rgba(180,220,240,.85)";
      ctx.font = "10px sans-serif";
      ctx.fillText(d.id, sx + 6, sy + 3);
    }
    for (const p of air.delivery_points || []) {
      const [sx, sy] = pt(p.x, p.y);
      ctx.strokeStyle = "#f0a93b";
      ctx.lineWidth = 1.6;
      ctx.beginPath(); ctx.arc(sx, sy, 6, 0, Math.PI * 2); ctx.stroke();
      ctx.fillStyle = "rgba(240,169,59,.9)";
      ctx.font = "10px sans-serif";
      ctx.fillText(p.id, sx + 8, sy + 3);
    }
    for (const s of state.infrastructure || []) {
      const [sx, sy] = pt(s.x, s.y);
      ctx.strokeStyle = s.kind === "isac" ? "rgba(80,180,220,.35)" : "rgba(120,160,200,.3)";
      ctx.lineWidth = 1;
      ctx.beginPath(); ctx.arc(sx, sy, Math.max(10, (s.range || 500) * scale), 0, Math.PI * 2); ctx.stroke();
      ctx.fillStyle = s.kind === "isac" ? "#50b4dc" : "#7aa0c8";
      ctx.beginPath(); ctx.arc(sx, sy, 3, 0, Math.PI * 2); ctx.fill();
    }
    for (const it of state.intruders || []) {
      const [sx, sy] = pt(it.x, it.y);
      ctx.save();
      ctx.translate(sx, sy);
      ctx.rotate(Math.PI / 4);
      ctx.fillStyle = "#e05a5a";
      ctx.fillRect(-5, -5, 10, 10);
      ctx.restore();
      ctx.fillStyle = "rgba(240,120,120,.9)";
      ctx.font = "10px sans-serif";
      ctx.fillText(`${it.id} · 非合作`, sx + 9, sy - 6);
    }
    for (const u of state.uavs || []) {
      const [sx, sy] = pt(u.x, u.y);
      const color = u.phase === "EMERGENCY_LAND" ? "#e05a5a"
        : (u.link_state === "lost" ? "#f0a93b" : "#61d6a5");
      ctx.fillStyle = color;
      ctx.strokeStyle = "rgba(6,12,18,.85)";
      ctx.lineWidth = 1.5;
      ctx.beginPath(); ctx.arc(sx, sy, 7, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
      if (u.flags && u.flags.length) {
        ctx.strokeStyle = "#f0a93b";
        ctx.lineWidth = 1.5;
        ctx.beginPath(); ctx.arc(sx, sy, 11, 0, Math.PI * 2); ctx.stroke();
      }
      ctx.fillStyle = "rgba(210,230,245,.9)";
      ctx.font = "10px sans-serif";
      ctx.fillText(`${u.id} · ${Math.round(u.z)}m`, sx + 9, sy - 6);
    }
    ctx.restore();
  }

  function drawSensors() {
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

  function vehicleColor(v) {
    if (v.flags && v.flags.length) return "#f0a93b";
    if (v.cls === "truck") return "#6b7f95";
    return "#b8c8da";
  }

  function drawVehicles() {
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

  // 幽灵目标：来自 sensing.objects 注入（A1 障碍物 / A2 停止牌），
  // 它们是静止世界坐标，所以按快照里的 x/y 直接画，不跟车走。
  function drawGhosts() {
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

  function drawSelection() {
    const v = (state.vehicles || []).find((x) => x.id === selected);
    if (!v) return;
    const [sx, sy] = toScreen(v.x, v.y);
    ctx.strokeStyle = "#ffffff";
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.arc(sx, sy, 16, 0, Math.PI * 2);
    ctx.stroke();
  }

  function drawHint(text) {
    const w = canvas.clientWidth, h = canvas.clientHeight;
    ctx.fillStyle = "rgba(125,143,163,.8)";
    ctx.font = "13px sans-serif";
    ctx.textAlign = "center";
    ctx.fillText(text, w / 2, h / 2);
    ctx.textAlign = "left";
  }


  // --------------------------------------------------------- core overlay
  function healthOf(node) {
    return (node && node.health) || { status: "unknown", reasons: [], metrics: {} };
  }

  function healthStatus(node) {
    return healthOf(node).status || "unknown";
  }

  function statusColor(node) {
    return HEALTH_COLORS[healthStatus(node)] || HEALTH_COLORS.unknown;
  }

  function nodeMetric(node) {
    const h = healthOf(node);
    const m = h.metrics || {};
    if (h.status === "red" || h.status === "orange") {
      return (h.reasons || []).slice(0, 1).join("");
    }
    return `L ${Math.round((m.load || 0) * 100)}%`;
  }

  function drawCoreNode(x, y, id, node, scale) {
    const w = (id === "gnb" ? 66 : 78) * scale;
    const h = (id === "gnb" ? 36 : 42) * scale;
    const status = healthStatus(node);
    const color = statusColor(node);
    const now = performance.now();

    if (status === "red") {
      const pulse = 3 + 4 * (0.5 + 0.5 * Math.sin(now / 240));
      ctx.beginPath();
      ctx.arc(x, y, Math.max(w, h) * 0.62 + pulse, 0, Math.PI * 2);
      ctx.strokeStyle = "rgba(224,90,90,.35)";
      ctx.lineWidth = 2;
      ctx.stroke();
    } else if (status === "orange") {
      const pulse = 1 + 1.5 * (0.5 + 0.5 * Math.sin(now / 600));
      ctx.beginPath();
      ctx.arc(x, y, Math.max(w, h) * 0.60 + pulse, 0, Math.PI * 2);
      ctx.strokeStyle = "rgba(240,169,59,.25)";
      ctx.lineWidth = 1.5;
      ctx.stroke();
    }

    ctx.beginPath();
    ctx.roundRect(x - w / 2, y - h / 2, w, h, 7 * scale);
    ctx.fillStyle = "rgba(16,25,36,.96)";
    ctx.fill();
    ctx.strokeStyle = color;
    ctx.lineWidth = status === "red" ? 2 : 1.4;
    ctx.stroke();

    ctx.fillStyle = "#d7e0ea";
    ctx.font = `${11 * scale}px sans-serif`;
    ctx.textAlign = "center";
    ctx.fillText(CORE_LABELS[id] || id, x, y - 4 * scale);
    ctx.fillStyle = color;
    ctx.font = `${9 * scale}px sans-serif`;
    ctx.fillText(nodeMetric(node), x, y + 10 * scale);
    ctx.textAlign = "left";

    const badge = status === "green" ? "✓" : status === "orange" ? "!" : status === "red" ? "×" : "?";
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.arc(x + w / 2 - 7 * scale, y - h / 2 + 7 * scale, 5 * scale, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = "#071018";
    ctx.font = `bold ${8 * scale}px sans-serif`;
    ctx.textAlign = "center";
    ctx.fillText(badge, x + w / 2 - 7 * scale, y - h / 2 + 9 * scale);
    ctx.textAlign = "left";

    coreBoxes.push({ id, x, y, w, h, node, status });
  }

  function drawCoreOverlay(full) {
    const w = canvas.clientWidth, h = canvas.clientHeight;
    coreBoxes = [];
    if (!state) {
      drawHint("启动仿真后显示 5G 核心网节点状态");
      return;
    }
    const core = state.core;
    if (!core) {
      drawHint("核心网未启用或后端版本过旧");
      return;
    }

    const margin = 18;
    // 叠加视图：右下角较小面板，避免遮挡右侧道路；核心网视图：居中大图
    const pw = full ? Math.min(w * 0.86, 980) : Math.min(Math.max(430, w * 0.32), 520);
    const ph = full ? Math.min(h * 0.78, 620) : Math.min(Math.max(270, h * 0.32), 330);
    const px = full ? (w - pw) / 2 : w - pw - margin;
    const py = full ? (h - ph) / 2 : h - ph - margin;
    const scale = full ? 1.18 : 0.90;

    ctx.save();
    ctx.beginPath();
    ctx.roundRect(px, py, pw, ph, 12);
    ctx.fillStyle = "rgba(10,17,25,.93)";
    ctx.fill();
    ctx.strokeStyle = "rgba(64,88,112,.85)";
    ctx.lineWidth = 1;
    ctx.stroke();

    ctx.fillStyle = "#d7e0ea";
    ctx.font = "bold 12px sans-serif";
    ctx.fillText("5G-A Core / V2X Platform", px + 14, py + 21);
    ctx.fillStyle = "#7d8fa3";
    ctx.font = "10px sans-serif";
    ctx.fillText("实时健康状态 · 绿色健康 / 橙色繁忙 / 红色拥塞或异常", px + 14, py + 37);

    const nodePos = {};
    for (const [id, rel] of Object.entries(CORE_SLOTS)) {
      nodePos[id] = [px + pw * rel[0], py + ph * rel[1]];
    }
    // gNB：叠加视图下锚定在地图真实位置；核心网视图下放进面板
    const gnbInfo = (state.infrastructure || []).find((s) => s.kind === "gnb");
    if (!full && gnbInfo && net && transform.scale > 0) {
      nodePos.gnb = toScreen(gnbInfo.x, gnbInfo.y);
    } else {
      nodePos.gnb = [px + pw * 0.06, py + ph * 0.88];
    }

    const nodes = {
      gnb: core.gnb, amf: core.amf, smf: core.smf, upf: core.upf,
      nef: core.nef, udm: core.udm, ausf: core.ausf, dn: core.dn,
      platform: state.platform,
    };

    for (const [src, dst, label] of CORE_EDGES) {
      if (!nodePos[src] || !nodePos[dst]) continue;
      const [x1, y1] = nodePos[src], [x2, y2] = nodePos[dst];
      const st1 = healthStatus(nodes[src]), st2 = healthStatus(nodes[dst]);
      const bad = [st1, st2].includes("red") ? "red" : ([st1, st2].includes("orange") ? "orange" : "normal");
      ctx.beginPath();
      ctx.moveTo(x1, y1);
      ctx.lineTo(x2, y2);
      ctx.strokeStyle = bad === "red" ? "rgba(224,90,90,.75)" : bad === "orange" ? "rgba(240,169,59,.55)" : "rgba(74,96,120,.65)";
      ctx.lineWidth = bad === "red" ? 1.8 : 1.1;
      if (bad === "red") ctx.setLineDash([4, 4]);
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.fillStyle = "rgba(125,143,163,.75)";
      ctx.font = "9px sans-serif";
      ctx.fillText(label, (x1 + x2) / 2 + 3, (y1 + y2) / 2 - 3);
    }

    for (const id of ["gnb", "amf", "smf", "upf", "nef", "udm", "ausf", "dn", "platform"]) {
      const [x, y] = nodePos[id];
      drawCoreNode(x, y, id, nodes[id], scale);
    }
    canvas.dataset.coreNodes = String(coreBoxes.length);
    canvas.dataset.coreStatuses = coreBoxes.map((b) => `${b.id}:${b.status}`).join(",");
    canvas.dataset.corePanel = `${Math.round(px)},${Math.round(py)},${Math.round(pw)},${Math.round(ph)}`;
    canvas.dataset.viewMode = viewMode;
    ctx.restore();
  }

  // -------------------------------------------------------------- render
  function setStateBadge(s) {
    const badge = $("stateBadge");
    const map = {
      idle: ["未启动", "idle"], running: ["运行中", "running"],
      paused: ["已暂停", "paused"], stopped: ["已停止", "idle"],
      starting: ["启动中", "starting"], error: ["错误", "error"],
    };
    const [text, cls] = map[s] || [s, "idle"];
    badge.textContent = text;
    badge.className = `badge ${cls}`;
  }

  function updateHeader(s) {
    setStateBadge(s.state);
    $("simTime").textContent = fmtTime(s.sim_time);
    $("speedLabel").textContent = `${(s.speed || 1).toFixed(1)}×`;
    const lowalt = s.profile === "lowalt";
    $("vehCount").textContent = fmtInt(lowalt ? (s.uavs || []).length : (s.vehicles || []).length);
    $("vehCount").title = lowalt ? "在线 UAV" : "在线车辆";
    if ($("vehCount").previousElementSibling) {
      $("vehCount").previousElementSibling.textContent = lowalt ? "在线 UAV" : "在线车辆";
    }
    $("ghostCount").textContent = fmtInt((s.ghosts || []).length);
    $("runId").textContent = s.run_id ? `run: ${s.run_id}` : "未启动";
    const running = s.state === "running";
    const paused = s.state === "paused";
    $("btnStart").disabled = !(s.state === "idle" || s.state === "stopped" || s.state === "error");
    $("btnPause").disabled = !running;
    $("btnResume").disabled = !paused;
    $("btnStop").disabled = !(running || paused);
    $("btnInject").disabled = !(running || paused);
    $("mapHint").style.display = (s.state === "running" || s.state === "paused") ? "none" : "block";
  }

  function updateStats(s) {
    const a = s.attacks || {};
    const primRec = Object.values(a.primitive_records || {}).reduce((x, y) => x + y, 0);
    $("statRecords").textContent = fmtInt(s.records_total);
    $("statBytes").textContent = fmtMB(s.bytes_total);
    $("statPrim").textContent = fmtInt(a.primitive_total);
    $("statPrimRec").textContent = `${fmtInt(primRec)} 条注入记录`;
    $("statCamp").textContent = fmtInt(a.campaign_total);
    $("statCampState").textContent = `进行 ${a.campaigns_active || 0} / 完成 ${a.campaigns_done || 0}`;
    $("statAlerts").textContent = fmtInt(s.alert_total);
    $("statEntities").textContent = `${s.anomaly_entities || 0} 个异常实体`;
    const lat = s.latency_ms || {};
    $("statLatency").textContent = `${(lat.p95 || 0).toFixed(1)} ms`;
    $("statLatencyN").textContent = `n=${lat.n || 0} · P50 ${(lat.p50 || 0).toFixed(1)}`;
    $("statTruth").textContent = fmtInt(s.truth_events);

    const box = $("campaignTypes");
    box.innerHTML = "";
    for (const key of Object.keys(CAMPAIGN_NAMES)) {
      const n = (a.campaigns || {})[key] || 0;
      const div = document.createElement("div");
      div.className = `type ${key}`;
      div.innerHTML = `<span class="name">${key} · ${CAMPAIGN_NAMES[key]}</span><span class="count">${n}</span>`;
      box.appendChild(div);
    }

    const tbody = $("streamTable").querySelector("tbody");
    tbody.innerHTML = "";
    const streams = Object.entries(s.streams || {}).sort((x, y) => y[1].records - x[1].records);
    for (const [name, v] of streams) {
      const tr = document.createElement("tr");
      tr.innerHTML = `<td>${name}</td><td class="num">${fmtInt(v.records)}</td><td class="num">${fmtMB(v.bytes)}</td>`;
      tbody.appendChild(tr);
    }
  }

  function updateInfra(s) {
    const core = s.core || {};
    const amf = core.amf || {};
    const smf = core.smf || {};
    const upf = core.upf || {};
    const nef = core.nef || {};
    const coreItems = [
      ["附着/注册", `${core.attached || 0} / ${core.registered || 0}`],
      ["PDU 会话", core.sessions || smf.sessions || 0],
      ["UPF 流", core.flows || upf.flows || 0],
      ["AMF 接收/拒绝", `${amf.received || 0} / ${amf.rejected || 0}`],
      ["NEF token/订阅", `${nef.tokens || 0} / ${nef.subscriptions || 0}`],
      ["Bus 待处理", core.bus_pending || 0],
    ];
    $("coreSummary").innerHTML = coreItems
      .map(([k, v]) => `<div class="item"><span>${k}</span><b>${v}</b></div>`).join("");

    const p = s.platform || {};
    const ingest = p.ingest || {};
    const iam = p.iam || {};
    const subs = p.subscriptions || {};
    const disp = p.dispatcher || {};
    const audit = p.audit || {};
    const platItems = [
      ["Ingest QPS", p.qps || 0],
      ["Ingest 总数", ingest.ingested || 0],
      ["Token 总数", iam.tokens || 0],
      ["活跃订阅", subs.active || 0],
      ["云控下发", disp.sent || 0],
      ["审计序列/抑制", `${audit.audit_seq || 0} / ${audit.suppressed || 0}`],
    ];
    $("platformSummary").innerHTML = platItems
      .map(([k, v]) => `<div class="item"><span>${k}</span><b>${v}</b></div>`).join("");

    const dt = $("defenseTable").querySelector("tbody");
    dt.innerHTML = "";
    const actions = (s.defense_actions || []).slice().reverse();
    if (!actions.length) {
      dt.innerHTML = `<tr><td colspan="4" class="muted">暂无防御动作</td></tr>`;
    } else {
      for (const a of actions.slice(0, 30)) {
        const tr = document.createElement("tr");
        tr.innerHTML = `<td>${a.action || "—"}</td><td>${a.target || "—"}</td>
          <td>${a.result || "—"}</td><td class="num">${(a.latency_ms || 0).toFixed(1)} ms</td>`;
        dt.appendChild(tr);
      }
    }

    const det = s.detector || {};
    const chains = det.chains || [];
    const cl = $("chainList");
    cl.innerHTML = "";
    if (!chains.length) {
      cl.innerHTML = `<p class="muted small">暂无链级输出</p>`;
    } else {
      for (const c of chains.slice().reverse()) {
        const div = document.createElement("div");
        div.className = "chain";
        const nodes = (c.nodes || []).map((n) =>
          `<span class="node ${n.id === c.root_cause ? "root" : ""}">${n.id}</span>`).join("");
        div.innerHTML = `<div class="head"><b>${c.chain_id}</b>
          <span>${(c.t0 || 0).toFixed(1)}–${(c.t1 || 0).toFixed(1)}s · 置信度 ${(c.confidence || 0).toFixed(2)}</span></div>
          <div class="nodes">${nodes}</div>
          <div class="meta muted small">根因：${c.root_cause || "—"} · 阶段 ${(c.stages || []).length}</div>`;
        cl.appendChild(div);
      }
    }
  }

  function updateEntities(s) {
    const vehicles = s.vehicles || [];
    const counts = { car: 0, truck: 0, victim: 0 };
    for (const v of vehicles) {
      if (v.flags && v.flags.length) counts.victim += 1;
      else if (v.cls === "truck") counts.truck += 1;
      else counts.car += 1;
    }
    const infra = s.infrastructure || [];
    const rsu = infra.filter((x) => x.kind === "rsu").length;
    const gnb = infra.filter((x) => x.kind === "gnb").length;
    const active = (s.attack_instances || []).filter((a) => a.started && !a.finished).length;
    $("entitySummary").innerHTML = [
      ["车辆总数", vehicles.length], ["普通车", counts.car],
      ["大型车", counts.truck], ["被攻击", counts.victim],
      ["RSU / gNB", `${rsu} / ${gnb}`], ["活跃攻击源", active],
    ].map(([k, v]) => `<div class="item"><span>${k}</span><b>${fmtInt(v)}</b></div>`).join("");

    const tbody = $("vehicleTable").querySelector("tbody");
    tbody.innerHTML = "";
    const rows = vehicles.slice(0).sort((a, b) => (b.flags || []).length - (a.flags || []).length || a.id.localeCompare(b.id)).slice(0, 80);
    for (const v of rows) {
      const tr = document.createElement("tr");
      tr.innerHTML = `<td>${v.id}</td><td>${v.cls}</td><td class="num">${v.speed.toFixed(1)} m/s</td>
        <td>${(v.flags || []).join(", ") || "—"}</td>`;
      tr.onclick = () => { selected = v.id; draw(); };
      tbody.appendChild(tr);
    }
  }

  function updateAttacks(s) {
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

  function pushLogs(s) {
    const items = [];
    for (const n of s.notes || []) {
      items.push({ key: `note:${n.t}:${n.msg}`, t: n.t, lv: n.level, msg: n.msg });
    }
    const det = s.detector || {};
    for (const a of det.recent || []) {
      items.push({ key: `alert:${a.t}:${a.rule}:${a.entity}`, t: a.t, lv: "alert",
                   msg: `${a.rule} @ ${a.entity}` });
    }
    const list = $("logList");
    for (const it of items.reverse()) {
      if (logKeys.has(it.key)) continue;
      logKeys.add(it.key);
      const li = document.createElement("li");
      li.innerHTML = `<time>${it.t.toFixed(1)}s</time><span class="lv-${it.lv}">${it.msg}</span>`;
      list.prepend(li);
    }
    while (list.children.length > 300) list.removeChild(list.lastChild);
  }

  function updateAll(s) {
    state = s;
    if (!net && s.run_id && !netRequested) {
      netRequested = true;
      api("/api/net").then((data) => {
        if (data && data.lanes && data.lanes.length) { net = data; computeTransform(); draw(); }
        else { netRequested = false; }
      }).catch(() => { netRequested = false; });
    }
    updateHeader(s);
    updateStats(s);
    updateInfra(s);
    updateEntities(s);
    updateAttacks(s);
    pushLogs(s);
    if (s.error) pushLogs({ notes: [{ t: s.sim_time || 0, level: "alert", msg: `错误：${s.error}` }] });
    requestAnimationFrame(draw);
  }

  // ------------------------------------------------------------ controls
  async function post(path, body = {}) {
    try {
      const res = await api(path, "POST", body);
      if (res && res.state !== undefined) updateAll(res);
      return res;
    } catch (err) {
      alert(err.message);
      return null;
    }
  }

  $("btnStart").onclick = () => post("/api/session/start", {
    seed: 11,
    duration: Number($("durationInput").value || 60),
    speed: Number($("speedSelect").value),
    scene: $("sceneSelect") ? $("sceneSelect").value : "arterial",
  });
  $("btnPause").onclick = () => post("/api/session/pause");
  $("btnResume").onclick = () => post("/api/session/resume");
  $("btnStop").onclick = () => post("/api/session/stop");
  $("speedSelect").onchange = (e) => post("/api/session/speed", { speed: Number(e.target.value) });

  $("attackAmplitude").oninput = (e) => {
    $("amplitudeOut").textContent = Number(e.target.value).toFixed(2);
  };

  $("attackForm").onsubmit = async (e) => {
    e.preventDefault();
    const body = {
      type: $("attackType").value,
      count: Number($("attackCount").value),
      amplitude: Number($("attackAmplitude").value),
      duration: Number($("attackDuration").value),
      start: Number($("attackStart").value) > 0
        ? (state ? state.sim_time + Number($("attackStart").value) : null)
        : null,
    };
    const res = await post("/api/attacks", body);
    if (res) {
      logKeys.add(`note:${state?.sim_time}:已注入 ${body.type} ×${body.count}`);
      if (state) pushLogs({ notes: [{ t: state.sim_time, level: "attack",
        msg: `已注入 ${body.type} ×${body.count}（强度 ${body.amplitude}）` }] });
    }
  };

  function syncViewSwitch() {
    document.querySelectorAll("#viewSwitch button").forEach((b) => {
      b.classList.toggle("active", b.dataset.view === viewMode);
    });
    $("coreLegend").style.display = viewMode === "road" ? "none" : "flex";
    draw();
  }

  document.querySelectorAll("#viewSwitch button").forEach((btn) => {
    btn.onclick = () => { viewMode = btn.dataset.view; coreHover = null; syncViewSwitch(); };
  });

  document.querySelectorAll(".tabs button").forEach((btn) => {
    btn.onclick = () => {
      document.querySelectorAll(".tabs button").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".tab-pane").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      $(`tab-${btn.dataset.tab}`).classList.add("active");
      if (btn.dataset.tab === "runs") { loadRuns(); loadStorage(); }
    };
  });

  async function loadStorage() {
    const bar = $("storageBar");
    try {
      const s = await api("/api/storage");
      bar.textContent = `out 占用 ${s.out_human}（会话 ${s.web.count} · 数据集 ${s.batch.count}）`
        + ` · 磁盘可用 ${fmtBytes(s.disk.free_bytes)}`;
    } catch (err) {
      bar.textContent = "占用信息不可用";
    }
  }

  async function loadRuns() {
    try {
      const runs = await api("/api/runs");
      const list = $("runList");
      list.innerHTML = "";
      if (!runs.length) { list.innerHTML = `<li class="muted">暂无运行产物</li>`; return; }
      for (const r of runs) {
        const li = document.createElement("li");
        li.innerHTML = `<span>${r.run_id}<br><span class="muted">${r.events} 个真值事件 · ${r.size_mb} MB</span></span>
          <a href="/api/runs/${encodeURIComponent(r.run_id)}/download">下载</a>`;
        list.appendChild(li);
      }
    } catch (err) { /* ignore */ }
  }
  $("btnRefreshRuns").onclick = loadRuns;

  // ------------------------------------------------------------- cleanup
  const escapeHtml = (v) => String(v).replace(/[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const cleanup = { plan: null, timer: null, poll: null, busy: false, seq: 0, polling: false };

  function cleanupPolicy() {
    const scope = [];
    if ($("scopeWeb").checked) scope.push("web");
    if ($("scopeBatch").checked) scope.push("batch");
    const age = $("ageInput").value.trim();
    return {
      scope,
      keep: Math.max(0, Math.min(999, Number($("keepInput").value || 0))),
      older_than_days: age ? Number(age) : null,
      all: $("allInput").checked,
    };
  }

  function cleanupSyncControls() {
    const all = $("allInput").checked;
    $("keepInput").disabled = all || cleanup.busy;
    $("ageInput").disabled = all || cleanup.busy;
    $("policyHint").textContent = all
      ? "将删除所选范围内的全部条目；正在运行的会话始终保留。"
      : "同时满足“超出最近 N 项”和“早于 N 天”（填写时）才会删除，两个条件都满足才动手。";
    updateApply();
  }

  function updateApply() {
    const can = !cleanup.busy && cleanup.plan && cleanup.plan.delete_count > 0
      && $("cleanupConfirm").checked;
    const btn = $("cleanupApply");
    btn.disabled = !can;
    btn.textContent = cleanup.busy ? "正在删除…" : "删除并释放空间";
  }

  function renderStorage(s) {
    if (!s) return;
    $("storageCards").innerHTML = `
      <div class="scard"><span>历史数据</span><b>${s.out_human}</b><small>${escapeHtml(s.root)}</small></div>
      <div class="scard"><span>磁盘可用</span><b>${fmtBytes(s.disk.free_bytes)}</b><small>共 ${fmtBytes(s.disk.total_bytes)}</small></div>
      <div class="scard"><span>控制台会话</span><b>${s.web.count} 项</b><small>${s.web.human}</small></div>
      <div class="scard"><span>数据集/实验</span><b>${s.batch.count} 项</b><small>${s.batch.human}</small></div>`;
    $("scopeWebInfo").textContent = `（${s.web.count} 项 · ${s.web.human}）`;
    $("scopeBatchInfo").textContent = `（${s.batch.count} 项 · ${s.batch.human}）`;
    $("cleanupRoot").textContent = `${s.root} · 最近写入 ${fmtClock(s.newest_mtime)}`;
  }

  function renderPlan(p) {
    cleanup.plan = p;
    renderStorage(p.summary);
    const badge = $("planBadge");
    badge.textContent = p.delete_count
      ? `将删除 ${p.delete_count} 项 · 释放 ${p.delete_human}`
      : "没有符合条件的条目";
    badge.className = `badge ${p.delete_count ? "error" : ""}`;
    const bits = [`保留 ${p.keep_count} 项`];
    if (p.protected_count) bits[0] += `（含受保护 ${p.protected_count} 项）`;
    if (p.policy.all) bits.push("清空模式");
    else if (p.policy.older_than_days) bits.push(`仅早于 ${p.policy.older_than_days} 天`);
    $("planSummary").textContent = bits.join(" · ");

    const tbody = $("planTable").querySelector("tbody");
    tbody.innerHTML = "";
    for (const it of p.items.slice(0, 80)) {
      const tr = document.createElement("tr");
      const kind = it.kind === "web" ? "控制台" : "数据集";
      tr.innerHTML = `<td title="${escapeHtml(it.path)}">${escapeHtml(it.name)}</td>
        <td>${kind}${it.runs > 1 ? ` · ${it.runs} 次` : ""}</td>
        <td class="num">${it.size_human}</td>
        <td>${fmtClock(it.mtime)}</td>`;
      tbody.appendChild(tr);
    }
    $("planTable").parentElement.style.display = p.delete_count ? "" : "none";
    $("planMore").textContent = p.items.length > 80
      ? `另有 ${p.items.length - 80} 项未列出，仍会按策略删除。`
      : "";
    updateApply();
  }

  async function refreshPlan() {
    if (cleanup.busy) return;
    const policy = cleanupPolicy();
    if (!policy.scope.length) {
      cleanup.seq += 1;
      cleanup.plan = null;
      $("planBadge").textContent = "请选择清理范围";
      $("planBadge").className = "badge";
      $("planSummary").textContent = "";
      $("planMore").textContent = "";
      $("planTable").parentElement.style.display = "none";
      updateApply();
      return;
    }
    $("planBadge").textContent = "计算中…";
    $("planBadge").className = "badge";
    const seq = ++cleanup.seq;
    try {
      const p = await api("/api/storage/plan", "POST", policy);
      if (seq !== cleanup.seq) return;
      renderPlan(p);
    } catch (err) {
      if (seq !== cleanup.seq) return;
      cleanup.plan = null;
      $("planBadge").textContent = "预览失败";
      $("planSummary").textContent = err.message;
      $("planMore").textContent = "";
      updateApply();
    }
  }

  function schedulePlan() {
    cleanupSyncControls();
    clearTimeout(cleanup.timer);
    cleanup.timer = setTimeout(refreshPlan, 300);
  }

  async function openCleanup() {
    $("cleanupModal").hidden = false;
    $("cleanupConfirm").checked = false;
    $("cleanupProgress").hidden = true;
    $("cleanupBar").style.width = "0%";
    $("allInput").checked = false;
    cleanup.busy = false;
    cleanupSyncControls();
    await refreshPlan();
    $("cleanupClose").focus();
  }

  function closeCleanup() {
    if (cleanup.busy) return;
    clearTimeout(cleanup.timer);
    $("cleanupModal").hidden = true;
  }

  function setBusyUI(busy) {
    cleanup.busy = busy;
    for (const id of ["scopeWeb", "scopeBatch", "keepInput", "ageInput",
                      "allInput", "cleanupConfirm", "cleanupCancel", "cleanupClose"]) {
      $(id).disabled = busy;
    }
    document.querySelectorAll("[data-preset]").forEach((b) => { b.disabled = busy; });
    updateApply();
  }

  async function pollCleanup() {
    if (cleanup.polling) return;
    cleanup.polling = true;
    try {
      const st = await api("/api/storage/cleanup");
      const pct = st.total ? Math.round((st.done / st.total) * 100) : 0;
      $("cleanupBar").style.width = `${pct}%`;
      if (st.state === "done") {
        $("cleanupProgressText").textContent =
          `完成：删除 ${st.removed}/${st.total} 项，释放 ${st.freed_human}`
          + (st.errors.length ? `；${st.errors.length} 个错误：${st.errors[0]}` : "");
        if (cleanup.poll) { clearInterval(cleanup.poll); cleanup.poll = null; }
        setBusyUI(false);
        cleanup.plan = null;
        $("cleanupConfirm").checked = false;
        updateApply();
        loadRuns();
        loadStorage();
        await refreshPlan();
      } else {
        $("cleanupProgressText").textContent =
          `正在删除 ${st.done}/${st.total} 项，已释放 ${st.freed_human}…`;
      }
    } catch (err) {
      $("cleanupProgressText").textContent = `读取进度失败：${err.message}`;
    } finally {
      cleanup.polling = false;
    }
  }

  async function applyCleanup() {
    if (!cleanup.plan || !cleanup.plan.delete_count) return;
    setBusyUI(true);
    $("cleanupProgress").hidden = false;
    $("cleanupBar").style.width = "0%";
    $("cleanupProgressText").textContent = "正在启动清理任务…";
    try {
      await api("/api/storage/cleanup", "POST", { ...cleanupPolicy(), confirm: true });
      if (cleanup.poll) clearInterval(cleanup.poll);
      cleanup.poll = setInterval(pollCleanup, 400);
      await pollCleanup();
    } catch (err) {
      setBusyUI(false);
      $("cleanupProgressText").textContent = `无法启动清理：${err.message}`;
    }
  }

  $("btnCleanup").onclick = openCleanup;
  $("cleanupClose").onclick = closeCleanup;
  $("cleanupCancel").onclick = closeCleanup;
  $("cleanupApply").onclick = applyCleanup;
  $("cleanupConfirm").onchange = updateApply;
  document.querySelectorAll("[data-preset]").forEach((btn) => {
    btn.onclick = () => {
      const preset = btn.dataset.preset;
      $("allInput").checked = preset === "all";
      $("keepInput").value = preset === "days" ? 0 : 3;
      $("ageInput").value = preset === "days" ? 7 : "";
      schedulePlan();
    };
  });
  for (const id of ["scopeWeb", "scopeBatch", "keepInput", "ageInput", "allInput"]) {
    const el = $(id);
    el.addEventListener("change", schedulePlan);
    if (el.type === "number") el.addEventListener("input", schedulePlan);
  }
  $("cleanupModal").addEventListener("click", (ev) => {
    if (ev.target === $("cleanupModal")) closeCleanup();
  });
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape" && !$("cleanupModal").hidden) closeCleanup();
  });

  $("btnClearLog").onclick = () => { $("logList").innerHTML = ""; logKeys = new Set(); };

  // ------------------------------------------------------------ pointer
  function pickCore(ev) {
    if (viewMode === "road" || !coreBoxes.length) return null;
    const rect = canvas.getBoundingClientRect();
    const mx = ev.clientX - rect.left, my = ev.clientY - rect.top;
    for (const b of coreBoxes) {
      if (Math.abs(mx - b.x) <= b.w / 2 + 3 && Math.abs(my - b.y) <= b.h / 2 + 3) return b;
    }
    return null;
  }

  function pickVehicle(ev) {
    if (!state) return null;
    const rect = canvas.getBoundingClientRect();
    const mx = ev.clientX - rect.left, my = ev.clientY - rect.top;
    let best = null, bestD = 14;
    for (const v of state.vehicles || []) {
      const [sx, sy] = toScreen(v.x, v.y);
      const d = Math.hypot(sx - mx, sy - my);
      if (d < bestD) { bestD = d; best = v; }
    }
    return best;
  }

  function pickGhost(ev) {
    if (!state) return null;
    const rect = canvas.getBoundingClientRect();
    const mx = ev.clientX - rect.left, my = ev.clientY - rect.top;
    let best = null, bestD = 12;
    for (const g of state.ghosts || []) {
      const [sx, sy] = toScreen(g.x, g.y);
      const d = Math.hypot(sx - mx, sy - my);
      if (d < bestD) { bestD = d; best = g; }
    }
    return best;
  }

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
    const v = pickVehicle(ev);
    selected = v ? v.id : null;
    draw();
  });

  // ------------------------------------------------------------- init
  window.addEventListener("resize", resize);

  async function init() {
    resize();
    syncViewSwitch();
    try {
      const hw = await api("/api/hardware");
      const sumo = hw.sumo && !hw.sumo.error ? hw.sumo.version.split(" ").slice(-1)[0] : "未安装";
      $("hwInfo").textContent = `CPU ${hw.cpu_count} 线程 · 内存 ${hw.mem_available_gib}/${hw.mem_total_gib} GiB · 磁盘 ${hw.disk_free_gib} GiB · SUMO ${sumo} · 生成器 ${hw.generator_version || "isacsim"}`;
    } catch (e) { $("hwInfo").textContent = "硬件信息不可用"; }

    const source = new EventSource("/api/stream");
    source.onopen = () => { $("connInfo").textContent = "实时连接已建立"; };
    source.onerror = () => { $("connInfo").textContent = "实时连接断开，正在重连…"; };
    source.onmessage = (ev) => {
      try { updateAll(JSON.parse(ev.data)); } catch (e) { /* ignore */ }
    };
    const snap = await api("/api/state");
    if (snap) updateAll(snap);
  }

  init();
})();
