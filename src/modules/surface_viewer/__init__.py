# -*- coding: utf-8 -*-
"""分子表面悬浮控制卡片，支持原位表面与外部 .cube 密度。"""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QDoubleSpinBox, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QPushButton, QSlider, QVBoxLayout, QWidget,
)

from core import ui_tokens as T
from core.i18n import attach_retranslator, tr
from display.ui_kit import (
    GhostButton, SecondaryButton, SegmentedControl, ToggleSwitch, make_font,
)
from display.viewport3d import SKELETON_PRESETS

__version__ = "0.3.0"

MODULE_INFO = {
    "id": "surface_viewer",
    "name": "分子表面",
    "category": "surface",
    "version": __version__,
    "right_panel_priority": 70,
}

SURFACE_TYPES: tuple[tuple[str, str], ...] = (
    ("none", tr("无表面")),
    ("esp", tr("静电势表面")),
    ("vdw", tr("范德华表面")),
    ("sas", tr("溶剂可及表面")),
    ("ses", tr("溶剂排除表面")),
    ("density", tr("电子密度与差分密度")),
)

SURFACE_QUALITY_TIERS: tuple[tuple[str, str], ...] = (
    ("coarse", tr("流畅")),
    ("medium", tr("标准")),
    ("fine", tr("精细")),
    ("ultra", tr("极细")),
)

SURFACE_STYLES: tuple[tuple[str, str], ...] = (
    ("edgy_glass", tr("轮廓玻璃")),
    ("fresnel_glass", tr("玻璃菲涅尔")),
    ("translucent", tr("柔和半透明")),
    ("glass_bubble", tr("通透泡泡")),
    ("glossy", tr("经典亮釉")),
    ("soft_glossy", tr("柔和清漆")),
    ("velvet_matte", tr("丝绒哑光")),
    ("wireframe", tr("网格线框")),
)

ESP_COLORMAP_OPTIONS: tuple[tuple[str, str], ...] = (
    ("bwr", tr("红白蓝")),
    ("turbo", tr("彩虹渐变")),
    ("rdbu", tr("经典红蓝")),
)

ESP_QUICK_PRESETS: tuple[tuple[str, str, dict | None], ...] = (
    ("", "自定义 / 独立混搭", None),
    ("e1_bwr_edgy", "E1 BWR 轮廓玻璃 ±0.03", {
        "kind": "esp", "style": "edgy_glass", "colormap": "bwr",
        "esp_vmax": 0.03, "opacity": 0.70, "skeleton": "goodsell",
    }),
    ("e2_bwr_trans", "E2 BWR 柔和半透明 ±0.03", {
        "kind": "esp", "style": "translucent", "colormap": "bwr",
        "esp_vmax": 0.03, "opacity": 0.80, "skeleton": "slim_cpk",
    }),
    ("e4_turbo_edgy", "E4 Turbo 彩虹玻璃 ±0.06", {
        "kind": "esp", "style": "edgy_glass", "colormap": "turbo",
        "esp_vmax": 0.06, "opacity": 0.73, "skeleton": "mono_silver",
    }),
    ("e5_bwr_bubble", "E5 BWR 通透泡泡 ±0.03", {
        "kind": "esp", "style": "glass_bubble", "colormap": "bwr",
        "esp_vmax": 0.03, "opacity": 0.48, "skeleton": "motong",
    }),
    ("e7_bwr_wire", "E7 BWR 网格线框 ±0.03", {
        "kind": "esp", "style": "wireframe", "colormap": "bwr",
        "esp_vmax": 0.03, "opacity": 0.85, "skeleton": "goodsell",
    }),
)

_CMAP_GRADIENTS: dict[str, str] = {
    "bwr": (
        "background: qlineargradient(x1:0, y1:0, x2:1, y2:0,"
        " stop:0 #DC2626, stop:0.5 #FFFFFF, stop:1 #2563EB);"
        " border-radius: 2px; border: none;"
    ),
    "turbo": (
        "background: qlineargradient(x1:0, y1:0, x2:1, y2:0,"
        " stop:0 #7A0403, stop:0.18 #E4460A, stop:0.36 #FABA39,"
        " stop:0.52 #78FE5A, stop:0.70 #1AE4B6, stop:0.86 #466BE3, stop:1 #30123B);"
        " border-radius: 2px; border: none;"
    ),
    "rdbu": (
        "background: qlineargradient(x1:0, y1:0, x2:1, y2:0,"
        " stop:0 #B2182B, stop:0.25 #EF8A62, stop:0.5 #F7F7F7,"
        " stop:0.75 #67A9CF, stop:1 #2166AC);"
        " border-radius: 2px; border: none;"
    ),
}


