"""前端静态资产回归：可访问性基线 + 增量客户端 + 无重复断点。"""
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "isacsim/web/static"


def _read(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


def test_index_has_a11y_baseline():
    html = _read("index.html")
    assert 'role="tablist"' in html
    assert 'role="img"' in html and "aria-label" in html
    assert 'aria-live="polite"' in html
    css = _read("style.css")
    assert ":focus-visible" in css
    assert "prefers-reduced-motion" in css
    # 1320 px 两段互相覆盖的断点已删除
    assert css.count("@media (max-width: 1320px)") == 0


def test_trace_page_has_a11y_and_incremental_client():
    html = _read("trace.html")
    assert "cardTabs" in html and "role=\"tablist\"" in html
    assert 'aria-live="polite"' in html
    js = _read("trace/connect.js")
    assert "mergeTrace" in js  # 客户端按 resync/frames 合并
    assert "store.frames" in js
    css = _read("trace.css")
    assert "#607a93" not in css and "#657d94" not in css


def test_contrast_tokens_are_not_low():
    # 4.08:1 / 4.18:1 的两处低对比度色值不应再出现
    for name in ("style.css", "trace.css"):
        css = _read(name)
        assert "#607a93" not in css
        assert "#657d94" not in css


def test_tables_use_keyed_patch_and_lowalt_history_is_slim():
    js = _read("app.js")
    assert "patchRows" in _read("panels/entities.js")
    assert 's.profile !== "lowalt"' in _read("core/history.js")  # 车联网不再记历史
    assert "lastStatsAt" in _read("panels/stats.js")   # 统计面板 2 Hz
    html = _read("index.html")
    assert 'id="entityTrunc"' in html


def test_shared_core_modules_are_used_by_both_pages():
    app = _read("app.js")
    trace = _read("trace.js")
    for name in ("format.js", "campaigns.js", "status.js"):
        assert f'./core/{name}' in app and f'./core/{name}' in trace, name
    # 单一来源：两页不再各自定义攻击剧本文案
    assert app.count("const CAMPAIGN_NAMES = {") == 0
    assert trace.count("const CAMPAIGN_NAMES = {") == 0
    assert 'type="module"' in _read("index.html")
    assert 'type="module"' in _read("trace.html")
    assert "./trace/panels.js" in trace
    assert "./trace/cards.js" in trace
    assert len(_read("trace/cards.js").splitlines()) < 390
    assert "./trace/stage.js" in trace
    assert len(_read("trace/stage.js").splitlines()) < 140
    assert "./trace/watch.js" in trace
    assert len(_read("trace/watch.js").splitlines()) < 100
    assert "./trace/controls.js" in trace
    assert len(_read("trace/controls.js").splitlines()) < 130
    assert "./trace/detail.js" in trace
    assert len(_read("trace/detail.js").splitlines()) < 90
    assert "./trace/connect.js" in trace
    assert len(_read("trace/connect.js").splitlines()) < 80
    assert "./trace/focus.js" in trace
    assert len(_read("trace/focus.js").splitlines()) < 100
    assert "./trace/render.js" in trace
    assert len(_read("trace/render.js").splitlines()) < 60
    assert "./trace/scene.js" in trace
    assert len(_read("trace/scene.js").splitlines()) < 70
    assert "./trace/api.js" in trace
    assert len(_read("trace/api.js").splitlines()) < 70
    assert len(trace.splitlines()) < 200
    view = _read("map/view.js")
    assert "./core-overlay.js" in view and "./scene.js" in view and "./lowalt.js" in view
    assert len(_read("map/scene.js").splitlines()) < 230
    assert "./map/picking.js" in _read("app.js")
    assert len(_read("map/lowalt.js").splitlines()) < 230
    assert len(_read("map/picking.js").splitlines()) < 90
    assert "./panels/cleanup.js" in _read("app.js")
    assert "./panels/replay.js" in _read("app.js")
    assert len(_read("panels/replay.js").splitlines()) < 130
    assert len(_read("core/history.js").splitlines()) < 60
    assert len(_read("panels/cleanup.js").splitlines()) < 260
    assert "./core/sse.js" in _read("app.js")
    assert len(_read("core/sse.js").splitlines()) < 80
    assert "./app/scene-config.js" in _read("app.js")
    assert len(_read("app/scene-config.js").splitlines()) < 120
    assert "./app/header.js" in _read("app.js")
    assert len(_read("app/header.js").splitlines()) < 120
    assert "./app/tabs.js" in _read("app.js")
    assert len(_read("app/tabs.js").splitlines()) < 130
    assert "./app/state.js" in _read("app.js")
    assert len(_read("app/state.js").splitlines()) < 80
    assert "./app/controls.js" in _read("app.js")
    assert len(_read("app/controls.js").splitlines()) < 90
    assert "./app/runs.js" in _read("app.js")
    assert len(_read("app/runs.js").splitlines()) < 70
    assert "./app/entities.js" in _read("app.js")
    assert len(_read("app/entities.js").splitlines()) < 60
    assert "./app/api.js" in _read("app.js")
    assert len(_read("app/api.js").splitlines()) < 40
    assert "./app/boot.js" in _read("app.js")
    assert len(_read("app/boot.js").splitlines()) < 90
    assert "./map/view.js" in _read("app.js")
    assert len(_read("map/view.js").splitlines()) < 170
    assert "./map/pointer.js" in _read("app.js")
    assert len(_read("map/pointer.js").splitlines()) < 130
    assert len(_read("app.js").splitlines()) < 360
    assert len(_read("map/core-overlay.js").splitlines()) < 240
    assert len(_read("trace/panels.js").splitlines()) < 140
    assert "fmtNumber" in _read("core/format.js")


def test_panels_are_extracted_from_app_js():
    app = _read("app.js")
    for name in ("stats.js", "infra.js", "attacks.js", "logs.js"):
        assert f"./panels/{name}" in app, name
    assert len(_read("panels/stats.js").splitlines()) < 120
    assert len(_read("panels/infra.js").splitlines()) < 140
    assert "export function patchRows" in _read("core/dom.js")
    assert "./panels/entities.js" in app
    assert len(_read("panels/entities.js").splitlines()) < 220
    assert "./panels/lowalt.js" in app
    assert len(_read("panels/lowalt.js").splitlines()) < 200
    assert len(app.splitlines()) < 1800
