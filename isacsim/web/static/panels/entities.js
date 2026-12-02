/* 参与实体面板（docs/17 §U9）：表格/汇总/选中态；选中动作由调用方注入。 */
import { fmtInt } from "../core/format.js";
import { patchRows, setText } from "../core/dom.js";

const $ = (id) => document.getElementById(id);

  function setVehicleHead(lowalt) {
    const tr = $("vehicleTable").querySelector("thead tr");
    const mode = lowalt ? "lowalt" : "road";
    if (!tr || tr.dataset.mode === mode) return;
    tr.dataset.mode = mode;
    tr.innerHTML = lowalt
      ? "<th>实体</th><th>阶段</th><th>高度</th><th>电量</th><th>速度</th><th>C2 / RID</th><th>标记</th>"
      : "<th>实体</th><th>类型</th><th>速度</th><th>标记</th>";
  }

  function makeVehicleRow(tr, lowalt, ctx) {
    tr.innerHTML = "<td></td>".repeat(lowalt ? 7 : 4);
    tr._cells = Array.from(tr.children);
    tr.onclick = () => {
      const id = tr.dataset.key;
      if (lowalt) ctx.onPickUav(id);
      else ctx.onPickVehicle(id);
    };
  }

  export function updateEntities(s, ctx) {
    if (s.profile === "lowalt") {
      const uavs = s.uavs || [];
      const affected = uavs.filter((u) => (u.flags || []).length).length;
      const active = (s.attack_instances || []).filter((a) => a.started && !a.finished).length;
      $("entitySummary").innerHTML = [
        ["UAV 总数", uavs.length], ["受攻击", affected],
        ["4D 调配", ((s.utm && s.utm.maneuvers) || []).length],
        ["计划修订", ((s.utm && s.utm.plans) || []).filter((p) => p.revision).length],
        ["订单", ((s.logi && s.logi.orders) || []).length],
        ["活跃攻击源", active],
      ].map(([k, v]) => `<div class="item"><span>${k}</span><b>${fmtInt(v)}</b></div>`).join("");
      setVehicleHead(true);
      const truncNote = $("entityTrunc");
      if (truncNote) truncNote.textContent = "";
      const tbody = $("vehicleTable").querySelector("tbody");
      const rows = uavs.slice().sort((a, b) => (b.flags || []).length - (a.flags || []).length
        || a.id.localeCompare(b.id));
      patchRows(tbody, rows, (u) => u.id,
        (tr) => makeVehicleRow(tr, true, ctx),
        (tr, u) => {
          setText(tr._cells[0], u.id);
          setText(tr._cells[1], u.phase);
          setText(tr._cells[2], `${(u.z || 0).toFixed(0)} m`);
          setText(tr._cells[3], `${(u.battery_pct || 0).toFixed(1)}%`);
          setText(tr._cells[4], `${(u.speed || 0).toFixed(1)} m/s`);
          setText(tr._cells[5], `${u.link_state || "—"} / ${u.rid_state || "—"}`);
          setText(tr._cells[6], (u.flags || []).join(", ") || "—");
          const on = ctx.selectedUav === u.id;
          if (tr.classList.contains("selected") !== on) tr.classList.toggle("selected", on);
        });
      return;
    }
    const vehicles = s.vehicles || [];
    const counts = { car: 0, truck: 0, victim: 0 };
    for (const v of vehicles) {
      if (v.flags && v.flags.length) counts.victim += 1;
      else if (v.cls === "truck") counts.truck += 1;
      else counts.car += 1;
    }
    const infra = s.infrastructure || [];
    const rsu = infra.filter((x) => x.kind === "rsu").length;
    const gnb = infra.filter((x) => x.kind === "gnb").length;
    const active = (s.attack_instances || []).filter((a) => a.started && !a.finished).length;
    $("entitySummary").innerHTML = [
      ["车辆总数", vehicles.length], ["普通车", counts.car],
      ["大型车", counts.truck], ["被攻击", counts.victim],
      ["RSU / gNB", `${rsu} / ${gnb}`], ["活跃攻击源", active],
    ].map(([k, v]) => `<div class="item"><span>${k}</span><b>${fmtInt(v)}</b></div>`).join("");

    setVehicleHead(false);
    const tbody = $("vehicleTable").querySelector("tbody");
    const all = vehicles.slice(0).sort((a, b) => (b.flags || []).length - (a.flags || []).length
      || a.id.localeCompare(b.id));
    const rows = all.slice(0, 80);
    patchRows(tbody, rows, (v) => v.id,
      (tr) => makeVehicleRow(tr, false, ctx),
      (tr, v) => {
        setText(tr._cells[0], v.id);
        setText(tr._cells[1], v.cls);
        setText(tr._cells[2], `${(v.speed || 0).toFixed(1)} m/s`);
        setText(tr._cells[3], (v.flags || []).join(", ") || "—");
        const on = ctx.selected === v.id;
        if (tr.classList.contains("selected") !== on) tr.classList.toggle("selected", on);
      });
    const note = $("entityTrunc");
    if (note) note.textContent = all.length > rows.length
      ? `仅显示前 ${rows.length} / ${all.length} 个实体（按受攻击优先）` : "";
  }
