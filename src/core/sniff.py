# -*- coding: utf-8 -*-
"""core.sniff —— 文件类型识别（core 只做三件事：识别/线程/设置）。

扔进来一个路径，告诉你它是什么。全项目唯一入口。
"""
from __future__ import annotations

import os

# 支持的类型 -> 说明
KIND_STRUCTURE_XYZ = "structure_xyz"  # .xyz 结构文件
KIND_ORCA_OUT = "orca_out"            # ORCA 输出文件（任意版本）
KIND_ORCA_INP = "orca_inp"            # ORCA 输入文件（.inp）
KIND_MOLDEN = "molden"                # .molden 轨道/密度文件
KIND_CUBE = "cube"                    # .cube 密度/ESP 格点文件
KIND_GBW = "gbw"                      # ORCA 波函数二进制（拖入自动 orca_2mkl 转 molden）
KIND_ORCA_HESS = "orca_hess"          # ORCA 解析 Hessian（.hess：频率、简正模式、IR）
KIND_UNKNOWN = "unknown"


def sniff(path: str) -> str:
    """识别文件类型。看内容，不看后缀（后缀只做参考加速）。"""
    if not os.path.isfile(path):
        return KIND_UNKNOWN
    ext = os.path.splitext(path)[1].lower()

    # GBW 是二进制，内容嗅探不适用，按扩展名直接识别
    if ext == ".gbw":
        return KIND_GBW

    # 快速通道：后缀明确的直接读小样
    try:
        with open(path, "rb") as fh:
            head = fh.read(65536)
    except OSError:
        return KIND_UNKNOWN

    # 编码统一由 core.textio 探测（UTF-8 / BOM / 有无 BOM 的 UTF-16）
    from core.textio import detect_encoding
    dec, _search, _rep = detect_encoding(head)
    if not dec.startswith("utf-16") and b"\x00" in head[:4096]:
        # 二进制文件（非 UTF-16）：不强行当文本解析
        return KIND_UNKNOWN
    body = head[2:] if head[:2] in (b"\xff\xfe", b"\xfe\xff") else head
    if dec.startswith("utf-16") and len(body) % 2:
        body = body[:-1]
    text = body.decode(dec, errors="replace")

    # 内容优先识别（完全不依赖扩展名：.log/.dat/.txt/.com/无后缀均可识别）
    # .hess 以 $orca_hessian_file 开头，其 $atoms 行为「元素 质量 x y z」，必须先于裸坐标兜底识别
    if "$orca_hessian_file" in text or (ext == ".hess" and "$hessian" in text):
        return KIND_ORCA_HESS
    # ORCA 输出：需要 ORCA 横幅，或 Program Version 与 ORCA 字样同时出现（避免其他程序日志误判）
    if "* O   R   C   A *" in text or ("Program Version" in text and "ORCA" in text):
        return KIND_ORCA_OUT
    if "[Molden Format]" in text:
        return KIND_MOLDEN
    if ext == ".cube" or _looks_like_cube(text):
        return KIND_CUBE
    if _looks_like_orca_inp(text) or ext == ".inp":
        return KIND_ORCA_INP
    if ext == ".xyz" or _looks_like_xyz(text) or _looks_like_bare_coords(text):
        return KIND_STRUCTURE_XYZ
    return KIND_UNKNOWN


def _looks_like_orca_inp(text: str) -> bool:
    """ORCA 输入文件：含 `* xyz` / `* xyzfile` / `* int` / `* gzmt` 坐标块。"""
    import re
    if re.search(r"^\s*\*\s*(?:xyz|xyzfile|int|gzmt|internal)\b", text, re.I | re.M):
        return True
    return False


def _looks_like_bare_coords(text: str) -> bool:
    """通用纯文本坐标兜底：恰好 4 列的「元素 x y z」行至少 3 行，或全部非空行都是坐标行。

    只要求 1 行时，.hess 的「元素 质量 x y z」、日志里的零散数值行都会被误判为 XYZ，
    静默显示错误结构；收紧为 4 列且行数达标。
    """
    hits = 0
    other = 0
    for raw in text.splitlines()[:400]:
        ln = raw.split("#", 1)[0].strip()
        if not ln:
            continue
        parts = ln.split()
        ok = False
        if len(parts) == 4 and _is_element(parts[0]):
            try:
                for v in parts[1:]:
                    float(v.replace("D", "E").replace("d", "e"))
                ok = True
            except ValueError:
                ok = False
        if ok:
            hits += 1
            if hits >= 3:
                return True
        else:
            other += 1
    return hits >= 1 and other <= 2


def _looks_like_cube(text: str) -> bool:
    """Gaussian cube：第 3 行原子数+原点，第 4-6 行网格维度+步长（整数 + 3 浮点）。"""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(lines) < 6:
        return False
    try:
        p3 = lines[2].split()
        n_atoms = int(p3[0])
        if not 0 < n_atoms < 100000 or len(p3) < 4:
            return False
        float(p3[1])
        for r in (3, 4, 5):
            p = lines[r].split()
            if len(p) < 4:
                return False
            int(p[0])
            float(p[1])
    except ValueError:
        return False
    return True


def _looks_like_xyz(text: str) -> bool:
    """裸 xyz：第一行原子数，第二行注释，之后元素+三坐标。"""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(lines) < 3:
        return False
    try:
        n = int(lines[0])
    except ValueError:
        return False
    if not 0 < n < 100000:
        return False
    parts = lines[2].split()
    if len(parts) < 4 or not _is_element(parts[0]):
        return False
    return True


def _is_element(sym: str) -> bool:
    from core.elements import ELEMENTS
    return sym.capitalize() in ELEMENTS
