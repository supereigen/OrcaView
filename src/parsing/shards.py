# -*- coding: utf-8 -*-
"""parsing.shards —— 规范化磁盘 JSON 归置与按任务类型分片落盘。

设计原则（任务书 4.12.2）：
- 所有解析结果统一归置为主 JSON：`<stem>.orcaview.json`（schema_version = 2）
- 长度不可预估的大段数据按任务类型自动分片为独立 JSON 文件，避免单个 JSON 巨幅膨胀：
  - opt / ts / irc  → `<stem>.opt.json`  （frames / opt_steps / irc_points）
  - mo (.molden)    → `<stem>.mo.json`   （orbitals_meta / molden_path）
  - freq            → `<stem>.freq.json` （normal_modes）
  - md              → `<stem>.md.json`   （md_steps / frames）
- 内存中仍保留直接可用字段以兼容旧调用方，磁盘主 JSON 用 `shards` 索引指向分片文件。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import threading
from typing import Any

from core.settings import cache_dir, source_cache_key
from core.cancellation import parsing_checkpoint

CACHE_REVISION = 15
MOLDEN_REVISION = 2
OPT_FRAME_REVISION = 1


def _write_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Keep the JSON format, but put large rows on separate lines. The stdlib
    # encoder/decoder can hold the GIL for a whole matrix if called on it at once.
    key = {"opt": "frames", "md": "frames", "freq": "normal_modes"}.get(data.get("shard"))
    records = data.get(key) if key else None

    def encode(value):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp_shard")
    try:
        with tmp.open("wb", buffering=512*1024) as stream:
            if records and len(records) >= 32:
                head = {k: v for k, v in data.items() if k != key}
                stream.write(encode(head)[:-1] + b"," + encode(key) + b":[\n")
                for i, item in enumerate(records):
                    if i:
                        stream.write(b",\n")
                    stream.write(encode(item))
                stream.write(b"\n]}")
            else:
                stream.write(encode(data))
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def source_revision(src: Path) -> tuple[int, int, int]:
    st = src.stat()
    return st.st_size, st.st_mtime_ns, st.st_ino


def _read_part(path: Path, doc: dict, name: str) -> dict:
    key = {"opt": "frames", "md": "frames", "freq": "normal_modes"}.get(name)
    with path.open("rb", buffering=512*1024) as stream:
        head = stream.readline()
        if key and head.endswith(b',"' + key.encode("ascii") + b'":[\n'):
            part = json.loads(head + b"]}")
            records = part[key]
            final = False
            for line in stream:
                parsing_checkpoint()
                if final:
                    if line != b"]}" or stream.read(1):
                        raise ValueError("Invalid result array terminator")
                    break
                final = not line.endswith(b",\n")
                records.append(json.loads(line if final else line[:-2]))
            else:
                raise ValueError("Incomplete result array")
            expected = part.get("n_modes" if key == "normal_modes" else "n_frames")
            if expected is not None and len(records) != expected:
                raise ValueError("Incomplete result array")
        else:
            part = json.loads(head + stream.read())
    if not isinstance(part, dict) or part.get("shard") != name:
        raise ValueError("Invalid shard")
    if doc.get("cache_rev") == CACHE_REVISION and part.get("revision") != doc.get("revision"):
        raise ValueError("Stale shard")
    return part


def write_sharded_json(doc: dict, source_path: str | Path, *,
                       output_dir: str | Path | None = None,
                       revision: tuple[int, int, int] | None = None) -> dict[str, str]:
    """把解析结果按任务类型分片写入磁盘 JSON，返回 `shards` 索引字典并记录 `json_path`。"""
    src = Path(source_path)
    out_dir = Path(output_dir) if output_dir else Path(cache_dir(source_cache_key(src)))
    stem = src.stem
    if revision is None and src.is_file():
        revision = source_revision(src)
    if revision is not None and source_revision(src) != revision:
        return {}
    # A late writer can invalidate a newer cache, but can never mix two generations.
    stamp = [source_cache_key(src), *(revision or ())]

    def write_part(name: str, payload: dict) -> None:
        payload["revision"] = stamp
        _write_json_atomic(out_dir / name, payload)


    summary = dict(doc)
    summary.pop("esd_curves", None)  # sidecars can be replaced without touching the OUT
    shards: dict[str, str] = {}

    # 1. opt / TS / IRC 分片（结构优化/过渡态/IRC 轨迹帧可能极长）
    is_opt_like = bool(doc.get("is_opt") or doc.get("is_ts") or doc.get("is_irc"))
    frames = doc.get("frames") or []
    irc_pts = doc.get("irc_points") or []
    is_md = bool(doc.get("is_md") or doc.get("md_steps"))
    if not is_md and (doc.get("opt_curve") or (is_opt_like and (len(frames) > 1 or irc_pts)) or len(frames) > 3):
        opt_file = f"{stem}.opt.json"
        opt_payload = {
            "schema_version": 2,
            "shard": "opt",
            "source_file": doc.get("source_file"),
            "is_opt": bool(doc.get("is_opt")),
            "is_ts": bool(doc.get("is_ts")),
            "is_irc": bool(doc.get("is_irc")),
            "n_frames": len(frames),
            "frames": frames,
            "irc_points": irc_pts,
            "opt_curve": summary.pop("opt_curve", None),
        }
        write_part(opt_file, opt_payload)
        shards["opt"] = opt_file
        summary["frames"] = frames[-1:] if frames else []
        summary["n_frames"] = len(frames)

    # 2. MO 分子轨道分片（大分子轨道数极多）
    orb_meta = doc.get("orbitals_meta") or []
    if doc.get("file_kind") == "molden" or orb_meta:
        mo_file = f"{stem}.mo.json"
        mo_payload = {
            "schema_version": 2,
            "shard": "mo",
            "source_file": doc.get("source_file"),
            "molden_path": doc.get("molden_path") or str(src),
            "n_orbitals": len(orb_meta),
            "orbitals_meta": orb_meta,
        }
        write_part(mo_file, mo_payload)
        shards["mo"] = mo_file
        summary.pop("orbitals_meta", None)

    # 3. 频率简正模式分片（大分子 3N×3N 矩阵很大）
    normal_modes = doc.get("normal_modes") or []
    if normal_modes:
        freq_file = f"{stem}.freq.json"
        freq_payload = {
            "schema_version": 2,
            "shard": "freq",
            "source_file": doc.get("source_file"),
            "n_modes": len(normal_modes),
            "frequencies": doc.get("frequencies") or [],
            "normal_modes": normal_modes,
        }
        write_part(freq_file, freq_payload)
        shards["freq"] = freq_file
        summary["normal_modes"] = []
        summary["n_normal_modes"] = len(normal_modes)

    # 4. 分子动力学 MD 分片
    md_steps = doc.get("md_steps") or []
    if doc.get("is_md") or md_steps:
        md_file = f"{stem}.md.json"
        md_payload = {
            "schema_version": 2,
            "shard": "md",
            "source_file": doc.get("source_file"),
            "n_steps": len(md_steps),
            "md_steps": md_steps,
            "frames": frames,
        }
        write_part(md_file, md_payload)
        shards["md"] = md_file
        summary["frames"] = frames[-1:]
        summary["n_frames"] = len(frames)
        summary["md_steps"] = []
        summary["n_md_steps"] = len(md_steps)

    if doc.get("file_kind") == "molden":
        summary["molden_revision"] = MOLDEN_REVISION
    if doc.get("is_opt") or doc.get("is_ts"):
        summary["opt_frame_revision"] = OPT_FRAME_REVISION
    summary["shards"] = shards
    summary["cache_rev"] = CACHE_REVISION
    summary["revision"] = stamp
    if revision is not None:
        if source_revision(src) != revision:
            return {}
        summary["source_size"], summary["source_mtime_ns"], _ = revision
    main_path = out_dir / f"{stem}.orcaview.json"
    _write_json_atomic(main_path, summary)
    doc["shards"] = shards
    doc["revision"] = stamp
    doc["cache_rev"] = CACHE_REVISION
    doc["json_path"] = str(main_path)
    return shards


def read_cached_sharded_json(
    source_path: str | Path,
    *,
    schema_version: int = 2,
    summary_only: bool = False,
    output_dir: str | Path | None = None,
) -> dict | None:
    """校验源文件 (schema_version, size, mtime_ns) 命中分片缓存时秒级还原完整内存文档（<20 ms）。"""
    src = Path(source_path)
    try:
        if not src.is_file():
            return None
        revision = source_revision(src)
        out_dir = Path(output_dir) if output_dir else Path(cache_dir(source_cache_key(src)))
        main_path = out_dir / f"{src.stem}.orcaview.json"
        if not main_path.is_file():
            return None
        doc = json.loads(main_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None

    if not isinstance(doc, dict):
        return None
    if (
        doc.get("schema_version") != schema_version
        or doc.get("cache_rev") != CACHE_REVISION
        or (doc.get("file_kind") == "molden" and doc.get("molden_revision") != MOLDEN_REVISION)
        or ((doc.get("is_opt") or doc.get("is_ts")) and doc.get("opt_frame_revision") != OPT_FRAME_REVISION)
        or doc.get("revision") != [source_cache_key(src), *revision]
        or doc.get("source_file") != src.name
    ):
        return None

    if doc.get("is_md"):
        from .orca_extras import md_dependencies
        previous=doc.get("md_dependencies",{})
        if not isinstance(previous,dict) or md_dependencies(src,previous)!=previous:
            return None
    shards = {} if summary_only else doc.get("shards") or {}
    if not isinstance(shards, dict):
        return None
    base_dir = main_path.parent
    try:
        if "opt" in shards:
            sp = base_dir / shards["opt"]
            if not sp.is_file():
                return None
            opt_d = _read_part(sp, doc, "opt")
            doc["frames"] = opt_d.get("frames") or []
            doc["opt_curve"] = opt_d.get("opt_curve")
            if "irc_points" in opt_d:
                doc["irc_points"] = opt_d.get("irc_points") or []
        if "mo" in shards:
            sp = base_dir / shards["mo"]
            if not sp.is_file():
                return None
            mo_d = _read_part(sp, doc, "mo")
            doc["orbitals_meta"] = mo_d.get("orbitals_meta") or []
        if "freq" in shards:
            sp = base_dir / shards["freq"]
            if not sp.is_file():
                return None
            fq_d = _read_part(sp, doc, "freq")
            doc["normal_modes"] = fq_d.get("normal_modes") or []
            if fq_d.get("frequencies"):
                doc["frequencies"] = fq_d["frequencies"]
        if "md" in shards:
            sp = base_dir / shards["md"]
            if not sp.is_file():
                return None
            md_d = _read_part(sp, doc, "md")
            doc["md_steps"] = md_d.get("md_steps") or []
            if "opt" not in shards and md_d.get("frames"):
                doc["frames"] = md_d["frames"]
        if source_revision(src) != revision:
            return None
    except (OSError, ValueError, TypeError):
        return None

    doc["source_path"] = str(src)
    doc["source_file"] = src.name
    doc["json_path"] = str(main_path)
    if doc.get("esd"):
        from core.esd import read_companions
        read_companions(doc, src)
    doc["_cache_hit"] = True
    return doc


def load_shard(doc_or_json_path: dict | str | Path, shard_name: str) -> Any:
    """按需懒加载指定分片（opt / mo / freq / md）；内联有数据时直接返回。"""
    if isinstance(doc_or_json_path, (str, Path)):
        main_p = Path(doc_or_json_path)
        doc = json.loads(main_p.read_text(encoding="utf-8"))
        base_dir = main_p.parent
    else:
        doc = doc_or_json_path
        jp = doc.get("json_path")
        base_dir = Path(jp).parent if jp else None

    shards = doc.get("shards") or {}
    rel = shards.get(shard_name)
    if rel and base_dir is not None:
        sp = base_dir / rel
        if sp.is_file():
            try:
                return _read_part(sp, doc, shard_name)
            except (OSError, ValueError, TypeError):
                pass

    # 兜底返回内存内联数据
    if shard_name == "opt":
        return {"frames": doc.get("frames") or [], "irc_points": doc.get("irc_points") or []}
    if shard_name == "freq":
        return {"frequencies": doc.get("frequencies") or [],
                "normal_modes": doc.get("normal_modes") or []}
    if shard_name == "mo":
        return {"orbitals_meta": doc.get("orbitals_meta") or [],
                "molden_path": doc.get("molden_path")}
    if shard_name == "md":
        return {"md_steps": doc.get("md_steps") or [], "frames": doc.get("frames") or []}
    return None
