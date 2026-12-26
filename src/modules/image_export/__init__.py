# -*- coding: utf-8 -*-
"""modules.image_export —— 分子及表面图片导出模块（全量走 file_output 调度）。"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtWidgets import (
    QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QHBoxLayout, QLabel,
    QMessageBox, QPushButton, QVBoxLayout,
)

import file_output

__version__ = "0.1.0"

MODULE_INFO = {
    "id": "image_export",
    "name": "图片导出",
    "category": "export",
    "version": __version__,
    "right_panel_priority": 95,
}


def export_molecule_view(path: str | Path, target: Any, *, fmt: str = "png",
                         scale: float = 2.0, scene_dict: dict | None = None,
                         auto_increment: bool = False, guard=None) -> file_output.OutputResult:
    """统一导出分子或含表面（ESP/VDW/SAS/SES）的视图为位图或矢量图。"""
    fmt_n = file_output.normalize_format(fmt, path) or "png"
    if fmt_n in ("svg", "pdf"):
        payload = scene_dict if scene_dict is not None else target
        return file_output.export_vector(
            path, payload, fmt=fmt_n, overwrite=not auto_increment,
            auto_increment=auto_increment, target=guard,
        )
    return file_output.export_image(
        path, target, fmt=fmt_n, scale=scale,
        overwrite=not auto_increment, auto_increment=auto_increment, target=guard,
    )


class ImageExportDialog(QDialog):
    """分子与表面出版级图片导出对话框。"""

    def __init__(self, target_widget: Any, *, suggested_dir: str = "",
                 suggested_stem: str = "molecule",
                 scene_dict: dict | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("导出分子 / 表面图像")
        self.resize(380, 190)
        self._target = target_widget
        self._scene_dict = scene_dict
        self._suggested = str(Path(suggested_dir) / suggested_stem) if suggested_dir else suggested_stem
        self.last_result: file_output.OutputResult | None = None

        lay = QVBoxLayout(self)
        r1 = QHBoxLayout()
        r1.addWidget(QLabel("输出格式"))
        self.combo_fmt = QComboBox()
        for label, key in (
            ("PNG 位图（支持透明/高分）", "png"),
            ("PDF 矢量图", "pdf"),
            ("SVG 矢量图", "svg"),
            ("TIFF 无损位图", "tiff"),
            ("BMP 位图", "bmp"),
            ("JPG 位图", "jpg"),
        ):
            self.combo_fmt.addItem(label, key)
        r1.addWidget(self.combo_fmt, 1)
        lay.addLayout(r1)

        r2 = QHBoxLayout()
        r2.addWidget(QLabel("渲染倍率"))
        self.spin_scale = QDoubleSpinBox()
        self.spin_scale.setRange(1.0, 4.0)
        self.spin_scale.setSingleStep(0.5)
        self.spin_scale.setValue(2.0)
        self.spin_scale.setSuffix("×")
        r2.addWidget(self.spin_scale)
        r2.addStretch(1)
        lay.addLayout(r2)

        btns = QHBoxLayout()
        btns.addStretch(1)
        b_cancel = QPushButton("取消")
        b_cancel.clicked.connect(self.reject)
        b_ok = QPushButton("选择路径并导出…")
        b_ok.clicked.connect(self._do_export)
        btns.addWidget(b_cancel)
        btns.addWidget(b_ok)
        lay.addLayout(btns)

    def _do_export(self):
        fmt = str(self.combo_fmt.currentData() or "png")
        from display.save_guard import pick_output
        from core.i18n import tr
        path, guard = pick_output(
            self, tr("导出图像"), f"{self._suggested}.{fmt}",
            f"{fmt.upper()} (*.{fmt});;" + tr("所有文件 (*)"))
        if not path:
            return
        if not path.lower().endswith(f".{fmt}"):
            path += f".{fmt}"
        res = export_molecule_view(
            path, self._target, fmt=fmt, scale=self.spin_scale.value(),
            scene_dict=self._scene_dict, guard=guard,
        )
        self.last_result = res
        if not res.ok:
            QMessageBox.warning(self, tr("导出失败"), res.message)
            return
        self.accept()


def build_dialog(target_widget: Any, parent=None, **kwargs) -> ImageExportDialog:
    return ImageExportDialog(target_widget, parent=parent, **kwargs)
