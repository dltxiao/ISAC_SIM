"""SSE 错误/恢复契约、gzip、流错误计数（docs/17 §U4/§2.1）。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from isacsim.core.stats import RunStats
from isacsim.web import api as web_api
from isacsim.web.api import _SSEState, create_app


@pytest.fixture(scope="module")
def client():
    return TestClient(create_app())


def test_sse_state_marks_stale_then_recovers():
    state = _SSEState()
    (event, payload), = state.fail(RuntimeError("deque mutated"))
    assert event == "error" and payload["stale"] is True
    frames = state.ok({"state": "running"})
    assert frames[0][0] == "recover"
    assert frames[1] == (None, {"state": "running"})
    assert state.stale is False


def test_static_assets_are_gzipped(client):
    r = client.get("/static/app.js", headers={"Accept-Encoding": "gzip"})
    assert r.status_code == 200
    assert r.headers.get("content-encoding") == "gzip"


def test_stream_emits_error_then_recover(client, monkeypatch):
    original = client.app.state.sessions.snapshot
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("deque mutated during iteration")
        return original()

    monkeypatch.setattr(client.app.state.sessions, "snapshot", flaky)
    with client.stream("GET", "/api/stream",
                       headers={"Accept-Encoding": "identity"}) as resp:
        assert resp.status_code == 200
        lines = []
        for line in resp.iter_lines():
            if line:
                lines.append(line)
            if any(l == "event: recover" for l in lines) and \
                    any(l.startswith("data: {") and "state" in l for l in lines):
                break
    assert "event: error" in lines
    assert any('"stale": true' in l for l in lines)
    assert "event: recover" in lines


def test_run_stats_counts_stream_errors_with_notes_throttled():
    stats = RunStats()
    stats.note_stream_error("boom-1")
    stats.note_stream_error("boom-2")
    assert stats.stream_errors == 2
    assert stats.snapshot()["stream_errors"] == 2
    notes = [n for n in stats.notes if "读路径错误" in n["msg"]]
    assert len(notes) == 1, "同类错误 2 s 内只写一条备注"


def test_html_passthrough_is_not_broken_by_sse_gzip(client):
    r = client.get("/trace", headers={"Accept-Encoding": "gzip"})
    assert r.status_code == 200
    assert "<title>" in r.text and 'id="connInfo"' in r.text
