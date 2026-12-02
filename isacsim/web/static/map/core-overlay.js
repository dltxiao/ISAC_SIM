/* 核心网 / 平台拓扑叠加（docs/17 §U9）：纯绘制，状态由调用方注入。 */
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

  // ---------------------------------------------------------------- utils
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

  export function healthOf(node) {
    return (node && node.health) || { status: "unknown", reasons: [], metrics: {} };
  }

  function healthStatus(node) {
    return healthOf(node).status || "unknown";
  }

  export function statusColor(node) {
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

  function drawCoreNode(ctx, coreBoxes, x, y, id, node, scale) {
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

export function drawCoreOverlay(view, opts = {}) {
    const { canvas, ctx, state, net, transform, viewMode, toScreen, drawHint } = view;
    const { full = false, bottom_offset = 18, top_offset = null,
            alpha = 0.93, left_offset = null } = opts;
    let coreBoxes = [];
    const w = canvas.clientWidth, h = canvas.clientHeight;
    coreBoxes = [];
    canvas.dataset.coreNodes = "0";
    if (!state || !state.core) {
      drawHint("启动仿真后显示 5G 核心网节点状态");
      return coreBoxes;
    }
    const core = state.core;

    const margin = 18;
    // 叠加视图：右下角较小面板，避免遮挡右侧道路；核心网视图：居中大图
    // 窄画布上缩小叠加面板，避免盖住整条路网（docs/17 §U2）
    const pw = full ? Math.min(w * 0.86, 980)
      : Math.min(Math.max(w < 760 ? 320 : 430, w * 0.32), 520);
    const ph = full ? Math.min(h * 0.78, 620) : Math.min(Math.max(260, h * 0.32), 330);
    const px = full ? (w - pw) / 2
      : (left_offset === null ? w - pw - margin : left_offset);
    const py = full ? (h - ph) / 2
      : (top_offset === null ? h - ph - bottom_offset : top_offset);
    const scale = full ? 1.18 : 0.90;

    ctx.save();
    ctx.beginPath();
    ctx.roundRect(px, py, pw, ph, 12);
    ctx.fillStyle = `rgba(10,17,25,${alpha})`;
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
      drawCoreNode(ctx, coreBoxes, x, y, id, nodes[id], scale);
    }
    canvas.dataset.coreNodes = String(coreBoxes.length);
    canvas.dataset.coreStatuses = coreBoxes.map((b) => `${b.id}:${b.status}`).join(",");
    canvas.dataset.corePanel = `${Math.round(px)},${Math.round(py)},${Math.round(pw)},${Math.round(ph)}`;
    canvas.dataset.viewMode = viewMode;
    ctx.restore();
    return coreBoxes;
  }


