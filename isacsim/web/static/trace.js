/* ISAC-SIM · 运行追踪页：SSE + watch cards + step controls */
import { escapeHtml as esc, fmtNumber as fmt } from "./core/format.js";
import { CAMPAIGN_NAMES } from "./core/campaigns.js";
import { stateLabel } from "./core/status.js";
import { renderBanner, renderEvents, renderTimeline } from "./trace/panels.js";
import { createCardsView } from "./trace/cards.js";
import { createStageView } from "./trace/stage.js";
import { createWatchView } from "./trace/watch.js";
import { initControls } from "./trace/controls.js";
import { initDetail } from "./trace/detail.js";
import { createFocusView } from "./trace/focus.js";
import { createRender } from "./trace/render.js";
import { createSceneView } from "./trace/scene.js";
import { api, toast } from "./trace/api.js";
import { connectTrace } from "./trace/connect.js";
(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const state = {
    snap: null,
    selectedEvent: null,
    selectedTarget: null,
    filter: "",
    follow: true,
    eventCache: new Map(),
    lastKey: "",
    tab: "overview",
    sensorTab: null,
    coreTab: "nodes",
    platformTab: "summary",
    stageCollapsed: false,
    stageExpandEvidence: false,
    flashTarget: null,
  };
  let webConfig = null;
  let stepBusy = false;

  const TABS = [
    { id: "overview", label: "总览", groups: ["Scene", "Network", "Detection", "Defense"] },
    { id: "sensing", label: "感知", groups: ["Sensors"] },
    { id: "vehicles", label: "车辆", groups: ["Vehicles"] },
    { id: "v2x", label: "V2X", groups: ["V2X"] },
    { id: "core", label: "核心网", groups: ["Core"] },
    { id: "platform", label: "平台", groups: ["Platform"] },
    { id: "uav", label: "低空", groups: ["UAV"] },
    { id: "attacks", label: "攻击", groups: ["Attacks"] },
  ];
  const TAB_BY_GROUP = Object.fromEntries(
    TABS.flatMap((tab) => tab.groups.map((group) => [group, tab.id])),
  );
  const tabForTarget = (t) => TAB_BY_GROUP[t.group] || "overview";
  function tabVisible(tab) {
    if (!webConfig) return true;
    if (webConfig.scene === "road") return tab.id !== "uav";
    if (webConfig.scene === "lowalt") {
      return !["sensing", "vehicles", "v2x"].includes(tab.id);
    }
    return true;
  }
  function visibleTabs() { return TABS.filter(tabVisible); }
  const targetMatches = (t, q) => !q
    || `${t.id} ${t.label} ${t.group}`.toLowerCase().includes(q);

  function summaryOf(f) {
    return f && f.summary ? f.summary : "—";
  }

  function cardSelector(t) {
    if (t.id.startsWith("sensor:")) return '[data-card="sensor-group"]';
    if (t.id.startsWith("core:")) return '[data-card="core-group"]';
    if (t.id.startsWith("platform:")) return '[data-card="platform-group"]';
    return `[data-card="${CSS.escape(t.id)}"]`;
  }

  const cardsView = createCardsView({
    getState: () => state,
    tabTargets, visibleTabs, targetMatches, summaryOf, cardSelector,
    applyFlash: () => focusView.applyFlash(),
  });

  const watchView = createWatchView({
    getState: () => state,
    targetMatches, summaryOf, getStepBusy: () => stepBusy,
    focusTarget: (tid) => focusView.focusTarget(tid),
  });

  const focusView = createFocusView({
    getState: () => state, tabForTarget, cardSelector, cardsView, watchView,
  });

  const stageView = createStageView({
    getState: () => state,
    resolveTargetId: (tid) => focusView.resolveTargetId(tid),
  });

  function tabTargets(tabId) {
    const tab = TABS.find((x) => x.id === tabId) || TABS[0];
    return ((state.snap && state.snap.targets) || [])
      .filter((t) => tab.groups.includes(t.group));
  }

  const sceneView = createSceneView({
    getState: () => state,
    setWebConfig: (c) => { webConfig = c; },
    updateAttackHint: () => controls.updateAttackHint(),
  });

  const render = createRender({
    getState: () => state, watchView, cardsView, stageView,
    renderBanner, renderEvents, renderTimeline,
  });

  const detail = initDetail({ getState: () => state, toast });

  $("stageBar").addEventListener("click", (e) => {
    const toggle = e.target.closest && e.target.closest("[data-stage-toggle]");
    if (toggle) {
      state.stageCollapsed = !state.stageCollapsed;
      stageView.renderStageBar();
      return;
    }
    const moreBtn = e.target.closest && e.target.closest("[data-stage-more]");
    if (moreBtn) {
      state.stageExpandEvidence = !state.stageExpandEvidence;
      stageView.renderStageBar();
      return;
    }
    const el = e.target.closest && e.target.closest("[data-focus]");
    if (el && el.dataset.focus) focusTarget(el.dataset.focus);
  });
  $("cards").addEventListener("click", (e) => {
    const btn = e.target.closest && e.target.closest("[data-subtab]");
    if (!btn) return;
    state[btn.dataset.subtab] = btn.dataset.value;
    cardsView.renderCards();
  });
  $("cards").addEventListener("pointerdown", (e) => {
    const tr = e.target.closest && e.target.closest("tr[data-raw]");
    if (!tr) return;
    try {
      detail.showDetail(JSON.parse(decodeURIComponent(tr.dataset.raw)));
    } catch (err) { /* ignore */ }
  });

  // ---------------------------------------------------------- controls
  const controls = initControls({
    getState: () => state,
    api, toast, schedule: render.schedule,
    renderHeader: () => watchView.renderHeader(),
    getStepBusy: () => stepBusy,
    setStepBusy: (v) => { stepBusy = v; },
  });

  $("searchInput").oninput = (e) => {
    state.filter = e.target.value.trim();
    watchView.renderTree();
    cardsView.renderTabs();
    cardsView.renderCards();
  };

  document.addEventListener("keydown", (e) => {
    const tag = (e.target && e.target.tagName || "").toLowerCase();
    if (tag === "input" || tag === "textarea") return;
    if (e.code === "Space") { e.preventDefault(); $("btnStep").click(); }
    if (e.key.toLowerCase() === "f") {
      const s = getState().snap || {};
      (s.state === "paused" ? $("btnResume") : $("btnPause")).click();
    }
  });


  (async () => {
    try { sceneView.applySceneConfig(await api("/api/config")); }
    catch (e) { sceneView.applySceneConfig({ scene: "road", peer_port: 8081 }); }
    controls.refresh();
    connectTrace({ schedule: render.schedule, refresh: controls.refresh });
  })();
})();
