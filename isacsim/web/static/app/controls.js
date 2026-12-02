/* 主页面控制：开始/暂停/继续/停止/倍速/攻击注入（docs/17 §U9）。 */
const $ = (id) => document.getElementById(id);

export function initControls({ getState, api, ingest, markLogKey, pushLogs }) {
      async function post(path, body = {}) {
      try {
        const res = await api(path, "POST", body);
        if (res && res.state !== undefined) ingest(res);
        return res;
      } catch (err) {
        alert(err.message);
        return null;
      }
    }

    $("btnStart").onclick = () => post("/api/session/start", {
      seed: 11,
      duration: Number($("durationInput").value || 60),
      speed: Number($("speedSelect").value),
    });
    $("btnPause").onclick = () => post("/api/session/pause");
    $("btnResume").onclick = () => post("/api/session/resume");
    $("btnStop").onclick = () => post("/api/session/stop");
    $("speedSelect").onchange = (e) => post("/api/session/speed", { speed: Number(e.target.value) });

    document.querySelectorAll("#lowaltLayers input").forEach((el) => {
      el.addEventListener("change", () => {
        lowaltFlags[el.dataset.layer] = el.checked;
        draw();
      });
    });

    $("attackAmplitude").oninput = (e) => {
      $("amplitudeOut").textContent = Number(e.target.value).toFixed(2);
    };

    $("attackForm").onsubmit = async (e) => {
      e.preventDefault();
      const body = {
        type: $("attackType").value,
        count: Number($("attackCount").value),
        amplitude: Number($("attackAmplitude").value),
        duration: Number($("attackDuration").value),
        start: Number($("attackStart").value) > 0
          ? (getState() ? getState().sim_time + Number($("attackStart").value) : null)
          : null,
      };
      const res = await post("/api/attacks", body);
      if (res) {
        markLogKey(`note:${getState()?.sim_time}:已注入 ${body.type} ×${body.count}`);
        if (getState()) pushLogs({ notes: [{ t: getState().sim_time, level: "attack",
          msg: `已注入 ${body.type} ×${body.count}（强度 ${body.amplitude}）` }] });
      }
    };
}
