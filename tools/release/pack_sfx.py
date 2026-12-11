#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ORCA View 双模发布打包器：
1. 生成单 EXE 自解压就地释放版（OVSFX001 + 分块原生 Windows LZMS 压缩 + SHA-256 校验）；
2. 生成标准便携免安装压缩包版（ZIP，含 ORCA-View.exe + _internal/）。
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import ctypes
import hashlib
import os
from pathlib import Path
import struct
import sys
import time
import zipfile

TRAILER_MAGIC = b"OVSFX001"
ARCHIVE_MAGIC = b"OVAR0001"
ALG_XPRESS_HUFF = 4
ALG_LZMS = 5
MAX_CHUNK_BYTES = 64 * 1024 * 1024
MAX_ARCHIVE_FILES = 100000
DEFAULT_CHUNK_BYTES = 16 * 1024 * 1024  # 16 MiB raw per chunk (parallel LZMS + low extraction RAM)

_RESERVED_DOS = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
    "COM¹", "COM²", "COM³",
    "LPT¹", "LPT²", "LPT³",
}


def validate_archive_relpath(rel_posix: str) -> str:
    """校验归档内相对路径（与 C++ 启动器 sanitize_rel_path 规则严格对称）。"""
    if not rel_posix or len(rel_posix.encode("utf-8")) > 1024:
        raise ValueError(f"Invalid archive path length: {rel_posix!r}")
    if any(ord(c) < 0x20 or c in ':*?"<>|' for c in rel_posix):
        raise ValueError(f"Illegal character in archive path: {rel_posix!r}")
    if rel_posix.startswith(("/", "\\")) or rel_posix.endswith(("/", "\\")):
        raise ValueError(f"Absolute or trailing-slash archive path: {rel_posix!r}")
    parts = rel_posix.replace("\\", "/").split("/")
    for seg in parts:
        if not seg or seg in (".", "..") or seg.endswith((".", " ")):
            raise ValueError(f"Unsafe path segment {seg!r} in {rel_posix!r}")
        base = seg.split(".", 1)[0].upper()
        if base in _RESERVED_DOS:
            raise ValueError(f"Reserved Windows device name in {rel_posix!r}")
    return "/".join(parts)


def _compress_chunk_win32(raw: bytes, alg_id: int) -> bytes:
    """使用系统自带 cabinet.dll（Compress API）压缩单个数据块。"""
    if not raw:
        raise ValueError("Cannot compress empty chunk")
    cab = ctypes.WinDLL("cabinet.dll")
    h_comp = ctypes.c_void_p()
    if not cab.CreateCompressor(ctypes.c_uint32(alg_id), None, ctypes.byref(h_comp)):
        raise OSError(f"CreateCompressor(alg={alg_id}) failed: winerr={ctypes.GetLastError()}")
    try:
        out_sz = ctypes.c_size_t(0)
        cab.Compress(h_comp, raw, len(raw), None, 0, ctypes.byref(out_sz))
        if out_sz.value == 0:
            raise OSError(f"Compress size probe failed: winerr={ctypes.GetLastError()}")
        out_buf = (ctypes.c_ubyte * out_sz.value)()
        if not cab.Compress(h_comp, raw, len(raw), out_buf, out_sz.value, ctypes.byref(out_sz)):
            raise OSError(f"Compress failed: winerr={ctypes.GetLastError()}")
        return bytes(memoryview(out_buf)[: out_sz.value])
    finally:
        cab.CloseCompressor(h_comp)


