#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""架构铁律机械检查（任务书 3.3 / 3.4 / 4.12 四大模块并行架构）。

强制检查：
1. 功能模块隔离：`modules/<A>` 绝不 import `modules/<B>`（A != B）或 `app`；
2. 解析模块边界：`parsing/` 绝不 import `modules` / `display` / `file_output` / `app`；
3. 显示模块边界：`display/` 绝不 import `modules` / `parsing` / `app`；
4. 文件输出边界：`file_output/` 绝不 import `modules` / `parsing` / `display` / `app`；
5. 核心底座边界：`core/` 绝不 import 任何业务层或渲染层。

每次提交前必跑；出现任意违规即非零退出。
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = ROOT / "src"  # src-layout：全部源码包位于 <repo>/src/
MIN_SCANNED = 100  # 防假通过：扫描文件数低于此值即视为路径配置错误

_FORBIDDEN_BY_LAYER: dict[str, set[str]] = {
    "core": {"app", "modules", "parsing", "display", "file_output", "vendor"},
    "parsing": {"app", "modules", "display", "file_output", "vendor"},
    "file_output": {"app", "modules", "parsing", "display"},
    "display": {"app", "modules", "parsing"},
}


def _parsing_allowed(own: str, full: str) -> bool:
    if own in {"thermochemistry", "batch_processor"}:
        return True
    return (own in {"structure_viewer", "structure_editor"}
            and full.split(".")[:2] == ["parsing", "structure_formats"])


def _imported_roots(py: Path) -> list[tuple[int, str, str]]:
    """AST 扫描所有 import / from-import，返回 [(行号, 顶层包, 完整目标)]。"""
    text = py.read_text(encoding="utf-8-sig", errors="replace")
    try:
        tree = ast.parse(text, filename=str(py))
    except SyntaxError as exc:
        return [(exc.lineno or 0, "__syntax_error__", str(exc))]
    found: list[tuple[int, str, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                target = alias.name.removeprefix("src.")
                found.append((node.lineno, target.split(".", 1)[0], target))
        elif isinstance(node, ast.ImportFrom):
            package = py.relative_to(SRC_ROOT).parts[:-1]
            base = package[:len(package) - node.level + 1] if node.level else ()
            if node.module:
                base += tuple(node.module.split("."))
            for alias in node.names:
                full = ".".join((*base, alias.name)).removeprefix("src.")
                found.append((node.lineno, full.split(".", 1)[0], full))
    return found


def violations() -> tuple[list[str], int]:
    """返回 (违规消息列表, 扫描文件数)。"""
    msgs: list[str] = []
    scanned = 0

    # 1. 功能模块间绝对 0 import
    mod_dir = SRC_ROOT / "modules"
    if mod_dir.is_dir():
        for py in sorted(mod_dir.rglob("*.py")):
            scanned += 1
            rel = py.relative_to(mod_dir)
            own = rel.parts[0] if rel.parts else ""
            for lineno, root, full in _imported_roots(py):
                if root == "__syntax_error__":
                    msgs.append(f"src/modules/{rel}:{lineno} 语法错误: {full}")
                elif root == "app":
                    msgs.append(f"src/modules/{rel}:{lineno} 禁止反向依赖 app ({full})")
                elif root == "parsing" and not _parsing_allowed(own, full):
                    if (own == "vibration_viewer" and py.name.startswith("test_")
                            and full == "parsing.parse_file"):
                        continue
                    msgs.append(f"src/modules/{rel}:{lineno} -> {full}（超出解析层接口范围）")
                elif root == "modules":
                    parts = full.split(".")
                    if len(parts) >= 2 and parts[1] != own:
                        msgs.append(f"src/modules/{rel}:{lineno} -> modules.{parts[1]}（禁止跨功能模块 import）")

    # 2. 四大顶层层与 core 边界检查
    for layer, forbidden in _FORBIDDEN_BY_LAYER.items():
        ldir = SRC_ROOT / layer
        if not ldir.is_dir():
            continue
        for py in sorted(ldir.rglob("*.py")):
            scanned += 1
            rel = py.relative_to(ROOT)
            is_test = py.name.startswith("test_")
            for lineno, root, full in _imported_roots(py):
                if root == "__syntax_error__":
                    msgs.append(f"{rel}:{lineno} 语法错误: {full}")
                elif root in forbidden:
                    # Parsing regression tests use the grid value type as a fixture.
                    if is_test and layer == "parsing" and full == "vendor.orcaview.grid.Grid":
                        continue
                    msgs.append(f"{rel}:{lineno} -> {full}（违反 {layer}/ 层依赖边界）")

    return msgs, scanned


def main(argv: list[str] | None = None) -> int:
    bad, scanned = violations()
    if scanned < MIN_SCANNED:
        print(f"check_arch: 失败（仅扫描 {scanned} 个文件，低于下限 {MIN_SCANNED}；请确认源码位于 {SRC_ROOT}）", file=sys.stderr)
        return 2
    if bad:
        print("架构铁律违规：", file=sys.stderr)
        for line in bad:
            print(f"  {line}", file=sys.stderr)
        return 1
    print(f"check_arch: OK（扫描 {scanned} 个架构/模块文件，0 处违规，功能模块间 0 跨模块 import）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
