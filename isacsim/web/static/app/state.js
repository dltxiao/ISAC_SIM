/* 主页面快照 ingest / applyState（docs/17 §U9）。 */
export function createAppState(ctx) {
  const { getState, setState, getNet, setNet, isNetRequested, setNetRequested,
          getCurrentRun, setCurrentRun, setLiveState, setSelectedUav, getWebConfig, getReplay,
          api, draw, computeTransform, updateHeader, updateStats, updateInfra,
          updateAttacks, renderEntities, updateLowaltPanel, lowaltContext, pushLogs,
          resetHistory, recordHistory, updateReplayBar } = ctx;

      function ingest(s) {
      if (s.run_id !== getCurrentRun()) {
        setCurrentRun(s.run_id || null);
        resetHistory();
        setSelectedUav(null);
      }
      setLiveState(s);
      recordHistory(s);
      if (!getReplay().active) applyState(s, false);
      updateReplayBar();
    }

      function applyState(s, historical) {
      setState(s);
      if (!getNet() && s.run_id && !isNetRequested()) {
        setNetRequested(true);
        api("/api/net").then((data) => {
          if (data && data.lanes && data.lanes.length) { setNet(data); computeTransform(); draw(); }
          else { setNetRequested(false); }
        }).catch(() => { setNetRequested(false); });
      }
      updateHeader(s, historical);
      if (!historical) {
        // 回放只服务低空地图/详情，统计与核心网面板保持实时值，避免被瘦快照清零
        updateStats(s, getWebConfig());
        updateInfra(s);
        updateAttacks(s);
      }
      renderEntities(s);
      updateLowaltPanel(s, lowaltContext());
      if (!historical) {
        pushLogs(s);
        if (s.error) pushLogs({ notes: [{ t: s.sim_time || 0, level: "alert", msg: `错误：${s.error}` }] });
      }
      requestAnimationFrame(draw);
    }

  return { ingest, applyState };
}
