/* 追踪页增量 SSE：本地物化 + 命名 error/recover + 3 s 看门狗（docs/17 §6.2）。 */
const $ = (id) => document.getElementById(id);

export function connectTrace({ schedule, refresh }) {
    // -------------------------------------------------------------- SSE
    function connectTrace() {
      if (!window.EventSource) {
        setInterval(refresh, 250);
        return;
      }
      const es = new EventSource("/api/trace/stream");
      let lastMsgAt = Date.now();
      let stale = false;
      const markStale = (on, reason) => {
        const el = $("connInfo");
        if (!el) return;
        el.textContent = on ? `数据过期：${reason || "后端读错误"}，等待恢复…` : "实时连接 · 10 Hz";
        el.classList.toggle("stale", on);
      };
      // 增量协议：本地物化为完整快照后再交给现有渲染（docs/17 §6.2 / §U4）。
      const store = { targets: [], frames: {}, events: [] };
      const seenEvents = new Set();
      const mergeTrace = (d) => {
        if (d.resync) {
          store.targets = d.targets || [];
          store.frames = d.frames || {};
          store.events = [];
          seenEvents.clear();
        } else {
          if (d.targets && d.targets.length) store.targets = d.targets;
          if (d.frames) Object.assign(store.frames, d.frames);
        }
        for (const e of d.events || []) {
          if (seenEvents.has(e.seq)) continue;
          seenEvents.add(e.seq);
          store.events.push(e);
        }
        if (store.events.length > 800) store.events.splice(0, store.events.length - 800);
        return Object.assign({}, d, {
          targets: store.targets, frames: store.frames, events: store.events,
          cursor: d.cursor,
        });
      };
      es.addEventListener("trace", (ev) => {
        lastMsgAt = Date.now();
        if (stale) { stale = false; markStale(false); }
        try { schedule(mergeTrace(JSON.parse(ev.data))); } catch (e) { /* ignore */ }
      });
      // 命名 error 不进 onmessage；后端构建失败时会发 event: error（docs/17 §2.1）
      es.addEventListener("error", (ev) => {
        if (!ev.data) return;
        stale = true;
        try { markStale(true, JSON.parse(ev.data).error); } catch (e) { markStale(true); }
      });
      es.addEventListener("recover", () => { stale = false; lastMsgAt = Date.now(); markStale(false); });
      es.onopen = () => { lastMsgAt = Date.now(); if (!stale) markStale(false); };
      es.onerror = () => { $("connInfo").textContent = "连接中断，正在重连…"; };
      setInterval(() => {
        if (!stale && Date.now() - lastMsgAt > 3000) { stale = true; markStale(true, "3 s 无数据"); }
      }, 1000);
    }

    connectTrace();
}
