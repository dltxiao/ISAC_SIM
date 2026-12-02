/* 追踪页事件详情（docs/17 §U9）：选中、详情面板、事件列表委托。 */
const $ = (id) => document.getElementById(id);

export function initDetail({ getState, toast }) {
      function selectEvent(seq) {
      const ev = (getState().snap && (getState().snap.events || []).find((x) => x.seq === seq))
              || getState().eventCache.get(seq);
      if (!ev) {
        toast("该事件已超出缓存范围，请重新选择");
        return;
      }
      getState().selectedEvent = seq;
      getState().eventCache.set(seq, ev);
      showDetail(ev);
      // 只切换 active，不重建列表
      document.querySelectorAll("#traceEvents .event-item.active")
        .forEach((el) => el.classList.remove("active"));
      const item = document.querySelector(`#traceEvents .event-item[data-seq="${seq}"]`);
      if (item) item.classList.add("active");
    }

      function showDetail(obj) {
      const box = $("eventDetail");
      box.textContent = JSON.stringify(obj, null, 2);
      box.scrollTop = 0;
    }

    // ----------------------------------------------------------- banner

  // 稳定容器上的事件委托：列表重绘不会丢掉点击处理器。
  $("traceEvents").addEventListener("pointerdown", (e) => {
    const item = e.target.closest && e.target.closest(".event-item");
    if (!item) return;
    selectEvent(Number(item.dataset.seq));
  });
  $("traceEvents").addEventListener("keydown", (e) => {
    if (e.key !== "Enter" && e.key !== " ") return;
    const item = e.target.closest && e.target.closest(".event-item");
    if (!item) return;
    e.preventDefault();
    selectEvent(Number(item.dataset.seq));
  });

  return { showDetail };
}