def build_raw_archive(
    internal_dir: Path,
    app_exe: Path,
    *,
    entry_name: str = "ORCA-View.exe",
    install_exe: Path | None = None,
) -> tuple[bytes, int, int]:
    """将 `_internal/` 全部文件与内嵌主程序打包为 OVAR0001 原始字节流。

    返回 ``(raw_stream, file_count, total_unpacked_file_bytes)``。
    """
    internal_dir = Path(internal_dir).resolve()
    app_exe = Path(app_exe).resolve()
    if not internal_dir.is_dir():
        raise FileNotFoundError(f"Missing _internal directory: {internal_dir}")
    if not app_exe.is_file():
        raise FileNotFoundError(f"Missing embedded app executable: {app_exe}")

    items: list[tuple[str, Path]] = []
    entry_rel = validate_archive_relpath(entry_name)
    items.append((entry_rel, app_exe))
    skip_names = {entry_rel.lower(), ".ov_sfx_manifest"}
    if install_exe is not None:
        install_exe = Path(install_exe).resolve()
        if not install_exe.is_file():
            raise FileNotFoundError(f"Missing install main executable: {install_exe}")
        items.append((validate_archive_relpath("_install_main.exe"), install_exe))
        skip_names.add("_install_main.exe")

    for p in sorted(internal_dir.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(internal_dir).as_posix()
        if rel.lower() in skip_names:
            continue
        items.append((validate_archive_relpath(rel), p))

    buf = bytearray()
    if len(items) > MAX_ARCHIVE_FILES:
        raise ValueError(f"Archive file count {len(items)} exceeds limit {MAX_ARCHIVE_FILES}")
    buf.extend(struct.pack("<I", len(items)))
    unpacked_bytes = 0
    for rel, path in items:
        data = path.read_bytes()
        rel_b = rel.encode("utf-8")
        buf.extend(struct.pack("<HQ", len(rel_b), len(data)))
        buf.extend(rel_b)
        buf.extend(data)
        unpacked_bytes += len(data)
    return bytes(buf), len(items), unpacked_bytes


def _replace_with_retry(src: Path, dst: Path, retries: int = 8, delay_s: float = 0.12) -> None:
    """Windows 下防病毒实时扫描可能短暂占用刚退出的 EXE，短重试原子替换避免偶发 WinError 5。"""
    for attempt in range(retries):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == retries - 1:
                raise
            time.sleep(delay_s)


def pack_sfx_exe(
    stub_exe: Path,
    internal_dir: Path,
    app_exe: Path,
    out_exe: Path,
    *,
    install_exe: Path | None = None,
    alg_id: int = ALG_LZMS,
    chunk_bytes: int = DEFAULT_CHUNK_BYTES,
    workers: int | None = None,
) -> dict[str, int | str]:
    """将 Win32 启动器 stub 与分块压缩载荷封装为单文件自解压 EXE。"""
    if chunk_bytes <= 0 or chunk_bytes > MAX_CHUNK_BYTES:
        raise ValueError(f"chunk_bytes must be within 1..{MAX_CHUNK_BYTES}, got {chunk_bytes}")
    stub_bytes = Path(stub_exe).read_bytes()
    raw_stream, file_count, unpacked_bytes = build_raw_archive(
        internal_dir, app_exe, install_exe=install_exe
    )

    chunks = [raw_stream[i : i + chunk_bytes] for i in range(0, len(raw_stream), chunk_bytes)]
    if not chunks:
        raise ValueError("Empty archive stream")

    max_workers = workers if workers is not None else max(1, min(len(chunks), (os.cpu_count() or 4)))
    if max_workers == 1 or len(chunks) == 1:
        comp_chunks = [_compress_chunk_win32(c, alg_id) for c in chunks]
    else:
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            comp_chunks = list(pool.map(lambda c: _compress_chunk_win32(c, alg_id), chunks))

    payload = bytearray()
    payload.extend(struct.pack("<8sII", ARCHIVE_MAGIC, len(chunks), alg_id))
    for raw_c, comp_c in zip(chunks, comp_chunks):
        payload.extend(struct.pack("<II", len(raw_c), len(comp_c)))
        payload.extend(comp_c)

    payload_bytes = bytes(payload)
    digest = hashlib.sha256(payload_bytes).digest()
    trailer = struct.pack(
        "<8sQQQ32s",
        TRAILER_MAGIC,
        len(stub_bytes),
        len(payload_bytes),
        unpacked_bytes,
        digest,
    )
    assert len(trailer) == 64

    out_exe = Path(out_exe)
    out_exe.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = out_exe.with_name(f"{out_exe.name}.{os.getpid()}.tmp")
    try:
        with open(tmp_out, "wb") as f:
            f.write(stub_bytes)
            f.write(payload_bytes)
            f.write(trailer)
        _replace_with_retry(tmp_out, out_exe)
    except Exception:
        tmp_out.unlink(missing_ok=True)
        raise

    return {
        "out_exe": str(out_exe),
        "stub_bytes": len(stub_bytes),
        "raw_bytes": unpacked_bytes,
        "payload_bytes": len(payload_bytes),
        "total_bytes": len(stub_bytes) + len(payload_bytes) + len(trailer),
        "file_count": file_count,
        "chunk_count": len(chunks),
        "sha256": digest.hex(),
    }


def pack_portable_zip(
    build_dir: Path,
    out_zip: Path,
    *,
    root_folder: str = "ORCA-View",
    compresslevel: int = 6,
) -> dict[str, int | str]:
    """将免解压目录版（build/ORCA-View.exe + build/_internal/）打包为便携 ZIP 压缩包。"""
    if "/" in root_folder or "\\" in root_folder:
        raise ValueError(f"root_folder must be a single path segment: {root_folder!r}")
    root_clean = validate_archive_relpath(root_folder)

    build_dir = Path(build_dir).resolve()
    exe_file = build_dir / "ORCA-View.exe"
    internal_dir = build_dir / "_internal"
    if not exe_file.is_file() or not internal_dir.is_dir():
        raise FileNotFoundError(f"Expected ORCA-View.exe and _internal/ inside {build_dir}")

    out_zip = Path(out_zip)
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    tmp_zip = out_zip.with_name(f"{out_zip.name}.{os.getpid()}.tmp")

    file_count = 0
    try:
        with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=compresslevel) as zf:
            zf.write(exe_file, validate_archive_relpath(f"{root_clean}/ORCA-View.exe"))
            file_count += 1
            for p in sorted(internal_dir.rglob("*")):
                if not p.is_file():
                    continue
                rel = p.relative_to(build_dir).as_posix()
                zf.write(p, validate_archive_relpath(f"{root_clean}/{rel}"))
                file_count += 1
        _replace_with_retry(tmp_zip, out_zip)
    except Exception:
        tmp_zip.unlink(missing_ok=True)
        raise
    return {
        "out_zip": str(out_zip),
        "zip_bytes": out_zip.stat().st_size,
        "file_count": file_count,
    }


