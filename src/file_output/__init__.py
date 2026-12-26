# -*- coding: utf-8 -*-
"""file_output —— 全软件唯一文件写出与导出调度模块（四大模块之一）。

规则（任务书 4.12.5）：
- 所有写出磁盘的操作（图像 PNG/JPG/BMP/TIFF、矢量图 SVG/PDF、表格 CSV/TXT、
  输入文件 .inp、分子结构 .xyz、格点 .cube、JSON）必须经由本模块调度。
- 本模块不依赖 modules/、parsing/、display/、app/，仅依赖 core/、vendor/ 与 Qt/numpy。
- 100% 保障中文路径安全（UTF-8 编码、自动建目录、可选自动递增避免误覆盖）。
"""
from __future__ import annotations

import csv
import io
import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.file_guard import Target, path_key, publish
from core.i18n import tr

IMAGE_FORMATS = ("png", "jpg", "jpeg", "bmp", "tif", "tiff")
VECTOR_FORMATS = ("svg", "pdf")
TABLE_FORMATS = ("csv", "txt")

# 兼容语音/别名输入（如 "tmp" -> "bmp"）
_FMT_ALIASES = {
    "jpeg": "jpg",
    "tif": "tiff",
    "tmp": "bmp",
}


@dataclass
class OutputRequest:
    """统一文件输出请求。"""
    kind: str                       # image | vector | table | inp | xyz | cube | json | text
    path: str | Path
    payload: Any
    fmt: str = ""
    options: dict[str, Any] = field(default_factory=dict)
    overwrite: bool = False
    auto_increment: bool = False
    target: Target | None = None


@dataclass
class OutputResult:
    """统一文件输出回执。"""
    ok: bool
    path: str
    bytes_written: int = 0
    fmt: str = ""
    message: str = ""

    def require_success(self):
        if not self.ok:
            raise OSError(self.message)
        return self


def normalize_format(fmt: str, path: str | Path = "") -> str:
    """规范化格式名，缺省时从路径扩展名推断。"""
    raw = (fmt or "").strip().lower().lstrip(".")
    if not raw and path:
        raw = Path(path).suffix.lower().lstrip(".")
    return _FMT_ALIASES.get(raw, raw)


def resolve_output_path(path: str | Path, *, overwrite: bool = False,
                        auto_increment: bool = False) -> Path:
    """解析目标输出路径，自动创建父目录；按需自动递增后缀（foo_2.ext）避免覆写。"""
    p = Path(path)
    if p.parent and str(p.parent) not in ("", "."):
        p.parent.mkdir(parents=True, exist_ok=True)
    if not overwrite and os.path.lexists(p):
        if not auto_increment:
            raise FileExistsError(tr("文件已存在。\n{path}", path=p))
        from core.file_guard import numbered
        for n in range(2, 100001):
            candidate = numbered(p, n)
            if not os.path.lexists(candidate):
                return candidate
        raise FileExistsError(tr("无法找到可用的文件名。"))
    return p


def _write_text(path: Path, text: str, encoding: str = "utf-8") -> int:
    size = 0
    with path.open("wb") as fh:
        for chunk in ((text,) if isinstance(text, str) else text):
            size += fh.write(chunk.encode(encoding))
    return size


