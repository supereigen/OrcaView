# -*- coding: utf-8 -*-
"""parsing —— 解析模块统一入口（四大顶层模块之 1）。

职责（任务书 4.12.2）：
- 将拖入或 Ctrl+O 打开的任意合法输入文件归置为规范化磁盘 JSON（schema_version=2）；
- 按任务类型对超长数据（opt/ts/irc、mo、freq、md）自动分片另存；
- 多文件打开时自动识别「低级别 Opt+Freq + 高级别 SP」热力学组合计算；
- 全链路提供 progress(percent, stage) 进度回调。

依赖边界：仅依赖 core/、标准库、numpy；绝不 import modules/、display/、file_output/、app/。
"""
from __future__ import annotations

from core.cancellation import checkpoint

from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from threading import BoundedSemaphore
from typing import Callable

from core import sniff
from .composite import compute_composite, detect_composite_pairs
from .formats import parse_cube_meta, parse_inp, parse_molden_meta, parse_xyz, parse_xyz_frames
from .hess import parse_hess
from .orca_out import SCHEMA_VERSION, parse_orca_out, quick_peek_orca_out
from .shards import source_revision, load_shard, read_cached_sharded_json, write_sharded_json
from .structure_formats import (
    STRUCTURE_2D_EXTS,
    SUPPORTED_STRUCTURE_EXTS,
    parse_structure_file,
    parse_structure_text,
)

__all__ = [
    "SCHEMA_VERSION",
    "parse_file",
    "parse_files",
    "parse_orca_out",
    "quick_peek_orca_out",
    "parse_hess",
    "parse_xyz",
    "parse_xyz_frames",
    "parse_structure_file",
    "parse_structure_text",
    "SUPPORTED_STRUCTURE_EXTS",
    "STRUCTURE_2D_EXTS",
    "parse_inp",
    "parse_molden_meta",
    "parse_cube_meta",
    "load_shard",
    "read_cached_sharded_json",
    "write_sharded_json",
    "detect_composite_pairs",
    "compute_composite",
]


_CACHE_SLOTS = BoundedSemaphore(3)
_CACHE_WRITER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ParsingShardWriter")


def parse_file(path: str | Path, *, output_dir: str | Path | None = None,
               write_json: bool = True,
               async_write: bool = False,
               use_cache: bool = True,
               summary_only: bool = False,
               progress: Callable[[int, str], None] | None = None) -> dict:
    """解析任意合法输入文件并可选归置分片 JSON 到磁盘（命中 mtime/size 缓存时 <20 ms 秒回）。"""
    p = Path(path)
    checkpoint()
    revision = source_revision(p) if write_json else None
    if use_cache:
        cached = read_cached_sharded_json(p, schema_version=SCHEMA_VERSION, output_dir=output_dir, summary_only=summary_only)
        if cached is not None:
            if progress:
                progress(100, "解析完成（缓存命中）")
            return cached

    if progress:
        progress(5, f"识别文件类型：{p.name}")
    kind = sniff.sniff(str(p))

    if kind == sniff.KIND_ORCA_OUT:
        doc = parse_orca_out(p, progress=progress)
    elif kind == sniff.KIND_GAUSSIAN_OUT:
        from .gaussian_output import parse_output
        doc = parse_output(p, progress=progress)
    elif kind == sniff.KIND_FCHK:
        from core.fchk import metadata, read_fchk
        doc = metadata(read_fchk(p,progress=progress))
    elif kind == sniff.KIND_ORCA_HESS:
        if progress:
            progress(40, "解析 ORCA Hessian 文件")
        doc = parse_hess(p)
    elif kind == sniff.KIND_ORCA_INP:
        if progress:
            progress(40, "解析 ORCA 输入文件")
        doc = parse_inp(p)
    elif kind == sniff.KIND_MOLDEN:
        if progress:
            progress(40, "解析 Molden 轨道元数据")
        doc = parse_molden_meta(p)
    elif kind == sniff.KIND_CUBE:
        if progress:
            progress(40, "解析 Gaussian .cube 格点")
        doc = parse_cube_meta(p)
    elif kind == sniff.KIND_STRUCTURE_XYZ:
        if progress:
            progress(40, "解析分子结构 / 轨迹")
        doc = parse_xyz(p)
    elif kind == sniff.KIND_GBW:
        doc = {
            "schema_version": SCHEMA_VERSION,
            "source_path": str(p),
            "source_file": p.name,
            "file_kind": sniff.KIND_GBW,
            "n_atoms": 0,
            "geometry": [],
            "frames": [],
            "task": "gbw",
        }
    else:
        raise ValueError(f"无法识别为合法的量子化学输入/结构文件：{p.name}")

    checkpoint()
    if write_json:
        if async_write and _CACHE_SLOTS.acquire(blocking=False):
            doc_snap = dict(doc)

            def _bg_write():
                try:
                    write_sharded_json(doc_snap, p, output_dir=output_dir, revision=revision)
                except OSError:
                    pass

                finally:
                    _CACHE_SLOTS.release()

            try:
                _CACHE_WRITER.submit(_bg_write)
            except RuntimeError:  # Interpreter shutdown, skip this optional write.
                _CACHE_SLOTS.release()
        elif not async_write:
            if progress:
                progress(90, "归置磁盘 JSON 与任务分片")
            try:
                write_sharded_json(doc, p, output_dir=output_dir, revision=revision)
            except OSError:
                pass  # 只读目录允许退化为纯内存解析

    if progress:
        progress(100, "解析完成")
    return doc


def parse_files(paths: list[str | Path], *, output_dir: str | Path | None = None,
                write_json: bool = True,
                summary_only: bool = False,
                progress: Callable[[int, str], None] | None = None) -> dict:
    """批量解析多个文件并自动识别热力学组合计算配对。"""
    docs: list[dict] = []
    errors: list[dict] = []
    total = max(1, len(paths))
    for idx, p in enumerate(paths):
        checkpoint()
        def _sub_prog(pct: int, stage: str, i: int = idx):
            if progress:
                overall = int(((i + pct / 100.0) / total) * 90)
                progress(overall, f"[{i + 1}/{total}] {stage}")

        try:
            doc = parse_file(p, output_dir=output_dir, write_json=write_json,
                             summary_only=summary_only, progress=_sub_prog)
            if summary_only:
                # Retain only fields used by batch rows and composite matching.
                # Release each trajectory and normal-mode matrix before the next file.
                fields = ("geometry", "source_file", "source_path", "task", "route", "final_energy",
                          "converged", "terminated_normally", "thermochemistry", "charge",
                          "multiplicity", "memory_mb", "frequencies")
                doc = {k: doc[k] for k in fields if k in doc}
            docs.append(doc)
        except Exception as exc:  # noqa: BLE001
            checkpoint()
            errors.append({"path": str(p), "error": str(exc)})

    if progress:
        progress(95, "检测多文件热力学组合计算配对")
    pairs = detect_composite_pairs(docs, single_point_only=True)
    if progress:
        progress(100, "全部文件解析完成")
    return {
        "documents": docs,
        "composite_pairs": pairs,
        "errors": errors,
    }
