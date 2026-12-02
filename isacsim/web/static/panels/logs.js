/* 事件日志：清屏状态与去重集合归本模块所有（docs/17 §U9）。 */
const $ = (id) => document.getElementById(id);
const logKeys = new Set();
let logClearedAt = 0;

export function markLogKey(key) {
  logKeys.add(key);
}

export function clearLogs(simTime) {
  logClearedAt = Number(simTime || 0);
  logKeys.clear();
  const list = $("logList");
  if (list) list.innerHTML = "";
}

export function pushLogs(s) {
    const items = [];
    for (const n of s.notes || []) {
      items.push({ key: `note:${n.t}:${n.msg}`, t: n.t, lv: n.level, msg: n.msg });
    }
    const det = s.detector || {};
    for (const a of det.recent || []) {
      items.push({ key: `alert:${a.t}:${a.rule}:${a.entity}`, t: a.t, lv: "alert",
                   msg: `${a.rule} @ ${a.entity}` });
    }
    const list = $("logList");
    for (const it of items.reverse()) {
      if (it.t <= logClearedAt + 1e-9) continue;  // 清屏后只显示新条目
      if (logKeys.has(it.key)) continue;
      logKeys.add(it.key);
      const li = document.createElement("li");
      li.innerHTML = `<time>${it.t.toFixed(1)}s</time><span class="lv-${it.lv}">${it.msg}</span>`;
      list.prepend(li);
    }
    while (list.children.length > 300) list.removeChild(list.lastChild);
  }
