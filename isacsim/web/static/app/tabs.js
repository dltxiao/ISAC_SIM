/* 视图切换与右侧标签页（docs/17 §U9）。 */
const $ = (id) => document.getElementById(id);

export function createTabsView(ctx) {
  const { getState, getViewMode, setViewMode, getSelectedUav, getWebConfig,
          updateMapHint, draw, loadRuns, loadStorage,
          updateLowaltPanel, drawUavChart, resetStatsThrottle, updateStats,
          resetInfraSignatures, updateInfra, renderEntities, updateAttacks, pushLogs } = ctx;

      function syncViewSwitch() {
      document.querySelectorAll("#viewSwitch button").forEach((b) => {
        b.classList.toggle("active", b.dataset.view === getViewMode());
      });
      $("coreLegend").style.display = getViewMode() === "road" ? "none" : "flex";
      const layers = $("lowaltLayers");
      const state = getState();
      if (layers && state && state.profile === "lowalt") layers.hidden = getViewMode() === "core";
      const legend = $("mapLegend");
      if (legend && state && state.profile === "lowalt") legend.style.display = getViewMode() === "core" ? "none" : "flex";
      updateMapHint();
      draw();
    }

  function bind() {
    document.querySelectorAll("#viewSwitch button").forEach((btn) => {
      btn.onclick = () => { setViewMode(btn.dataset.view); syncViewSwitch(); };
    });
    document.querySelectorAll(".tabs button").forEach((btn) => {
      btn.setAttribute("role", "tab");
      btn.setAttribute("aria-controls", `tab-${btn.dataset.tab}`);
      btn.setAttribute("aria-selected", btn.classList.contains("active") ? "true" : "false");
      const pane = $(`tab-${btn.dataset.tab}`);
      if (pane) { pane.setAttribute("role", "tabpanel"); pane.setAttribute("aria-labelledby", btn.id || ""); }
      btn.onclick = () => {
        document.querySelectorAll(".tabs button").forEach((b) => {
          b.classList.remove("active");
          b.setAttribute("aria-selected", "false");
        });
        document.querySelectorAll(".tab-pane").forEach((p) => p.classList.remove("active"));
        btn.classList.add("active");
        btn.setAttribute("aria-selected", "true");
        $(`tab-${btn.dataset.tab}`).classList.add("active");
        if (btn.dataset.tab === "runs") { loadRuns(); loadStorage(); }
        const state = getState();
        if (btn.dataset.tab === "lowalt") {
          updateLowaltPanel(state);
          requestAnimationFrame(() => drawUavChart(state, getSelectedUav()));
        }
        if (state) {
          if (btn.dataset.tab === "stats") { resetStatsThrottle(); updateStats(state, getWebConfig()); }
          else if (btn.dataset.tab === "infra") { resetInfraSignatures(); updateInfra(state); }
          else if (btn.dataset.tab === "entities") renderEntities(state);
          else if (btn.dataset.tab === "attack") updateAttacks(state);
          else if (btn.dataset.tab === "logs") pushLogs(state);
        }
      };
    });
  }

  return { syncViewSwitch, bind };
}
