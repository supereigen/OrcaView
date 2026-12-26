# -*- coding: utf-8 -*-
"""分子表面悬浮控制卡片，支持原位表面与外部 .cube 密度。"""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QSignalBlocker, QSize, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QDoubleSpinBox, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QPushButton, QSlider, QVBoxLayout, QWidget,
)

from core import ui_tokens as T, esp
from core.i18n import attach_retranslator, tr
from display.ui_kit import (
    GhostButton, SecondaryButton, SegmentedControl, ToggleSwitch, make_font,
)
from display.viewport3d import SKELETON_PRESETS, ESP_COLORMAPS

__version__ = "0.3.0"

MODULE_INFO = {
    "id": "surface_viewer",
    "name": "分子表面",
    "category": "surface",
    "version": __version__,
    "right_panel_priority": 70,
}

SURFACE_TYPES: tuple[tuple[str, str], ...] = (
    ("none", tr("无表面", _lang="zh_CN")),
    ("esp", tr("静电势表面", _lang="zh_CN")),
    ("vdw", tr("范德华表面", _lang="zh_CN")),
    ("sas", tr("溶剂可及表面", _lang="zh_CN")),
    ("ses", tr("溶剂排除表面", _lang="zh_CN")),
    ("density", tr("电子密度与差分密度", _lang="zh_CN")),
)

SURFACE_QUALITY_TIERS: tuple[tuple[str, str], ...] = (
    ("coarse", tr("流畅", _lang="zh_CN")),
    ("medium", tr("标准", _lang="zh_CN")),
    ("fine", tr("精细", _lang="zh_CN")),
    ("ultra", tr("极细", _lang="zh_CN")),
)

# Material, opacity, show skeleton. The colour map is independent. Style changes never change the field.
SURFACE_STYLES = {
    "scientific": (tr("柔光", _lang="zh_CN"), 100, False),
    "esp_glass": (tr("透视", _lang="zh_CN"), 67, True),
    "esp_spectrum": (tr("亮釉", _lang="zh_CN"), 78, True),
    "raw": (tr("原色", _lang="zh_CN"), 100, False),
    "wireframe": (tr("线框", _lang="zh_CN"), 78, True),
}

ESP_ONLY_STYLES = {
    "esp_clear_rim": (tr("清透轮廓", _lang="zh_CN"), 26, True),
    "esp_deep_glass": (tr("深色玻璃", _lang="zh_CN"), 70, True),
}
SURFACE_STYLES.update(ESP_ONLY_STYLES)

ESP_COLORMAP_OPTIONS = tuple((key, label) for key, (label, _) in ESP_COLORMAPS.items())


def _gradient(lut):
    from PySide6.QtGui import QColor, QLinearGradient
    gradient = QLinearGradient(0, 0, 1, 0)
    gradient.setCoordinateMode(QLinearGradient.ObjectBoundingMode)
    for i in range(33):
        color = lut[round(i * (len(lut)-1) / 32)]
        gradient.setColorAt(i/32, QColor.fromRgbF(*map(float, color)))
    return gradient


def _swatch(lut, size):
    from PySide6.QtGui import QPainter, QPixmap
    image = QPixmap(size*2)
    image.setDevicePixelRatio(2)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(_gradient(lut))
    painter.drawRoundedRect(0, 0, size.width(), size.height(), 3, 3)
    painter.end()
    return image


class _PaletteBar(QPushButton):
    """The preview uses the same linear potential samples as the canvas legend."""

    def set_colors(self, lut):
        self._gradient = _gradient(lut)
        self.update()

    def paintEvent(self, event):
        from PySide6.QtGui import QPainter, QPen, QColor
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(T.ACCENT_RING)) if self.hasFocus() else Qt.NoPen)
        p.setBrush(self._gradient)
        p.drawRoundedRect(self.rect().adjusted(1, 4, -1, -4), 4, 4)
        p.end()


@dataclass
class SurfaceConfig:
    kind: str = "none"
    quality: str = esp.QUALITY
    opacity: float = esp.OPACITY
    probe_radius: float = 1.40
    isovalue: float = esp.ISO
    show_surface: bool = True
    style: str = esp.STYLE
    colormap: str = "bwr"
    show_extrema: bool = False
    skeleton_preset: str = ""


