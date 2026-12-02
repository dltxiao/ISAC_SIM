/* 场景绑定与顶栏/tab/攻击组切换（docs/17 §U9）。 */
  export function applySceneConfig(cfg, ctx) {
  const { $, setWebConfig, setViewMode, syncViewSwitch } = ctx;
    const webConfig = cfg || { scene: "road", peer_port: 8081 };
    setWebConfig(webConfig);
    const scene = webConfig.scene === "lowalt" ? "lowalt" : "road";
    document.body.dataset.scene = scene;
    document.title = `${webConfig.system || "5GA通感一体跨层攻击模拟演示平台"} · ${scene === "road" ? "车联网" : "低空无人机"}`;
    const h1 = document.querySelector(".brand h1");
    if (h1 && webConfig.system) h1.textContent = webConfig.system;
    const peer = `${location.protocol}//${location.hostname}:${webConfig.peer_port}/`;
    const road = document.querySelector(".scene-btn[data-scene='road']");
    const low = document.querySelector(".scene-btn[data-scene='lowalt']");
    if (road) {
      road.href = scene === "road" ? "#" : peer;
      road.classList.toggle("active", scene === "road");
      road.onclick = (ev) => { if (scene === "road") ev.preventDefault(); };
    }
    if (low) {
      low.href = scene === "lowalt" ? "#" : peer;
      low.classList.toggle("active", scene === "lowalt");
      low.onclick = (ev) => { if (scene === "lowalt") ev.preventDefault(); };
    }
    const lowTab = document.querySelector(".tabs button[data-tab='lowalt']");
    const lowPane = document.getElementById("tab-lowalt");
    const groupA = document.getElementById("attackGroupA");
    const groupU = document.getElementById("attackGroupU");
    if (scene === "road") {
      if (lowTab) lowTab.style.display = "none";
      if (lowPane) lowPane.classList.remove("active");
      if (groupU) groupU.style.display = "none";
      if (groupA) groupA.style.display = "";
      const prim = document.getElementById("attackGroupPrim");
      if (prim) prim.style.display = "";
      const attack = $("attackType");
      if (attack && attack.value.startsWith("U")) attack.value = "A1";
      const view = $("viewSwitch");
      if (view) {
        view.style.display = "flex";
        const labels = { road: "路网", overlay: "叠加", core: "核心网" };
        view.querySelectorAll("button").forEach((b) => { b.textContent = labels[b.dataset.view]; });
      }
      const hint = $("mapHint");
      if (hint) hint.textContent = "启动仿真后显示实时车辆与攻击叠加";
    } else {
      if (groupA) groupA.style.display = "none";
      if (groupU) groupU.style.display = "";
      const prim = document.getElementById("attackGroupPrim");
      if (prim) prim.style.display = "none";
      const attack = $("attackType");
      if (attack && attack.value.startsWith("A")) attack.value = "U1";
      const view = $("viewSwitch");
      if (view) {
        view.style.display = "flex";
        const labels = { road: "空域", overlay: "叠加", core: "核心网" };
        view.querySelectorAll("button").forEach((b) => { b.textContent = labels[b.dataset.view]; });
      }
      setViewMode("road");
      const hint = $("mapHint");
      if (hint) hint.textContent = "启动仿真后显示低空 UAV、航路与 ISAC 覆盖";
    }
    syncViewSwitch();
  }
