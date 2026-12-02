/* 追踪页目标定位/闪烁（docs/17 §U9）。 */
export function createFocusView({ getState, tabForTarget, cardSelector, cardsView, watchView }) {
      function focusTarget(tid) {
      const t = ((getState().snap && getState().snap.targets) || []).find((x) => x.id === tid);
      if (!t) return;
      getState().selectedTarget = tid;
      getState().tab = tabForTarget(t);
      if (t.id.startsWith("sensor:")) getState().sensorTab = t.id;
      if (t.id.startsWith("core:")) {
        getState().coreTab = ["core:ues", "core:sessions", "core:flows"].includes(t.id)
          ? t.id : "nodes";
      }
      if (t.id.startsWith("platform:")) {
        getState().platformTab = t.id === "platform:summary" ? "summary" : t.id;
      }
      cardsView.renderTabs();
      cardsView.renderCards();
      watchView.renderTree();
      getState().flashTarget = tid;
      setTimeout(() => {
        if (getState().flashTarget === tid) getState().flashTarget = null;
        applyFlash();
      }, 1300);
      applyFlash();
      requestAnimationFrame(() => {
        const card = document.querySelector(cardSelector(t));
        if (card) card.scrollIntoView({ block: "center", behavior: "smooth" });
      });
    }

    // 卡片每次重渲染都会换 DOM，flash 不能只加一次：按 getState().flashTarget 重新贴。

      function applyFlash() {
      document.querySelectorAll("#cards .card.flash")
        .forEach((el) => el.classList.remove("flash"));
      if (!getState().flashTarget) return;
      const t = ((getState().snap && getState().snap.targets) || [])
        .find((x) => x.id === getState().flashTarget);
      if (!t) return;
      const card = document.querySelector(cardSelector(t));
      if (card) {
        void card.offsetWidth;
        card.classList.add("flash");
      }
    }

    // ------------------------------------------------------ stage bar

      function targetExists(tid) {
      return ((getState().snap && getState().snap.targets) || []).some((t) => t.id === tid);
    }

    // 事件里的 target_id 与 watch target 命名不完全一致：
    // v2x.cpm.degraded 给的是 veh:<vid>，面板是 veh:<vid>.state。

      function resolveTargetId(tid) {
      if (!tid) return null;
      if (targetExists(tid)) return tid;
      if (tid.startsWith("veh:") && targetExists(`${tid}.state`)) return `${tid}.state`;
      if (tid.startsWith("uav:") && targetExists(`${tid}.state`)) return `${tid}.state`;
      if (tid.startsWith("isac:") && targetExists(`${tid}.tracks`)) return `${tid}.tracks`;
      if (tid.startsWith("sensor:")) {
        const base = tid.split(".")[0];
        if (targetExists(`${base}.objects`)) return `${base}.objects`;
      }
      return null;
    }


  return { focusTarget, applyFlash, targetExists, resolveTargetId };
}
