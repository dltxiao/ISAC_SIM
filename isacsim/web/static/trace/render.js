/* 追踪页快照调度：requestAnimationFrame 合帧 + 变化键去重（docs/17 §U9）。 */
export function createRender({ getState, watchView, cardsView, stageView,
                               renderBanner, renderEvents, renderTimeline }) {
  let pending = null;
  let raf = 0;

    function schedule(snap) {
      pending = snap;
      if (!raf) {
        raf = requestAnimationFrame(() => {
          raf = 0;
          if (pending) apply(pending);
          pending = null;
        });
      }
    }

    function apply(snap) {
      getState().snap = snap;
      // 状态/时间这类轻量区域每次都更新；列表只在 cursor/step/state 真正变化时重绘。
      watchView.renderHeader();
      renderBanner(snap);
      stageView.renderStageBar();
      const step = snap.last_step || {};
      const key = `${snap.cursor}:${step.step_id || ""}:${snap.state || ""}:${snap.pause_reason || ""}`;
      if (key === getState().lastKey) return;
      getState().lastKey = key;
      watchView.renderTree();
      cardsView.renderTabs();
      cardsView.renderCards();
      renderEvents(snap, getState().eventCache, getState().selectedEvent);
      renderTimeline(snap);
    }

  return { schedule };
}
