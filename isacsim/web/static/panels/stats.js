/* 统计面板（docs/17 §U9）：自身持有节流与活动列表签名。 */
import { fmtInt, fmtMB } from "../core/format.js";
import { CAMPAIGN_NAMES } from "../core/campaigns.js";
import { patchRows, setText } from "../core/dom.js";

const $ = (id) => document.getElementById(id);
let lastStatsAt = 0;
let campCache = "";

export function resetStatsThrottle() {
  lastStatsAt = 0;
}

export function updateStats(s, webConfig) {
    const nowMs = performance.now();
    if (nowMs - lastStatsAt < 500) return;   // 统计面板 2 Hz 足够，流表不再每帧重排
    lastStatsAt = nowMs;
    const a = s.attacks || {};
    const primRec = Object.values(a.primitive_records || {}).reduce((x, y) => x + y, 0);
    $("statRecords").textContent = fmtInt(s.records_total);
    $("statBytes").textContent = fmtMB(s.bytes_total);
    $("statPrim").textContent = fmtInt(a.primitive_total);
    $("statPrimRec").textContent = `${fmtInt(primRec)} 条注入记录`;
    $("statCamp").textContent = fmtInt(a.campaign_total);
    $("statCampState").textContent = `进行 ${a.campaigns_active || 0} / 完成 ${a.campaigns_done || 0}`;
    $("statAlerts").textContent = fmtInt(s.alert_total);
    $("statEntities").textContent = `${s.anomaly_entities || 0} 个异常实体`;
    const lat = s.latency_ms || {};
    $("statLatency").textContent = `${(lat.p95 || 0).toFixed(1)} ms`;
    $("statLatencyN").textContent = `n=${lat.n || 0} · P50 ${(lat.p50 || 0).toFixed(1)}`;
    $("statTruth").textContent = fmtInt(s.truth_events);

    const box = $("campaignTypes");
    const campSig = `${webConfig && webConfig.scene}|${JSON.stringify(a.campaigns || {})}`;
    if (campSig !== campCache) {
      campCache = campSig;
      box.innerHTML = "";
    }
    if (box.childElementCount === 0) {
    for (const key of Object.keys(CAMPAIGN_NAMES)) {
      const n = (a.campaigns || {})[key] || 0;
      const div = document.createElement("div");
      div.className = `type ${key}`;
      if (webConfig && webConfig.scene === "road" && key.startsWith("U")) continue;
      if (webConfig && webConfig.scene === "lowalt" && key.startsWith("A")) continue;
      div.innerHTML = `<span class="name">${key} · ${CAMPAIGN_NAMES[key]}</span><span class="count">${n}</span>`;
      box.appendChild(div);
    }
    } else {
      const nodes = box.querySelectorAll(".type");
      let i = 0;
      for (const key of Object.keys(CAMPAIGN_NAMES)) {
        if (webConfig && webConfig.scene === "road" && key.startsWith("U")) continue;
        if (webConfig && webConfig.scene === "lowalt" && key.startsWith("A")) continue;
        const node = nodes[i++];
        if (node) setText(node.querySelector(".count"), (a.campaigns || {})[key] || 0);
      }
    }

    const tbody = $("streamTable").querySelector("tbody");
    const streams = Object.entries(s.streams || {})
      .sort((x, y) => y[1].records - x[1].records)
      .map(([name, v]) => ({ name, records: v.records, bytes: v.bytes }));
    patchRows(tbody, streams, (r) => r.name,
      (tr) => {
        tr.innerHTML = "<td></td><td class='num'></td><td class='num'></td>";
        tr._cells = Array.from(tr.children);
      },
      (tr, r) => {
        setText(tr._cells[0], r.name);
        setText(tr._cells[1], fmtInt(r.records));
        setText(tr._cells[2], fmtMB(r.bytes));
      });
  }