def _export_image_impl(dest: Path, payload: Any, fmt: str,
                       options: dict[str, Any]) -> OutputResult:
    fmt = normalize_format(fmt, dest) or "png"
    if fmt not in ("png", "jpg", "bmp", "tiff"):
        return OutputResult(False, str(dest), 0, fmt, f"不支持的图像格式：{fmt}")

    from PySide6.QtGui import QImage, QPixmap
    from PySide6.QtWidgets import QWidget

    img: QImage | None = None
    if isinstance(payload, QImage):
        img = payload
    elif isinstance(payload, QPixmap):
        img = payload.toImage()
    elif isinstance(payload, QWidget):
        scale = float(options.get("scale", 1.0))
        if hasattr(payload, "grabFramebuffer"):
            try:
                fb = payload.grabFramebuffer()
                if fb is not None and not fb.isNull():
                    img = fb
            except Exception:  # noqa: BLE001
                img = None
        if img is None or img.isNull():
            if scale > 1.0 and hasattr(payload, "render"):
                from PySide6.QtCore import QPoint
                from PySide6.QtGui import QPainter
                w = max(1, int(round(payload.width() * scale)))
                h = max(1, int(round(payload.height() * scale)))
                img = QImage(w, h, QImage.Format_ARGB32)
                img.fill(0xFFFFFFFF)
                p = QPainter(img)
                p.scale(scale, scale)
                payload.render(p, QPoint(0, 0))
                p.end()
            else:
                img = payload.grab().toImage()
    else:
        # 尝试 numpy RGBA/RGB 数组
        try:
            import numpy as np
            arr = np.asarray(payload)
            if arr.ndim == 3 and arr.shape[2] in (3, 4):
                arr = np.ascontiguousarray(arr.astype(np.uint8))
                h, w, ch = arr.shape
                qfmt = QImage.Format_RGBA8888 if ch == 4 else QImage.Format_RGB888
                img = QImage(arr.data, w, h, w * ch, qfmt).copy()
        except Exception:  # noqa: BLE001
            img = None

    if img is None or img.isNull():
        return OutputResult(False, str(dest), 0, fmt, "图像渲染结果为空")

    if fmt in ("jpg", "bmp") and img.hasAlphaChannel():
        # JPG/BMP 无透明通道，白底合成避免黑底
        from PySide6.QtGui import QColor, QPainter
        flat = QImage(img.size(), QImage.Format_RGB32)
        flat.fill(QColor("#FFFFFF"))
        p = QPainter(flat)
        p.drawImage(0, 0, img)
        p.end()
        img = flat

    dpi = int(options.get("dpi", 300))
    if dpi > 0:
        dpm = int(round(dpi / 0.0254))
        img.setDotsPerMeterX(dpm)
        img.setDotsPerMeterY(dpm)

    qt_fmt = {"png": "PNG", "jpg": "JPEG", "bmp": "BMP", "tiff": "TIFF"}[fmt]
    default_q = 95 if fmt == "jpg" else (65 if fmt == "png" else -1)
    quality = int(options.get("quality", default_q))
    ok = img.save(str(dest), qt_fmt, quality)
    if not ok or not dest.exists():
        return OutputResult(False, str(dest), 0, fmt, f"Qt 写出图像失败：{dest}")
    return OutputResult(True, str(dest), dest.stat().st_size, fmt, "导出图像成功")


