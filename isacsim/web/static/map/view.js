/* 画布视图：尺寸/变换/绘制编排（docs/17 §U9）。 */
import { drawCoreOverlay } from "./core-overlay.js";
import { drawGhosts, drawLanes, drawSensors, drawSelection, drawVehicles } from "./scene.js";
import { drawLowAlt } from "./lowalt.js";

export function createMapView(canvas, deps) {
  const ctx = canvas.getContext("2d");
  let transform = { scale: 1, ox: 0, oy: 0, xmin: 0, ymax: 0 };
  let coreBoxes = [];
  let lowaltPick = [];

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
    const net = deps.getNet();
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

  function drawHint(text) {
    const w = canvas.clientWidth, h = canvas.clientHeight;
    ctx.fillStyle = "rgba(125,143,163,.8)";
    ctx.font = "13px sans-serif";
    ctx.textAlign = "center";
    ctx.fillText(text, w / 2, h / 2);
    ctx.textAlign = "left";
  }

  function draw() {
    const state = deps.getState();
    const net = deps.getNet();
    const viewMode = deps.getViewMode();
    const selected = deps.getSelected();
    const w = canvas.clientWidth, h = canvas.clientHeight;
    const hint = document.getElementById("mapHint");
    const htmlHint = hint && hint.style.display !== "none";
    canvas.dataset.viewMode = viewMode;
    ctx.clearRect(0, 0, w, h);
    drawBackground();
    if (viewMode === "core") {
      coreBoxes = drawCoreOverlay(
        { canvas, ctx, state, net, transform, viewMode, toScreen, drawHint }, { full: true });
      return;
    }
    if (state && state.profile === "lowalt") {
      lowaltPick = drawLowAlt({
        canvas, ctx, state,
        lowaltFlags: deps.getLowaltFlags(),
        history: deps.getHistory(), replay: deps.getReplay(),
        selectedUav: deps.getSelectedUav(),
      });
      if (viewMode === "overlay") {
        ctx.fillStyle = "rgba(6,12,18,.38)";
        ctx.fillRect(0, 0, w, h);
        coreBoxes = drawCoreOverlay(
          { canvas, ctx, state, net, transform, viewMode, toScreen, drawHint },
          { full: false, bottom_offset: 18, top_offset: 170, alpha: 0.70, left_offset: 18 });
      }
      return;
    }
    if (!net) {
      if (htmlHint) return;
      if (viewMode === "overlay") {
        coreBoxes = drawCoreOverlay(
          { canvas, ctx, state, net, transform, viewMode, toScreen, drawHint }, { full: false });
      } else drawHint("等待路网数据…");
      return;
    }
    drawLanes({ ctx, net, toScreen, transform });
    drawSensors({ ctx, state, toScreen, transform });
    if (state) drawGhosts({ ctx, state, toScreen });
    if (state) drawVehicles({ ctx, state, toScreen, transform, selected });
    if (selected) drawSelection({ ctx, state, selected, toScreen });
    if (viewMode === "overlay") {
      ctx.fillStyle = "rgba(6,12,18,.48)";
      ctx.fillRect(0, 0, w, h);
      coreBoxes = drawCoreOverlay(
        { canvas, ctx, state, net, transform, viewMode, toScreen, drawHint }, { full: false });
    } else {
      coreBoxes = [];
    }
  }

  return {
    resize, draw, toScreen, computeTransform,
    getCoreBoxes: () => coreBoxes,
    getLowaltPick: () => lowaltPick,
  };
}
