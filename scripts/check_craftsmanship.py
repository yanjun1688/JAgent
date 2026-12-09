"""JAgent 项目专属 AST 守卫（整洁度审计 §3.5）。

三条机械规则，沿用归档在 legacy/v8/scripts/check_invariants.py 的先例：
  1. 禁止跨模块 ``getattr(x, "_private")``（所有权白名单除外）；
  2. ``DECLARATION`` / ``_DECLARATION`` 在 ``src/jagent/`` 下只能定义一次；
  3. ``def`` 参数数 > 8 或函数体 > 60 行时告警（审计 §3 原文为「告警」）。

1/2 为硬失败；3 为告警（不阻断门禁）。
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "src" / "jagent"

#: 允许读取私有属性的所有者（自省/测试接缝等有意为之的场景）。
PRIVATE_GETATTR_ALLOWLIST: frozenset[str] = frozenset()

DECLARATION_NAMES: frozenset[str] = frozenset({"DECLARATION", "_DECLARATION"})

MAX_PARAMS = 8
MAX_BODY_LINES = 60


def _py_files() -> list[Path]:
    return sorted(PKG.rglob("*.py"))


def _check_private_getattr(files: list[Path]) -> list[str]:
    problems: list[str] = []
    for path in files:
        rel = path.relative_to(ROOT).as_posix()
        if rel in PRIVATE_GETATTR_ALLOWLIST:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8-sig", errors="replace"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if not isinstance(node.func, ast.Attribute) or node.func.attr != "getattr":
                continue
            if len(node.args) < 2:
                continue
            name = node.args[1]
            if isinstance(name, ast.Constant) and isinstance(name.value, str) and name.value.startswith("_"):
                problems.append(f"{rel}:{node.lineno}: getattr 读取私有属性 {name.value!r}")
    return problems


def _check_declaration_singleton(files: list[Path]) -> list[str]:
    sites: list[str] = []
    for path in files:
        rel = path.relative_to(ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8-sig", errors="replace"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    if isinstance(target, ast.Name) and target.id in DECLARATION_NAMES:
                        sites.append(f"{rel}:{node.lineno}: {target.id}")
    if len(sites) <= 1:
        return []
    return [f"DECLARATION/_DECLARATION 定义了 {len(sites)} 次（只允许一次）: {', '.join(sites)}"]


def _check_size(files: list[Path]) -> list[str]:
    warnings: list[str] = []
    for path in files:
        rel = path.relative_to(ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8-sig", errors="replace"))
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            args = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
            if node.args.vararg:
                args.append(node.args.vararg)
            if node.args.kwarg:
                args.append(node.args.kwarg)
            if len(args) > MAX_PARAMS:
                warnings.append(f"{rel}:{node.lineno}: {node.name} 有 {len(args)} 个参数 (>{MAX_PARAMS})")
            body = node.body
            if not body:
                continue
            lines = body[-1].end_lineno - body[0].lineno + 1
            if lines > MAX_BODY_LINES:
                warnings.append(f"{rel}:{node.lineno}: {node.name} 函数体 {lines} 行 (>{MAX_BODY_LINES})")
    return warnings


def main() -> int:
    files = _py_files()
    errors = [
        *_check_private_getattr(files),
        *_check_declaration_singleton(files),
    ]
    warnings = _check_size(files)
    for line in warnings:
        print(f"WARN  {line}")
    for line in errors:
        print(f"ERROR {line}")
    if errors:
        print(f"AST guard failed: {len(errors)} error(s), {len(warnings)} warning(s)")
        return 1
    print(f"AST guard ok: {len(files)} files, 0 error(s), {len(warnings)} warning(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
