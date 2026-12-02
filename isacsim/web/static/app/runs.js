/* 存储占用与运行产物列表（docs/17 §U9）。 */
import { fmtBytes } from "../core/format.js";

const $ = (id) => document.getElementById(id);

  export async function loadStorage(api) {
    const bar = $("storageBar");
    try {
      const s = await api("/api/storage");
      bar.textContent = `out 占用 ${s.out_human}（会话 ${s.web.count} · 数据集 ${s.batch.count}）`
        + ` · 磁盘可用 ${fmtBytes(s.disk.free_bytes)}`;
    } catch (err) {
      bar.textContent = "占用信息不可用";
    }
  }

  export async function loadRuns(api) {
    try {
      const runs = await api("/api/runs");
      const list = $("runList");
      list.innerHTML = "";
      if (!runs.length) { list.innerHTML = `<li class="muted">暂无运行产物</li>`; return; }
      for (const r of runs) {
        const li = document.createElement("li");
        li.innerHTML = `<span>${r.run_id}<br><span class="muted">${r.events} 个真值事件 · ${r.size_mb} MB</span></span>
          <a href="/api/runs/${encodeURIComponent(r.run_id)}/download">下载</a>`;
        list.appendChild(li);
      }
    } catch (err) { /* ignore */ }
  }
  $("btnRefreshRuns").onclick = loadRuns;

  $("btnClearLog").onclick = () => {
    clearLogs(state ? state.sim_time : 0);
  };
