/* 启动编排：尺寸/场景/硬件/SSE/参数面板/首帧（docs/17 §U9）。 */
import { connectStream } from "../core/sse.js";

const $ = (id) => document.getElementById(id);

export async function bootApp({ api, ingest, applySceneConfig, resize, syncViewSwitch }) {
    resize();
    syncViewSwitch();
    try {
      const cfg = await api("/api/config");
      applySceneConfig(cfg);
    } catch (e) {
      applySceneConfig({ scene: "road", peer_port: 8081 });
    }
    try {
      const hw = await api("/api/hardware");
      const sumo = hw.sumo && !hw.sumo.error ? hw.sumo.version.split(" ").slice(-1)[0] : "未安装";
      $("hwInfo").textContent = `CPU ${hw.cpu_count} 线程 · 内存 ${hw.mem_available_gib}/${hw.mem_total_gib} GiB · 磁盘 ${hw.disk_free_gib} GiB · SUMO ${sumo} · 生成器 ${hw.generator_version || "isacsim"}`;
    } catch (e) { $("hwInfo").textContent = "硬件信息不可用"; }

    connectStream({
      onSnapshot: ingest,
      onStatus: (text, stale) => {
        const el = $("connInfo");
        if (!el) return;
        el.textContent = text;
        el.classList.toggle("stale", stale);
      },
    });

    const paramBox = $("paramBox");
    $("btnParams").onclick = (ev) => {
      ev.stopPropagation();
      paramBox.classList.toggle("open");
    };
    document.addEventListener("click", (ev) => {
      if (paramBox.classList.contains("open") && !paramBox.contains(ev.target)
          && ev.target !== $("btnParams")) paramBox.classList.remove("open");
    });
    const snap = await api("/api/state");
    if (snap) ingest(snap);
  }