@dataclass
class SurfaceConfig:
    kind: str = "none"
    quality: str = "fine"
    opacity: float = 0.68
    probe_radius: float = 1.40
    isovalue: float = 0.001
    show_surface: bool = True
    style: str = "edgy_glass"
    colormap: str = "bwr"
    esp_vmax: float = 0.0
    show_extrema: bool = False
    skeleton_preset: str = ""


class SurfaceControlWidget(QWidget):
    """原位分子表面控制卡片（支持 8 套表面材质 × 骨架预设独立混搭、ESP 色带/范围/极值点与透明出图）。"""

    config_changed = Signal(object)  # SurfaceConfig
    atoms_visibility_changed = Signal(bool)
    open_cube_requested = Signal()
    export_esp_cube_requested = Signal()
    export_image_requested = Signal(bool)  # True = 透明背景

    def __init__(self, parent=None):
        super().__init__(parent)
        self.cfg = SurfaceConfig()
        self._syncing = False
        self.setMinimumWidth(256)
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
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)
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
        self._cards: dict[str, QPushButton] = {}
        for index, key in enumerate(("esp", "vdw", "sas", "ses")):
            button = QPushButton(key.upper(), self)
            button.setObjectName("surfaceTypeButton")
            button.setCheckable(True)
            button.setFixedHeight(30)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda checked=False, kind=key: self._on_card_click(kind))
            type_grid.addWidget(button, index // 2, index % 2)
            self._cards[key] = button
        layout.addLayout(type_grid)

        self._seg_q = SegmentedControl(
            [(key, tr(label)) for key, label in SURFACE_QUALITY_TIERS], self, compact=True
        )
        self._seg_q.setAccessibleName(tr("网格精细度"))
        self._seg_q.set_current(self.cfg.quality, emit=False)
        self._seg_q.currentChanged.connect(self._on_seg_q)
        layout.addWidget(self._seg_q)

        self._row_labels: list[tuple[QLabel, str]] = []

        def _make_row(label_text: str) -> QHBoxLayout:
            r = QHBoxLayout()
            r.setSpacing(6)
            lb = QLabel(tr(label_text), self)
            lb.setFixedWidth(52)
            lb.setStyleSheet(f"color: {T.TEXT_2}; font-size: 11px;")
            self._row_labels.append((lb, label_text))
            r.addWidget(lb)
            return r

        # 一键 ESP 科研预设（E1~E7）
        preset_row = _make_row("预设")
        self.combo_preset = QComboBox(self)
        self.combo_preset.setFixedHeight(28)
        for pkey, plbl, _spec in ESP_QUICK_PRESETS:
            self.combo_preset.addItem(tr(plbl), pkey)
        self.combo_preset.currentIndexChanged.connect(self._on_quick_preset)
        preset_row.addWidget(self.combo_preset, 1)
        layout.addLayout(preset_row)

        # 独立混搭：表面材质 × 分子骨架
        style_row = _make_row("材质")
        self.combo_style = QComboBox(self)
        self.combo_style.setFixedHeight(28)
        for skey, slbl in SURFACE_STYLES:
            self.combo_style.addItem(tr(slbl), skey)
        self.combo_style.setCurrentIndex(max(0, self.combo_style.findData(self.cfg.style)))
        self.combo_style.currentIndexChanged.connect(self._emit)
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
        layout.addLayout(skel_row)

        # ESP 色带与 ±vmax 范围
        cmap_row = _make_row("色带")
        self.combo_cmap = QComboBox(self)
        self.combo_cmap.setFixedHeight(28)
        for ckey, clbl in ESP_COLORMAP_OPTIONS:
            self.combo_cmap.addItem(tr(clbl), ckey)
        self.combo_cmap.setCurrentIndex(max(0, self.combo_cmap.findData(self.cfg.colormap)))
        self.combo_cmap.currentIndexChanged.connect(self._on_cmap_changed)
        cmap_row.addWidget(self.combo_cmap, 1)
        layout.addLayout(cmap_row)

        vmax_row = _make_row("范围")
        self.spin_vmax = QDoubleSpinBox(self)
        self.spin_vmax.setFixedHeight(28)
        self.spin_vmax.setDecimals(3)
        self.spin_vmax.setRange(0.0, 1.0)
        self.spin_vmax.setSingleStep(0.005)
        self.spin_vmax.setSpecialValueText(tr("自动 (98%)"))
        self.spin_vmax.setPrefix("±")
        self.spin_vmax.setSuffix(" a.u.")
        self.spin_vmax.setValue(self.cfg.esp_vmax)
        self.spin_vmax.setToolTip(tr("ESP 色标截断范围 ±vmax（0 表示自动 98% 分位；BWR 常用 ±0.03，Turbo 常用 ±0.06）"))
        self.spin_vmax.valueChanged.connect(self._emit)
        vmax_row.addWidget(self.spin_vmax, 1)
        layout.addLayout(vmax_row)

        opacity_row = _make_row("不透明")
        self.slider_op = QSlider(Qt.Orientation.Horizontal, self)
        self.slider_op.setRange(15, 100)
        self.slider_op.setValue(round(self.cfg.opacity * 100))
        self.slider_op.valueChanged.connect(self._emit)
        opacity_row.addWidget(self.slider_op, 1)
        self.lbl_op = QLabel(f"{self.slider_op.value()}%", self)
        self.lbl_op.setFixedWidth(34)
        self.lbl_op.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.lbl_op.setFont(make_font(T.FONT_CAPTION, 600))
        self.lbl_op.setStyleSheet(f"color: {T.TEXT_2};")
        opacity_row.addWidget(self.lbl_op)
        layout.addLayout(opacity_row)

        probe_row = _make_row("探针")
        self.spin_probe = QDoubleSpinBox(self)
        self.spin_probe.setFixedHeight(28)
        self.spin_probe.setRange(0.5, 4.0)
        self.spin_probe.setSingleStep(0.1)
        self.spin_probe.setSuffix(" Å")
        self.spin_probe.setValue(self.cfg.probe_radius)
        self.spin_probe.valueChanged.connect(self._emit)
        probe_row.addWidget(self.spin_probe, 1)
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
        self.chk_extrema.setToolTip(tr("标记 ESP 表面全局极大（蓝）/极小（红）静电势点"))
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
        self._esp_bar = QFrame(self)
        self._esp_bar.setFixedHeight(6)
        self._esp_bar.setStyleSheet(_CMAP_GRADIENTS[self.cfg.colormap])
        legend.addWidget(minus)
        legend.addWidget(self._esp_bar, 1)
        legend.addWidget(plus)
        layout.addLayout(legend)

        actions = QHBoxLayout()
        actions.setSpacing(5)
        self._btn_cube = SecondaryButton(".cube", self)
        self._btn_cube.setToolTip(tr("导入外部 .cube 文件，或在 ESP 模式下按需导出当前静电势 .cube 文件"))
        self._btn_cube.clicked.connect(self._on_cube_btn_clicked)
        actions.addWidget(self._btn_cube, 1)
        self.btn_export_png = SecondaryButton(tr("导出图像"), self)
        self.btn_export_png.setToolTip(tr("导出高清图像（可选择格式、分辨率与透明背景）"))
        self.btn_export_png.clicked.connect(lambda: self.export_image_requested.emit(True))
        actions.addWidget(self.btn_export_png, 1)
        self.btn_clear = GhostButton(tr("清除"), self)
        self.btn_clear.clicked.connect(lambda: self.combo_kind.setCurrentIndex(0))
        actions.addWidget(self.btn_clear)
        layout.addLayout(actions)
        self._sync_cards(self.combo_kind.currentData())

        self.lbl_status = QLabel(self)
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setFont(make_font(T.FONT_CAPTION))
        self.lbl_status.setStyleSheet(f"color: {T.TEXT_MUTED};")
        self.lbl_status.hide()
        layout.addWidget(self.lbl_status)
        attach_retranslator(self)

    def _on_cube_btn_clicked(self) -> None:
        if self.combo_kind.currentData() == "esp":
            from PySide6.QtWidgets import QMenu
            menu = QMenu(self)
            menu.addAction(tr("导入外部 .cube 文件…"), lambda: self.open_cube_requested.emit())
            menu.addAction(tr("导出当前 ESP .cube 文件…"), lambda: self.export_esp_cube_requested.emit())
            menu.exec(self._btn_cube.mapToGlobal(self._btn_cube.rect().bottomLeft()))
            return
        self.open_cube_requested.emit()

    def on_language_changed(self) -> None:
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
        for i, (_pkey, plbl, _spec) in enumerate(ESP_QUICK_PRESETS):
            if i < self.combo_preset.count():
                self.combo_preset.setItemText(i, tr(plbl))
        for i, (_skey, slbl) in enumerate(SURFACE_STYLES):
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
        self.spin_vmax.setSpecialValueText(tr("自动 (98%)"))
        self.spin_vmax.setToolTip(tr("ESP 色标截断范围 ±vmax（0 表示自动 98% 分位；BWR 常用 ±0.03，Turbo 常用 ±0.06）"))
        self.chk_surface.setText(tr("表面"))
        self.chk_atoms.setText(tr("原子"))
        self.chk_extrema.setText(tr("极值"))
        self.chk_extrema.setToolTip(tr("标记 ESP 表面全局极大（蓝）/极小（红）静电势点"))
        self._btn_cube.setToolTip(tr("导入外部 .cube 体积数据文件"))
        self.btn_export_png.setText(tr("导出图像"))
        self.btn_export_png.setToolTip(tr("导出高清图像（可选择格式、分辨率与透明背景）"))
        self.btn_clear.setText(tr("清除"))

    def sync_state(
        self,
        *,
        kind: str = "none",
        quality: str = "fine",
        opacity: float = 0.68,
        probe_radius: float = 1.40,
        show_surface: bool = True,
        show_atoms: bool = True,
        style: str = "edgy_glass",
        colormap: str = "bwr",
        esp_vmax: float = 0.0,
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
            ist = self.combo_style.findData(style)
            if ist >= 0:
                self.combo_style.setCurrentIndex(ist)
            icm = self.combo_cmap.findData(colormap)
            if icm >= 0:
                self.combo_cmap.setCurrentIndex(icm)
            self._esp_bar.setStyleSheet(_CMAP_GRADIENTS.get(colormap, _CMAP_GRADIENTS["bwr"]))
            isk = self.combo_skeleton.findData(skeleton_preset)
            if isk >= 0:
                self.combo_skeleton.setCurrentIndex(isk)
            self.spin_vmax.setValue(float(esp_vmax))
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

    def _on_quick_preset(self, _idx: int) -> None:
        if self._syncing:
            return
        key = str(self.combo_preset.currentData() or "")
        spec = next((cfg for k, _lbl, cfg in ESP_QUICK_PRESETS if k == key), None)
        if not spec:
            return
        self._syncing = True
        try:
            ik = self.combo_kind.findData(spec.get("kind", "esp"))
            if ik >= 0:
                self.combo_kind.setCurrentIndex(ik)
            ist = self.combo_style.findData(spec.get("style", "edgy_glass"))
            if ist >= 0:
                self.combo_style.setCurrentIndex(ist)
            cm = spec.get("colormap", "bwr")
            icm = self.combo_cmap.findData(cm)
            if icm >= 0:
                self.combo_cmap.setCurrentIndex(icm)
            self._esp_bar.setStyleSheet(_CMAP_GRADIENTS.get(cm, _CMAP_GRADIENTS["bwr"]))
            isk = self.combo_skeleton.findData(spec.get("skeleton", ""))
            if isk >= 0:
                self.combo_skeleton.setCurrentIndex(isk)
            self.spin_vmax.setValue(float(spec.get("esp_vmax", 0.0)))
            self.slider_op.setValue(int(round(float(spec.get("opacity", 0.70)) * 100)))
            self.lbl_op.setText(f"{self.slider_op.value()}%")
            self.chk_surface.setChecked(True)
            self._sync_cards(str(self.combo_kind.currentData() or "esp"))
        finally:
            self._syncing = False
        self._emit()

    def _on_cmap_changed(self, _idx: int) -> None:
        cm = str(self.combo_cmap.currentData() or "bwr")
        self._esp_bar.setStyleSheet(_CMAP_GRADIENTS.get(cm, _CMAP_GRADIENTS["bwr"]))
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
        self._sync_cards(kind)
        if not self._syncing:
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
            style=str(self.combo_style.currentData() or "edgy_glass"),
            colormap=str(self.combo_cmap.currentData() or "bwr"),
            esp_vmax=float(self.spin_vmax.value()),
            show_extrema=self.chk_extrema.isChecked(),
            skeleton_preset=str(self.combo_skeleton.currentData() or ""),
        )
        self.config_changed.emit(self.cfg)


def build_widget(parent=None) -> SurfaceControlWidget:
    return SurfaceControlWidget(parent=parent)
