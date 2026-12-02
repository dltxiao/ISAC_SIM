"""运行产物列表的元数据缓存（docs/17 U16-K）。"""
import json

from isacsim.web.session import SessionManager


def test_runs_uses_meta_and_backfills(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    cached = out / "web-road-11-000001"
    (cached / "truth").mkdir(parents=True)
    (cached / "truth" / "events.jsonl").write_text("a\nb\n", encoding="utf-8")
    (cached / "run_meta.json").write_text(
        json.dumps({"events": 99, "size_bytes": 3 * 2**20}), encoding="utf-8")

    fresh = out / "web-road-11-000002"
    (fresh / "truth").mkdir(parents=True)
    (fresh / "truth" / "events.jsonl").write_text("x\n", encoding="utf-8")
    (fresh / "blob.bin").write_bytes(b"0" * 1024)

    runs = {r["run_id"]: r for r in SessionManager(out_root=out).runs()}
    assert runs[cached.name] == {"run_id": cached.name, "events": 99, "size_mb": 3.0}
    assert runs[fresh.name]["events"] == 1
    assert runs[fresh.name]["size_mb"] == 0.0
    assert (fresh / "run_meta.json").exists()
