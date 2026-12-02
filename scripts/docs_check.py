#!/usr/bin/env python
"""文档门禁：链接、状态头、索引覆盖、陈旧 token、体量告警（docs/17 §U9）。

用法::

    .venv/bin/python scripts/docs_check.py
    .venv/bin/python scripts/docs_check.py --json

退出码：0 = 通过；1 = 有 error。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
INDEX = DOCS / "README.md"

LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
LINE_LINK_RE = re.compile(r"\.(?:py|js|json|md):\d+")
STATUS_RE = re.compile(r"^>\s*状态[：:]\s*\S+", re.M)
STALE = {
    "196 项": "旧测试数（当前 227）",
    "MANAGER": "旧 Web 单例（已改为 app.state.sessions）",
    "v0.4 规划": "低空文档旧标签（已实现）",
    "isacsim.record/2": "旧契约版本（当前 record/3）",
}
# 允许保留的历史上下文：文档状态为历史/存档，或显式 allow 注释。
STALE_ALLOW_FILES = {
    "docs/10-通信层语义级拓展详细设计.md",  # M0 历史里程碑
    "docs/13-低空无人机场景概要设计.md",    # D4 记录了 v2→v3 的决策
    "docs/17-前后端评审汇总与统一意见-2026-12-01.md",  # 评审时的旧基线分析
}
SKIP_DIRS = {"assets", "__pycache__", ".git", "archive"}
MASTER = DOCS / "01-总体设计.md"
PART2 = "## 第二部分 车联网场景"
PART3 = "## 第三部分 无人机场景"
SYMMETRIC = [
    "### 1 场景定位与需求", "### 2 世界与领域模型", "### 3 感知与通信",
    "### 5 攻击与防御", "### 6 数据契约扩展", "### 7 Web 与追踪",
    "### 8 配置、性能与验收", "### 9 实现与测试",
]
SKIP_INDEX_COVERAGE = {"review", "archive"}


def rel(p: Path) -> str:
    return str(p.relative_to(ROOT))


def is_historical(text: str) -> bool:
    head = "\n".join(text.splitlines()[:10])
    return any(k in head for k in ("状态：历史", "状态：评审存档", "状态：评估存档"))


def check_links(p: Path, text: str) -> list[str]:
    errs = []
    for m in LINK_RE.finditer(text):
        raw = m.group(1).strip()
        target = raw.strip("<>").split("#", 1)[0].split("?", 1)[0]
        if not target or target.startswith(("http://", "https://", "mailto:", "#")):
            continue
        if not (p.parent / target).exists():
            errs.append(f"{rel(p)}: 链接不存在 -> {raw}")
    return errs


def check_line_links(p: Path, text: str) -> list[str]:
    errs = []
    for m in LINK_RE.finditer(text):
        target = m.group(1)
        if LINE_LINK_RE.search(target):
            errs.append(f"{rel(p)}: 行号链接应使用 #L -> {target}")
    return errs


def check_status(p: Path, text: str) -> list[str]:
    head = "\n".join(text.splitlines()[:8])
    if not STATUS_RE.search(head):
        return [f"{rel(p)}: 前 8 行缺少 `> 状态：...` 状态头"]
    return []


def check_stale(p: Path, text: str) -> list[str]:
    if p == INDEX or is_historical(text) or rel(p) in STALE_ALLOW_FILES:
        return []
    errs = []
    for i, line in enumerate(text.splitlines(), 1):
        if "docs-check:allow" in line:
            continue
        for token, why in STALE.items():
            if token in line:
                errs.append(f"{rel(p)}:{i}: 陈旧内容 `{token}`（{why}）")
    return errs


def index_text() -> str:
    return INDEX.read_text(encoding="utf-8") if INDEX.exists() else ""


def covered(p: Path, idx: str) -> bool:
    """docs/README 直接引用，或同目录 README 引用（子索引）。"""
    name = p.name
    if name in idx:
        return True
    local = p.parent / "README.md"
    if local.exists() and local != p:
        try:
            return name in local.read_text(encoding="utf-8")
        except OSError:
            return False
    return False



def check_master(p: Path, text: str) -> list[str]:
    """总体设计结构：三部分 + 两场景 9 节模板对称。"""
    if p != MASTER:
        if p == INDEX:
            return []
        if "> 状态：总体设计" in text:
            return [f"{rel(p)}: 只能有一个总体设计，现行总体设计应为 {rel(MASTER)}"]
        return []
    errs = []
    if "> 状态：总体设计" not in text:
        errs.append(f"{rel(p)}: 状态必须是“总体设计”")
    for part in (PART2, PART3):
        if part not in text:
            errs.append(f"{rel(p)}: 缺少 {part}")
    for h in SYMMETRIC:
        if text.count(h) < 2:
            errs.append(f"{rel(p)}: 第二/三部分应各有一个 `{h}`")
    if text.count("### 4 ") < 2:
        errs.append(f"{rel(p)}: 第二/三部分应各有一个第 4 节")
    return errs



def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true", help="JSON 输出")
    args = ap.parse_args()

    errors: list[str] = []
    warnings: list[str] = []
    idx = index_text()
    docs = [
        p for p in sorted(DOCS.rglob("*.md"))
        if not any(part in SKIP_DIRS for part in p.parts)
    ]
    for p in docs:
        try:
            text = p.read_text(encoding="utf-8")
        except OSError as exc:
            errors.append(f"{rel(p)}: 读取失败 {exc}")
            continue
        errors += check_links(p, text)
        errors += check_line_links(p, text)
        errors += check_status(p, text)
        errors += check_stale(p, text)
        errors += check_master(p, text)
        if p.stat().st_size > 40 * 1024 or len(text.splitlines()) > 800:
            warnings.append(
                f"{rel(p)}: 体量较大（{len(text.splitlines())} 行 / "
                f"{p.stat().st_size // 1024} KiB），考虑拆分")
        parts = set(p.relative_to(DOCS).parts)
        if (p != INDEX and "README.md" not in p.name
                and not (parts & SKIP_INDEX_COVERAGE)
                and "attacks" not in parts
                and not covered(p, idx)):
            errors.append(f"{rel(p)}: 未被 docs/README.md 索引")

    # 根 README 的文档链接也检查
    root_readme = ROOT / "README.md"
    if root_readme.exists():
        errors += check_links(root_readme, root_readme.read_text(encoding="utf-8"))

    result = {"docs": len(docs), "errors": errors, "warnings": warnings}
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        for e in errors:
            print(f"ERROR {e}")
        for w in warnings:
            print(f"WARN  {w}")
        print(f"checked {len(docs)} docs: {len(errors)} errors, {len(warnings)} warnings")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
