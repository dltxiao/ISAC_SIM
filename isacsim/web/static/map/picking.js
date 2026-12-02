/* 画布拾取（docs/17 §U9）：纯函数，画布/状态由调用方注入。 */


  // ------------------------------------------------------------ pointer
  export function pickCore(ev, { canvas, viewMode, coreBoxes }) {
    if (viewMode === "road" || !coreBoxes.length) return null;
    const rect = canvas.getBoundingClientRect();
    const mx = ev.clientX - rect.left, my = ev.clientY - rect.top;
    for (const b of coreBoxes) {
      if (Math.abs(mx - b.x) <= b.w / 2 + 3 && Math.abs(my - b.y) <= b.h / 2 + 3) return b;
    }
    return null;
  }


  export function pickVehicle(ev, { canvas, state, toScreen }) {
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


  export function pickUav(ev, { canvas, lowaltPick }) {
    const rect = canvas.getBoundingClientRect();
    const mx = ev.clientX - rect.left, my = ev.clientY - rect.top;
    let best = null, bestD = 16;
    for (const u of lowaltPick) {
      const d = Math.hypot(u.sx - mx, u.sy - my);
      if (d < bestD) { bestD = d; best = u; }
    }
    return best;
  }


  export function pickGhost(ev, { canvas, state, toScreen }) {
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
