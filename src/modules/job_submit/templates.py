# -*- coding: utf-8 -*-
"""job_submit.templates —— 用户自定义 ORCA 输入文件模板的持久化存取与 .inp 模板导入。

存储位置：``%LOCALAPPDATA%/OrcaView/job_templates.json``（与安装目录隔离，升级不丢失）。
支持两类模板：
- ``structured``：直接保存单任务或多任务（``$new_job``）参数配置，下次应用可继续在界面中自由微调；
- ``raw``：保留用户手动微调后的预览文本或从已有 ``.inp`` 文件导入的完整路由/%块（自动剥离原分子坐标，
  下次应用时自动注入当前分子的实时几何坐标与电荷/多重度）。
"""
from __future__ import annotations

import copy
import datetime
import json
import os
import re
import tempfile
from pathlib import Path

from .builder import build_geometry

_GEOM_BLOCK_RE = re.compile(
    r"(?im)^[ \t]*\*\s*(?:xyz|int|gzmt)\s+([-+]?\d+)\s+(\d+)[^\r\n]*\r?\n.*?^[ \t]*\*[ \t]*$",
    re.MULTILINE | re.DOTALL,
)
_TEMPLATE_GEOM_TOKEN = "# <<< TEMPLATE_GEOMETRY >>>"


def default_templates_path() -> Path:
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    folder = Path(base) / "OrcaView"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "job_templates.json"


def sanitize_jobs_for_template(jobs: list[dict]) -> list[dict]:
    """清洗待保存为模板的任务列表：去除依赖特定分子原子序号的约束/扫描/单原子基组。"""
    cleaned: list[dict] = []
    for idx, job in enumerate(jobs or []):
        cfg = copy.deepcopy(job)
        cfg["constraints"] = []
        cfg["scan"] = None
        # 仅保留元素级混合基组，剔除绑定特定原子序号的条目
        raw_cb = cfg.get("custom_basis") or []
        cfg["custom_basis"] = [e for e in raw_cb if e.get("atom_index") is None]
        if idx == 0:
            cfg["inherit_geometry"] = False
        cleaned.append(cfg)
    return cleaned


def strip_geometry_from_inp(inp_text: str) -> str:
    """将已有 .inp 文本中的分子坐标块替换为模板占位符（保留所有 ! 路由行、% 块与 $new_job）。"""
    text = (inp_text or "").replace("\r\n", "\n").strip()
    if not text:
        return ""
    count = 0

    def _repl(_m: re.Match[str]) -> str:
        nonlocal count
        count += 1
        return _TEMPLATE_GEOM_TOKEN

    out = _GEOM_BLOCK_RE.sub(_repl, text)
    if count == 0:
        out = out.rstrip("\n") + "\n\n" + _TEMPLATE_GEOM_TOKEN
    return out.rstrip("\n") + "\n"


def render_raw_template(raw_template: str, settings: dict, structure: dict) -> str:
    """将 raw 模板中的几何占位符替换为当前分子的实时几何块。"""
    geom_text = "\n".join(build_geometry(settings, structure))
    text = (raw_template or "").replace("\r\n", "\n")
    if _TEMPLATE_GEOM_TOKEN in text:
        return text.replace(_TEMPLATE_GEOM_TOKEN, geom_text).rstrip("\n") + "\n"
    if re.search(r"(?im)^[ \t]*\*\s*(?:xyz|int|gzmt|xyzfile)\b", text):
        return text.rstrip("\n") + "\n"
    pos = text.find("$new_job")
    if pos >= 0:
        return (text[:pos].rstrip("\n") + "\n\n" + geom_text + "\n\n" + text[pos:]).rstrip("\n") + "\n"
    return (text.rstrip("\n") + "\n\n" + geom_text).rstrip("\n") + "\n"


def load_templates(path: Path | None = None) -> list[dict]:
    """读取所有用户自定义输入模板（按名称去重，异常时返回空列表）。"""
    fp = Path(path) if path is not None else default_templates_path()
    if not fp.is_file():
        return []
    try:
        raw = json.loads(fp.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return []
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        kind = str(item.get("kind") or "structured")
        if kind not in ("structured", "raw"):
            kind = "structured"
        out.append({
            "name": name,
            "kind": kind,
            "jobs": list(item.get("jobs") or []),
            "raw_template": str(item.get("raw_template") or ""),
            "updated_at": str(item.get("updated_at") or ""),
        })
    return out


def _save_all(items: list[dict], path: Path | None = None) -> None:
    fp = Path(path) if path is not None else default_templates_path()
    fp.parent.mkdir(parents=True, exist_ok=True)
    tmp = fp.with_name(f"{fp.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, fp)


def save_template(
    name: str,
    *,
    kind: str = "structured",
    jobs: list[dict] | None = None,
    raw_template: str = "",
    path: Path | None = None,
) -> list[dict]:
    """保存或覆盖同名输入模板，返回更新后的全部模板列表。"""
    clean_name = str(name or "").strip()
    if not clean_name:
        raise ValueError("Template name cannot be empty")
    items = load_templates(path)
    entry = {
        "name": clean_name,
        "kind": "raw" if kind == "raw" else "structured",
        "jobs": sanitize_jobs_for_template(jobs or []) if kind != "raw" else [],
        "raw_template": str(raw_template or "") if kind == "raw" else "",
        "updated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
    replaced = False
    for i, it in enumerate(items):
        if it["name"] == clean_name:
            items[i] = entry
            replaced = True
            break
    if not replaced:
        items.insert(0, entry)
    _save_all(items, path)
    return items


def delete_template(name: str, path: Path | None = None) -> list[dict]:
    """删除指定名称的用户模板，返回更新后的模板列表。"""
    clean_name = str(name or "").strip()
    items = [it for it in load_templates(path) if it["name"] != clean_name]
    _save_all(items, path)
    return items