def _export_vector_impl(dest: Path, payload: Any, fmt: str,
                        options: dict[str, Any]) -> OutputResult:
    fmt = normalize_format(fmt, dest) or "pdf"
    if fmt not in ("svg", "pdf"):
        return OutputResult(False, str(dest), 0, fmt, f"不支持的矢量格式：{fmt}")

    # 1. 字符串 SVG 直接落盘
    if isinstance(payload, str) and fmt == "svg":
        n = _write_text(dest, payload)
        return OutputResult(True, str(dest), n, "svg", "导出 SVG 成功")

    # 2. 3D 分子矢量场景字典（走 vendor.orcaview.svg_export，真正矢量 SVG / PDF）
    if isinstance(payload, dict) and "symbols" in payload and "coords" in payload:
        from vendor.orcaview.svg_export import export_pdf as _v_pdf, export_svg as _v_svg
        symbols = payload["symbols"]
        coords = payload["coords"]
        camera = payload.get("camera")
        bonds = payload.get("bonds") or []
        appearance = payload.get("appearance") or {}
        bond_orders = payload.get("bond_orders")
        if bond_orders is None:
            bond_orders = payload.get("orders")
        if camera is None:
            return OutputResult(False, str(dest), 0, fmt, "缺少三维相机对象，无法执行 3D 矢量投影")
        if fmt == "svg":
            _v_svg(symbols, coords, camera, bonds, appearance, str(dest),
                   bond_orders=bond_orders)
        else:
            _v_pdf(symbols, coords, camera, bonds, appearance, str(dest),
                   bond_orders=bond_orders)
        size = dest.stat().st_size if dest.exists() else 0
        return OutputResult(size > 0, str(dest), size, fmt, f"导出 3D {fmt.upper()} 矢量图成功")

    # 3. Qt QWidget（如光谱图/科学绘图控件）→ 真矢量 PDF 或 SVG
    from PySide6.QtCore import QMarginsF, QPoint, QRectF, QSizeF
    from PySide6.QtGui import QPageLayout, QPageSize, QPainter, QPdfWriter
    from PySide6.QtWidgets import QWidget

    if isinstance(payload, QWidget):
        w = max(100, int(options.get("width", payload.width() or 900)))
        h = max(100, int(options.get("height", payload.height() or 540)))
        if fmt == "pdf":
            writer = QPdfWriter(str(dest))
            dpi = int(options.get("dpi", 300))
            writer.setResolution(dpi)
            # 1 pt = 1/72 inch, 按像素 96 DPI 换算毫米保证页面尺寸与画面一致
            mm_w = max(40.0, w * 25.4 / 96.0)
            mm_h = max(30.0, h * 25.4 / 96.0)
            writer.setPageLayout(QPageLayout(
                QPageSize(QSizeF(mm_w, mm_h), QPageSize.Millimeter),
                QPageLayout.Portrait, QMarginsF(0, 0, 0, 0),
            ))
            painter = QPainter(writer)
            try:
                if hasattr(payload, "render_to_painter"):
                    sx = writer.width() / float(w)
                    sy = writer.height() / float(h)
                    painter.scale(sx, sy)
                    payload.render_to_painter(painter, QRectF(0, 0, w, h))
                else:
                    sx = writer.width() / float(max(1, payload.width()))
                    sy = writer.height() / float(max(1, payload.height()))
                    painter.scale(sx, sy)
                    payload.render(painter, QPoint(0, 0))
            finally:
                painter.end()
            size = dest.stat().st_size if dest.exists() else 0
            return OutputResult(size > 0, str(dest), size, "pdf", "导出矢量 PDF 成功")

        # SVG 兜底：若 QtSvg 可用则用 QSvgGenerator，否则写出带内联 PNG 的 SVG
        try:
            from PySide6.QtSvg import QSvgGenerator
            gen = QSvgGenerator()
            gen.setFileName(str(dest))
            gen.setSize(payload.size())
            gen.setViewBox(payload.rect())
            painter = QPainter(gen)
            try:
                if hasattr(payload, "render_to_painter"):
                    payload.render_to_painter(painter, QRectF(payload.rect()))
                else:
                    payload.render(painter, QPoint(0, 0))
            finally:
                painter.end()
            size = dest.stat().st_size if dest.exists() else 0
            return OutputResult(size > 0, str(dest), size, "svg", "导出矢量 SVG 成功")
        except ImportError:
            import base64
            from PySide6.QtCore import QBuffer, QIODevice
            img = payload.grab().toImage()
            buf = QBuffer()
            buf.open(QIODevice.WriteOnly)
            img.save(buf, "PNG")
            b64 = base64.b64encode(bytes(buf.data())).decode("ascii")
            svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}">'
                   f'<image href="data:image/png;base64,{b64}" width="{w}" height="{h}"/>'
                   f'</svg>\n')
            n = _write_text(dest, svg)
            return OutputResult(True, str(dest), n, "svg", "导出 SVG 成功")

    return OutputResult(False, str(dest), 0, fmt, "不支持的矢量导出载荷类型")


def _export_table_impl(dest: Path, payload: Any, fmt: str,
                       options: dict[str, Any]) -> OutputResult:
    fmt = normalize_format(fmt, dest) or "csv"
    headers = payload.get("headers") or [] if isinstance(payload, dict) else []
    rows = payload.get("rows") or [] if isinstance(payload, dict) else list(payload)
    comments = options.get("comments") or (payload.get("comments") if isinstance(payload, dict) else None)
    delim = options.get("delimiter") or ("\t" if fmt == "txt" else ",")
    buf = io.StringIO()
    if comments:
        for line in comments:
            buf.write(f"# {line}\n")
    writer = csv.writer(buf, delimiter=delim, lineterminator="\n")
    if headers:
        writer.writerow(headers)
    for row in rows:
        writer.writerow(row)
    enc = "utf-8-sig" if (fmt == "csv" and options.get("excel_bom", True)) else "utf-8"
    n = _write_text(dest, buf.getvalue(), encoding=enc)
    return OutputResult(True, str(dest), n, fmt, f"导出 {fmt.upper()} 数据成功")