def pack_setup_zip(
    build_dir: Path,
    setup_exe: Path,
    out_zip: Path,
    *,
    root_folder: str = "ORCA-View-Setup",
    compresslevel: int = 6,
) -> dict[str, int | str]:
    """将交互式安装程序包装为带 Setup 入口的 ZIP 压缩包（含 ORCA-View-Setup.exe + _payload/）。"""
    if "/" in root_folder or "\\" in root_folder:
        raise ValueError(f"root_folder must be a single path segment: {root_folder!r}")
    root_clean = validate_archive_relpath(root_folder)

    build_dir = Path(build_dir).resolve()
    setup_exe = Path(setup_exe).resolve()
    exe_file = build_dir / "ORCA-View.exe"
    internal_dir = build_dir / "_internal"
    if not setup_exe.is_file():
        raise FileNotFoundError(f"Missing setup launcher executable: {setup_exe}")
    if not exe_file.is_file() or not internal_dir.is_dir():
        raise FileNotFoundError(f"Expected ORCA-View.exe and _internal/ inside {build_dir}")

    out_zip = Path(out_zip)
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    tmp_zip = out_zip.with_name(f"{out_zip.name}.{os.getpid()}.tmp")

    file_count = 0
    try:
        with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=compresslevel) as zf:
            zf.write(setup_exe, validate_archive_relpath(f"{root_clean}/ORCA-View-Setup.exe"))
            file_count += 1
            for legal in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
                lp = build_dir / legal
                if lp.is_file():
                    zf.write(lp, validate_archive_relpath(f"{root_clean}/{legal}"))
                    file_count += 1
            zf.write(exe_file, validate_archive_relpath(f"{root_clean}/_payload/ORCA-View.exe"))
            file_count += 1
            for p in sorted(internal_dir.rglob("*")):
                if not p.is_file():
                    continue
                rel = p.relative_to(build_dir).as_posix()
                zf.write(p, validate_archive_relpath(f"{root_clean}/_payload/{rel}"))
                file_count += 1
        _replace_with_retry(tmp_zip, out_zip)
    except Exception:
        tmp_zip.unlink(missing_ok=True)
        raise
    return {
        "out_zip": str(out_zip),
        "zip_bytes": out_zip.stat().st_size,
        "file_count": file_count,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Pack ORCA View single-EXE SFX & portable ZIP releases.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_sfx = sub.add_parser("sfx", help="Pack single-EXE self-extracting launcher")
    p_sfx.add_argument("--stub", required=True, type=Path)
    p_sfx.add_argument("--internal", required=True, type=Path)
    p_sfx.add_argument("--app-exe", required=True, type=Path)
    p_sfx.add_argument("--install-exe", default=None, type=Path)
    p_sfx.add_argument("--out", required=True, type=Path)
    p_sfx.add_argument("--alg", choices=("lzms", "xpress"), default="lzms")
    p_sfx.add_argument("--chunk-mb", type=int, default=16)

    p_zip = sub.add_parser("zip", help="Pack portable ZIP archive")
    p_zip.add_argument("--build-dir", required=True, type=Path)
    p_zip.add_argument("--out", required=True, type=Path)
    p_zip.add_argument("--root-folder", default="ORCA-View")

    p_szip = sub.add_parser("setup-zip", help="Pack Setup ZIP archive (ORCA-View-Setup.exe + _payload/)")
    p_szip.add_argument("--build-dir", required=True, type=Path)
    p_szip.add_argument("--setup-exe", required=True, type=Path)
    p_szip.add_argument("--out", required=True, type=Path)
    p_szip.add_argument("--root-folder", default="ORCA-View-Setup")

    args = ap.parse_args(argv)
    if args.cmd == "sfx":
        alg_id = ALG_LZMS if args.alg == "lzms" else ALG_XPRESS_HUFF
        info = pack_sfx_exe(
            args.stub,
            args.internal,
            args.app_exe,
            args.out,
            install_exe=args.install_exe,
            alg_id=alg_id,
            chunk_bytes=max(1, args.chunk_mb) * 1024 * 1024,
        )
        print(
            f"SFX OK: {info['out_exe']}  "
            f"{info['total_bytes'] / 1e6:.2f} MB "
            f"(files={info['file_count']}, chunks={info['chunk_count']}, sha256={info['sha256'][:12]})"
        )
        return 0

    if args.cmd == "zip":
        info = pack_portable_zip(args.build_dir, args.out, root_folder=args.root_folder)
        print(
            f"ZIP OK: {info['out_zip']}  "
            f"{info['zip_bytes'] / 1e6:.2f} MB (files={info['file_count']})"
        )
        return 0

    if args.cmd == "setup-zip":
        info = pack_setup_zip(
            args.build_dir, args.setup_exe, args.out, root_folder=args.root_folder
        )
        print(
            f"SETUP ZIP OK: {info['out_zip']}  "
            f"{info['zip_bytes'] / 1e6:.2f} MB (files={info['file_count']})"
        )
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
