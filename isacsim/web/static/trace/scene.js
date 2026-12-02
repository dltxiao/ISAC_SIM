/* 追踪页场景绑定（docs/17 §U9）。 */
const $ = (id) => document.getElementById(id);

export function createSceneView({ getState, setWebConfig, updateAttackHint }) {
      function applySceneConfig(cfg) {
      const webConfig = cfg || { scene: "road", peer_port: 8081 };
        setWebConfig(webConfig);
      const scene = webConfig.scene === "lowalt" ? "lowalt" : "road";
      document.body.dataset.scene = scene;
      getState().tab = "overview";
      document.title = `${webConfig.system || "5GA通感一体跨层攻击模拟演示平台"} · 运行追踪`;
      const peer = `${location.protocol}//${location.hostname}:${webConfig.peer_port}/trace`;
      for (const btn of document.querySelectorAll("#traceSceneSwitch .scene-btn")) {
        const target = btn.dataset.scene;
        btn.href = target === scene ? "#" : peer;
        btn.classList.toggle("active", target === scene);
        btn.onclick = (ev) => { if (target === scene) ev.preventDefault(); };
      }
      const ga = $("traceGroupA"), gu = $("traceGroupU");
      if (scene === "road") {
        if (gu) gu.style.display = "none";
        if (ga) ga.style.display = "";
        if ($("attackType") && $("attackType").value.startsWith("U")) $("attackType").value = "A1";
      } else {
        if (ga) ga.style.display = "none";
        if (gu) gu.style.display = "";
        if ($("attackType") && $("attackType").value.startsWith("A")) $("attackType").value = "U1";
      }
      updateAttackHint();
    }

  return { applySceneConfig };
}