def _export_xyz_impl(dest: Path, payload: Any) -> OutputResult:
    lines: list[str] = []
    if isinstance(payload, str):
        n = _write_text(dest, payload)
        return OutputResult(True, str(dest), n, "xyz", "导出 XYZ 成功")

    frames = payload.get("frames") if isinstance(payload, dict) else None
    if frames:
        for fr in frames:
            atoms = fr.get("atoms") or []
            comment = str(fr.get("comment") or "")
            lines.append(str(len(atoms)))
            lines.append(comment)
            for a in atoms:
                lines.append(f"{a['symbol']:<3s} {float(a['x']):14.8f} "
                             f"{float(a['y']):14.8f} {float(a['z']):14.8f}")
    elif isinstance(payload, dict):
        symbols = payload.get("symbols")
        if symbols is None:
            symbols = []
        coords = payload.get("coords")
        if coords is None:
            coords = []
        comment = str(payload.get("comment") or "")
        lines.append(str(len(symbols)))
        lines.append(comment)
        for s, xyz in zip(symbols, coords):
            lines.append(f"{s:<3s} {float(xyz[0]):14.8f} "
                         f"{float(xyz[1]):14.8f} {float(xyz[2]):14.8f}")
    else:
        return OutputResult(False, str(dest), 0, "xyz", "XYZ 数据格式无效")

    n = _write_text(dest, "\n".join(lines) + "\n")
    return OutputResult(True, str(dest), n, "xyz", "导出 XYZ 成功")


def _stage(req: OutputRequest, dest: Path, fmt: str) -> OutputResult:
    kind = req.kind.strip().lower()
    if kind == "image":
        return _export_image_impl(dest, req.payload, fmt, req.options)
    if kind == "vector":
        return _export_vector_impl(dest, req.payload, fmt, req.options)
    if kind == "table":
        return _export_table_impl(dest, req.payload, fmt, req.options)
    if kind == "inp":
        n = _write_text(dest, str(req.payload))
        return OutputResult(True, str(dest), n, "inp", "写出 ORCA 输入文件成功")
    if kind == "xyz":
        return _export_xyz_impl(dest, req.payload)
    if kind == "cube":
        n = _write_text(dest, req.payload, encoding="ascii")
        return OutputResult(True, str(dest), n, "cube", "写出 Gaussian .cube 成功")
    if kind == "json":
        indent = req.options.get("indent", 2)
        text = json.dumps(req.payload, ensure_ascii=False, indent=indent)
        n = _write_text(dest, text)
        return OutputResult(True, str(dest), n, "json", "写出 JSON 成功")
    if kind == "text":
        n = _write_text(dest, str(req.payload))
        return OutputResult(True, str(dest), n, fmt or "txt", "写出文本成功")
    return OutputResult(False, str(dest), 0, fmt, f"未知输出类型：{kind}")


def dispatch(req: OutputRequest) -> OutputResult:
    """All writers, including Qt image writers, render to a unique sibling first."""
    path = Path(req.path)
    fmt = normalize_format(req.fmt, path)
    staged = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        dest = resolve_output_path(path, overwrite=req.overwrite, auto_increment=req.auto_increment)
        if req.target is not None:
            target = req.target
            if req.kind=="inp" and target.check is not None:
                # No destination bytes are touched while preparing the sibling.
                # publish() performs the full revision and ownership check.
                if path_key(path)!=target.key:
                    from core.file_guard import changed
                    raise changed(path)
            else:
                target.verify(path)
        elif req.overwrite:
            target = Target.capture(path)
        else:
            target = Target(path.absolute(), path_key(path), None)
        if not req.overwrite and target.stamp is not None:
            raise FileExistsError(tr("文件已存在。\n{path}", path=path))
        fd, name = tempfile.mkstemp(prefix=".ov-", suffix=path.suffix, dir=path.parent)
        os.close(fd)
        staged = Path(name)
        result = _stage(req, staged, fmt)
        result.path = str(dest)
        if result.ok:
            published = publish(staged, target, increment=req.auto_increment and not req.overwrite)
            result.path = str(published if published != path.absolute() else path)
        return result
    except PermissionError:
        return OutputResult(False, str(path), 0, fmt, tr("目标文件不可写。请检查权限或另存为新文件。"))
    except Exception as exc:
        return OutputResult(False, str(path), 0, fmt, str(exc))
    finally:
        if staged:
            try:
                staged.unlink(missing_ok=True)
            except OSError:
                pass


