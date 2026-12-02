/* 顶栏状态/指标/按钮与地图提示（docs/17 §U9）。 */
import { fmtInt, fmtTime } from "../core/format.js";
import { stateLabel } from "../core/status.js";

const $ = (id) => document.getElementById(id);
const speedProbe = { sim: null, wall: 0, actual: null };

  // -------------------------------------------------------------- render
  function setStateBadge(s) {
    const badge = $("stateBadge");
    const [text, cls] = stateLabel(s);
    badge.textContent = text;
    badge.className = `badge ${cls}`;
  }

  export function updateMapHint(ctx) {
    const hint = $("mapHint");
    if (!hint) return;
    const live = ctx.getLiveState() || ctx.getState();
    // 核心网视图自己会画提示；已有运行数据时画布有内容，不再盖 HTML 提示层
    const drawn = !!(live && live.run_id);
    hint.style.display = (ctx.getViewMode() === "core" || drawn) ? "none" : "block";
  }

  export function updateHeader(s, historical, ctx) {
    const live = ctx.getLiveState() || s;
    if (historical) {
      const badge = $("stateBadge");
      badge.textContent = "回放";
      badge.className = "badge paused";
    } else {
      setStateBadge(s.state);
    }
    $("simTime").textContent = fmtTime(s.sim_time);
    const targetSpeed = Number(s.speed || 1);
    if (!historical && s.state === "running") {
      const now = performance.now();
      const simNow = Number(s.sim_time || 0);
      if (speedProbe.sim === null) {
        speedProbe.sim = simNow;
        speedProbe.wall = now;
      } else if (now - speedProbe.wall >= 2000) {
        const dt = (now - speedProbe.wall) / 1000;
        const actual = (simNow - speedProbe.sim) / dt;
        if (dt > 0 && actual > 0) speedProbe.actual = actual;
        speedProbe.sim = simNow;
        speedProbe.wall = now;
      }
    } else if (s.state !== "running") {
      speedProbe.sim = null;
      speedProbe.actual = null;
    }
    const actualSpeed = speedProbe.actual;
    if (actualSpeed && Math.abs(actualSpeed - targetSpeed) > 0.15 * targetSpeed) {
      $("speedLabel").textContent = `${targetSpeed.toFixed(1)}× / ${actualSpeed.toFixed(1)}×`;
      $("speedLabel").title = `标称 ${targetSpeed.toFixed(1)}×，实测 ${actualSpeed.toFixed(1)}×`;
    } else {
      $("speedLabel").textContent = `${targetSpeed.toFixed(1)}×`;
      $("speedLabel").title = "标称倍速";
    }
    const lowalt = s.profile === "lowalt";
    $("vehCount").textContent = fmtInt(lowalt ? (s.uavs || []).length : (s.vehicles || []).length);
    $("vehCount").title = lowalt ? "在线 UAV" : "在线车辆";
    if ($("vehCount").previousElementSibling) {
      $("vehCount").previousElementSibling.textContent = lowalt ? "在线 UAV" : "在线车辆";
    }
    const ghostCount = $("ghostCount");
    if (ghostCount) ghostCount.textContent = fmtInt((s.ghosts || []).length);
    const legend = $("mapLegend");
    if (legend) {
      legend.innerHTML = lowalt
        ? `<span><i class="dot uav"></i>UAV</span>
           <span><i class="dot victim"></i>受攻击</span>
           <span><i class="dot isac"></i>ISAC 覆盖圈</span>
           <span><i class="dot gnb"></i>gNB</span>
           <span><i class="dot intruder"></i>非合作目标 <b id="intruderCount">0</b></span>`
        : `<span><i class="dot car"></i>普通车辆</span>
           <span><i class="dot truck"></i>大型车</span>
           <span><i class="dot victim"></i>被攻击</span>
           <span><i class="dot rsu"></i>RSU</span>
           <span><i class="dot gnb"></i>gNB</span>
           <span><i class="dot ghost"></i>幽灵目标 <b id="ghostCount">0</b></span>`;
      if (lowalt) {
        const ic = $("intruderCount");
        if (ic) ic.textContent = fmtInt((s.intruders || []).length);
      }
    }
    $("runId").textContent = s.run_id ? `run: ${s.run_id}` : "未启动";
    const running = live.state === "running";
    const paused = live.state === "paused";
    $("btnStart").disabled = !(live.state === "idle" || live.state === "stopped" || live.state === "error");
    $("btnPause").disabled = !running || historical;
    $("btnResume").disabled = !paused || historical;
    $("btnStop").disabled = !(running || paused);
    $("btnInject").disabled = !(running || paused) || historical;
    updateMapHint(ctx);
  }
