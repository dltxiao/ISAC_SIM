import json

from isacsim.attacks.base import AttackSpec
from isacsim.config import load_scene
from isacsim.core.engine import Simulation
from isacsim.io.adapters.lowalt_dataset import export_lowalt


def test_export_lowalt_windows(tmp_path):
    scene = load_scene("configs/scenes/lowalt_logistics.yaml")
    scene.duration_s = 10.0
    run = tmp_path / "run"
    sim = Simulation(scene, out_dir=run, run_id="ds-test")
    sim.run()
    out = tmp_path / "ds"
    result = export_lowalt(run, out, window_s=5.0)
    assert result["rows"] == 8  # 4 UAV × 2 windows
    rows = [json.loads(line) for line in (out / "windows.jsonl").read_text().splitlines()]
    assert rows and "network_rsrp_dbm_mean" in rows[0]["features"]
    assert rows[0]["features"]["task_deviation_m_mean"] is not None
    manifest = json.loads((out / "manifest.json").read_text())
    assert manifest["schema"] == "isacsim.lowalt.dataset/1"
    assert manifest["rows"] == 8
