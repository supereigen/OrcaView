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
PORTABLE_README_NAME = "必读-README.txt"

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


def render_portable_readme(version: str = "") -> str:
    """生成便携免安装压缩包根目录的必读说明与完整法律免责声明（CRLF 换行）。"""
    ver_clean = (version or "").strip().lstrip("vV")
    ver_tag = f"v{ver_clean}" if ver_clean else "当前版本"
    setup_name = (
        f"ORCA-View-v{ver_clean}-win64-setup.exe"
        if ver_clean
        else "ORCA-View-v<版本>-win64-setup.exe"
    )
    lines = [
        f"OrcaView {ver_tag} 便携版（免安装）—— 必读说明与免责声明 (README)",
        "=" * 72,
        "",
        "【重要提示：使用本版本即视为您默认同意以下全部协议，并已仔细阅读且完全理解免责声明】",
        "",
        "一、使用前必读：协议默认同意声明",
        "1. 您解压、复制、运行或以任何方式使用本便携版软件，即视为您已仔细阅读、充分理解并默认同意",
        "   本软件的全部开源许可协议（MIT License 与随包附带的 THIRD_PARTY_NOTICES.md 第三方",
        "   开源组件许可条款）以及下文第四节所述的完整法律免责声明。",
        "2. 如您不同意本说明及上述许可/免责条款中的任何内容，请立即停止使用，并彻底删除本压缩包及",
        "   已解压的全部文件。",
        "",
        "二、无安装向导与引导配置声明（便携版与 Setup 安装程序的区别）",
        "1. 本压缩包为纯便携免安装发行版，不包含 Setup 交互式安装向导与首次引导配置流程，因此不会",
        "   自动执行以下原本由 Setup 安装程序完成的配置项目：",
        "   - 不会交互式引导选择系统安装目录，也不会创建桌面快捷方式、开始菜单快捷方式、用户 PATH",
        "     环境变量或 Windows「设置 -> 应用」卸载注册项；",
        "   - 不会在安装阶段自动探测或引导配置本机 Windows ORCA 路径、WSL ORCA 路径、NBO 路径",
        "     以及默认计算核数 / 单核内存参数；",
        "   - 不会自动注册 .out / .inp / .xyz / .molden / .cube / .gbw / .hess / .cif / .mol /",
        "     .sdf 等量子化学与分子结构文件类型的默认双击打开关联。",
        f"2. 如果您需要上述交互式引导安装、环境路径向导配置、快捷方式创建或文件类型关联功能，请前往",
        f"   Release 页面下载并运行单文件安装程序：{setup_name}",
        "   下载地址：https://github.com/supereigen/OrcaView/releases",
        "3. 若继续使用便携版，您可在启动 ORCA-View.exe 后，通过主界面顶栏「设置」自行手动配置",
        "   ORCA / WSL / NBO 路径与默认计算参数。",
        "",
        "三、便携版使用说明",
        "1. 请先将本压缩包完整解压至任意本地非临时文件夹，再进入目录双击 ORCA-View.exe 启动。",
        "   切勿直接在压缩软件预览窗口中双击运行，亦勿将 ORCA-View.exe 单独移出 _internal 所在目录。",
        "2. 系统要求：Windows 10 / 11 x64 与支持 OpenGL 2.1 的显卡。",
        "3. 许可证文件：本目录随附 LICENSE、THIRD_PARTY_NOTICES.md，第三方许可证全文位于 _internal\\licenses\\。",
        "",
        "四、开源软件许可与完整法律免责声明",
        "1. 软件性质与免费开源声明：",
        "   - OrcaView（下称“本软件”）是由 Mengyang Han（@WilliamWhite080808，Tsinghua University）与",
        "     Haozong Guan（@supereigen，Guizhou University）共同发起并维护的完全免费、非商业性质的",
        "     开源桌面软件项目（源码仓库：https://github.com/supereigen/OrcaView）。",
        "   - 本软件依据 MIT 开源许可证（MIT License）向公众开放，允许个人、高校、科研机构及企业在",
        "     遵守 MIT 协议与第三方组件许可条款的前提下自由下载、使用、学习与二次开发，不收取任何",
        "     许可费或订阅费。作者所在院校名称仅作开发者个人身份识别用途，不代表相关院校或单位的",
        "     官方立场或背书。",
        "2. 与 ORCA 官方无任何隶属或合作关系之声明：",
        "   - 本软件系完全独立的第三方开源可视化与辅助分析工具，与 FACCTs GmbH、德国马克斯·普朗克",
        "     煤炭研究所（Max-Planck-Institut für Kohlenforschung, MPI-KOFO）以及 ORCA 官方开发团队",
        "     不存在任何形式的隶属、代理、授权、赞助、联合研发、商业合作或官方背书关系。",
        "   - 本软件中提及的“ORCA”及相关文件格式名称仅用于描述本软件所兼容解析的量子化学输入/输出",
        "     文本格式，其商标、著作权及其他知识产权均归其各自合法权利人所有。",
        "   - 本软件不包含、不捆绑、不内置、亦不以任何形式分发 ORCA 主程序（orca / orca_2mkl /",
        "     orca_plot 等）、动态链接库、基组专有数据或任何受专有许可限制的 ORCA 官方文件。如需调用",
        "     ORCA 进行计算或波函数转换，用户须自行从 ORCA 官方渠道合法注册、下载并严格遵守 ORCA",
        "     最终用户许可协议（EULA）。",
        "3. 科研数据准确性与责任限制（“按现状”提供）：",
        "   - 本软件及所有可视化渲染、分子建模、光谱拟合、轨道/静电势等值面与热力学分析结果均按“现状”",
        "     （AS IS）提供，不附带任何明示或默示担保（包括但不限于适销性、特定用途适用性及无缺陷保证）。",
        "   - 量子化学计算与科研论文发表对数值精度要求极高，用户在使用本软件处理或呈现任何科研数据、",
        "     图表、分子坐标及热力学量前，须自行对照原始输出文件及权威计算程序进行独立复核与验证。",
        "   - 在适用法律允许的最大范围内，无论基于合同、侵权（含过失）或其他法律理论，开发者及项目",
        "     贡献者均不对因使用或无法使用本软件而导致的任何直接、间接、附带、特殊或后果性损失承担责任。",
        "4. 知识产权、本地离线隐私与反馈沟通：",
        "   - 本软件为纯本地离线运行的桌面工具，不会主动收集、上传或向任何第三方传输用户的分子结构、",
        "     计算结果或个人隐私数据。",
        "   - 若任何个人、组织或权利人认为本软件的名称、图标、代码、文档或任何内容涉嫌侵犯著作权、",
        "     商标权或其他合法权益，或存在合规争议，请及时通过下方邮箱或 GitHub Issues 与我们联系并附",
        "     相关说明，我们将在核实后的第一时间予以核实处理。",
        "",
        "联系开发者：",
        "  Mengyang Han (@WilliamWhite080808) — hanmy26@mails.tsinghua.edu.cn",
        "  Haozong Guan (@supereigen)         — ce.hzguan24@gzu.edu.cn",
        "  GitHub Issues                      — https://github.com/supereigen/OrcaView/issues",
        "",
        "Disclaimer (EN):",
        "  By extracting or running this portable build of OrcaView, you agree to the MIT License,",
        "  THIRD_PARTY_NOTICES.md, and all terms stated above. This portable archive omits the",
        f"  guided Setup wizard; download {setup_name} if you need guided installation,",
        "  path configuration, shortcuts, or file associations. OrcaView is an independent open-source",
        "  project and is NOT affiliated with, endorsed by, or sponsored by FACCTs GmbH, the",
        "  Max-Planck-Institut für Kohlenforschung, or the official ORCA development team. It does NOT",
        "  bundle or distribute any ORCA binaries or proprietary files. Provided AS IS; always verify",
        "  all scientific results independently prior to publication.",
        "",
    ]
    return "\r\n".join(lines)


def pack_portable_zip(
    build_dir: Path,
    out_zip: Path,
    *,
    root_folder: str = "ORCA-View",
    compresslevel: int = 6,
    include_readme: bool = False,
    version: str = "",
    readme_name: str = PORTABLE_README_NAME,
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
            if include_readme:
                readme_rel = validate_archive_relpath(f"{root_clean}/{readme_name}")
                readme_bytes = render_portable_readme(version).encode("utf-8-sig")
                zf.writestr(readme_rel, readme_bytes)
                file_count += 1
            for legal in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
                lp = build_dir / legal
                if lp.is_file():
                    zf.write(lp, validate_archive_relpath(f"{root_clean}/{legal}"))
                    file_count += 1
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
    p_zip.add_argument("--version", default="")
    p_zip.add_argument("--with-readme", action="store_true")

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
        info = pack_portable_zip(
            args.build_dir,
            args.out,
            root_folder=args.root_folder,
            include_readme=bool(args.with_readme),
            version=args.version,
        )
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
