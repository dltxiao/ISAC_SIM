"""Web 会话/输出目录隔离：同进程可建多个 app，run 目录跟随 out_root。"""
from __future__ import annotations

from isacsim.web.api import create_app
from isacsim.web.session import SessionManager


def test_two_apps_have_independent_sessions(tmp_path):
    road = create_app(scene_name="road", out_root=tmp_path / "road")
    lowalt = create_app(scene_name="lowalt", out_root=tmp_path / "lowalt")
    assert road.state.sessions is not lowalt.state.sessions
    assert road.state.sessions.scene_name == "road"
    assert lowalt.state.sessions.scene_name == "lowalt"
    assert road.state.sessions.out_root == tmp_path / "road"
    assert lowalt.state.sessions.out_root == tmp_path / "lowalt"


def test_session_run_dir_follows_out_root(tmp_path):
    root = tmp_path / "web"
    sessions = SessionManager(scene="road", out_root=root)
    sessions.start(duration=2.0, seed=5)
    try:
        assert sessions.run_dir is not None
        assert sessions.run_dir.parent == root
        assert (root / ".active-road").read_text(encoding="utf-8").strip() == sessions.run_dir.name
    finally:
        sessions.stop()
    assert not (root / ".active-road").exists()
