"""本地门禁（stdlib）：Python 编译、JS 语法、schema JSON，可选跑测试。

用法::

    .venv/bin/python scripts/dev_check.py           # 快速静态检查
    .venv/bin/python scripts/dev_check.py --tests   # 追加 pytest

有 ruff 时顺带执行 `ruff check`；没有则跳过（CI 可用 `pip install ruff` 补齐）。
"""
from __future__ import annotations

import compileall
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _python() -> bool:
    ok = True
    for target in (ROOT / "isacsim", ROOT / "scripts", ROOT / "tests"):
        if not compileall.compile_dir(str(target), quiet=1):
            print(f"FAIL: Python 编译失败 {target}")
            ok = False
    return ok


def _javascript() -> bool:
    node = shutil.which("node")
    if not node:
        print("SKIP: 未安装 node，跳过 JS 语法检查")
        return True
    ok = True
    for path in sorted((ROOT / "isacsim/web/static").rglob("*.js")):
        proc = subprocess.run([node, "--check", str(path)], capture_output=True, text=True)
        if proc.returncode != 0:
            print(f"FAIL: {path.relative_to(ROOT)}\n{proc.stderr.strip()}")
            ok = False
    return ok


def _schemas() -> bool:
    ok = True
    for path in sorted((ROOT / "schemas").glob("*.json")):
        try:
            json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            print(f"FAIL: {path.relative_to(ROOT)}: {exc}")
            ok = False
    return ok


def _ruff() -> bool:
    ruff = shutil.which("ruff")
    if not ruff:
        print("SKIP: 未安装 ruff（pip install ruff 后自动启用）")
        return True
    proc = subprocess.run([ruff, "check", str(ROOT / "isacsim")],
                          capture_output=True, text=True)
    if proc.returncode != 0:
        print(proc.stdout.strip() or proc.stderr.strip())
        return False
    return True


def main(argv: list[str]) -> int:
    checks = [("python", _python), ("javascript", _javascript),
              ("schemas", _schemas), ("ruff", _ruff)]
    ok = True
    for name, fn in checks:
        print(f"== {name}")
        ok = fn() and ok
    if "--tests" in argv:
        print("== pytest")
        proc = subprocess.run([sys.executable, "-m", "pytest", "-q"], cwd=ROOT)
        ok = proc.returncode == 0 and ok
    print("\nPASS" if ok else "\nFAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
