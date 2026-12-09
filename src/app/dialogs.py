# -*- coding: utf-8 -*-
"""app.dialogs —— 主窗口非核心对话框（显示设置、固定尺寸高清图像导出选项）。

从 app/main.py 拆出以保持主壳轻量易维护。
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox,
    QFormLayout, QHBoxLayout, QLabel, QPushButton, QSlider, QSpinBox,
    QVBoxLayout, QWidget,
)

from app import theme

TXT = theme.TXT
TXT_DIM = theme.TXT_DIM


def ask_highres_export_options(
    parent, *, has_orbitals: bool = False, default_transparent: bool | None = None,
) -> dict | None:
    """弹出出版级统一图片导出选项对话框（含图片格式、分辨率、超采样与透明底选项）；取消返回 None。"""
    from core import settings
    from core.i18n import tr

    opt_dlg = QDialog(parent)
    opt_dlg.setWindowTitle(
        tr("导出带轨道的高清图像") if has_orbitals else tr("导出高清分子图像")
    )
    opt_dlg.setMinimumWidth(400)
    ov = QVBoxLayout(opt_dlg)
    form = QFormLayout()

    fmt_combo = QComboBox(opt_dlg)
    for lbl, fkey in (
        ("PNG 位图（支持透明背景，推荐）", "png"),
        ("TIFF 无损位图（支持透明背景）", "tiff"),
        ("JPEG 位图", "jpg"),
        ("BMP 位图", "bmp"),
    ):
        fmt_combo.addItem(tr(lbl), fkey)
    saved_fmt = str(settings.get("export_format", "png") or "png").lower()
    if default_transparent is True and saved_fmt not in ("png", "tiff"):
        saved_fmt = "png"
    fmt_idx = fmt_combo.findData(saved_fmt)
    if fmt_idx >= 0:
        fmt_combo.setCurrentIndex(fmt_idx)
    form.addRow(tr("图片格式："), fmt_combo)

    res_combo = QComboBox(opt_dlg)
    presets_wh = [
        ("出版标准 4:3 — 2400 × 1800 px（300 DPI，推荐）", (2400, 1800), "2400x1800"),
        ("4K 超清 16:9 — 3840 × 2160 px", (3840, 2160), "3840x2160"),
        ("双栏大图 3:2 — 3600 × 2400 px", (3600, 2400), "3600x2400"),
        ("单栏方图 1:1 — 2000 × 2000 px", (2000, 2000), "2000x2000"),
        ("全高清 16:9 — 1920 × 1080 px", (1920, 1080), "1920x1080"),
        ("自定义像素尺寸…", None, "custom"),
    ]
    saved_res = str(settings.get("export_resolution", "2400x1800") or "2400x1800")
    init_res_idx = 0
    for idx_r, (lbl, wh, rkey) in enumerate(presets_wh):
        res_combo.addItem(tr(lbl), wh)
        if rkey == saved_res:
            init_res_idx = idx_r
    form.addRow(tr("输出分辨率："), res_combo)

    wh_row = QHBoxLayout()
    sp_w = QSpinBox(opt_dlg)
    sp_w.setRange(320, 6000)
    sp_w.setSingleStep(100)
    sp_w.setValue(2400)
    sp_w.setSuffix(" px")
    sp_h = QSpinBox(opt_dlg)
    sp_h.setRange(240, 6000)
    sp_h.setSingleStep(100)
    sp_h.setValue(1800)
    sp_h.setSuffix(" px")
    wh_row.addWidget(sp_w)
    wh_row.addWidget(QLabel("×"))
    wh_row.addWidget(sp_h)
    form.addRow(tr("固定尺寸："), wh_row)

    def _on_res_change(_i):
        wh = res_combo.currentData()
        if wh is not None:
            sp_w.setValue(wh[0])
            sp_h.setValue(wh[1])
            sp_w.setEnabled(False)
            sp_h.setEnabled(False)
        else:
            sp_w.setEnabled(True)
            sp_h.setEnabled(True)

    res_combo.currentIndexChanged.connect(_on_res_change)
    res_combo.setCurrentIndex(init_res_idx)
    _on_res_change(init_res_idx)

    cb_ssaa = QCheckBox(tr("启用 2× 超采样抗锯齿与原子细节锐化（推荐）"), opt_dlg)
    cb_ssaa.setChecked(bool(settings.get("export_ssaa", True)))
    cb_trans = QCheckBox(tr("透明背景（仅 PNG / TIFF 生效）"), opt_dlg)
    init_trans = (
        bool(settings.get("export_transparent", False))
        if default_transparent is None
        else bool(default_transparent)
    )
    cb_trans.setChecked(init_trans)

    def _sync_fmt_trans(_i=0):
        fmt_now = str(fmt_combo.currentData() or "png")
        supports_alpha = fmt_now in ("png", "tiff")
        cb_trans.setEnabled(supports_alpha)
        if not supports_alpha:
            cb_trans.setChecked(False)

    fmt_combo.currentIndexChanged.connect(_sync_fmt_trans)
    _sync_fmt_trans()

    form.addRow("", cb_ssaa)
    form.addRow("", cb_trans)
    ov.addLayout(form)

    btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, opt_dlg)
    btns.button(QDialogButtonBox.Ok).setText(tr("选择保存位置…"))
    btns.button(QDialogButtonBox.Cancel).setText(tr("取消"))
    btns.accepted.connect(opt_dlg.accept)
    btns.rejected.connect(opt_dlg.reject)
    ov.addWidget(btns)
    if opt_dlg.exec() != QDialog.Accepted:
        return None
    enhance = bool(cb_ssaa.isChecked())
    fmt_out = str(fmt_combo.currentData() or "png")
    return {
        "format": fmt_out,
        "width": int(sp_w.value()),
        "height": int(sp_h.value()),
        "enhance_detail": enhance,
        "supersample": 2 if enhance else 1,
        "transparent": bool(cb_trans.isChecked()) and fmt_out in ("png", "tiff"),
    }


def open_appearance_dialog(
    main_win,
    canvas,
    *,
    style_btn_fn,
    reopen_fn,
    on_changed=None,
    nonbonded_supported: bool = True,
) -> QDialog | None:
    """打开非模态「显示设置」弹窗（统一骨架预设、配色、球键比例、论文渲染与分子表面）。"""
    if canvas is None:
        return None
    dlg = QDialog(main_win.window())
    dlg.setWindowTitle("显示设置")
    dlg.setMinimumWidth(360)
    dlg.setModal(False)
    dlg.setAttribute(Qt.WA_DeleteOnClose, True)
    lay = QVBoxLayout(dlg)
    lay.setContentsMargins(16, 14, 16, 14)
    lay.setSpacing(10)
    suspend = {"on": False}

    def _notify_changed(**info):
        if callable(on_changed):
            try:
                on_changed(**info)
            except Exception:  # noqa: BLE001
                pass

    def apply(**kw):
        if not suspend["on"]:
            canvas.set_appearance(**kw)
            _notify_changed(appearance_patch=kw)

    def paint_btn(btn, color_hex: str):
        btn.setStyleSheet(
            f"QPushButton {{ background:{color_hex}; border:1px solid {theme.BORDER_STRONG};"
            " border-radius:7px; }")

    def row(label: str):
        h = QHBoxLayout()
        h.setSpacing(8)
        lab = QLabel(label)
        lab.setStyleSheet(f"color:{TXT}; font-size:12px;")
        lab.setFixedWidth(78)
        h.addWidget(lab)
        lay.addLayout(h)
        return h

    from PySide6.QtCore import QSize as _QSize
    from display.icons import make_skeleton_icon as _make_skel_icon
    from vendor.orcaview.molecule import SKELETON_PRESETS as STYLE_PRESETS
    preset = QComboBox()
    preset.setIconSize(_QSize(26, 14))
    for key, spec in STYLE_PRESETS.items():
        preset.addItem(_make_skel_icon(key, spec=spec), spec["label"], key)
        preset.setItemData(preset.count() - 1, spec.get("tip", ""), Qt.ToolTipRole)
    preset.setCurrentIndex(max(0, preset.findData(canvas.display_preset)))
    preset.setToolTip(
        STYLE_PRESETS.get(canvas.display_preset, STYLE_PRESETS["motong"])["tip"]
    )
    row("骨架样式").addWidget(preset, 1)

    # 渲染精度：与系统设置「网格精度」同源（全局作用于全部画布），右键菜单不再单列
    quality_fn = getattr(main_win, "_on_quality", None)
    if callable(quality_fn):
        q_combo = QComboBox()
        for q_key, q_lbl in (("balanced", "流畅"), ("high", "标准"), ("ultra", "高清"), ("extreme", "极致")):
            q_combo.addItem(q_lbl, q_key)
        q_combo.setCurrentIndex(max(0, q_combo.findData(getattr(main_win, "_quality", "high"))))
        q_combo.setToolTip("三维网格细分程度：精度越高越平滑，大体系建议使用「流畅」或「标准」")
        q_combo.currentIndexChanged.connect(
            lambda _i: None if suspend["on"] else quality_fn(str(q_combo.currentData())))
        row("渲染精度").addWidget(q_combo, 1)

    h = row("背景颜色")
    btn_bg = QPushButton()
    btn_bg.setFixedSize(46, 26)
    paint_btn(btn_bg, canvas.appearance["bg"])
    h.addWidget(btn_bg)
    h.addStretch(1)

    def pick_bg():
        c = QColorDialog.getColor(QColor(canvas.appearance["bg"]), dlg, "背景颜色")
        if c.isValid():
            paint_btn(btn_bg, c.name())
            apply(bg=c.name())
    btn_bg.clicked.connect(pick_bg)

    h = row("原子配色")
    combo = QComboBox()
    for text, key in (("明亮（默认）", "bright"),
                      ("莫兰迪哑光", "nature"),
                      ("高对比", "science"),
                      ("柔光渐变", "cylview"),
                      ("经典 CPK", "classic"),
                      ("单色", "mono")):
        combo.addItem(text, key)
    combo.setCurrentIndex(max(0, combo.findData(canvas.appearance["scheme"])))
    h.addWidget(combo, 1)
    mono_btn = QPushButton()
    mono_btn.setFixedSize(40, 26)
    mono = tuple(canvas.appearance["mono_color"])
    paint_btn(mono_btn, QColor(*mono).name())
    h.addWidget(mono_btn)

    def pick_mono():
        c = QColorDialog.getColor(QColor(*tuple(canvas.appearance["mono_color"])),
                                  dlg, "单色配色")
        if c.isValid():
            paint_btn(mono_btn, c.name())
            apply(mono_color=(c.red(), c.green(), c.blue()))
    mono_btn.clicked.connect(pick_mono)
    mono_btn.setEnabled(canvas.appearance["scheme"] == "mono")
    combo.currentIndexChanged.connect(
        lambda _i: (apply(scheme=combo.currentData()),
                    mono_btn.setEnabled(combo.currentData() == "mono")))

    h = row("原子大小")
    s_atom = QSlider(Qt.Horizontal)
    s_atom.setRange(40, 280)
    s_atom.setValue(int(round(canvas.appearance["atom_scale"] * 100)))
    h.addWidget(s_atom, 1)
    lbl_atom = QLabel(f"{s_atom.value()}%")
    lbl_atom.setStyleSheet(f"color:{TXT_DIM}; font-size:11px;")
    lbl_atom.setFixedWidth(44)
    h.addWidget(lbl_atom)
    s_atom.valueChanged.connect(
        lambda v: (lbl_atom.setText(f"{v}%"), apply(atom_scale=v / 100.0)))

    h = row("键粗细")
    s_bond = QSlider(Qt.Horizontal)
    s_bond.setRange(25, 180)
    s_bond.setValue(round(canvas.appearance["bond_radius"] * 1000))
    h.addWidget(s_bond, 1)
    lbl_bond = QLabel(f"{canvas.appearance['bond_radius']:.3f} Å")
    lbl_bond.setStyleSheet(f"color:{TXT_DIM}; font-size:11px;")
    lbl_bond.setFixedWidth(54)
    h.addWidget(lbl_bond)
    s_bond.valueChanged.connect(
        lambda v: (lbl_bond.setText(f"{v / 1000:.3f} Å"),
                   apply(bond_radius=v / 1000)))

    h = row("键颜色")
    cb_follow = QCheckBox("跟随原子配色")
    cb_follow.setStyleSheet(f"color:{TXT}; font-size:11px;")
    cb_follow.setChecked(canvas.appearance["bond_color"] is None)
    h.addWidget(cb_follow)
    bond_btn = QPushButton()
    bond_btn.setFixedSize(40, 26)
    bond_rgb = canvas.appearance["bond_color"]
    paint_btn(bond_btn, QColor.fromRgbF(*bond_rgb).name() if bond_rgb else "#94A3B8")
    h.addWidget(bond_btn)
    bond_btn.setEnabled(not cb_follow.isChecked())

    def pick_bond():
        old = canvas.appearance["bond_color"]
        initial = QColor.fromRgbF(*old) if old else QColor("#94A3B8")
        c = QColorDialog.getColor(initial, dlg, "键颜色")
        if c.isValid():
            paint_btn(bond_btn, c.name())
            apply(bond_color=(c.red() / 255.0, c.green() / 255.0, c.blue() / 255.0))
    bond_btn.clicked.connect(pick_bond)

    def on_follow(checked):
        if suspend["on"]:
            bond_btn.setEnabled(not checked)
            return
        bond_btn.setEnabled(not checked)
        if checked:
            apply(bond_color=None)
        else:
            color = QColor("#94A3B8")
            paint_btn(bond_btn, color.name())
            apply(bond_color=color.getRgbF()[:3])
    cb_follow.toggled.connect(on_follow)

    cb_hb = QCheckBox("显示氢键 / 非共价接触")
    cb_hb.setStyleSheet(f"color:{TXT}; font-size:12px;")
    cb_hb.setChecked(bool(getattr(canvas, "_show_nonbonded", False)))
    cb_hb.setEnabled(bool(nonbonded_supported))
    if not nonbonded_supported:
        cb_hb.setToolTip("非共价接触虚线仅在查看模式下显示，退出编辑模式后可切换")
    cb_hb.toggled.connect(lambda checked: (canvas.set_show_nonbonded(checked), _notify_changed(show_nonbonded=checked)))
    lay.addWidget(cb_hb)

    cb_axes = QCheckBox("左下角 XYZ 坐标轴")
    cb_axes.setStyleSheet(f"color:{TXT}; font-size:12px;")
    cb_axes.setChecked(bool(getattr(canvas, "_show_axes", False)))
    cb_axes.toggled.connect(lambda checked: (canvas.set_show_axes(checked), _notify_changed(show_axes=checked)))
    lay.addWidget(cb_axes)

    publication = QCheckBox("论文渲染")
    publication.setToolTip("加强轮廓线、深度雾化及相邻原子间环境光遮蔽")
    publication.setChecked(canvas.appearance["publication"])
    publication.toggled.connect(lambda checked: apply(publication=checked))
    lay.addWidget(publication)

    from modules.structure_viewer.surfaces import SURFACE_LABELS, SURFACE_QUALITIES
    surface = QComboBox()
    surface.addItem("关闭", None)
    for key, label in SURFACE_LABELS.items():
        surface.addItem(label, key)
    surface.setCurrentIndex(max(0, surface.findData(canvas._surface_kind)))
    surface.setToolTip(
        "VDW / SAS / SES / 静电势 (ESP)。选择静电势会同步在源目录生成标准 *_esp.cube 文件；振动播放期间自动隐藏。")
    surface_row = QHBoxLayout()
    lbl_sf = QLabel("分子表面")
    lbl_sf.setStyleSheet(f"color:{TXT}; font-size:12px;")
    lbl_sf.setFixedWidth(78)
    surface_row.addWidget(lbl_sf)
    surface_row.addWidget(surface, 1)
    lay.addLayout(surface_row)

    surf_opts = QWidget()
    surf_lay = QVBoxLayout(surf_opts)
    surf_lay.setContentsMargins(0, 2, 0, 2)
    surf_lay.setSpacing(8)

    surf_color_row_w = QWidget()
    surf_color_row = QHBoxLayout(surf_color_row_w)
    surf_color_row.setContentsMargins(0, 0, 0, 0)
    surf_color_row.setSpacing(8)
    lbl_sc = QLabel("表面颜色")
    lbl_sc.setStyleSheet(f"color:{TXT}; font-size:12px;")
    lbl_sc.setFixedWidth(78)
    surf_color_row.addWidget(lbl_sc)
    surf_color_btn = QPushButton()
    surf_color_btn.setFixedSize(48, 26)
    surf_color_btn.setCursor(Qt.PointingHandCursor)
    sc_rgb = canvas._surface_color
    paint_btn(surf_color_btn, QColor.fromRgbF(*sc_rgb).name())
    surf_color_row.addWidget(surf_color_btn)
    surf_color_row.addStretch(1)
    surf_lay.addWidget(surf_color_row_w)

    def pick_surface_color():
        cur = QColor.fromRgbF(*canvas._surface_color)
        c = QColorDialog.getColor(cur, dlg, "分子表面颜色")
        if c.isValid():
            paint_btn(surf_color_btn, c.name())
            canvas.set_surface_color((c.red() / 255.0, c.green() / 255.0, c.blue() / 255.0))
    surf_color_btn.clicked.connect(pick_surface_color)

    esp_hint_w = QWidget()
    esp_hint_l = QHBoxLayout(esp_hint_w)
    esp_hint_l.setContentsMargins(0, 0, 0, 0)
    esp_hint_l.setSpacing(8)
    lbl_eh = QLabel("静电势色带")
    lbl_eh.setStyleSheet(f"color:{TXT}; font-size:12px;")
    lbl_eh.setFixedWidth(78)
    esp_hint_l.addWidget(lbl_eh)
    esp_bar = QLabel("负 (红)  ·  0 (白)  ·  正 (蓝) · 同步生成 _esp.cube")
    esp_bar.setStyleSheet(
        "font-size:11px; color:#1E293B; padding:3px 8px; border-radius:4px;"
        " border:1px solid #CBD5E1;"
        " background: qlineargradient(x1:0, y1:0, x2:1, y2:0,"
        "   stop:0 #FCA5A5, stop:0.5 #FFFFFF, stop:1 #93C5FD);")
    esp_hint_l.addWidget(esp_bar, 1)
    surf_lay.addWidget(esp_hint_w)

    op_row = QHBoxLayout()
    op_row.setContentsMargins(0, 0, 0, 0)
    op_row.setSpacing(8)
    lbl_op = QLabel("表面透明度")
    lbl_op.setStyleSheet(f"color:{TXT}; font-size:12px;")
    lbl_op.setFixedWidth(78)
    op_row.addWidget(lbl_op)
    s_surf_trans = QSlider(Qt.Horizontal)
    s_surf_trans.setRange(0, 95)
    init_trans = int(round((1.0 - float(canvas._surface_opacity)) * 100))
    s_surf_trans.setValue(max(0, min(95, init_trans)))
    lbl_trans_val = QLabel(f"{s_surf_trans.value()}%")
    lbl_trans_val.setStyleSheet(f"color:{TXT_DIM}; font-size:11px; min-width:34px;")
    lbl_trans_val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)

    def on_trans_changed(val: int):
        lbl_trans_val.setText(f"{val}%")
        if not suspend["on"]:
            canvas.set_surface_opacity(max(0.05, 1.0 - val / 100.0))

    s_surf_trans.valueChanged.connect(on_trans_changed)
    op_row.addWidget(s_surf_trans, 1)
    op_row.addWidget(lbl_trans_val)
    surf_lay.addLayout(op_row)

    fq_row = QHBoxLayout()
    fq_row.setContentsMargins(0, 0, 0, 0)
    fq_row.setSpacing(8)
    lbl_fq = QLabel("表面精细度")
    lbl_fq.setStyleSheet(f"color:{TXT}; font-size:12px;")
    lbl_fq.setFixedWidth(78)
    fq_row.addWidget(lbl_fq)
    surf_qual = QComboBox()
    for qk, qinfo in SURFACE_QUALITIES.items():
        surf_qual.addItem(qinfo["label"], qk)
    surf_qual.setCurrentIndex(max(0, surf_qual.findData(canvas._surface_quality)))
    surf_qual.currentIndexChanged.connect(
        lambda _: (None if suspend["on"] else canvas.set_surface_quality(surf_qual.currentData())))
    fq_row.addWidget(surf_qual, 1)
    surf_lay.addLayout(fq_row)

    lay.addWidget(surf_opts)

    def _sync_surf_opts():
        kind_now = surface.currentData()
        surf_opts.setVisible(kind_now is not None)
        surf_color_row_w.setVisible(kind_now is not None and kind_now != "esp")
        esp_hint_w.setVisible(kind_now == "esp")
        dlg.adjustSize()

    def _on_surface_kind_changed(_idx):
        _sync_surf_opts()
        if not suspend["on"]:
            canvas.set_surface(surface.currentData())

    surface.currentIndexChanged.connect(_on_surface_kind_changed)
    _sync_surf_opts()

    hb = QHBoxLayout()
    hb.addStretch(1)
    def _on_reset():
        canvas.reset_appearance()
        _notify_changed(preset=canvas.display_preset, appearance_patch=dict(canvas.appearance))
        dlg.close()
        reopen_fn()

    btn_reset = QPushButton("恢复默认")
    style_btn_fn(btn_reset)
    btn_reset.clicked.connect(_on_reset)
    hb.addWidget(btn_reset)
    btn_close = QPushButton("关闭")
    style_btn_fn(btn_close)
    btn_close.clicked.connect(dlg.close)
    hb.addWidget(btn_close)
    lay.addLayout(hb)

    def choose_preset(_index):
        key = preset.currentData()
        canvas.set_display_preset(key, force=True)
        if key in STYLE_PRESETS:
            preset.setToolTip(STYLE_PRESETS[key]["tip"])
        values = canvas.appearance
        suspend["on"] = True
        combo.setCurrentIndex(combo.findData(values["scheme"]))
        s_atom.setValue(round(values["atom_scale"] * 100))
        s_bond.setValue(round(values["bond_radius"] * 1000))
        bond_rgb = values["bond_color"]
        cb_follow.setChecked(bond_rgb is None)
        paint_btn(bond_btn, QColor.fromRgbF(*bond_rgb).name() if bond_rgb else "#94A3B8")
        paint_btn(btn_bg, values["bg"])
        paint_btn(mono_btn, QColor(*values["mono_color"]).name())
        publication.setChecked(values["publication"])
        suspend["on"] = False
        _notify_changed(preset=key, appearance_patch=dict(values))

    preset.currentIndexChanged.connect(choose_preset)
    dlg.show()
    return dlg
