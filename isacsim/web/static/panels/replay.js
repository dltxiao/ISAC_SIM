/* 低空回放条与播放控制（docs/17 §U9）：history/replay 由 core/history 持有。 */
import { history, replay } from "../core/history.js";

const $ = (id) => document.getElementById(id);
let applyState = () => {};
let getState = () => null;
let getLiveState = () => null;
let getViewMode = () => "overlay";

export function updateReplayBar() {
  const live = getLiveState();
  const snap = getState();
  const viewMode = getViewMode();
  const bar = $("replayBar");
  const isLow = (live && live.profile === "lowalt") || (snap && snap.profile === "lowalt");
  bar.hidden = !isLow;
  $("lowaltLayers").hidden = !isLow || viewMode === "core";
  const legendEl = $("mapLegend");
  if (legendEl && isLow) legendEl.style.display = viewMode === "core" ? "none" : "flex";
  if (!isLow) return;
  const r = $("replayRange");
  r.max = String(Math.max(0, history.length - 1));
  if (!replay.active) r.value = String(Math.max(0, history.length - 1));
  else r.value = String(replay.idx);
  $("replayPlay").textContent = replay.playing ? "❚❚" : "▶";
  const cur = replay.active && history[replay.idx] ? history[replay.idx].t
    : (history.length ? history[history.length - 1].t : 0);
  const liveT = live ? Number(live.sim_time || 0) : cur;
  $("replayTime").textContent = replay.active
    ? `回放 ${cur.toFixed(1)} / ${liveT.toFixed(1)} s`
    : `实时 ${liveT.toFixed(1)} s`;
  $("replayLive").disabled = !replay.active;
}

function replayAt(idx) {
  if (!history.length) return;
  replay.active = true;
  replay.idx = Math.max(0, Math.min(history.length - 1, idx));
  applyState(history[replay.idx].snap, true);
  updateReplayBar();
}

function goLive() {
  replay.active = false;
  replay.playing = false;
  if (replay.timer) { clearInterval(replay.timer); replay.timer = null; }
  const live = getLiveState();
  if (live) applyState(live, false);
  updateReplayBar();
}

function toggleReplay() {
  if (!history.length) return;
  if (!replay.active) replayAt(0);
  replay.playing = !replay.playing;
  if (replay.timer) { clearInterval(replay.timer); replay.timer = null; }
  if (replay.playing) {
    replay.timer = setInterval(() => {
      if (replay.idx >= history.length - 1) {
        replay.playing = false;
        if (replay.timer) clearInterval(replay.timer);
        replay.timer = null;
        updateReplayBar();
        return;
      }
      replayAt(replay.idx + 1);
    }, 250);
  }
  updateReplayBar();
}

export function initReplay(opts) {
  applyState = opts.applyState;
  getState = opts.getState;
  getLiveState = opts.getLiveState;
  getViewMode = opts.getViewMode;
  $("replayRange").addEventListener("input", (e) => replayAt(Number(e.target.value)));
  $("replayPlay").onclick = toggleReplay;
  $("replayLive").onclick = goLive;
}
