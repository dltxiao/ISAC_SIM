#!/usr/bin/env python
"""文档门禁：三库结构、链接、状态、索引与陈旧内容（docs/README.md §6）。"""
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
    "isacsim.record/2": "旧契约版本（当前 record/3）",
    "01-系统架构与数据流": "旧总体设计路径",
    "docs/13-": "旧低空路径",
    "docs/14-": "旧低空路径",
    "docs/10-": "旧通信层路径",
    "docs/trace": "旧 trace 目录",
    "docs/attacks": "旧 attacks 目录",
    "docs/review": "旧 review 目录",
}
STALE_ALLOW_FILES = {
    "docs/评审与历史/通信层评估.md",
    "docs/评审与历史/2026-12-01/决策摘要.md",
    "docs/评审与历史/2026-12-01/16-后端评审.md",
    "docs/评审与历史/2026-12-01/implementation-log/01-wave0-1.md",
    "docs/评审与历史/2026-12-01/implementation-log/02-wave2-backend.md",
    "docs/评审与历史/2026-12-01/implementation-log/03-wave2-frontend.md",
    "docs/评审与历史/2026-12-01/implementation-log/04-wave2-finish.md",
    "docs/专题/通信层详细设计.md",
}
SKIP_DIRS = {"assets", "__pycache__", ".git", "archive"}

DESIGN = DOCS / "总体设计"
SCENARIOS = [DOCS / "车联网场景", DOCS / "无人机场景"]
OVERALL = [
    "01-系统定位与profile.md", "02-运行时生命周期并发.md", "03-分层管线与扩展点.md",
    "04-通信与核心网.md", "05-攻击与防御框架.md", "06-数据契约.md",
    "07-评估指标与预算.md", "08-Web与追踪.md", "09-配置性能与运行.md",
    "10-测试验收与CI.md",
]
SCENARIO_FILES = [
    "01-需求与指标.md", "02-世界与领域模型.md", "03-感知与通信.md",
    "04-网络与平台.md", "05-攻击与防御.md", "06-数据契约扩展.md",
    "07-Web与追踪.md", "08-配置性能与验收.md", "09-实现与测试.md",
]
ATTACKS = {"车联网场景": ("A", 10), "无人机场景": ("U", 6)}


def rel(p: Path) -> str:
    return str(p.relative_to(ROOT))


def is_historical(text: str) -> bool:
    head = "\n".join(text.splitlines()[:10])
    return any(k in head for k in ("状态：历史", "状态：评审存档", "状态：评估存档", "状态：历史归档"))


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
    return [f"{rel(p)}: 行号链接应使用 #L -> {m.group(1)}"
            for m in LINK_RE.finditer(text) if LINE_LINK_RE.search(m.group(1))]


def check_status(p: Path, text: str) -> list[str]:
    head = "\n".join(text.splitlines()[:8])
    return [] if STATUS_RE.search(head) else [f"{rel(p)}: 前 8 行缺少状态头"]


def check_stale(p: Path, text: str) -> list[str]:
    if is_historical(text) or rel(p) in STALE_ALLOW_FILES:
        return []
    errs = []
    for i, line in enumerate(text.splitlines(), 1):
        if "docs-check:allow" in line:
            continue
        for token, why in STALE.items():
            if token in line:
                errs.append(f"{rel(p)}:{i}: 陈旧内容 `{token}`（{why}）")
    return errs


def check_structure() -> list[str]:
    errs = []
    for d in [DESIGN, *SCENARIOS]:
        if not d.is_dir():
            errs.append(f"{rel(d)}: 目录不存在")
        elif not (d / "README.md").exists():
            errs.append(f"{rel(d)}/README.md: 缺少库索引")
    for name in OVERALL:
        if not (DESIGN / name).exists():
            errs.append(f"{rel(DESIGN / name)}: 缺少总体设计文件")
    for d in SCENARIOS:
        for name in SCENARIO_FILES:
            if not (d / name).exists():
                errs.append(f"{rel(d / name)}: 缺少场景设计文件")
    if len(SCENARIOS) == 2:
        a = {p.name for p in SCENARIOS[0].glob("*.md") if p.name != "README.md"}
        b = {p.name for p in SCENARIOS[1].glob("*.md") if p.name != "README.md"}
        if a != b:
            errs.append("车联网/无人机场景文件不对称: " + ", ".join(sorted(a ^ b)))
    for d in SCENARIOS:
        prefix, count = ATTACKS[d.name]
        atk = d / "attacks"
        if not (atk / "README.md").exists():
            errs.append(f"{rel(atk)}/README.md: 缺少攻击索引")
        found = len(list(atk.glob(f"{prefix}*.md")))
        if found != count:
            errs.append(f"{rel(atk)}: 期望 {count} 个 {prefix} 攻击文件，实际 {found}")
    root_docs = [p for p in DOCS.glob("*.md") if p.name != "README.md"]
    if root_docs:
        errs.append("docs/ 根目录不应有活动设计文档: " + ", ".join(p.name for p in root_docs))
    return errs


def check_index(p: Path, text: str) -> list[str]:
    """每个活动文件应出现在同目录 README 或父目录 README。"""
    if p.name == "README.md":
        return []
    for base in (p.parent, p.parent.parent):
        readme = base / "README.md"
        if readme.exists() and p.name in readme.read_text(encoding="utf-8"):
            return []
    return [f"{rel(p)}: 未被目录 README 索引"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    errors = check_structure()
    warnings = []
    docs = [p for p in sorted(DOCS.rglob("*.md"))
            if not any(part in SKIP_DIRS for part in p.parts)]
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
        errors += check_index(p, text)
        if p.stat().st_size > 40 * 1024 or len(text.splitlines()) > 800:
            warnings.append(f"{rel(p)}: 体量较大（{len(text.splitlines())} 行 / "
                            f"{p.stat().st_size // 1024} KiB），考虑拆分")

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
