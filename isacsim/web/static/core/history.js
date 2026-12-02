// 低空回放历史：只有 profile=lowalt 记录瘦快照，120 s 窗口（docs/17 §U15）
export const history = [];
export const replay = { active: false, idx: 0, playing: false, timer: null };

export function resetHistory() {
  history.length = 0;
  replay.active = false;
  replay.playing = false;
  replay.idx = 0;
  if (replay.timer) {
    clearInterval(replay.timer);
    replay.timer = null;
  }
}

export function recordHistory(s) {
  if (!s || s.profile !== "lowalt" || s.sim_time === undefined || s.sim_time === null) return;
  const t = Number(s.sim_time);
  const last = history[history.length - 1];
  const slim = {
    sim_time: s.sim_time, profile: "lowalt", run_id: s.run_id, speed: s.speed,
    airspace: s.airspace, uavs: s.uavs, intruders: s.intruders,
    ghosts: s.ghosts, core: s.core,
  };
  if (last && Math.abs(last.t - t) < 1e-6) { last.snap = slim; return; }
  if (last && t < last.t) return;
  history.push({ t, snap: slim });
  while (history.length > 1 && t - history[0].t > 120) history.shift();
  if (history.length > 1800) history.splice(0, history.length - 1800);
}
