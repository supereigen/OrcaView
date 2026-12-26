# -*- coding: utf-8 -*-
"""structure_editor.export —— 把 vispy 画布当前帧导出为图片（复用当前画布，不复制渲染器）。"""
from __future__ import annotations

from pathlib import Path


def grab_image(native):
    """从 vispy 画布的 Qt 原生控件抓当前帧为 QImage。

    优先 ``grabFramebuffer()``（拿真实 GL 内容）；离屏/无 GL 环境回退 ``grab()``。
    """
    img = None
    if hasattr(native, "grabFramebuffer"):
        try:
            img = native.grabFramebuffer()
        except Exception:  # noqa: BLE001
            img = None
    # 坑：grabFramebuffer 失败时不抛异常，而是返回空 QImage（isNull=True）——
    # 只判断 None 会漏掉，离屏/部分显卡下导出永远是空图。必须同时兜 isNull。
    if img is None or img.isNull():
        img = native.grab()
    return img


def autoname(candidate: Path, suffix: str = ".png") -> Path:
    """源文件旁自动命名并递增（不弹框）：``job.png`` 被占用 → ``job_2.png``、``job_3.png``…"""
    if not candidate.suffix:
        candidate = Path(str(candidate) + suffix)
    n = 1
    while candidate.exists():
        n += 1
        candidate = candidate.with_name(f"{candidate.stem}_{n}{suffix}")
    return candidate


def export_canvas(native, parent=None, default_name: str = "orca_view.png",
                  dialog: bool = True) -> str | None:
    """抓画布当前帧 → 存 png/jpg/bmp/tiff。

    ``dialog=True``：弹保存对话框选路径/格式；``dialog=False``：**一键导出**
    （任务书 4.10.3）——直接写到 ``default_name`` 指定位置，自动递增不弹框。
    返回路径或 None。
    """
    from display.save_guard import pick_output
    from core.i18n import tr
    guard = None

    img = grab_image(native)
    if img is None or img.isNull():
        return None

    if dialog:
        path, guard = pick_output(
            parent, tr("导出图像"), default_name,
            "PNG (*.png);;JPEG (*.jpg *.jpeg);;BMP (*.bmp);;TIFF (*.tiff *.tif);;" + tr("所有文件 (*)"))
        if not path:
            return None
    else:
        # 一键导出：默认路径自动递增，不弹对话框
        path = str(autoname(Path(default_name)))

    # 根据扩展名兜底补后缀，统一经 file_output 落盘（自动处理透明底与 300 DPI）
    import file_output
    p = Path(path)
    if not p.suffix:
        path += ".png"
        p = Path(path)
    res = file_output.export_image(p, img, overwrite=dialog, auto_increment=not dialog, dpi=300, target=guard)
    return res.path if res.ok else None
