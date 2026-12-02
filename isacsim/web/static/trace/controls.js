/* 追踪页控制：开始/停止/暂停/继续/注入/单步 + 攻击提示（docs/17 §U9）。 */
import { CAMPAIGN_NAMES } from "../core/campaigns.js";

const $ = (id) => document.getElementById(id);

export function initControls(ctx) {
  const { getState, api, toast, schedule, renderHeader, getStepBusy, setStepBusy } = ctx;

    async function post(path, body = {}) {
      try {
        return await api(path, "POST", body);
      } catch (err) {
        toast(err.message);
        return null;
      }
    }

    async function refresh() {
      try {
        const snap = await api("/api/trace/state");
        schedule(snap);
      } catch (e) { /* ignore */ }
    }

    async function startSession() {
      const duration = Math.max(5, Math.min(600,
        Number((getState().snap && getState().snap.duration_s) || 60)));
      const res = await post("/api/session/start", {
        seed: 11, duration, speed: 1,
      });
      if (res) {
        toast(`仿真已启动（${duration}s）；点“冻结”后注入攻击`);
        setTimeout(refresh, 300);
      }
    }

    async function stopSession() {
      const res = await post("/api/session/stop");
      if (res) {
        toast("仿真已停止");
        setTimeout(refresh, 300);
      }
    }

    function updateAttackHint() {
      const type = $("attackType").value;
      $("attackHint").textContent = CAMPAIGN_NAMES[type] || "";
      $("amplitudeOut").textContent = Number($("attackAmplitude").value).toFixed(2);
    }

    async function injectAttack() {
      const s = getState().snap || {};
      if (!(s.state === "running" || s.state === "paused")) {
        toast("请先点“开始”启动仿真");
        return;
      }
      const wasRunning = s.state === "running";
      if (wasRunning) {
        const paused = await post("/api/session/pause");
        if (!paused) return;
      }
      const type = $("attackType").value;
      const amplitude = Number($("attackAmplitude").value);
      const duration = Math.max(1, Math.min(60,
        Number($("attackDuration").value) || 10));
      const res = await post("/api/attacks", {
        type, count: 1, amplitude, duration, start: null,
      });
      if (res) {
        toast(`${wasRunning ? "已暂停并注入" : "已注入"} ${type}（${amplitude.toFixed(2)} / ${duration}s）；点“下一步”从检查点开始`);
        setTimeout(refresh, 250);
      }
    }

    $("btnStart").onclick = startSession;
    $("btnStop").onclick = stopSession;
    $("btnPause").onclick = async () => { await post("/api/session/pause"); refresh(); };
    $("btnResume").onclick = async () => { await post("/api/session/resume"); refresh(); };
    async function doStep(mode) {
      if (getStepBusy()) return;
      setStepBusy(true);
      renderHeader();
      try {
        const res = await post("/api/trace/step", { mode, count: 1 });
        if (res && res.trace) schedule(res.trace);
        else await refresh();
      } finally {
        setStepBusy(false);
        renderHeader();
      }
    }
    $("btnStep").onclick = () => doStep("checkpoint");
    $("btnTick").onclick = () => doStep("tick");
    $("btnInject").onclick = injectAttack;
    $("attackType").onchange = updateAttackHint;
    $("attackAmplitude").oninput = updateAttackHint;
    updateAttackHint();

    return { updateAttackHint, refresh };
}
