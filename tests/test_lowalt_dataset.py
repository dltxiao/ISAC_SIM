import json

from isacsim.attacks.base import AttackSpec
from isacsim.config import load_scene
from isacsim.core.engine import Simulation
from isacsim.io.adapters.lowalt_dataset import (export_graph, export_graph_sequence,
                                                export_lowalt)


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


def test_export_lowalt_graph(tmp_path):
    import numpy as np

    scene = load_scene("configs/scenes/lowalt_logistics.yaml")
    scene.duration_s = 3.0
    run = tmp_path / "run"
    sim = Simulation(scene, out_dir=run, run_id="graph-test")
    sim.run()
    out = tmp_path / "graph"
    result = export_graph(run, out)
    assert result["nodes"] >= 4 and result["edges"] >= 1
    data = np.load(out / "graph.npz", allow_pickle=True)
    assert data["node_x"].shape[0] == result["nodes"]
    assert data["edge_index"].shape == (2, result["edges"])


def test_export_lowalt_graph_sequence(tmp_path):
    import numpy as np

    scene = load_scene("configs/scenes/lowalt_logistics.yaml")
    scene.duration_s = 3.0
    run = tmp_path / "run"
    sim = Simulation(scene, out_dir=run, run_id="graphseq-test")
    sim.run()
    out = tmp_path / "graphseq"
    result = export_graph_sequence(run, out)
    assert result["frames"] >= 10 and result["nodes"] >= 4
    data = np.load(out / "graph_seq.npz", allow_pickle=True)
    assert data["node_x"].shape == (result["frames"], result["nodes"], 5)
    assert data["edge_index"].shape[0] == result["frames"]
