# -*- coding: utf-8 -*-
"""ORCA View 界面质量棘轮检查：未翻译的界面中文字符串与模块内硬编码颜色。

两项指标按模块统计，并与 ``tools/ui_audit_baseline.json`` 比较：只允许减少、不允许增加，
从而在逐步推进国际化与设计令牌迁移的同时，防止新增代码引入新的裸中文 / 裸色值。

用法：
    python tools/ui_audit.py            # 打印统计并与基线比较（超出基线时退出码 1）
    python tools/ui_audit.py --update   # 用当前统计覆盖基线（只应在指标下降后执行）
"""
from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
BASELINE = Path(__file__).resolve().parent / "ui_audit_baseline.json"
_CJK = re.compile(r"[\u4e00-\u9fff]")
_HEX = re.compile(r"#[0-9A-Fa-f]{6}\b")
# 不计入的调用：已翻译 tr()、日志、异常吞咽记录
_SKIP_CALLS = {"tr", "swallowed", "log_exception", "debug", "info", "warning", "error",
               "exception", "critical", "progress", "_emit_v2_progress"}
# core/ui_tokens.py 是颜色的唯一事实来源；vendor/ 为渲染内核（配色表属于数据）
_COLOR_EXEMPT = ("core/ui_tokens.py", "vendor/")


def _module_key(path: Path) -> str:
    rel = path.relative_to(SRC).as_posix()
    parts = rel.split("/")
    if parts[0] == "modules" and len(parts) > 2:
        return f"modules/{parts[1]}"
    return parts[0]


def _docstring_nodes(tree: ast.AST) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                    and isinstance(body[0].value.value, str):
                ids.add(id(body[0].value))
    return ids


def _call_name(node: ast.Call) -> str:
    f = node.func
    if isinstance(f, ast.Name):
        return f.id
    if isinstance(f, ast.Attribute):
        return f.attr
    return ""


def scan_file(path: Path) -> tuple[int, int]:
    """返回 (未翻译的界面中文字符串数, 硬编码颜色数)。"""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    except (SyntaxError, UnicodeDecodeError):
        return 0, 0
    docs = _docstring_nodes(tree)
    skip: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _call_name(node) in _SKIP_CALLS:
            for sub in ast.walk(node):
                if isinstance(sub, ast.Constant):
                    skip.add(id(sub))
        # 字典键（数据标识）不算界面文本
        if isinstance(node, ast.Dict):
            for k in node.keys:
                if isinstance(k, ast.Constant):
                    skip.add(id(k))
    cjk = hexes = 0
    rel = path.relative_to(SRC).as_posix()
    color_exempt = any(rel.startswith(e) or rel == e for e in _COLOR_EXEMPT)
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if id(node) in docs:
                continue
            if id(node) not in skip and _CJK.search(node.value):
                cjk += 1
            if not color_exempt:
                hexes += len(_HEX.findall(node.value))
    return cjk, hexes


def collect() -> dict[str, dict[str, int]]:
    stats: dict[str, dict[str, int]] = {}
    for path in sorted(SRC.rglob("*.py")):
        if path.name.startswith("test_") or "__pycache__" in path.parts:
            continue
        c, h = scan_file(path)
        key = _module_key(path)
        entry = stats.setdefault(key, {"untranslated_cjk": 0, "hex_colors": 0})
        entry["untranslated_cjk"] += c
        entry["hex_colors"] += h
    return stats


def compare(stats: dict, baseline: dict) -> list[str]:
    problems = []
    for key, cur in stats.items():
        base = baseline.get(key, {"untranslated_cjk": 0, "hex_colors": 0})
        for metric in ("untranslated_cjk", "hex_colors"):
            if cur[metric] > base.get(metric, 0):
                problems.append(f"{key}: {metric} {cur[metric]} > 基线 {base.get(metric, 0)}")
    return problems


def main(argv: list[str]) -> int:
    stats = collect()
    if "--update" in argv:
        BASELINE.write_text(json.dumps(stats, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
                            encoding="utf-8")
        print(f"已更新基线：{BASELINE}")
        return 0
    baseline = json.loads(BASELINE.read_text(encoding="utf-8")) if BASELINE.exists() else {}
    tot_c = sum(v["untranslated_cjk"] for v in stats.values())
    tot_h = sum(v["hex_colors"] for v in stats.values())
    print(f"ui_audit：未翻译界面中文 {tot_c} 处，模块硬编码颜色 {tot_h} 处")
    problems = compare(stats, baseline)
    for p in problems:
        print("  超出基线 —", p)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