# ---------------------------------------------------------------- 便捷函数

def export_image(path: str | Path, image_or_widget: Any, *, fmt: str = "",
                 scale: float = 1.0, quality: int | None = None,
                 dpi: int = 300,
                 overwrite: bool = False, auto_increment: bool = False, target: Target | None = None) -> OutputResult:
    opts: dict[str, Any] = {"scale": scale, "dpi": int(dpi)}
    if quality is not None:
        opts["quality"] = int(quality)
    return dispatch(OutputRequest(
        "image", path, image_or_widget, fmt=fmt,
        options=opts,
        overwrite=overwrite, target=target, auto_increment=auto_increment,
    ))


def export_vector(path: str | Path, source: Any, *, fmt: str = "",
                  width: int | None = None, height: int | None = None,
                  dpi: int = 300, overwrite: bool = False,
                  auto_increment: bool = False, target: Target | None = None) -> OutputResult:
    opts: dict[str, Any] = {"dpi": dpi}
    if width is not None:
        opts["width"] = width
    if height is not None:
        opts["height"] = height
    return dispatch(OutputRequest(
        "vector", path, source, fmt=fmt, options=opts,
        overwrite=overwrite, target=target, auto_increment=auto_increment,
    ))


def export_table(path: str | Path, headers: list[str], rows: list[list[Any]], *,
                 fmt: str = "", delimiter: str | None = None,
                 comments: list[str] | None = None, excel_bom: bool = True,
                 overwrite: bool = True, auto_increment: bool = False, target: Target | None = None) -> OutputResult:
    return dispatch(OutputRequest(
        "table", path, {"headers": headers, "rows": rows}, fmt=fmt,
        options={"delimiter": delimiter, "comments": comments, "excel_bom": excel_bom},
        overwrite=overwrite, target=target, auto_increment=auto_increment,
    ))


def export_inp(path: str | Path, content: str, *,
               overwrite: bool = True, auto_increment: bool = False, target: Target | None = None) -> OutputResult:
    return dispatch(OutputRequest(
        "inp", path, content, fmt="inp",
        overwrite=overwrite, target=target, auto_increment=auto_increment,
    ))


def export_xyz(path: str | Path, symbols: list[str], coords: Any, *,
               comment: str = "", overwrite: bool = True,
               auto_increment: bool = False, target: Target | None = None) -> OutputResult:
    return dispatch(OutputRequest(
        "xyz", path, {"symbols": symbols, "coords": coords, "comment": comment},
        fmt="xyz", overwrite=overwrite, target=target, auto_increment=auto_increment,
    ))


def export_cube(path: str | Path, content: str, *,
                overwrite: bool = True, auto_increment: bool = False, target: Target | None = None) -> OutputResult:
    return dispatch(OutputRequest(
        "cube", path, content, fmt="cube",
        overwrite=overwrite, target=target, auto_increment=auto_increment,
    ))


def export_json(path: str | Path, data: Any, *, indent: int | None = 2,
                overwrite: bool = True, auto_increment: bool = False,
                target: Target | None = None) -> OutputResult:
    return dispatch(OutputRequest(
        "json", path, data, fmt="json", options={"indent": indent},
        overwrite=overwrite, target=target, auto_increment=auto_increment,
    ))


def export_text(path: str | Path, text: str, *,
                overwrite: bool = True, auto_increment: bool = False, target: Target | None = None) -> OutputResult:
    return dispatch(OutputRequest(
        "text", path, text, fmt="txt",
        overwrite=overwrite, target=target, auto_increment=auto_increment,
    ))
