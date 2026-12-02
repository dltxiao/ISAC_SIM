// 主页面 SSE：内容签名静默、命名 error/recover、3 s 过期看门狗（docs/17 §2.1 / §6.1）
export function connectStream({ onSnapshot, onStatus }) {
  const source = new EventSource("/api/stream");
  let lastMsgAt = Date.now();
  let stale = false;
  const mark = (on, reason) => {
    stale = on;
    onStatus(on
      ? `数据过期：${reason || "后端读错误"}，等待恢复…`
      : "实时连接已建立", on);
  };
  source.onopen = () => { lastMsgAt = Date.now(); if (!stale) mark(false); };
  source.onerror = () => {
    onStatus("实时连接断开，正在重连…", true);
    stale = false;
  };
  // 命名事件不会进入 onmessage：后端构建失败时会发 event: error
  source.addEventListener("error", (ev) => {
    if (!ev.data) return;                 // 无 data 的 error 是传输层，交给 onerror
    let reason = "";
    try { reason = JSON.parse(ev.data).error; } catch (e) { /* ignore */ }
    mark(true, reason);
  });
  source.addEventListener("recover", () => { lastMsgAt = Date.now(); mark(false); });
  source.onmessage = (ev) => {
    lastMsgAt = Date.now();
    if (stale) mark(false);
    try { onSnapshot(JSON.parse(ev.data)); } catch (e) { /* ignore */ }
  };
  const timer = setInterval(() => {
    if (!stale && Date.now() - lastMsgAt > 3000) mark(true, "3 s 无数据");
  }, 1000);
  return () => { clearInterval(timer); source.close(); };
}