class SurfaceControlWidget(QWidget):
    """分子表面与独立渲染设置。"""

    config_changed = Signal(object)  # SurfaceConfig
    atoms_visibility_changed = Signal(bool)
    open_cube_requested = Signal()
    export_esp_cube_requested = Signal()
    export_image_requested = Signal(bool)  # True = 透明背景

    def __init__(self, parent=None):
        super().__init__(parent)
        self.cfg = SurfaceConfig()
        self._shared_style = (esp.STYLE, round(100 * esp.OPACITY), True, {})
        self._syncing = True
        self.setMinimumWidth(314)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(f"""
            SurfaceControlWidget {{ background-color: transparent; }}
            QPushButton#surfaceTypeButton {{
                background-color: {T.SURFACE};
                color: {T.TEXT};
                border: 1px solid {T.LINE};
                border-radius: 8px;
                padding: 0;
            }}
            QPushButton#surfaceTypeButton:hover {{ background-color: {T.HOVER}; }}
            QPushButton#surfaceTypeButton:checked {{
                background-color: {T.ACCENT_SOFT};
                border: 1.5px solid {T.ACCENT_RING};
                color: {T.ACCENT};
                font-weight: 600;
            }}
        """)
        from PySide6.QtWidgets import QScrollArea
        shell=QHBoxLayout(self)
        shell.setContentsMargins(0,0,0,0)
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        shell.setSpacing(0)
        self.more = QScrollArea(self)
        self.more.setWidgetResizable(True)
        self.more.setFrameShape(QFrame.NoFrame)
        self.more.hide()
        shell.addWidget(self.more)
        shell.addWidget(self.scroll, 1)
        body=QWidget()
        self.scroll.setWidget(body)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(4)
        layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        self.combo_kind = QComboBox(self)
        for key, label in SURFACE_TYPES:
            self.combo_kind.addItem(tr(label), key)
        self.combo_kind.hide()
        self.combo_kind.currentIndexChanged.connect(self._on_combo_kind)

        self.combo_q = QComboBox(self)
        for key, label in SURFACE_QUALITY_TIERS:
            self.combo_q.addItem(tr(label), key)
        self.combo_q.setCurrentIndex(self.combo_q.findData(self.cfg.quality))
        self.combo_q.hide()
        self.combo_q.currentIndexChanged.connect(self._on_combo_q)

        type_grid = QGridLayout()
        type_grid.setSpacing(6)
        type_grid.setColumnStretch(0, 1)
        type_grid.setColumnStretch(1, 1)
        type_grid.setColumnStretch(2, 1)
        type_grid.setColumnStretch(3, 1)
        self._cards: dict[str, QPushButton] = {}
        for index, key in enumerate(("esp", "vdw", "sas", "ses")):
            button = QPushButton(key.upper(), self)
            button.setObjectName("surfaceTypeButton")
            button.setCheckable(True)
            button.setFixedHeight(30)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda checked=False, kind=key: self._on_card_click(kind))
            type_grid.addWidget(button, 0, index)
            self._cards[key] = button
        layout.addLayout(type_grid)
        from .field_controls import FieldControls
        self.fields = FieldControls(self)
        layout.addWidget(self.fields)
        from .render_controls import RenderControls
        self.fields.details = QWidget()
        self.more.setWidget(self.fields.details)
        advanced = QVBoxLayout(self.fields.details)
        advanced.setAlignment(Qt.AlignTop)
        advanced.setSpacing(5)
        advanced.setContentsMargins(6, 0, 6, 8)
        self.lighting = RenderControls(self)
        advanced.addWidget(self.lighting)
        self.fields.advanced.toggled.connect(self._expand)
        from display.ui_kit import draw_line_icon
        self.fields.advanced.setIcon(draw_line_icon("chevron_left", 12, T.TEXT_2))
        self._extra_width = 0
        self._extra_left = 0

        self._seg_q = SegmentedControl(
            [(key, tr(label)) for key, label in SURFACE_QUALITY_TIERS], self, compact=True
        )
        self._seg_q.setAccessibleName(tr("网格精细度"))
        self._seg_q.set_current(self.cfg.quality, emit=False)
        self._seg_q.currentChanged.connect(self._on_seg_q)
        layout.addWidget(self._seg_q)
        layout.addWidget(self.fields.actions)
        layout.addWidget(self.fields.backend_notice)

        self._row_labels: list[tuple[QLabel, str]] = []

        def _make_row(label_text: str) -> QHBoxLayout:
            r = QHBoxLayout()
            r.setSpacing(8)
            lb = QLabel(tr(label_text), self)
            lb.setMinimumWidth(54)
            lb.setStyleSheet(f"color: {T.TEXT_2}; font-size: 11px;")
            self._row_labels.append((lb, label_text))
            r.addWidget(lb)
            return r

        style_row = _make_row("样式")
        self.combo_style = QComboBox(self)
        self.combo_style.setFixedHeight(28)
        for skey, (slbl, *_) in SURFACE_STYLES.items():
            if skey not in ESP_ONLY_STYLES:
                self.combo_style.addItem(tr(slbl), skey)
        self.combo_style.setCurrentIndex(max(0, self.combo_style.findData(self.cfg.style)))
        self.combo_style.currentIndexChanged.connect(self._style_changed)
        style_row.addWidget(self.combo_style, 1)
        layout.addLayout(style_row)

        skel_row = _make_row("骨架")
        self.combo_skeleton = QComboBox(self)
        self.combo_skeleton.setFixedHeight(28)
        self.combo_skeleton.setIconSize(QSize(26, 14))
        self.combo_skeleton.addItem(tr("保持当前骨架"), "")
        from display.icons import make_skeleton_icon as _make_skel_icon
        for sk_key, sk_spec in SKELETON_PRESETS.items():
            self.combo_skeleton.addItem(_make_skel_icon(sk_key, spec=sk_spec), tr(sk_spec["label"]), sk_key)
            if sk_spec.get("tip"):
                self.combo_skeleton.setItemData(self.combo_skeleton.count() - 1, tr(sk_spec["tip"]), Qt.ItemDataRole.ToolTipRole)
        self.combo_skeleton.currentIndexChanged.connect(self._emit)
        skel_row.addWidget(self.combo_skeleton, 1)
        self._skeleton_label = skel_row.itemAt(0).widget()
        self._skeleton_label.setStyleSheet(f"color:{T.TEXT_2};")
        self._skeleton_label.setMinimumWidth(66)
        self.combo_skeleton.setMinimumContentsLength(7)
        self.combo_skeleton.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        advanced.addLayout(skel_row)
        advanced.addWidget(self.fields.gpu)

        # ESP 色带与 ±vmax 范围
        cmap_row = _make_row("色带")
        self.combo_cmap = QComboBox(self)
        self.combo_cmap.setFixedHeight(28)
        for ckey, clbl in ESP_COLORMAP_OPTIONS:
            self.combo_cmap.addItem(tr(clbl), ckey)
        self.combo_cmap.setCurrentIndex(max(0, self.combo_cmap.findData(self.cfg.colormap)))
        self.combo_cmap.currentIndexChanged.connect(self._on_cmap_changed)
        self.combo_cmap.setIconSize(QSize(54, 12))
        self.combo_cmap.setMinimumContentsLength(7)
        self.combo_cmap.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        cmap_row.addWidget(self.combo_cmap, 1)
        from display.ui_kit import IconButton
        self.flip_cmap = IconButton(draw_line_icon("reverse", 18), tr("翻转色带"), self, size=28)
        self.flip_cmap.setIconSize(QSize(18, 18))
        self.flip_cmap.setCheckable(True)
        self.flip_cmap.setFixedSize(30, 28)
        self.flip_cmap.setToolTip(tr("翻转色带"))
        self.flip_cmap.setAccessibleName(tr("翻转色带"))
        self.flip_cmap.setCursor(Qt.PointingHandCursor)
        self.flip_cmap.toggled.connect(self._on_cmap_changed)
        cmap_row.addWidget(self.flip_cmap)
        layout.addLayout(cmap_row)
        layout.addWidget(self.fields.display)
        layout.addWidget(self.fields.bounds)

        opacity_row = _make_row("不透明")
        self.slider_op = QSlider(Qt.Orientation.Horizontal, self)
        self.slider_op.setRange(15, 100)
        self.slider_op.setValue(round(self.cfg.opacity * 100))
        self.slider_op.valueChanged.connect(self._emit)
        opacity_row.addWidget(self.slider_op, 1)
        self.lbl_op = QLabel(f"{self.slider_op.value()}%", self)
        self.lbl_op.setMinimumWidth(42)
        self.lbl_op.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.lbl_op.setFont(make_font(T.FONT_CAPTION, 600))
        self.lbl_op.setStyleSheet(f"color: {T.TEXT_2};")
        opacity_row.addWidget(self.lbl_op)
        layout.addLayout(opacity_row)

        probe_row = _make_row("距离")
        self.spin_probe = QDoubleSpinBox(self)
        self.spin_probe.setFixedHeight(28)
        self.spin_probe.setRange(0.5, 4.0)
        self.spin_probe.setSingleStep(0.1)
        self.spin_probe.setSuffix(" Å")
        self.spin_probe.setToolTip(tr("溶剂探针半径，单位为 Å。"))
        self.spin_probe.setValue(self.cfg.probe_radius)
        self.spin_probe.valueChanged.connect(self._emit)
        probe_row.addWidget(self.spin_probe, 1)
        self._probe_row = probe_row
        self._cmap_row = cmap_row
        layout.addLayout(probe_row)

        switches = QHBoxLayout()
        switches.setSpacing(6)
        self.chk_surface = ToggleSwitch(tr("表面"), self)
        self.chk_surface.setChecked(self.cfg.show_surface)
        self.chk_surface.toggled.connect(self._emit)
        switches.addWidget(self.chk_surface, 1)
        self.chk_atoms = ToggleSwitch(tr("原子"), self)
        self.chk_atoms.setChecked(True)
        self.chk_atoms.toggled.connect(self.atoms_visibility_changed.emit)
        switches.addWidget(self.chk_atoms, 1)
        self.chk_extrema = ToggleSwitch(tr("极值"), self)
        self.chk_extrema.setToolTip(tr("标记全局极值，颜色与电势图例一致"))
        self.chk_extrema.setChecked(self.cfg.show_extrema)
        self.chk_extrema.toggled.connect(self._emit)
        switches.addWidget(self.chk_extrema, 1)
        layout.addLayout(switches)

        legend = QHBoxLayout()
        legend.setSpacing(4)
        minus = QLabel("−", self)
        plus = QLabel("+", self)
        for label in (minus, plus):
            label.setFont(make_font(T.FONT_CAPTION))
            label.setStyleSheet(f"color: {T.TEXT_3};")
        self._esp_bar = _PaletteBar(self)
        self._esp_bar.setFixedHeight(18)
        self._esp_bar.setMinimumWidth(54)
        self._esp_bar.setStyleSheet("padding:0;min-height:0;border:none;")
        self._esp_bar.setCursor(Qt.PointingHandCursor)
        self._esp_bar.setToolTip(tr("选择色带"))
        self._esp_bar.setAccessibleName(tr("选择色带"))
        self._esp_bar.clicked.connect(self.combo_cmap.showPopup)
        self._on_cmap_changed()
        legend.addWidget(minus)
        legend.addWidget(self._esp_bar, 1)
        legend.addWidget(plus)
        self._minus, self._plus = minus, plus
        layout.addLayout(legend)
        layout.addWidget(self.fields.summary)
        actions = QHBoxLayout()
        actions.setSpacing(3)
        actions.addWidget(self.fields.advanced)
        self._btn_cube = SecondaryButton(".cube", self)
        self._btn_cube.setToolTip(tr("导入外部 .cube 文件，或在 ESP 模式下按需导出当前静电势 .cube 文件"))
        self._btn_cube.clicked.connect(self._on_cube_btn_clicked)
        actions.addWidget(self._btn_cube, 1)
        self.btn_export_png = SecondaryButton(tr("导出图像"), self)
        self.btn_export_png.setToolTip(tr("导出高清图像（可选择格式、分辨率与透明背景）"))
        self.btn_export_png.clicked.connect(lambda: self.export_image_requested.emit(False))
        actions.addWidget(self.btn_export_png, 1)
        self.btn_clear = GhostButton(tr("清除"), self)
        self.btn_clear.clicked.connect(lambda: self.combo_kind.setCurrentIndex(0))
        actions.addWidget(self.btn_clear)
        for btn in (self.fields.advanced, self._btn_cube, self.btn_export_png, self.btn_clear):
            btn.setStyleSheet(btn.styleSheet() + "QPushButton#" + btn.objectName() + " { padding: 0 6px; }")
        layout.addLayout(actions)
        self._syncing = False
        self._sync_cards(self.combo_kind.currentData())

        self.lbl_status = QLabel(self)
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setFont(make_font(T.FONT_CAPTION))
        self.lbl_status.setStyleSheet(f"color: {T.TEXT_MUTED};")
        self.lbl_status.hide()
        layout.addWidget(self.lbl_status)
        layout.addStretch(1)
        attach_retranslator(self)
        self._fit_surface_labels()

    def sizeHint(self):
        return QSize(350, max(586,min(680,self.scroll.widget().sizeHint().height()+46)))

    def _on_cube_btn_clicked(self) -> None:
        if self.combo_kind.currentData() == "esp":
            from PySide6.QtWidgets import QMenu
            menu = QMenu(self)
            menu.addAction(tr("导入外部 .cube 文件…"), lambda: self.open_cube_requested.emit())
            menu.addAction(tr("导出当前 ESP .cube 文件…"), lambda: self.export_esp_cube_requested.emit())
            menu.exec(self._btn_cube.mapToGlobal(self._btn_cube.rect().bottomLeft()))
            return
        self.open_cube_requested.emit()

    def _fit_surface_labels(self):
        from display.ui_kit import align_field_labels

        items = (self.fields.level_row, self.fields.display, self.fields.bounds)
        for row in items:
            row.layout().setSpacing(8)
        labels = [label for label, _ in self._row_labels]
        labels += [row.layout().itemAt(0).widget() for row in items]
        align_field_labels(labels, floor=65, limit=106)
        self.lbl_op.setFixedWidth(self.lbl_op.fontMetrics().horizontalAdvance("100%")+9)

    def on_language_changed(self) -> None:
        self.lighting.translate()
        self._esp_bar.setAccessibleName(tr("选择色带"))
        self.flip_cmap.setAccessibleName(tr("翻转色带"))
        self.fields.gpu.setText(tr("GPU 加速（实验性）"))
        self.fields.advanced.setText(tr("其他设置"))
        self.fields.set_notice(self.fields._file_state)
        self.fields.show_result(self.fields.result)
        self._seg_q.setAccessibleName(tr("网格精细度"))
        for key, label in SURFACE_QUALITY_TIERS:
            self._seg_q.set_item_label(key, tr(label))
        for i, (_key, label) in enumerate(SURFACE_TYPES):
            if i < self.combo_kind.count():
                self.combo_kind.setItemText(i, tr(label))
        for i, (_key, label) in enumerate(SURFACE_QUALITY_TIERS):
            if i < self.combo_q.count():
                self.combo_q.setItemText(i, tr(label))
        for lb, zh in self._row_labels:
            lb.setText(tr(zh))
        self._fit_surface_labels()
        for i, (slbl, *_) in enumerate(SURFACE_STYLES.values()):
            if i < self.combo_style.count():
                self.combo_style.setItemText(i, tr(slbl))
        if self.combo_skeleton.count() > 0:
            self.combo_skeleton.setItemText(0, tr("保持当前骨架"))
        for idx, (_sk_key, sk_spec) in enumerate(SKELETON_PRESETS.items(), start=1):
            if idx < self.combo_skeleton.count():
                self.combo_skeleton.setItemText(idx, tr(sk_spec["label"]))
                if sk_spec.get("tip"):
                    self.combo_skeleton.setItemData(idx, tr(sk_spec["tip"]), Qt.ItemDataRole.ToolTipRole)
        for i, (_ckey, clbl) in enumerate(ESP_COLORMAP_OPTIONS):
            if i < self.combo_cmap.count():
                self.combo_cmap.setItemText(i, tr(clbl))
        self.chk_surface.setText(tr("表面"))
        self.chk_atoms.setText(tr("原子"))
        self.chk_extrema.setText(tr("极值"))
        self.chk_extrema.setToolTip(tr("标记全局极值，颜色与电势图例一致"))
        self._btn_cube.setToolTip(tr("导入外部 .cube 体积数据文件"))
        self.btn_export_png.setText(tr("导出图像"))
        self.btn_export_png.setToolTip(tr("导出高清图像（可选择格式、分辨率与透明背景）"))
        self.btn_clear.setText(tr("清除"))

    def sync_state(
        self,
        *,
        kind: str = "none",
        quality: str = esp.QUALITY,
        opacity: float = esp.OPACITY,
        probe_radius: float = 1.40,
        show_surface: bool = True,
        show_atoms: bool = True,
        style: str = esp.STYLE,
        colormap: str = "bwr",
        show_extrema: bool = False,
        skeleton_preset: str = "",
    ) -> None:
        self._syncing = True
        try:
            ik = self.combo_kind.findData(kind)
            if ik >= 0:
                self.combo_kind.setCurrentIndex(ik)
            iq = self.combo_q.findData(quality)
            if iq >= 0:
                self.combo_q.setCurrentIndex(iq)
            self._seg_q.set_current(quality, emit=False)
            if style in ESP_ONLY_STYLES and kind != "esp":
                style, default_opacity, show_atoms, _ = self._shared_style
                opacity = default_opacity / 100
            if style not in SURFACE_STYLES:
                style = "esp_glass" if opacity < .99 else "scientific"
            ist = self.combo_style.findData(style)
            if ist >= 0:
                self.combo_style.setCurrentIndex(ist)
            self.flip_cmap.setChecked(colormap.endswith("_r"))
            icm = self.combo_cmap.findData(colormap.removesuffix("_r"))
            if icm >= 0:
                self.combo_cmap.setCurrentIndex(icm)
            self._on_cmap_changed()
            isk = self.combo_skeleton.findData(skeleton_preset)
            if isk >= 0:
                self.combo_skeleton.setCurrentIndex(isk)
            self.lighting.load(self.combo_style.currentData())
            self.slider_op.setValue(int(round(opacity * 100)))
            self.lbl_op.setText(f"{self.slider_op.value()}%")
            self.spin_probe.setValue(probe_radius)
            self.chk_surface.setChecked(show_surface)
            self.chk_atoms.setChecked(show_atoms)
            self.chk_extrema.setChecked(bool(show_extrema))
            self._sync_cards(kind)
        finally:
            self._syncing = False

    def sync_skeleton_preset(self, preset_key: str) -> None:
        """外部切换全局骨架样式后静默同步本面板骨架下拉框，不重复触发 config_changed。"""
        if not preset_key:
            return
        isk = self.combo_skeleton.findData(preset_key)
        if isk < 0:
            return
        self._syncing = True
        try:
            self.combo_skeleton.setCurrentIndex(isk)
            self.cfg.skeleton_preset = str(preset_key)
        finally:
            self._syncing = False

    def _sync_cards(self, kind: str) -> None:
        for k, card in self._cards.items():
            card.setChecked(k == kind)
        self.btn_clear.setEnabled(kind != "none")
        enabled = kind=="esp"
        for i in range(self._probe_row.count()):
            self._probe_row.itemAt(i).widget().setVisible(kind in ("sas","ses"))
        for i in range(self._cmap_row.count()):
            self._cmap_row.itemAt(i).widget().setVisible(enabled)
        for w in (self.fields,self.fields.display,self.fields.summary,self.fields.actions,
                  self.chk_extrema,self._minus,self._plus,self._esp_bar):
            w.setVisible(enabled)
        self.fields._visibility()

    def _expand(self, on):
        from display.ui_kit import draw_line_icon
        host = self.window()
        screen = host.screen().availableGeometry()
        if on:
            width = min(288, max(180, screen.width() - host.width()))
            self._extra_width = min(width, max(0, screen.width() - host.width()))
            self._extra_left = min(self._extra_width, max(0, host.x() - screen.left()))
            self.more.setFixedWidth(width)
            self.more.show()
            host.setGeometry(host.x()-self._extra_left, host.y(),
                             host.width()+self._extra_width, host.height())
        else:
            self.more.hide()
            target = host.width()-self._extra_width
            host.setGeometry(min(screen.right()-target+1, host.x()+self._extra_left),
                             host.y(), target, host.height())
        self.fields.advanced.setIcon(draw_line_icon("chevron_right" if on else "chevron_left", 12, T.TEXT_2))

    def _offer_esp_styles(self, enabled: bool) -> None:
        box = self.combo_style
        if (box.findData("esp_clear_rim") >= 0) == enabled:
            return
        restore = not enabled and box.currentData() in ESP_ONLY_STYLES and not self._syncing
        with QSignalBlocker(box):
            for key, (label, *_) in ESP_ONLY_STYLES.items():
                if enabled:
                    box.addItem(tr(label), key)
                else:
                    box.removeItem(box.findData(key))
            if restore:
                style, percent, atoms, light = self._shared_style
                box.setCurrentIndex(box.findData(style))
                with QSignalBlocker(self.slider_op), QSignalBlocker(self.chk_atoms):
                    self.slider_op.setValue(percent)
                    self.chk_atoms.setChecked(atoms)
                self.lighting.load(style, light)
                self.lighting.changed.emit(light)

    def _style_changed(self, *_):
        if self._syncing:
            return
        style = self.combo_style.currentData()
        if style not in SURFACE_STYLES:
            return
        self._syncing = True
        try:
            if style in ESP_ONLY_STYLES and self.lighting.style not in ESP_ONLY_STYLES:
                self._shared_style = (self.lighting.style, self.slider_op.value(),
                                      self.chk_atoms.isChecked(), self.lighting._values())
            _, opacity, atoms = SURFACE_STYLES[style]
            self.lighting.load(style)
            self.slider_op.setValue(opacity)
            self.chk_atoms.blockSignals(True)
            self.chk_atoms.setChecked(atoms)
            self.chk_atoms.blockSignals(False)
        finally:
            self._syncing = False
        self.lighting.changed.emit({})
        self._emit()

    def _palette_key(self):
        return str(self.combo_cmap.currentData() or "bwr") + ("_r" if self.flip_cmap.isChecked() else "")

    def _paint_palette(self, lut):
        self._esp_bar.set_colors(lut)

    def _on_cmap_changed(self, *_):
        from PySide6.QtGui import QIcon
        from vendor.orcaview.colormap import get_esp_lut
        suffix = "_r" if self.flip_cmap.isChecked() else ""
        for i, (key, _) in enumerate(ESP_COLORMAP_OPTIONS):
            self.combo_cmap.setItemIcon(i, QIcon(_swatch(get_esp_lut(key+suffix), self.combo_cmap.iconSize())))
        self._paint_palette(get_esp_lut(self._palette_key()))
        if not self._syncing:
            self._emit()

    def _on_card_click(self, key: str) -> None:
        cur = str(self.combo_kind.currentData() or "none")
        target = "none" if cur == key else key
        idx = self.combo_kind.findData(target)
        if idx >= 0:
            if target != "none" and not self.chk_surface.isChecked():
                self.chk_surface.blockSignals(True)
                self.chk_surface.setChecked(True)
                self.chk_surface.blockSignals(False)
            self.combo_kind.setCurrentIndex(idx)

    def _on_combo_kind(self, _idx: int) -> None:
        kind = str(self.combo_kind.currentData() or "none")
        self._offer_esp_styles(kind == "esp")
        self._sync_cards(kind)
        if not self._syncing:
            if kind=="esp" and self.slider_op.value()==100:
                self.chk_atoms.blockSignals(True)
                self.chk_atoms.setChecked(False)
                self.chk_atoms.blockSignals(False)
            self._emit()

    def _on_combo_q(self, _idx: int) -> None:
        q = str(self.combo_q.currentData() or "fine")
        self._seg_q.set_current(q, emit=False)
        if not self._syncing:
            self._emit()

    def _on_seg_q(self, q: str) -> None:
        idx = self.combo_q.findData(q)
        if idx >= 0:
            self.combo_q.setCurrentIndex(idx)

    def set_status(self, text: str) -> None:
        self.lbl_status.setTextFormat(Qt.PlainText)
        self.lbl_status.setText(text)
        self.lbl_status.setVisible(bool(text.strip()))

    def _emit(self):
        if self._syncing:
            return
        self.lbl_op.setText(f"{self.slider_op.value()}%")
        kind = str(self.combo_kind.currentData() or "none")
        self._sync_cards(kind)
        self.cfg = SurfaceConfig(
            kind=kind,
            quality=str(self.combo_q.currentData() or "fine"),
            opacity=self.slider_op.value() / 100.0,
            probe_radius=float(self.spin_probe.value()),
            show_surface=self.chk_surface.isChecked(),
            style=str(self.combo_style.currentData() or esp.STYLE),
            colormap=self._palette_key(),
            isovalue=self.fields._level_au,
            show_extrema=self.chk_extrema.isChecked(),
            skeleton_preset=str(self.combo_skeleton.currentData() or ""),
        )
        self.config_changed.emit(self.cfg)


def build_widget(parent=None) -> SurfaceControlWidget:
    return SurfaceControlWidget(parent=parent)
