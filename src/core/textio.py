# -*- coding: utf-8 -*-
"""core.textio —— 文本编码的唯一事实来源（探测、解码、按编码检索）。

ORCA 输出常见三种编码：UTF-8（含 BOM）、Windows PowerShell 重定向产生的 UTF-16-LE（含或不含 BOM），
少数环境为 UTF-16-BE 或本地 ANSI 代码页。此前解析、查看、建模、嗅探各自实现探测逻辑且行为不一，
无 BOM 的 UTF-16 会被当成夹着 NUL 的 UTF-8 而静默解析失败；统一由本模块处理。
"""
from __future__ import annotations

from pathlib import Path
import re

# Match a complete execution banner, not a job number quoted by an input echo.
JOB_MARKER_RE = re.compile(
    r"^[ \t]*(?:[$*=-]*|#{3,})[ \t]*(?:ORCA[ \t]+)?JOB NUMBER[ \t]+(\d+)[ \t]*[$*#=-]*[ \t]*\r?$",
    re.MULTILINE,
)

__all__ = ["detect_encoding", "decode_bytes", "read_text", "char_width", "encode_needle",
           "file_contains"]

_PROBE = 4096


def detect_encoding(head: bytes) -> tuple[str, str, str]:
    """根据文件头字节判断编码，返回 (解码编码, 检索编码, 报告名)。

    - 解码编码：用于 ``bytes.decode``（含 BOM 的 UTF-8 用 ``utf-8-sig`` 去掉 BOM）；
    - 检索编码：把检索词 ``str.encode`` 后在原始字节 / mmap 中查找时使用（不含 BOM）；
    - 报告名：写入解析结果 ``encoding`` 字段的规范名称。
    """
    if head[:2] == b"\xff\xfe":
        return "utf-16-le", "utf-16-le", "utf-16"
    if head[:2] == b"\xfe\xff":
        return "utf-16-be", "utf-16-be", "utf-16"
    if head[:3] == b"\xef\xbb\xbf":
        return "utf-8-sig", "utf-8", "utf-8-sig"
    sample = head[:_PROBE]
    if len(sample) >= 4:
        odd_nul = sum(b == 0 for b in sample[1::2])
        even_nul = sum(b == 0 for b in sample[0::2])
        half = max(1, len(sample) // 2)
        if odd_nul >= half // 3 and odd_nul > even_nul:
            return "utf-16-le", "utf-16-le", "utf-16"
        if even_nul >= half // 3 and even_nul > odd_nul:
            return "utf-16-be", "utf-16-be", "utf-16"
    return "utf-8", "utf-8", "utf-8"


def decode_bytes(raw: bytes) -> tuple[str, str]:
    """把整段字节解码为文本，返回 (文本, 报告名)。UTF-8 失败时依次回退 GB18030 与 latin-1。"""
    dec, _search, report = detect_encoding(raw[:_PROBE])
    if dec.startswith("utf-16"):
        body = raw[2:] if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else raw
        if len(body) % 2:
            body = body[:-1]
        return body.decode(dec, errors="replace"), report
    try:
        return raw.decode(dec), report
    except UnicodeDecodeError:
        pass
    for enc in ("gb18030", "latin-1"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8"


def read_text(path: str | Path) -> tuple[str, str]:
    """读取整个文本文件，返回 (文本, 报告名)。"""
    return decode_bytes(Path(path).read_bytes())


def char_width(encoding: str) -> int:
    """每个 ASCII 字符占用的字节数：UTF-16 为 2，其余为 1（用于按字节开窗时换算）。"""
    return 2 if "16" in (encoding or "") else 1


def encode_needle(text: str, encoding: str) -> bytes:
    """把检索词编码为与文件相同的字节序列（BOM 已剥离的编码名）。"""
    enc = {"utf-8-sig": "utf-8", "utf-16": "utf-16-le"}.get(encoding, encoding)
    return text.encode(enc, errors="ignore")


def file_contains(path: str | Path, needles: list[str] | tuple[str, ...], *,
                  max_bytes: int | None = None) -> bool:
    """按文件自身编码检索任一关键词是否出现（不整文件解码，供重新载入预检等轻量场景使用）。"""
    p = Path(path)
    with open(p, "rb") as fh:
        head = fh.read(_PROBE)
        fh.seek(0)
        raw = fh.read(max_bytes) if max_bytes else fh.read()
    _dec, search, _rep = detect_encoding(head)
    return any(encode_needle(n, search) in raw for n in needles)
