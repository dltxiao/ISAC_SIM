/* 5GA通感一体跨层攻击模拟演示平台 · 双场景控制台前端 */
import { fmtInt, fmtMB, fmtBytes, fmtClock, fmtTime, escapeHtml } from "./core/format.js";
import { CAMPAIGN_NAMES } from "./core/campaigns.js";
import { stateLabel } from "./core/status.js";
import { updateStats, resetStatsThrottle } from "./panels/stats.js";
import { updateInfra, resetInfraSignatures } from "./panels/infra.js";
import { updateAttacks } from "./panels/attacks.js";
import { pushLogs, clearLogs, markLogKey } from "./panels/logs.js";
import { updateEntities } from "./panels/entities.js";
import { updateLowaltPanel, drawUavChart } from "./panels/lowalt.js";
import { initCleanup } from "./panels/cleanup.js";
import { history, recordHistory, resetHistory, replay } from "./core/history.js";
import { initReplay, updateReplayBar } from "./panels/replay.js";
import { connectStream } from "./core/sse.js";
import { applySceneConfig as applySceneConfigModule } from "./app/scene-config.js";
import { updateHeader as updateHeaderModule, updateMapHint as updateMapHintModule } from "./app/header.js";
import { bootApp } from "./app/boot.js";
import { healthOf, statusColor } from "./map/core-overlay.js";
import { createMapView } from "./map/view.js";
import { initPointer } from "./map/pointer.js";
import { createTabsView } from "./app/tabs.js";
import { createAppState } from "./app/state.js";
import { createEntitiesView } from "./app/entities.js";
import { initControls } from "./app/controls.js";
import { api } from "./app/api.js";
import { loadRuns as loadRunsData, loadStorage as loadStorageData } from "./app/runs.js";
import {
  pickCore as pickCoreAt, pickGhost as pickGhostAt, pickUav as pickUavAt,
  pickVehicle as pickVehicleAt,
} from "./map/picking.js";
(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const canvas = $("map");
  const ctx = canvas.getContext("2d");

  let state = null;
  let net = null;
  let netRequested = false;
  let selected = null;
  let selectedUav = null;
  let liveState = null;
  let webConfig = null;
  let currentRun = null;
  const lowaltFlags = { corridors: true, geofences: true, docks: true,
                        sensors: true, intruders: true, labels: true };

  // 实际倍率采样：标称 speed 只是目标值，单步成本饱和时实际推进更慢（docs/17 §U6）。
  let viewMode = "overlay";

  const mapView = createMapView(canvas, {
    getState: () => state,
    getNet: () => net,
    getViewMode: () => viewMode,
    getSelected: () => selected,
    setSelected: (v) => { selected = v; },
    getSelectedUav: () => selectedUav,
    getHistory: () => history,
    getReplay: () => replay,
    getLowaltFlags: () => lowaltFlags,
  });

  function resize() { mapView.resize(); }
  function draw() { mapView.draw(); }
  function toScreen(x, y) { return mapView.toScreen(x, y); }

  function pickCore(ev) { return pickCoreAt(ev, { canvas, viewMode, coreBoxes: mapView.getCoreBoxes() }); }
  function pickVehicle(ev) { return pickVehicleAt(ev, { canvas, state, toScreen }); }
  function pickUav(ev) { return pickUavAt(ev, { canvas, lowaltPick: mapView.getLowaltPick() }); }
  function pickGhost(ev) { return pickGhostAt(ev, { canvas, state, toScreen }); }

  const entitiesView = createEntitiesView({
    getState: () => state,
    getSelected: () => selected,
    setSelected: (v) => { selected = v; },
    getSelectedUav: () => selectedUav,
    setSelectedUav: (v) => { selectedUav = v; },
    getHistory: () => history,
    getReplay: () => replay,
    draw,
    updateLowaltPanel: (s) => updateLowaltPanel(s, lowaltContext()),
  });

  const appState = createAppState({
    getState: () => state, setState: (v) => { state = v; },
    getNet: () => net, setNet: (v) => { net = v; },
    isNetRequested: () => netRequested, setNetRequested: (v) => { netRequested = v; },
    getCurrentRun: () => currentRun, setCurrentRun: (v) => { currentRun = v; },
    setLiveState: (v) => { liveState = v; },
    setSelectedUav: (v) => { selectedUav = v; },
    getWebConfig: () => webConfig, getReplay: () => replay,
    api, draw, computeTransform: () => mapView.computeTransform(),
    updateHeader, updateStats, updateInfra, updateAttacks,
    renderEntities, updateLowaltPanel, lowaltContext, pushLogs,
    resetHistory, recordHistory, updateReplayBar,
  });

  function headerContext() {
    return {
      getLiveState: () => liveState,
      getState: () => state,
      getViewMode: () => viewMode,
    };
  }
  function updateHeader(s, historical) { updateHeaderModule(s, historical, headerContext()); }
  function updateMapHint() { updateMapHintModule(headerContext()); }

  function ingest(s) { appState.ingest(s); }

  function lowaltContext() { return entitiesView.lowaltContext(); }
  function renderEntities(s) { entitiesView.renderEntities(s); }

  function applyState(s, historical) { appState.applyState(s, historical); }

  initControls({ getState: () => state, api, ingest, markLogKey, pushLogs });

  function applySceneConfig(cfg) {
    applySceneConfigModule(cfg, {
      $,
      setWebConfig: (c) => { webConfig = c; },
      setViewMode: (v) => { viewMode = v; },
      syncViewSwitch,
    });
  }

  const tabsView = createTabsView({
    getState: () => state,
    getViewMode: () => viewMode,
    setViewMode: (v) => { viewMode = v; },
    getSelectedUav: () => selectedUav,
    getWebConfig: () => webConfig,
    updateMapHint, draw, loadRuns, loadStorage,
    updateLowaltPanel: (s) => updateLowaltPanel(s, lowaltContext()),
    drawUavChart: (s, uid) => drawUavChart(s, uid, lowaltContext()),
    resetStatsThrottle, updateStats, resetInfraSignatures, updateInfra,
    renderEntities, updateAttacks, pushLogs,
  });
  function syncViewSwitch() { tabsView.syncViewSwitch(); }
  tabsView.bind();

  function loadStorage() { return loadStorageData(api); }
  function loadRuns() { return loadRunsData(api); }

  $("btnClearLog").onclick = () => { clearLogs(state ? state.sim_time : 0); };

  initPointer({
    canvas,
    getState: () => state,
    setSelected: (v) => { selected = v; },
    setSelectedUav: (v) => { selectedUav = v; },
    pickCore, pickVehicle, pickUav, pickGhost,
    draw, healthOf, statusColor,
    updateLowaltPanel: () => updateLowaltPanel(state, lowaltContext()),
  });

  // ------------------------------------------------------------- init
  window.addEventListener("resize", () => { resize(); drawUavChart(state, selectedUav, lowaltContext()); });

  async function init() {
    await bootApp({ api, ingest, applySceneConfig, resize, syncViewSwitch });
  }

  initCleanup({ api, onChange: () => { loadRuns(); loadStorage(); } });
  initReplay({
    applyState,
    getState: () => state,
    getLiveState: () => liveState,
    getViewMode: () => viewMode,
  });

  init();
})();
