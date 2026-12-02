/* 追踪页卡片/标签渲染（docs/17 §U9）。 */
import { escapeHtml as esc, fmtNumber as fmt } from "../core/format.js";

const $ = (id) => document.getElementById(id);

export function createCardsView(ctx) {
  const { getState, tabTargets, visibleTabs, targetMatches, applyFlash,
          summaryOf, cardSelector } = ctx;
  let state = null;
  const syncState = () => (state = getState());
  const raw = (v) => {
    if (v === null || v === undefined) return "—";
    if (typeof v === "object") return JSON.stringify(v, null, 2);
    return String(v);
  };
  const short = (v) => {
    if (v === null || v === undefined) return "—";
    if (typeof v === "object") return JSON.stringify(v);
    return String(v);
  };

    function colNames(target, rows) {
      if (target.fields && target.fields.length) return target.fields.map((f) => f.name);
      return rows && rows.length ? Object.keys(rows[0]).slice(0, 7) : [];
    }

    // 列对齐：数值列右对齐，标识符/文本列左对齐。
    // 只按“列”判定，避免同一列里数字和字符串混排时逐格跳动。
    const ID_COL = /(?:^|_)ids?$/i;   // object_id / session_id / teid 之类
    function isIdColumn(name) {
      return ID_COL.test(name) || /^teid$/i.test(name);
    }
    function numericColumn(rows, name) {
      if (isIdColumn(name)) return false;
      let seen = 0;
      for (const r of rows) {
        const v = r[name];
        if (v === null || v === undefined || v === "") continue;
        if (typeof v !== "number" || !Number.isFinite(v)) return false;
        seen += 1;
      }
      return seen > 0;
    }

    function cell(row, name) {
      if (name === "ghost") return row[name] ? `<span class="flag">GHOST</span>` : "—";
      if (name === "affected") return row[name] ? `<span class="flag warn">AFFECTED</span>` : "—";
      if (name === "flags") return row[name] ? `<span class="flag warn">${esc(row[name])}</span>` : "—";
      if (name === "truncated") return row[name] ? `<span class="flag warn">TRUNC</span>` : "—";
      const v = row[name];
      if (typeof v === "number") return fmt(v, 2);
      return esc(short(v));
    }

    function tableHTML(target, f) {
      const rows = (f.values && f.values.rows) || [];
      if (!rows.length) return `<div class="card-empty">尚无数据</div>`;
      const cols = colNames(target, rows);
      const shown = rows.slice(0, 40);
      const numCols = new Set(cols.filter((c) => numericColumn(shown, c)));
      const clsOf = (c) => (numCols.has(c) ? "num" : "");
      const added = new Set(((f.delta && f.delta.added) || []).map(String));
      let h = `<table class="watch-table"><thead><tr>`;
      for (const c of cols) {
        const cls = clsOf(c);
        h += `<th${cls ? ` class="${cls}"` : ""}>${esc(c)}</th>`;
      }
      h += `</tr></thead><tbody>`;
      for (const r of shown) {
        const key = String(r[target.key_field || "id"] ?? "");
        const isNew = added.has(key);
        const isGhost = !!r.ghost;
        h += `<tr class="${isNew ? "new" : ""} ${isGhost ? "ghost" : ""}"
                data-raw="${esc(encodeURIComponent(JSON.stringify(r)))}">`;
        for (const c of cols) {
          const cls = clsOf(c);
          h += `<td${cls ? ` class="${cls}"` : ""}>${cell(r, c)}</td>`;
        }
        h += `</tr>`;
      }
      h += `</tbody></table>`;
      if (rows.length > 40) h += `<div class="muted small">仅显示 40/${rows.length} 行</div>`;
      return h;
    }

    function structHTML(target, f) {
      const vals = (f.values && (f.values.values || f.values)) || {};
      if (!vals || typeof vals !== "object") return `<div class="card-empty">${esc(short(vals))}</div>`;
      const changed = new Set(((f.delta && f.delta.changed) || []).map((c) => c.key || c));
      let h = `<div class="kv">`;
      for (const [k, v] of Object.entries(vals)) {
        if (k === "rows" || k === "alerts") continue;
        let cls = changed.has(k) ? "changed" : "";
        if (k === "finished" && v) cls = "bad";
        if (k === "affected" && v) cls = "bad";
        if (k === "health_status") {
          cls = v === "green" ? "good" : v === "red" ? "bad" : "changed";
        }
        h += `<span class="k">${esc(k)}</span><span class="v ${cls}">${esc(raw(v))}</span>`;
      }
      h += `</div>`;
      return h;
    }

    function eventHTML(target, f) {
      const alerts = (f.values && f.values.alerts) || [];
      if (!alerts.length) return `<div class="card-empty">尚无告警</div>`;
      let h = `<div class="kv">`;
      for (const a of alerts.slice(-8).reverse()) {
        h += `<span class="k">${esc(fmt(a.t, 2))}s</span>
              <span class="v bad">${esc(a.rule)} @ ${esc(a.entity)}</span>`;
      }
      h += `</div>`;
      return h;
    }

    function subTabsHTML(items, active, key) {
      if (items.length <= 1) return "";
      return `<div class="sub-tabs">` + items.map((it) => `
        <button type="button" class="sub-tab ${it.value === active ? "active" : ""}"
          data-subtab="${key}" data-value="${esc(it.value)}">${esc(it.label)}</button>
      `).join("") + `</div>`;
    }

    function mergedCardHTML(cardId, title, tag, summary, body) {
      return `<article class="card merged" data-card="${esc(cardId)}">
        <div class="card-head">
          <span class="ctitle">${esc(title)}</span>
          <span class="tag">${esc(tag)}</span>
          <span class="csum">${esc(summary)}</span>
        </div>
        <div class="card-body">${body}</div>
      </article>`;
    }

    function singleCardHTML(t) {
      const s = state.snap || {};
      const f = (s.frames || {})[t.id];
      const kindCls = t.group === "Attacks" ? "attack" : "";
      // CPM 表列多，独占一整行；否则半宽卡片会把后面的列裁掉。
      const wide = t.id === "v2x:cpm" ? " merged" : "";
      let body = `<div class="card-empty">等待数据…</div>`;
      if (f) {
        if (t.kind === "table") body = tableHTML(t, f);
        else if (t.kind === "event") body = eventHTML(t, f);
        else body = structHTML(t, f);
      }
      return `<article class="card ${kindCls}${wide}" data-card="${esc(t.id)}">
        <div class="card-head">
          <span class="ctitle">${esc(t.label)}</span>
          <span class="tag ${kindCls}">${esc(t.kind)}</span>
          <span class="csum">${esc(summaryOf(f))}</span>
        </div>
        <div class="card-body">${body}</div>
      </article>`;
    }

    function sensorCard(targets) {
      const s = state.snap || {};
      const list = targets.filter((t) => t.kind === "table");
      if (!list.length) return "";
      if (!list.some((t) => t.id === state.sensorTab)) state.sensorTab = list[0].id;
      const active = list.find((t) => t.id === state.sensorTab) || list[0];
      const f = (s.frames || {})[active.id];
      const items = list.map((t) => ({ value: t.id, label: t.label.split(" · ")[0] }));
      const body = subTabsHTML(items, active.id, "sensorTab")
        + `<div class="sub-body">${f ? tableHTML(active, f) : `<div class="card-empty">等待数据…</div>`}</div>`;
      return mergedCardHTML("sensor-group", "感知 · 目标列表", "sensors",
        `${list.length} 个传感器 · ${summaryOf(f)}`, body);
    }

    function nodeMetrics(v) {
      const skip = new Set(["entity", "health_status", "health_score",
        "health_reasons", "ues", "enabled"]);
      const preferred = ["attached", "registered", "sessions", "flows",
        "bus_pending", "queue_depth", "rejected", "received", "route",
        "active_sessions", "degraded_sessions", "unsubscribed", "revoked"];
      const keys = [];
      for (const k of preferred) {
        if (k in v && (v[k] === null || typeof v[k] !== "object")) keys.push(k);
        if (keys.length >= 4) break;
      }
      if (!keys.length) {
        for (const k of Object.keys(v)) {
          if (skip.has(k) || v[k] === null || typeof v[k] === "object") continue;
          keys.push(k);
          if (keys.length >= 3) break;
        }
      }
      return keys.map((k) => `<span><i>${esc(k)}</i>${esc(short(v[k]))}</span>`).join("");
    }

    function nodeChipHTML(t) {
      const s = state.snap || {};
      const f = (s.frames || {})[t.id];
      const v = (f && f.values) || {};
      const health = v.health_status || "unknown";
      const reasons = v.health_reasons ? ` title="${esc(v.health_reasons)}"` : "";
      const label = t.label.replace(" · node", "");
      return `<div class="node-chip ${esc(health)}" data-node="${esc(t.id)}"${reasons}>
        <div class="nc-head">
          <span class="hc-dot ${esc(health)}"></span>
          <b>${esc(label)}</b>
          <span class="nc-h">${esc(health)}</span>
        </div>
        <div class="nc-metrics">${nodeMetrics(v) || `<span class="muted">${esc(summaryOf(f))}</span>`}</div>
      </div>`;
    }

    function coreCard(targets) {
      const s = state.snap || {};
      const summaryT = targets.find((t) => t.id === "core:summary");
      const nodes = targets.filter((t) => t.id !== "core:summary"
        && t.kind === "struct" && t.id.startsWith("core:"));
      const tables = ["core:ues", "core:sessions", "core:flows"]
        .map((id) => targets.find((t) => t.id === id)).filter(Boolean);
      const tableLabels = { "core:ues": "UE", "core:sessions": "会话", "core:flows": "流表" };
      const items = [{ value: "nodes", label: "节点" }]
        .concat(tables.map((t) => ({ value: t.id, label: tableLabels[t.id] || t.label })));
      if (!items.some((it) => it.value === state.coreTab)) state.coreTab = "nodes";
      const summaryF = summaryT ? (s.frames || {})[summaryT.id] : null;

      let body = "";
      if (state.coreTab === "nodes") {
        body = (summaryT && summaryF ? structHTML(summaryT, summaryF) : "")
          + `<div class="node-grid">${nodes.map(nodeChipHTML).join("")}</div>`;
        if (!nodes.length && !summaryT) body = `<div class="card-empty">没有匹配的核心网节点</div>`;
      } else {
        const t = tables.find((x) => x.id === state.coreTab);
        const f = t ? (s.frames || {})[t.id] : null;
        body = t && f ? tableHTML(t, f) : `<div class="card-empty">等待数据…</div>`;
      }
      body = subTabsHTML(items, state.coreTab, "coreTab") + `<div class="sub-body">${body}</div>`;
      return mergedCardHTML("core-group", "核心网 · Core", "core",
        summaryF ? summaryOf(summaryF) : `${nodes.length} 个节点`, body);
    }

    function platformCard(targets) {
      const s = state.snap || {};
      const summaryT = targets.find((t) => t.id === "platform:summary");
      const tokenT = targets.find((t) => t.id === "platform:tokens");
      const subT = targets.find((t) => t.id === "platform:subscriptions");
      const items = [];
      if (summaryT) items.push({ value: "summary", label: "概览" });
      if (tokenT) items.push({ value: tokenT.id, label: "Token" });
      if (subT) items.push({ value: subT.id, label: "订阅" });
      if (!items.length) return "";
      if (!items.some((it) => it.value === state.platformTab)) {
        state.platformTab = items[0].value;
      }
      const summaryF = summaryT ? (s.frames || {})[summaryT.id] : null;
      let body;
      if (state.platformTab === "summary") {
        body = summaryT && summaryF ? structHTML(summaryT, summaryF)
          : `<div class="card-empty">等待数据…</div>`;
      } else {
        const t = state.platformTab === tokenT?.id ? tokenT : subT;
        const f = t ? (s.frames || {})[t.id] : null;
        body = t && f ? tableHTML(t, f) : `<div class="card-empty">等待数据…</div>`;
      }
      body = subTabsHTML(items, state.platformTab, "platformTab") + `<div class="sub-body">${body}</div>`;
      return mergedCardHTML("platform-group", "平台 · V2X", "platform",
        summaryF ? summaryOf(summaryF) : `${items.length} 个视图`, body);
    }

    function tabCount(tabId) {
      syncState();
      const n = tabTargets(tabId).length;
      if (!n) return 0;
      return ["sensing", "core", "platform"].includes(tabId) ? 1 : n;
    }

    function renderTabs() {
      syncState();
      let active = state.tab;
      const tabs = visibleTabs();
      if (!tabs.some((tab) => tab.id === active && tabCount(tab.id) > 0)) {
        const first = tabs.find((tab) => tabCount(tab.id) > 0);
        active = first ? first.id : tabs[0].id;
        state.tab = active;
      }
      $("cardTabs").innerHTML = tabs.map((tab) => {
        const n = tabCount(tab.id);
        return `<button type="button" role="tab" aria-selected="${active === tab.id}"
          class="card-tab ${active === tab.id ? "active" : ""}"
          data-tab="${tab.id}" ${n ? "" : "disabled"}>${tab.label}<span>${n}</span></button>`;
      }).join("");
      document.querySelectorAll("#cardTabs .card-tab").forEach((btn) => {
        btn.onclick = () => {
          state.tab = btn.dataset.tab;
          renderTabs();
          renderCards();
        };
      });
    }

    function renderCards() {
      syncState();
      const q = state.filter.toLowerCase();
      let targets = tabTargets(state.tab).filter((t) => targetMatches(t, q));
      if (!targets.length && q) {
        const alt = visibleTabs().find((tab) => tabTargets(tab.id).some((t) => targetMatches(t, q)));
        if (alt) {
          state.tab = alt.id;
          renderTabs();
          targets = tabTargets(state.tab).filter((t) => targetMatches(t, q));
        }
      }
      targets = targets.slice().sort((a, b) => (a.order || 0) - (b.order || 0));
      const cards = [];
      if (state.tab === "sensing") {
        const card = sensorCard(targets);
        if (card) cards.push(card);
      } else if (state.tab === "core") {
        const card = coreCard(targets);
        if (card) cards.push(card);
      } else if (state.tab === "platform") {
        const card = platformCard(targets);
        if (card) cards.push(card);
      } else {
        for (const t of targets) cards.push(singleCardHTML(t));
      }
      $("cards").innerHTML = cards.join("")
        || `<p class="muted">该分组暂无匹配 target；可用左侧搜索或切换标签。</p>`;
      applyFlash();
    }

  return { renderTabs, renderCards };
}
