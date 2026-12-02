/* 核心网/平台/防御/链级面板（docs/17 §U9）。 */
import { setText } from "../core/dom.js";

const $ = (id) => document.getElementById(id);
const sigs = {};

export function resetInfraSignatures() {
  delete sigs.core; delete sigs.platform; delete sigs.defense; delete sigs.chains;
}

export function updateInfra(s) {
    const core = s.core || {};
    const amf = core.amf || {};
    const smf = core.smf || {};
    const upf = core.upf || {};
    const nef = core.nef || {};
    const coreItems = [
      ["附着/注册", `${core.attached || 0} / ${core.registered || 0}`],
      ["PDU 会话", core.sessions || smf.sessions || 0],
      ["UPF 流", core.flows || upf.flows || 0],
      ["AMF 接收/拒绝", `${amf.received || 0} / ${amf.rejected || 0}`],
      ["NEF token/订阅", `${nef.tokens || 0} / ${nef.subscriptions || 0}`],
      ["Bus 待处理", core.bus_pending || 0],
    ];
    const coreSig = JSON.stringify(coreItems);
    if (coreSig !== sigs.core) {
      sigs.core = coreSig;
      $("coreSummary").innerHTML = coreItems
        .map(([k, v]) => `<div class="item"><span>${k}</span><b>${v}</b></div>`).join("");
    }

    const p = s.platform || {};
    const ingest = p.ingest || {};
    const iam = p.iam || {};
    const subs = p.subscriptions || {};
    const disp = p.dispatcher || {};
    const audit = p.audit || {};
    const platItems = [
      ["Ingest QPS", p.qps || 0],
      ["Ingest 总数", ingest.ingested || 0],
      ["Token 总数", iam.tokens || 0],
      ["活跃订阅", subs.active || 0],
      ["云控下发", disp.sent || 0],
      ["审计序列/抑制", `${audit.audit_seq || 0} / ${audit.suppressed || 0}`],
    ];
    const platSig = JSON.stringify(platItems);
    if (platSig !== sigs.platform) {
      sigs.platform = platSig;
      $("platformSummary").innerHTML = platItems
        .map(([k, v]) => `<div class="item"><span>${k}</span><b>${v}</b></div>`).join("");
    }

    const actions = (s.defense_actions || []).slice().reverse();
    const defSig = JSON.stringify(actions);
    const dt = $("defenseTable").querySelector("tbody");
    if (defSig !== sigs.defense) {
      sigs.defense = defSig;
      dt.innerHTML = "";
      if (!actions.length) {
        dt.innerHTML = `<tr><td colspan="4" class="muted">暂无防御动作</td></tr>`;
      } else {
        for (const a of actions.slice(0, 30)) {
          const tr = document.createElement("tr");
          tr.innerHTML = `<td>${a.action || "—"}</td><td>${a.target || "—"}</td>
            <td>${a.result || "—"}</td><td class="num">${(a.latency_ms || 0).toFixed(1)} ms</td>`;
          dt.appendChild(tr);
        }
      }
    }

    const det = s.detector || {};
    const chains = (s.lowalt && s.lowalt.chains) || det.chains || [];
    const chainSig = JSON.stringify(chains);
    const cl = $("chainList");
    if (chainSig === sigs.chains) return;
    sigs.chains = chainSig;
    cl.innerHTML = "";
    if (!chains.length) {
      cl.innerHTML = `<p class="muted small">暂无链级输出</p>`;
    } else {
      for (const c of chains.slice().reverse()) {
        const div = document.createElement("div");
        div.className = "chain";
        const nodes = (c.nodes || []).map((n) =>
          `<span class="node ${n.id === c.root_cause ? "root" : ""}">${n.id}</span>`).join("");
        div.innerHTML = `<div class="head"><b>${c.chain_id}</b>
          <span>${(c.t0 || 0).toFixed(1)}–${(c.t1 || 0).toFixed(1)}s · 置信度 ${(c.confidence || 0).toFixed(2)}</span></div>
          <div class="nodes">${nodes}</div>
          <div class="meta muted small">根因：${c.root_cause || "—"} · 阶段 ${(c.stages || []).length}</div>`;
        cl.appendChild(div);
      }
    }
  }
