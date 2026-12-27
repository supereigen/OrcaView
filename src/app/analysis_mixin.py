# -*- coding: utf-8 -*-
"""app.analysis_mixin —— MainWindow 的「分析结果展示」mixin。

把光谱面板（NMR/振动/Raman/UV-Vis）、振动动画、属性着色 + 色标、能量曲线
(opt/IRC) 从 app/main.py 拆出来，缓解 God Object。方法用 self.* 状态（由
MainWindow.__init__ 定义），运行时绑定到 MainWindow 实例。

任务书 3.2：app 只做调度；本 mixin 仍是调度层（组织各模块的展示），不含业务逻辑。
"""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QDockWidget, QStackedWidget, QTabWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from app import theme
from core.i18n import attach_retranslator, tr


class _SqueezeTabWidget(QTabWidget):
    """标签页窄时可滚动省略，且最小尺寸极低——让整个 dock 挤到只剩当前标签。"""

    def minimumSizeHint(self):
        return QSize(16, 36)

class AnalysisMixin:
    """分析结果展示：结果菜单 / 光谱面板 / 振动动画 / 属性着色 / 能量曲线。"""

    # ---------------------------------------------------------------- 结果菜单

    def _find_molden_for_current(self):
        """为当前文档找关联的 .molden 文件（同名 .molden / .molden.input / *.molden*）；无则 None。"""
        p = getattr(self, "_current_path", None)
        if not p:
            return None
        import glob
        import os
        base = os.path.splitext(p)[0]
        for cand in (p, base + ".molden", base + ".molden.input"):
            if os.path.isfile(cand) and cand.lower().endswith(".molden"):
                return cand
        for cand in glob.glob(base + "*.molden*"):
            if os.path.isfile(cand):
                return cand
        return None

    def _populate_results_menu(self, menu) -> None:
        """向右键「结果查看」子菜单**全量**注入条目；输出里没有的灰态（老板要求默认全显示）。

        常用结果扁平排列（不加横线分隔）；「数值表」横线分隔后集中收起（不常用）。
        """
        data = getattr(self, "_meta", {}) or {}
        nmr = bool(data.get("nmr") or data.get("nmr_2d"))
        vib = bool(data.get("frequencies") or data.get("normal_modes"))
        ir = any(mode.get("intensity") is not None and not mode.get("imaginary")
                 for mode in (data.get("frequencies") or ()))
        raman = bool(data.get("raman"))
        uv = bool(data.get("uvvis") or data.get("uvvis_soc"))
        ecd = bool(data.get("ecd"))
        has_opt = bool(data.get("is_opt"))
        has_ts = bool(data.get("is_ts"))
        has_irc = bool(data.get("is_irc"))
        available = self._sync_result_actions()

        def add(label, enabled, fn):
            act = menu.addAction(label)
            act.setEnabled(enabled)
            act.triggered.connect(fn)
            return act

        # 常用结果：扁平排列，不加分隔线
        add(tr("分子轨道"), "orbitals" in available,
            lambda checked=False: self._show_result_tab("orbitals"))
        add(tr("分子表面"), "surfaces" in available, lambda: self._on_sidebar_action("result_surfaces"))
        add(tr("优化曲线"), has_opt, lambda: self._show_result_tab("opt"))
        add(tr("频率分析"), vib, lambda: self._show_dock_tab(1))
        add(tr("过渡态优化"), has_ts, lambda: self._show_result_tab("opt"))
        add(tr("内禀反应路径"), has_irc, lambda: self._show_result_tab("opt"))
        add(tr("红外光谱"), ir, lambda: self._open_spectrum("IR"))
        add(tr("拉曼光谱"), raman, lambda: self._open_spectrum("Raman"))
        add(tr("紫外可见光谱"), uv or ecd, lambda: self._open_spectrum("UV-Vis"))
        add(tr("核磁共振"), nmr, lambda: self._show_dock_tab(0))
        has_det_thermo = bool(
            getattr(self, "vib_panel", None) is not None
            and hasattr(self.vib_panel, "has_thermo_context")
            and self.vib_panel.has_thermo_context()
        )
        add(tr("热力学与组合计算"), bool(data.get("thermochemistry") or data.get("composite_thermochemistry") or has_det_thermo),
            lambda: self._on_sidebar_action("thermo"))
        add(tr("计算资源与执行详情"), bool(data.get("memory_modules") or data.get("nprocs") or data.get("timings")),
            lambda: self._on_sidebar_action("compute"))
        add(tr("分子动力学轨迹"), bool(data.get("is_md") or data.get("md_steps")),
            lambda: self._on_sidebar_action("md"))
        add(tr("电磁与磁共振性质"),
            bool(data.get("polarizability") or data.get("magnetizability") or data.get("epr")),
            lambda: self._on_sidebar_action("em_props"))

        # 数值表（不常用）：横线分隔后集中收起
        menu.addSeparator()
        sub = menu.addMenu(tr("数值表"))
        sub.addAction(tr("分子 / 原子 / 键性质"), self._open_properties)
        sub.addAction(tr("NMR 位移与耦合表"), lambda: self._show_dock_tab(0)).setEnabled(nmr)
        sub.addAction(tr("振动频率表"), lambda: self._show_dock_tab(1)).setEnabled(vib)
        sub.addAction(tr("Raman 表"), lambda: self._show_dock_tab(2)).setEnabled(raman)
        sub.addAction(tr("UV-Vis / ECD 表"), lambda: self._show_dock_tab(3)).setEnabled(uv or ecd)
        sub.addAction(tr("热化学"), lambda: self._show_dock_tab(4)).setEnabled(
            bool(data.get("thermochemistry") or has_det_thermo))

        # 属性着色（电荷 / 自旋布居 → 原子颜色 + color bar，与电荷面板口径完全一致）
        charges = data.get("charges") or {}
        nbo_charges = charges.get("nbo") or (data.get("nbo") or {}).get("charges") or []
        color_kinds = []
        if nbo_charges:
            color_kinds.append(("NBO 电荷", "nbo"))
        if charges.get("hirshfeld"):
            color_kinds.append(("Hirshfeld 电荷", "hirshfeld"))
        if charges.get("mulliken"):
            color_kinds.append(("Mulliken 电荷", "mulliken"))
        if charges.get("loewdin"):
            color_kinds.append(("Löwdin 电荷", "loewdin"))
        if charges.get("mbis"):
            color_kinds.append(("MBIS 电荷", "mbis"))
        if any(abs(float(s.get("spin", 0.0))) > 1e-6 for s in (data.get("spin_population") or [])):
            color_kinds.append(("自旋布居", "spin"))
        col = sub.addMenu(tr("原子着色"))
        for label, kind in color_kinds:
            col.addAction(tr(label), lambda checked=False, k=kind: self._color_by(k))
        mode = self._selected_vibration_mode()
        displacement_menu = col.addMenu(tr("所选模式的位移幅度"))
        displacement_menu.setEnabled(mode is not None)
        for label, scale in (("线性", "linear"), ("对数", "log"), ("95% 分位上限", "p95")):
            displacement_menu.addAction(tr(label), lambda checked=False, key=scale:
                                       self._color_displacement(key))
        col.addSeparator()
        col.addAction(tr("恢复元素配色"), self._clear_color).setEnabled(
            self.canvas is not None and self.canvas._attr_colors is not None)
        dipole = sub.addAction(tr("分子偶极矩矢量"), self._toggle_dipole)
        dipole.setEnabled(bool(data.get("dipole")))
        dipole.setCheckable(True)
        dipole.setChecked(self.canvas is not None and self.canvas._dipole_arrow is not None)

    def _open_properties(self) -> None:
        """分子/原子/键性质（化学式/分子量 + 偶极矩/电荷/自旋布居/键级）。"""
        from modules.structure_editor.properties import build_properties_dialog
        from modules.structure_editor.model import Atom, Structure
        struct = None
        if self.canvas is not None and len(self.canvas.symbols):
            atoms = [Atom(s, float(c[0]), float(c[1]), float(c[2]))
                     for s, c in zip(self.canvas.symbols, self.canvas.coords)]
            struct = Structure(atoms)
        dlg = build_properties_dialog(self, struct=struct,
                                      parse_data=getattr(self, "_meta", {}) or {})
        dlg.exec_()

    # ---------------------------------------------------------------- 属性着色

    def _selected_vibration_mode(self):
        panel = getattr(self, "vib_panel", None)
        row = panel.current_index() if panel is not None else None
        modes = getattr(self, "_vib_modes", ())
        if row is None or row >= len(modes) or not modes[row].can_animate:
            return None
        return modes[row]

    def _color_displacement(self, scale):
        from vendor.orcaview.colormap import lookup

        mode = self._selected_vibration_mode()
        if mode is None or self.canvas is None or len(mode.vectors) != len(self.canvas.symbols):
            return
        vals = np.linalg.norm(mode.vectors, axis=1)
        lut = np.linspace((0.91, 0.95, 1.0), (0.12, 0.29, 0.71), 256)
        vmax = float(np.percentile(vals, 95) if scale == "p95" else vals.max()) or 1.0
        ticks = None
        if scale == "log":
            mapped = np.log1p(99 * vals / vmax) / np.log(100)
            midpoint = vmax * 9 / 99
            ticks = [(0.0, 0.0), (midpoint, 0.5), (vmax, 1.0)]
        else:
            mapped = vals / vmax
        self.canvas.set_attribute_colors(lookup(lut, mapped))
        self._show_colorbar(lut, 0.0, vmax, f"模式 {mode.index}", "Å", ticks=ticks)
        description = {"linear": "线性", "log": "对数", "p95": "超过 P95 的值使用最高颜色"}
        self.lbl_status.setText(
            f"模式 {mode.index} 的位移幅度 · 峰值按 1 Å 归一化 · {description[scale]}")

    def _toggle_dipole(self):
        if self.canvas is None:
            return
        if self.canvas._dipole_arrow is not None:
            self.canvas.set_dipole(None)
            self.lbl_status.setText(tr("已隐藏分子偶极矩"))
            return
        data = self._meta.get("dipole") or {}
        if not data:
            return
        vector = [data[key] for key in ("x", "y", "z")]
        self.canvas.set_dipole(vector)
        x, y, z = (value * 2.541746 for value in vector)
        self.lbl_status.setText(tr("分子偶极矩 (D)") + f"  X {x:+.3f}  Y {y:+.3f}  Z {z:+.3f}")

    def _color_by(self, kind: str) -> None:
        """按属性给原子着色 + color bar（电荷 / 自旋布居）。"""
        from core.table_colors import get_charge_polarity_summary
        from vendor.orcaview.colormap import get_charge_lut, map_diverging
        data = getattr(self, "_meta", {}) or {}
        if self.canvas is None or not len(self.canvas.symbols):
            return
        n = len(self.canvas.symbols)
        values = np.zeros(n)
        if kind == "spin":
            rows = data.get("spin_population") or []
            title, unit = tr("自旋布居"), ""
        elif kind == "nbo":
            rows = (data.get("charges") or {}).get("nbo") or (data.get("nbo") or {}).get("charges") or []
            title, unit = "NBO", "e"
        else:
            key_map = {
                "hirshfeld": ("hirshfeld", "Hirshfeld"),
                "mulliken": ("mulliken", "Mulliken"),
                "loewdin": ("loewdin", "Löwdin"),
                "mbis": ("mbis", "MBIS"),
            }
            key, title = key_map[kind]
            rows = (data.get("charges") or {}).get(key) or []
            unit = "e"
        field = "spin" if kind == "spin" else "charge"
        base = min((int(r.get("index", 0)) for r in rows),default=0)
        if (
            len(rows) != n
            or {r.get("index") for r in rows} != set(range(base, base + n))
            or any(r.get(field) is None for r in rows)
        ):
            self.lbl_status.setText(tr("电荷表不完整，无法着色。"))
            return
        for r in rows:
            idx = int(r.get("index", 0))-base
            if 0 <= idx < n:
                values[idx] = float(r.get(field, 0.0))
        vmax = float(np.abs(values).max()) or 1.0
        lut = get_charge_lut()
        neg_lbl, pos_lbl = get_charge_polarity_summary()
        self._last_charge_color_args = ("kind", kind)
        self.canvas.set_attribute_colors(map_diverging(values, vmax=vmax, lut=lut))
        self._show_colorbar(lut, -vmax, vmax, title, unit)
        self.lbl_status.setText(tr("原子着色：{label}（{neg}=负 / {pos}=正，范围 [{lo:+.3f}, {hi:+.3f}] {unit}）",
                                   label=title,neg=neg_lbl,pos=pos_lbl,lo=-vmax,hi=vmax,unit=unit))

    def _clear_color(self) -> None:
        """恢复元素配色（同时清除属性着色与 ESP 表面着色）。"""
        if self.canvas is not None:
            self.canvas.set_attribute_colors(None)
            if getattr(self.canvas, "_surface_kind", None) == "esp":
                self.canvas.set_surface(None)
        self._hide_colorbar()
        self.lbl_status.setText(tr("已取消着色并恢复默认元素配色"))

    def _show_colorbar(self, lut, vmin: float, vmax: float,
                       title: str, unit: str, *, ticks=None) -> None:
        if getattr(self, "colorbar", None) is not None:
            self.colorbar.set_data(lut, vmin, vmax, title=title, unit=unit, ticks=ticks,
                                   compact=unit in ("e", "μ_B"))
            self.colorbar.show()

    def _hide_colorbar(self) -> None:
        if getattr(self, "colorbar", None) is not None:
            self.colorbar.hide()

    # ---------------------------------------------------------------- 光谱

    def _show_dock_tab(self, idx_or_id: int | str) -> None:
        """把右侧统一结果栏切到指定功能标签页并显示（即便之前被关闭也可一键找回）。"""
        legacy = {0: "nmr", 1: "vib", 2: "raman", 3: "uvvis", 4: "thermo"}
        tid = legacy.get(idx_or_id, str(idx_or_id)) if isinstance(idx_or_id, int) else str(idx_or_id)
        if hasattr(self, "_show_result_tab"):
            self._show_result_tab(tid)

    def _close_spectrum(self):
        from shiboken6 import isValid
        win = getattr(self, "_spectrum_win", None)
        self._spectrum_win = self._spectrum_source = None
        if win is not None and isValid(win):
            win.close()

    def _position_ir_window(self, window):
        """Align the spectrum frame to the inside of the viewport, leaving the mode table usable."""
        from PySide6.QtCore import QPoint
        from PySide6.QtGui import QGuiApplication
        from shiboken6 import isValid
        if not isValid(self) or not isValid(window) or self._live_spectrum_window() is not window:
            return
        dock=getattr(self,"_v2_priority_dock",None)
        bounds=self.frameGeometry()
        edge=self.mapToGlobal(QPoint(self.width(),0)).x()
        if dock is not None and isValid(dock) and dock.isVisible() and not dock.isFloating():
            edge=dock.mapToGlobal(QPoint(0,0)).x()
        point=QPoint(edge-1,bounds.center().y())
        screen=QGuiApplication.screenAt(point) or self.screen()
        avail=screen.availableGeometry()
        right=max(avail.left(),min(avail.right()+1,edge))
        extra=window.frameGeometry().size()-window.size()
        width=min(window.width(),max(window.minimumWidth(),right-max(bounds.left(),avail.left())-extra.width()))
        height=min(window.height(),min(bounds.height(),avail.height())-extra.height())
        window.resize(width,max(320,height))
        rect=window.frameGeometry()
        left=max(avail.left(),right-rect.width())
        top=max(avail.top(),min(bounds.center().y()-rect.height()//2,avail.bottom()-rect.height()+1))
        window.move(left,top)

    def _open_spectrum(self, start: str | None = None, *, exact=False) -> None:
        from modules.spectrum_viewer import build_specs, open_window
        panel = getattr(self, "nmr_panel", None)
        refs = panel.refs if panel is not None else None
        win = self._live_spectrum_window()
        if not exact and start=="NMR" and panel is not None and panel.combo.currentData()!="ALL":
            from modules.spectrum_viewer.nmr import nmr_specs
            available = win.specs if win else nmr_specs(self._meta, refs)
            start = next((k for k,s in available.items() if s.get("nucleus")==panel.combo.currentData()),start)
        if win is not None and win.isVisible() and (not start or start in win.specs):
            if start:
                from PySide6.QtCore import Qt
                idx = win.combo.findData(start, role=Qt.UserRole+1)
                if idx >= 0:
                    switch_to_ir=start=="IR" and win.current_spec_name()!="IR"
                    win.combo.setCurrentIndex(idx)
                    if switch_to_ir:
                        self._position_ir_window(win)
                self._sync_spectrum_to_mode()
            win.raise_()
            win.activateWindow()
            return
        self._close_spectrum()
        specs = build_specs(getattr(self, "_meta", {}) or {}, nmr_references=refs)
        if not specs:
            return
        page = getattr(self, "_spectrum_pages", {}).get("nmr")
        if hasattr(page, "specs"):
            for key, spec in page.specs.items():
                if key in specs and spec.get("nmr"):
                    specs[key] = dict(spec)
        self._spectrum_source = self._meta
        self._spectrum_win = win = open_window(specs, parent=self, start=start)
        if win.current_spec_name()=="IR":
            from PySide6.QtCore import QTimer
            self._position_ir_window(win)
            QTimer.singleShot(0,win,lambda:self._position_ir_window(win))
        win.allow_nmr_partner = bool(self._meta.get("geometry") and self._meta.get("nmr"))
        win.nmrPartnerRequested.connect(lambda: self._choose_nmr_partner(win))
        def synced(name, updated, data=self._meta):
            if self._meta is data and self._live_spectrum_window() is win and hasattr(page, "refresh"):
                page.refresh(updated, prefer=name if updated.get(name, {}).get("nucleus") else None)
        win.nmrChanged.connect(synced)
        self._track_child_window(win)
        owner = id(win)

        def detached(*_):
            if id(getattr(self, "_spectrum_win", None)) == owner:
                self._spectrum_win = self._spectrum_source = None

        win.destroyed.connect(detached)
        panel = getattr(self, "vib_panel", None)
        if panel is not None:
            win.set_frequency_scale(panel.freq_scale())
        def linked(curve, data=self._meta):
            if self._meta is not data or self._live_spectrum_window() is not win:
                return
            curves = data.get("esd_curves", [])
            data["esd_curves"] = [curve] + [c for c in curves if c.get("root") != curve.get("root")]
            data["esd"]["state"] = "ready"
            page = getattr(self, "_spectrum_pages", {}).get("esd")
            if page is not None:
                page.refresh(build_specs(data))

        win.curveLoaded.connect(linked)
        win.peakActivated.connect(self._on_spectrum_peak)
        win.calcInputRequested.connect(lambda p: self._open_job_submit(preset_calc=p))
        self._sync_spectrum_to_mode()

    def _live_spectrum_window(self):
        from shiboken6 import isValid
        win = getattr(self, "_spectrum_win", None)
        if (win is not None and isValid(win)
                and getattr(self, "_spectrum_source", None) is self._meta):
            return win
        return None

    def _on_spectrum_peak(self, spec_name: str, pid) -> None:
        """光谱中选中谱线 → 振动模式 / NMR 原子联动。"""
        if pid is None:
            return
        win = self._live_spectrum_window()
        spec = (getattr(win, "specs", None) or {}).get(spec_name) or {}
        kind = spec.get("id_kind")
        if kind == "mode" and getattr(self, "vib_panel", None) is not None:
            self._syncing_spectrum = True
            try:
                if self.vib_panel.select_mode(int(pid)):
                    self._show_dock_tab("vib")
            finally:
                self._syncing_spectrum = False
        elif kind == "atom" and self.canvas is not None:
            atoms = list(pid) if isinstance(pid, (tuple, list)) else [int(pid)]
            if all(0 <= idx < len(self.canvas.symbols) for idx in atoms):
                self._select_nmr_atoms(atoms)

    def _sync_spectrum_to_mode(self) -> None:
        if getattr(self, "_syncing_spectrum", False):
            return
        win = self._live_spectrum_window()
        panel = getattr(self, "vib_panel", None)
        mode = panel.current_mode() if panel is not None else None   # 仅有频率无位移的模式也联动
        if win is not None and mode is not None and hasattr(win, "highlight_peak_id"):
            win.highlight_peak_id(mode.index)

    def _on_vib_freq_scale(self, value: float, panel=None) -> None:
        if panel is not None and panel is not getattr(self, "vib_panel", None):
            return   # 非当前文档的面板（或其热力学窗口）不影响当前光谱窗口
        win = self._live_spectrum_window()
        if win is not None and hasattr(win, "set_frequency_scale"):
            win.set_frequency_scale(float(value))
        for key in ("raman", "other_spectra"):
            page = getattr(self, "_spectrum_pages", {}).get(key)
            if hasattr(page, "_changed"):
                page.scale = float(value)
                page._changed()
        pp = getattr(self, "_v2_priority_panel", None)
        if pp is not None and hasattr(pp, "widget_for_tab"):
            w_th = pp.widget_for_tab("thermo", create=False)
            if w_th is not None and hasattr(w_th, "set_freq_scale"):
                w_th.set_freq_scale(float(value))

    def _open_detailed_thermo(self) -> None:
        """从侧栏「热力学」统一入口展开完整的频率校正与热力学分析窗口。"""
        panel = getattr(self, "vib_panel", None)
        if panel is not None and hasattr(panel, "open_thermo_dialog"):
            panel.open_thermo_dialog()

    def _on_vib_arrow_scale(self, value: float) -> None:
        from core import settings as _settings
        _settings.set("vib_arrow_scale", float(value))
        self._sync_vib_vectors()

    def _vib_thermo_context(self, data: dict) -> dict | None:
        geometry = data.get("geometry") or []
        freqs = [f for f in (data.get("frequencies") or []) if f.get("freq") is not None]
        if not geometry or not freqs:
            return None
        # 多作业输出中几何与频率可能来自不同作业：3N 个模式与原子数不符时不提供重算
        if len(freqs) != 3 * len(geometry):
            return None
        thermo = (data.get("thermochemistry") or [None])[-1] or {}
        e_el = thermo.get("electronic_energy_eh")
        if e_el is None:
            e_el = data.get("final_energy") if isinstance(data.get("final_energy"), (int, float)) else None
        try:
            mult = int(data.get("multiplicity") or 1)
        except (TypeError, ValueError):
            mult = 1
        return {
            "symbols": [a["symbol"] for a in geometry],
            "coords": [[float(a["x"]), float(a["y"]), float(a["z"])] for a in geometry],
            "frequencies": freqs,
            "electronic_energy_eh": e_el,
            "multiplicity": mult,
            "symmetry_number": thermo.get("symmetry_number"),
            "point_group": thermo.get("point_group"),
            "reference": thermo or None,
            "masses": data.get("atomic_masses"),   # .hess 的同位素质量；无则用元素标准质量
        }

    def _build_spectra_panel(self):
        """左侧数据 dock（挂在内部 _workspace 下，位于顶栏和 Chrome 标签栏之下）。"""
        parent = getattr(self, "_workspace", None) or self
        self.spectra_panel = QDockWidget("数据", parent)
        self.spectra_panel.setObjectName("spectraDock")
        self.spectra_panel.setFeatures(
            QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetFloatable
            | QDockWidget.DockWidgetClosable)
        self.spectra_panel.setAllowedAreas(
            Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        self.spectra_panel.setMinimumWidth(0)

        self._spectra_stack = QStackedWidget()
        self._spectra_stack.setMinimumWidth(0)
        self.spectra_panel.setWidget(self._spectra_stack)
        self.spectra_panel.hide()

        # Each document binds its own widgets. A second, unused set is expensive
        # on the first paste and would stay alive for the entire session.
        self._bind_spectra_bundle(None)

    def _create_spectra_bundle(self, data) -> dict:
        """为单个标签页创建独立的数据面板组件（切换标签时 QStackedWidget 秒切，零重建）。"""
        from display.value_table import SpectrumTable
        body = QWidget()
        body.setObjectName("spectraPanel")
        body.setMinimumWidth(0)
        body.setStyleSheet(
            f"QWidget#spectraPanel {{ background: {theme.SURFACE_2}; }}")
        v = QVBoxLayout(body)
        v.setContentsMargins(0, 4, 0, 0)
        v.setSpacing(0)

        tabs = _SqueezeTabWidget()
        tabs.setMinimumWidth(0)
        tabs.setUsesScrollButtons(True)     # 变窄时标签可滚动/省略，只留当前标签
        tabs.setElideMode(Qt.ElideRight)
        tabs.setStyleSheet("QTabWidget::pane { border: none; }")

        nmr_panel = nmr_table = vib_panel = raman_table = uv_table = None
        if data.get("nmr") or data.get("nmr_2d"):
            from display.nmr_panel import NmrPanel
            nmr_panel = NmrPanel(data)
            nmr_table = nmr_panel.table
            nmr_panel.atomsSelected.connect(self._select_nmr_atoms)
            nmr_panel.labelsChanged.connect(lambda: self._sync_nmr_3d_labels(nmr_panel._nmr_state))
            nmr_panel.referenceEdited.connect(lambda: self._nmr_reference_edited(nmr_panel))
            nmr_panel.spectrumRequested.connect(self._open_spectrum)

        if data.get("frequencies") or data.get("raman") or data.get("thermochemistry"):
            from modules.vibration_viewer import VibrationPanel
            vib_panel = VibrationPanel()
            vib_panel.stateChanged.connect(self._on_vibration_changed)
            vib_panel.saveRequested.connect(lambda p=vib_panel: self._vibration_output(p, False))
            vib_panel.inputRequested.connect(lambda p=vib_panel: self._vibration_output(p, True))
            vib_panel.jumpLastFrameRequested.connect(self._jump_to_last_frame_for_vib)
            vib_panel.vectorsVisibilityChanged.connect(self._on_vib_vectors_toggled)
            from core import settings as _settings
            vib_panel.chk_vectors.setChecked(bool(_settings.get("vib_vectors_on", True)))
            try:
                vib_panel.spin_arrow.setValue(float(_settings.get("vib_arrow_scale", 1.0)))
            except (TypeError, ValueError):
                pass
            vib_panel.currentModeChanged.connect(self._sync_vib_vectors)
            vib_panel.currentModeChanged.connect(self._sync_spectrum_to_mode)
            vib_panel.arrowScaleChanged.connect(self._on_vib_arrow_scale)
            vib_panel.scaleChanged.connect(lambda v, p=vib_panel: self._on_vib_freq_scale(v, p))
            vib_panel.spectrumRequested.connect(lambda: self._open_spectrum("IR"))
            tabs.addTab(vib_panel, tr("振动"))

        if data.get("raman"):
            raman_table = SpectrumTable(4)
            raman_table.set_header_sources(["模式", "频率 /cm⁻¹", "活性", "去偏振"])
            raman_table.cellClicked.connect(self._on_raman_clicked)

        if data.get("uvvis"):
            uv_table = SpectrumTable(6)
            uv_table.set_header_sources(["跃迁", "λ /nm", "E /eV", "fosc", "R (CD)", "主轨道跃迁"])
            uv_table.horizontalHeaderItem(5).setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)

        from modules.spectrum_viewer import build_specs
        from modules.spectrum_viewer.preview import category, SpectrumPage
        specs = build_specs(data, nmr_references=nmr_panel.refs if nmr_panel else None)
        groups = {category(key, spec) for key, spec in specs.items()}
        pages = {}
        for group, label, widget in (("nmr", "NMR", nmr_panel), ("raman","Raman",raman_table),
                                      ("uvvis","UV-Vis",uv_table), ("esd","ESD",None),
                                      ("other_spectra",tr("光谱", _lang="zh_CN"),None)):
            if group in groups:
                page = SpectrumPage(group, specs, widget)
                page.requested.connect(lambda name, host=page: self._open_preview_spectrum(host, name))
                pages[group] = page
            elif widget is not None:
                pages[group] = widget
            else:
                continue
            tabs.addTab(pages[group], tr(label))
        if nmr_panel and hasattr(pages.get("nmr"), "pick"):
            def pick_nucleus():
                page = pages["nmr"]
                key = nmr_panel.combo.currentData()
                pairs = nmr_panel.mode.currentData() == "pairs"
                for name, spec in page.specs.items():
                    if bool(spec.get("is_2d")) == pairs and (
                            pairs or key == "ALL" or spec.get("nucleus") == key):
                        page.pick.setCurrentIndex(page.pick.findData(name))
                        break
            nmr_panel.combo.currentIndexChanged.connect(pick_nucleus)
            nmr_panel.mode.currentIndexChanged.connect(pick_nucleus)
        attach_retranslator(tabs)
        v.addWidget(tabs)
        return {
            "body": body,
            "tabs": tabs,
            "nmr_panel": nmr_panel,
            "nmr_table": nmr_table,
            "vib_panel": vib_panel,
            "raman_table": raman_table,
            "uv_table": uv_table,
            "spectrum_pages": pages,
        }

    def _open_preview_spectrum(self, page, name):
        if page in getattr(self, "_spectrum_pages", {}).values():
            self._open_spectrum(name, exact=True)

    def _bind_spectra_bundle(self, bundle: dict | None) -> None:
        self._spectrum_pages = bundle.get("spectrum_pages", {}) if bundle else {}
        if bundle is None:
            self.spectra_tabs = self.nmr_panel = self.nmr_table = None
            self.vib_panel = self.raman_table = self.uv_table = None
            return
        self._spectra_stack.setCurrentWidget(bundle["body"])
        self.spectra_tabs = bundle["tabs"]
        self.nmr_panel = bundle["nmr_panel"]
        self.nmr_table = bundle["nmr_table"]
        self.vib_panel = bundle["vib_panel"]
        self.raman_table = bundle["raman_table"]
        self.uv_table = bundle["uv_table"]

    def _select_nmr_atoms(self, indices):
        if self.canvas is None:
            return
        indices = [i for i in indices if isinstance(i,int) and 0<=i<len(self.canvas.symbols)]
        if indices:
            self.canvas.selected = indices
            self.canvas._draw_selection()

    def _prepare_spectra_bundle(self, doc, data):
        if self._workspace is None:
            self._build_view()
        if not doc.get("spectra_bundle"):
            bundle = self._create_spectra_bundle(data)
            self._spectra_stack.addWidget(bundle["body"])
            doc["spectra_bundle"] = bundle
        self._bind_spectra_bundle(doc["spectra_bundle"])

    def _show_spectra(self, data: dict) -> None:
        """按解析结果填充 NMR / 振动 / Raman / UV-Vis；全无则隐藏。"""
        self._stop_vibration()
        nmr = data.get("nmr") or []
        raman = data.get("raman") or []
        uvvis = data.get("uvvis") or []
        from modules.vibration_viewer import build_modes
        prepared = data.pop("_prepared_modes", None)
        self._vib_modes = prepared if prepared is not None else build_modes(data)
        extra = any(data.get(k) for k in ("uvvis_soc","ecd","esd","fluorescence","phosphorescence","vcd","xas","xps"))
        if not (extra or nmr or data.get("nmr_2d") or raman or uvvis or self._vib_modes or data.get("thermochemistry")):
            return
        if self.vib_panel is None:
            doc = self._doc_by_path(None)
            if doc is None:
                return
            self._prepare_spectra_bundle(doc, data)
        if self._vib_modes:
            self.vib_panel.set_modes(self._vib_modes)
            # 打开文件时保持原结构（不自动位移/播放，避免“怎么一打开就变形”）
            self._stop_vibration()
        if hasattr(self.vib_panel, "set_thermo_context"):
            try:
                self.vib_panel.set_thermo_context(
                    self._vib_thermo_context(data) if self._vib_modes else None)
            except (KeyError, TypeError, ValueError):
                self.vib_panel.set_thermo_context(None)

        if self.nmr_panel is not None:
            self.nmr_panel.refresh()

        if self.raman_table is not None:
            self._populate_raman_table(raman)
        if self.uv_table is not None:
            self._populate_uv_table(uvvis, data.get("ecd") or [])

        # 所有结果标签统一交由右侧单一 PriorityResultPanel 顶部标签页管理，左侧绝不再显示数据 dock
        if getattr(self, "spectra_panel", None) is not None:
            self.spectra_panel.hide()

    def _populate_raman_table(self, raman: list[dict]) -> None:
        from PySide6.QtGui import QColor
        from core.table_colors import intensity_colors, is_enabled
        coloring = is_enabled() if raman else False
        self._raman_rows = list(raman or [])
        max_act = max((float(s.get("activity") or 0.0) for s in self._raman_rows), default=0.0)
        rows = self._raman_rows
        def render_row(r):
            cells = []
            s = rows[r]
            act = float(s["activity"])
            vals = (str(s["mode"]), f"{s['freq']:.2f}",
                    f"{act:.3f}", f"{s['depolarization']:.3f}")
            for c, val in enumerate(vals):
                item = QTableWidgetItem(val)
                item.setTextAlignment(Qt.AlignCenter)
                item.setToolTip(val)
                if c == 2:
                    cols = intensity_colors(act, max_act, enabled=coloring)
                    if cols is not None:
                        item.setBackground(QColor(*cols[0]))
                        item.setForeground(QColor(*cols[1]))
                cells.append(item)
            cells[0].setData(Qt.UserRole, s["mode"])
            return cells
        self.raman_table.replace_rows(len(rows), render_row)

    def _populate_uv_table(self, uvvis: list[dict], ecd: list[dict]) -> None:
        from PySide6.QtGui import QColor
        from core.table_colors import diverging_colors, intensity_colors, is_enabled, get_charge_preset_key, is_charge_inverted
        coloring = is_enabled() if uvvis else False
        palette = dict(preset=get_charge_preset_key(), inverted=is_charge_inverted()) if ecd else {}
        self._uv_rows = list(uvvis or [])
        self._ecd_rows = list(ecd or [])
        rows = self._uv_rows
        from core.absorption import transition_key
        from collections import Counter

        keys = Counter(transition_key(row) for row in self._ecd_rows)
        uv_keys = Counter(transition_key(row) for row in self._uv_rows)
        rot_by_state={}
        for e in self._ecd_rows:
            key=transition_key(e)
            if key and keys[key]==uv_keys[key]==1 and e.get("rot_strength") is not None and e.get("transition"):
                rot_by_state[key]=float(e["rot_strength"])

        max_fosc = max((float(s["fosc"]) for s in self._uv_rows if s.get("fosc") is not None), default=0.0)
        max_rot = max((abs(v) for v in rot_by_state.values()), default=0.0)
        has_dom = any(bool(s.get("dominant")) for s in self._uv_rows)
        def render_row(r):
            cells = []
            s = rows[r]
            fosc = s.get("fosc")
            f_txt = tr("禁阻") if fosc is None else f"{fosc:z.4g}"
            st = transition_key(s)
            rot = rot_by_state.get(st) if st is not None else None
            r_txt = (f"{rot:z.4g}" if rot is not None else "—")
            dom_txt = str(s.get("dominant") or "—")
            label = s["transition"].replace(" -> ", "→")
            vals = (label, f"{s['wavelength_nm']:.1f}",
                    f"{s['energy_ev']:.3f}", f_txt, r_txt, dom_txt)
            details = (s["transition"], s["wavelength_nm"], s["energy_ev"], fosc, rot, dom_txt)
            for c, val in enumerate(vals):
                item = QTableWidgetItem(val)
                item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter if c == 5 else Qt.AlignCenter)
                item.setToolTip(str(details[c]) if details[c] is not None else val)
                if c == 3 and fosc is not None:
                    cols = intensity_colors(float(fosc), max_fosc, enabled=coloring)
                    if cols is not None:
                        item.setBackground(QColor(*cols[0]))
                        item.setForeground(QColor(*cols[1]))
                elif c == 4 and rot is not None:
                    cols = diverging_colors(rot, max_rot, enabled=coloring, **palette)
                    if cols is not None:
                        item.setBackground(QColor(*cols[0]))
                        item.setForeground(QColor(*cols[1]))
                cells.append(item)
            return cells
        self.uv_table.replace_rows(len(rows), render_row)
        self.uv_table.setColumnHidden(4, not bool(rot_by_state))
        self.uv_table.setColumnHidden(5, not has_dom)

    def _refresh_all_table_colors(self) -> None:
        """响应系统设置「表格数值按化学意义着色」开关即时刷新所有已打开数据表。"""
        if getattr(self, "vib_panel", None) is not None and hasattr(self.vib_panel, "refresh_table_colors"):
            self.vib_panel.refresh_table_colors()
        if hasattr(self, "_raman_rows") and getattr(self, "raman_table", None) is not None:
            self._populate_raman_table(self._meta.get("raman") or [])
        if hasattr(self, "_uv_rows") and getattr(self, "uv_table", None) is not None:
            self._populate_uv_table(self._meta.get("uvvis") or [], self._meta.get("ecd") or [])
        nmr_p = getattr(self, "nmr_panel", None)
        if nmr_p is not None and hasattr(nmr_p, "_nmr_state"):
            nmr_p.refresh()
        pp = getattr(self, "_v2_priority_panel", None)
        if pp is not None and hasattr(pp, "available_tab_ids") and hasattr(pp, "widget_for_tab"):
            for tid in pp.available_tab_ids():
                w = pp.widget_for_tab(tid, create=False)
                if w is not None and hasattr(w, "refresh_table_colors"):
                    w.refresh_table_colors()

    def _choose_nmr_partner(self, win):
        from PySide6.QtWidgets import QFileDialog, QMessageBox
        from shiboken6 import isValid
        from core.tasks import run_in_background
        from core.file_guard import revision
        from modules.spectrum_viewer.nmr_spin import verified_partner
        from parsing.orca_out import parse_orca_out

        if self._live_spectrum_window() is not win:
            return
        path, _ = QFileDialog.getOpenFileName(
            win, tr("选择独立的耦合计算…"), "", "ORCA (*.out *.log)")
        if not path:
            return
        data = self._meta

        def read():
            stamp = revision(path)
            combined = verified_partner(data, parse_orca_out(path))
            if not stamp or revision(path) != stamp:
                raise ValueError(tr("源文件已更改，请重新打开后再保存。"))
            return combined

        def ready(paired, error):
            if not isValid(self) or self._meta is not data or self._live_spectrum_window() is not win:
                return
            win.nmr_details.setEnabled(True)
            if error:
                QMessageBox.warning(win, tr("耦合与等价核"), str(error))
                return
            if self.nmr_panel:
                def accepted():
                    if self._meta is data and self.nmr_panel and self._live_spectrum_window() is win:
                        self.nmr_panel.accept_partner(paired)
                        win.statusBar().showMessage(tr("已载入耦合常数。") + "  " + path, 6000)
                win.update_nmr(paired, self.nmr_panel.refs, accepted=accepted)

        win.nmr_details.setEnabled(False)
        run_in_background(read, on_done=ready)

    def _nmr_reference_edited(self, panel):
        if panel is not self.nmr_panel:
            return
        data = getattr(panel, "paired", self._meta)
        win = self._live_spectrum_window()
        if win is not None:
            win.update_nmr(data, panel.refs)
            return
        page = getattr(self, "_spectrum_pages", {}).get("nmr")
        if hasattr(page, "refresh"):
            from modules.spectrum_viewer.nmr import nmr_specs
            page.refresh(nmr_specs(data, panel.refs))

    def _sync_nmr_3d_labels(self, st: dict) -> None:
        from core.nmr_reference import nucleus, value
        if self.canvas is None or not hasattr(self.canvas,"set_custom_atom_labels"):
            return
        if st.get("panel") is not getattr(self,"nmr_panel",None):
            return
        if not st["chk"].isChecked():
            self.canvas.set_custom_atom_labels(None)
            return
        sel = st["combo"].currentData()
        labels = [""]*len(self.canvas.symbols)
        for r in st["rows"]:
            idx = int(r["index"])
            if (sel=="ALL" or nucleus(r)==sel) and 0<=idx<len(labels):
                x,symbol = value(r,st["refs"])
                labels[idx] = f"{symbol} {x:.2f}"
        self.canvas.set_custom_atom_labels(labels)

    def _on_vib_vectors_toggled(self, on: bool) -> None:
        from core import settings as _settings
        _settings.set("vib_vectors_on", bool(on))
        self._sync_vib_vectors(force_on=on)

    def _sync_vib_vectors(self, *, force_on: bool | None = None) -> None:
        if self.canvas is None or not hasattr(self.canvas, "set_vibration_vectors_visible"):
            return
        panel = getattr(self, "vib_panel", None)
        on = bool(force_on) if force_on is not None else bool(
            panel is not None and getattr(panel, "chk_vectors", None) is not None and panel.chk_vectors.isChecked()
        )
        if not on:
            self.canvas.set_vibration_vectors_visible(False)
            return
        mode = self._selected_vibration_mode()
        if mode is not None and mode.has_vectors:
            scale = panel.arrow_scale() if panel is not None and hasattr(panel, "arrow_scale") else None
            self.canvas.set_vibration_vectors_visible(True, vectors=mode.vectors, scale=scale)
        else:
            self.canvas.set_vibration_vectors_visible(False)

    def _on_raman_clicked(self, row: int, _col: int):
        """点 Raman 表 → 跳到对应振动模式并播放（若该任务有振动数据）。"""
        item = self.raman_table.item(row, 0)
        if item is None:
            return
        mode = item.data(Qt.UserRole)
        self.vib_panel.select_mode(int(mode))

    # ---------------------------------------------------------------- 振动动画

    def _jump_to_last_frame_for_vib(self) -> None:
        if getattr(self, "_frames", None) and self._frame_idx != len(self._frames) - 1:
            self._goto_frame(len(self._frames) - 1)
        elif getattr(self, "vib_panel", None) is not None:
            self.vib_panel.set_motion_available(True)

    def _vibration_output(self, panel, send_to_input):
        if self.vib_panel is not panel or self._editing or self.canvas is None:
            return
        # The panel paused and discarded its draft before emitting the request.
        # Copy the displayed static geometry, not the equilibrium or last OUT frame.
        if send_to_input:
            self._generate_input(list(self.canvas.symbols), self.canvas.coords.copy(),
                                 vibration_geometry=True)
        else:
            self._save_current_structure(force_dialog=True)

    def _on_vibration_changed(self):
        """Build the static centre once. Only the selected mode oscillates."""
        if self.canvas is None or not self.canvas.symbols or self.vib_panel is None or self._editing:
            return
        st = self.vib_panel.state()
        offsets = st["offsets"]
        moving = self.vib_panel.current_mode() if st["playing"] else None
        if moving is not None and (not moving.can_animate or moving.index != st["mode"]):
            moving = None
        if ((offsets or moving) and self.vib_panel.chk_vectors.isChecked()
                and not getattr(self.canvas, "_vib_arrows_on", False)):
            self._sync_vib_vectors()
        modes = [m for m in self._vib_modes if m.can_animate and abs(offsets.get(m.index, 0.)) > 1.e-9]
        if not modes and moving is None:
            self._vib_timer.stop()
            self.canvas.set_animation_mode(False)
            if self._vib_base is not None:
                self.canvas.set_coords(self._vib_base)
            self._vib_base = self._vib_active = self._vib_signature = None
            self._vib_t = 0.
            self.vib_panel.set_stats(0., 0.)
            return

        self.frame_dot_strip.pause()
        if self._vib_base is None:
            self._vib_base = self.canvas.coords.copy()
        center = self._vib_base.copy()
        for mode in modes:
            center += offsets[mode.index] * mode.vectors
        signature = (tuple((m.index, offsets[m.index]) for m in modes), st["mode"])
        if signature != self._vib_signature:
            self._vib_t = 0.
        self._vib_signature = signature
        self._vib_active = (modes, center, moving, st["amplitude"])
        self._vib_timer.stop()
        self.canvas.set_animation_mode(moving is not None)
        self._apply_vibration(animate=moving is not None)
        if moving is not None:
            self._vib_last_tick = None
            self._vib_timer.start()

    def _apply_vibration(self, animate: bool):
        if self._vib_base is None or self._vib_active is None:
            return
        _, center, moving, amplitude = self._vib_active
        from modules.vibration_viewer import displacement_stats
        xyz = center
        motion = None
        if animate and moving is not None:
            import math
            phase = amplitude * math.sin(2. * math.pi * self._vib_t)
            xyz = center + phase * moving.vectors
            if getattr(self.canvas, "_instanced", False):
                motion = (center, moving.vectors, phase)
        self.canvas.set_coords(xyz, motion=motion)
        stats = displacement_stats(xyz - self._vib_base)
        self.vib_panel.set_stats(stats["max"], stats["rms"])

    def _vibration_tick(self):
        if self._vib_base is None or self._vib_active is None:
            self._vib_timer.stop()
            return
        # Vispy drains queued buffer uploads on draw. A minimized or hidden
        # canvas cannot draw, so generating frames would accumulate memory.
        if not self._animation_canvas_visible():
            self._vib_last_tick = None
            return
        import time
        now = time.monotonic()
        then = getattr(self, "_vib_last_tick", None)
        elapsed = min(.06, now - then) if then is not None else .016
        self._vib_last_tick = now
        self._vib_t = (self._vib_t + 1.1 * elapsed) % 1.0e6
        self._apply_vibration(animate=True)

    def _stop_vibration(self, *, keep_offsets=False):
        self._vib_timer.stop()
        if self.canvas is not None and hasattr(self.canvas, "set_animation_mode"):
            self.canvas.set_animation_mode(False)
        if self.canvas is not None and hasattr(self.canvas, "set_vibration_vectors_visible"):
            self.canvas.set_vibration_vectors_visible(False)
        if self._vib_base is not None and self.canvas is not None:
            self.canvas.set_coords(self._vib_base)
        self._vib_base = None
        self._vib_active = None
        self._vib_signature = None
        self._vib_t = 0.0
        if getattr(self, "vib_panel", None) is not None:
            # 位移箭头开关是用户偏好（持久化），此处只清除画面上的箭头，不改勾选状态
            if keep_offsets:
                self.vib_panel.pause_preview()
            else:
                self.vib_panel.reset_offsets(emit=False)

    def _vib_tag(self) -> str:
        if not self._vib_active:
            return "structure"
        modes, _, moving, _ = self._vib_active
        indices = dict.fromkeys(m.index for m in modes)
        if moving:
            indices[moving.index] = None
        return "vib_" + "-".join(f"m{i}" for i in indices)

    # ---------------------------------------------------------------- 能量曲线

    def _open_optviewer(self, path: str) -> None:
        """opt / IRC 任务：后台线程解析能量曲线（绝不阻塞主线程导致白屏未响应）并缓存进每标签页。"""
        doc = self._doc_by_path(path) if hasattr(self, "_doc_by_path") else None
        if doc is not None and doc.get("opt_widget") is not None:
            self._set_opt_widget(doc["opt_widget"], default_width=True)
            return
        if doc is not None and doc.get("_opt_loading"):
            return
        if doc is not None:
            doc["_opt_loading"] = True

        from core.tasks import run_in_background
        from modules.optviewer import parse as opt_parse
        from modules.optviewer.ui import OptViewerWidget
        from pathlib import Path
        from parsing.formats import parse_xyz_frames
        from parsing.orca_out import scan_point_frames

        # Main parsing and its cache already contain the full, per-cycle curve.
        # Keep trajectory resolution in the worker for scan/NEB/IRC sidecars.
        meta = self._meta if doc is self._doc_by_path(None) else (doc or {}).get("meta", {})
        cached = (meta or {}).get("opt_curve")
        generation = (doc or {}).get("_load_gen")
        load_token = (doc or {}).get("_load_token")

        def load_curve(source):
            data = dict(cached) if cached else opt_parse(source)
            filename = data.get("trajectory_name")
            if filename:
                candidate = Path(source).with_name(Path(filename).name)
                if candidate.is_file():
                    try:
                        frames = parse_xyz_frames(candidate)
                    except (OSError, ValueError):
                        frames = []
                    if len(frames) == len(data["steps"]):
                        data["path_frames"] = frames
            elif data.get("kind") == "scan":
                data["path_frames"] = scan_point_frames(
                    source, [step["energy"] for step in data["steps"]])
            return data

        def _done(data, err):
            if doc is not None:
                if (not any(d is doc for d in self._docs) or doc.get("_load_gen") != generation
                        or doc.get("_load_token") is not load_token):
                    return
                doc["_opt_loading"] = False
            if err is not None or not data:
                if doc is not None:
                    doc["_opt_failed"] = True
                if err is not None and self._doc_by_path(None) is doc:
                    self.lbl_status.setText(tr("优化曲线解析失败：{error}", error=str(err)))
                    if hasattr(self, "_sync_result_actions"):
                        self._sync_result_actions()
                return
            steps = data.get("steps") or []
            if not steps:
                if doc is not None:
                    doc["_opt_failed"] = True
                if self._doc_by_path(None) is doc and hasattr(self, "_sync_result_actions"):
                    self._sync_result_actions()
                return
            if doc is not None:
                doc.pop("_opt_failed", None)
            widget = OptViewerWidget(data)
            if not widget.is_path:
                frames = doc.get("frames", []) if doc is not None else self._frames
                by_cycle = {frame["opt_cycle"]: i for i, frame in enumerate(frames)
                            if "opt_cycle" in frame}
                step_to_frame = {i: by_cycle[step["opt_cycle"]]
                                 for i, step in enumerate(steps)
                                 if step.get("opt_cycle") in by_cycle}
                if not by_cycle and not any(s.get("opt_cycle") for s in steps):
                    if len(frames) == len(steps):
                        step_to_frame = {i: i for i in range(len(steps))}
                if doc is not None:
                    doc["frame_to_step"] = {frame: step for step, frame in step_to_frame.items()}
                for step, frame in step_to_frame.items():
                    frames[frame]["energy"] = steps[step].get("energy")
                if self._doc_by_path(None) is doc:
                    self.frame_dot_strip.set_labels(self._frame_labels())

                def jump_to_step(frame_no):
                    idx = step_to_frame.get(frame_no - 1)
                    if idx is not None:
                        self._goto_frame(idx)

                widget.frame_selected.connect(jump_to_step)
                if len(step_to_frame) < len(steps):
                    widget.hint.setText(tr("点击曲线查看数据；有对应结构的优化步可定位到画布"))
            else:
                frames = data.pop("path_frames", [])
                expected = [atom["symbol"] for atom in (doc.get("meta", {}).get("geometry") or [])] if doc else []
                linked = bool(frames and expected and all(
                    [atom["symbol"] for atom in frame["atoms"]] == expected for frame in frames))
                if linked:
                    for frame, step in zip(frames, steps):
                        frame["energy"] = step.get("energy")
                    doc["curve_frames"] = True
                    doc["frames"] = frames
                    init_idx = 0
                    p_step = doc.pop("_pending_path_step", None)
                    if p_step is not None and 1 <= int(p_step) <= len(frames):
                        init_idx = int(p_step) - 1
                    doc["frame_idx"] = init_idx
                    if self._doc_by_path(None) is doc:
                        self._set_frames(frames)
                        self._frame_idx = -1
                        self._goto_frame(init_idx)
                        self._save_active_state()
                    widget.frame_selected.connect(lambda num: self._goto_frame(num - 1))
                    widget.hint.setText(tr("点击曲线可定位对应结构帧"))
                else:
                    widget.hint.setText(tr("点击曲线可查看能量 · 未找到与路径点逐一对应的结构帧"))
            if doc is not None:
                doc["opt_widget"] = widget
                doc["has_opt"] = True
                if widget.is_path:
                    meta = doc.get("meta") or {}
                    version = meta.get("orca_version") or "版本未知"
                    doc["status_text"] = f"{doc['title']} · ORCA {version} · {widget.tab_title}"
                    if self._doc_by_path(None) is doc and not self._editing:
                        self.lbl_status.setText(doc["status_text"])
            if doc is None or self._doc_by_path(None) is doc:
                self._set_opt_widget(widget, default_width=True, doc=doc)
                self._update_frame_label()

        run_in_background(load_curve, (path,), on_done=_done, token=load_token)

    def _clear_opt_widget(self) -> None:
        """切换到非 opt / 非 IRC 文件时移除右侧「优化曲线」标签页（不销毁其他标签页已缓存的曲线）。"""
        self._opt_win = None
        if getattr(self, "_v2_priority_panel", None) is not None:
            self._v2_priority_panel.remove_tab("opt")
        if hasattr(self, "_sync_analysis_dock"):
            self._sync_analysis_dock()

    def _set_opt_widget(self, widget, *, collapsed=False, width=None, default_width=False, doc: dict | None = None) -> None:
        """将优化/TS/IRC 曲线作为顶部标签页放入右侧统一结果面板（不再上下分栏）。"""
        self._opt_win = widget
        if hasattr(self, "_ensure_v2_priority_dock"):
            self._ensure_v2_priority_dock()
        panel = getattr(self, "_v2_priority_panel", None)
        dock = getattr(self, "_v2_priority_dock", None)
        if panel is not None and dock is not None:
            if doc is None and hasattr(self, "_doc_by_path"):
                doc = self._doc_by_path(None)
            from app.v2_bridge_mixin import _preferred_result
            should_select = (
                panel.current_tab_id() is None
                or (doc is not None and doc.get("_reload_preferred_tab") == "opt")
                or (doc is not None and not doc.get("_user_picked_right_tab")
                    and _preferred_result(doc.get("meta") or {}, set(panel.available_tab_ids()) | {"opt"}) == "opt")
            )
            prev_auto = getattr(self, "_auto_selecting_tab", False)
            self._auto_selecting_tab = True
            try:
                panel.upsert_tab("opt", widget.tab_title, widget, select=should_select)
            finally:
                self._auto_selecting_tab = prev_auto
            from core import settings as _settings
            if (not getattr(self, "_editing", False)
                    and bool(_settings.get("auto_show_results_on_open", True))
                    and (doc is None or not doc.get("_results_manually_closed"))):
                dock.show()
                if hasattr(self, "_ensure_right_dock_width"):
                    self._ensure_right_dock_width()
            if hasattr(self, "_sync_result_actions"):
                self._sync_result_actions()
            self._sync_result_actions()
