"""前端 P0 回归：布局、核心网视图、清屏（Playwright，无头浏览器）。

用法：先启动一个 Web 控制台，再运行
    .venv/bin/python scripts/ui_layout_smoke.py [url]

覆盖 docs/17 wave 0 的验收项：
- 1600/1400/1366/1280/1024/900 宽度下顶栏单行、无横向溢出、标题不裁切；
- 未启动/已停止时切"核心网"仍绘制拓扑（dataset.coreNodes > 0）；
- 事件日志清屏后 1.8 s 不再回灌；
- 页面无 console error。
"""
from __future__ import annotations

import sys

from playwright.sync_api import sync_playwright

WIDTHS = (1600, 1400, 1366, 1280, 1024, 900)


def _overflow(page) -> int:
    return page.evaluate(
        "() => Math.max(document.documentElement.scrollWidth - document.documentElement.clientWidth,"
        " document.body.scrollWidth - document.body.clientWidth, 0)")


def main(url: str = "http://127.0.0.1:8080") -> int:
    failures: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1600, "height": 900})
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.goto(url, wait_until="networkidle")

        # 1) 静态布局：各宽度顶栏高度、溢出、标题裁切、按钮换行
        for w in WIDTHS:
            page.set_viewport_size({"width": w, "height": 760})
            page.wait_for_timeout(120)
            top_h = page.evaluate("document.querySelector('.topbar').offsetHeight")
            over = _overflow(page)
            clipped = page.evaluate(
                "() => { const h = document.querySelector('.brand h1');"
                " return h ? h.scrollWidth - h.clientWidth : 0; }")
            btn_h = page.evaluate("document.querySelector('#btnPause').offsetHeight")
            state = f"w={w} topbar={top_h} overflow={over} title_clip={clipped} btnH={btn_h}"
            print("[layout]", state)
            if top_h > 72:
                failures.append(f"{w}px 顶栏 {top_h}px > 72")
            if over > 0:
                failures.append(f"{w}px 横向溢出 {over}px")
            if clipped > 1:
                failures.append(f"{w}px 标题被裁切 {clipped}px")
            if btn_h > 34:
                failures.append(f"{w}px 按钮高度 {btn_h} > 34（文字换行）")
            if w <= 1099:
                assert page.is_visible("#btnParams"), f"{w}px 参数按钮未显示"
                assert not page.is_visible("#paramBox"), f"{w}px 参数面板未收起"
            else:
                assert not page.is_visible("#btnParams"), f"{w}px 参数按钮不应显示"

        # 2) 追踪页顶栏
        trace_url = url.rstrip("/") + "/trace"
        page.goto(trace_url, wait_until="networkidle")
        for w in (1600, 1366, 1280, 1024):
            page.set_viewport_size({"width": w, "height": 760})
            page.wait_for_timeout(120)
            top_h = page.evaluate("document.querySelector('.trace-top').offsetHeight")
            over = _overflow(page)
            print(f"[trace] w={w} topbar={top_h} overflow={over}")
            if top_h > 72:
                failures.append(f"trace {w}px 顶栏 {top_h}px > 72")
            if over > 0:
                failures.append(f"trace {w}px 横向溢出 {over}px")

        # 3) 运行一局，停止后切核心网仍应绘制
        page.goto(url, wait_until="networkidle")
        page.set_viewport_size({"width": 1366, "height": 768})
        page.fill("#durationInput", "12")
        page.click("#btnStart")
        page.wait_for_timeout(2500)
        page.click("button[data-tab='attack']")
        page.select_option("#attackType", "A1")
        page.fill("#attackCount", "2")
        page.click("#btnInject")
        page.wait_for_timeout(2500)
        page.click("#btnStop")
        page.wait_for_timeout(800)

        page.click("#viewSwitch button[data-view='core']")
        page.wait_for_timeout(400)
        nodes = page.evaluate("document.getElementById('map').dataset.coreNodes")
        mode = page.evaluate("document.getElementById('map').dataset.viewMode")
        print(f"[core] mode={mode} nodes={nodes}")
        if mode != "core":
            failures.append("核心网视图 dataset.viewMode 未更新")
        if not nodes or nodes == "0":
            failures.append("未启动/已停止时切核心网没有绘制节点")

        # 4) 清屏后不再回灌
        page.click("button[data-tab='logs']")
        page.wait_for_timeout(300)
        before = page.evaluate("document.querySelectorAll('#logList li').length")
        page.click("#btnClearLog")
        page.wait_for_timeout(1800)
        after = page.evaluate("document.querySelectorAll('#logList li').length")
        print(f"[logs] before={before} after_clear_1.8s={after}")
        if before == 0:
            failures.append("日志本身为空，清屏用例无效")
        if after != 0:
            failures.append(f"清屏 1.8 s 后回灌 {after} 条")

        if errors:
            failures.append(f"console/page errors: {errors[:3]}")
        browser.close()

    if failures:
        print("\nFAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("\nPASS: 布局/核心网/清屏检查全部通过")
    return 0


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8080"
    raise SystemExit(main(target))
