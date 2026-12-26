"""Workspace, canvas holders and analysis docks."""
from __future__ import annotations

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QDockWidget, QGridLayout, QHBoxLayout, QLabel, QMainWindow, QStackedWidget, QVBoxLayout, QWidget
from core.i18n import tr
from app import theme
from app.window_constants import BG, BORDER, VIEW_BG


class WorkspaceMixin:
    def _build_view(self):
        """构建内嵌工作区 QMainWindow：所有 dock（振动/能量曲线/构建/测量）均位于顶栏与 Chrome 标签栏之下！"""
        if self._workspace is not None:
            return
        ws = QMainWindow()
        ws.setWindowFlags(Qt.Widget)
        ws.setObjectName("analysisWorkspace")
        ws.setStyleSheet(
            f"QMainWindow#analysisWorkspace {{ background: {BG}; }}"
            "QMainWindow#analysisWorkspace::separator { width: 7px; background: transparent; }"
            f"QMainWindow#analysisWorkspace::separator:hover {{ background: {BORDER}; }}"
        )
        from display.workspace_docks import configure_workspace
        configure_workspace(ws)
        self._workspace = ws

        ws_center = QWidget()
        ws_lay = QVBoxLayout(ws_center)
        ws_lay.setContentsMargins(0, 0, 0, 0)
        ws_lay.setSpacing(0)
        self._ws_layout = ws_lay
        ws.setCentralWidget(ws_center)

        # 顶部信息条已移除（老板要求：信息全放底栏，避免顶部粗体重复占位）
        self.header = QLabel("")

        # 多标签 3D 画布栈：每页独立 GPU 画布，切标签 < 10 ms 秒切且保留视角/选中/隐藏状态
        self._canvas_stack = QStackedWidget()
        ws_lay.addWidget(self._canvas_stack, 1)

        # 帧导航条（多帧分子才显示）
        self._build_frame_bar()
        ws_lay.addWidget(self.frame_bar)

        # 创建每文档数据面板组件池（不作为左侧独立 dock 停靠，全部统一由右侧顶部标签页呈现）
        self._build_spectra_panel()
        self._build_analysis_dock()

        # 右栏默认宽度 = 内容最适宽度
        QTimer.singleShot(0, self, self._apply_default_dock_widths)

        # 隐藏兼容 panel 对象（按需导入 StructurePanel，降低冷启动耗时）
        from modules.structure_viewer import StructurePanel
        self.panel = StructurePanel()
        self.panel.qualityChanged.connect(self._on_quality)
        self.panel.labelsToggled.connect(self._on_labels)
        self.panel.resetViewRequested.connect(self._on_reset)

        self._body_stack.addWidget(ws)
        self._body_stack.setCurrentWidget(ws)

    def _create_canvas_holder(self):
        """创建一个独立的 3D 画布容器（StructureCanvas + ColorBar），绑定全部主窗口回调。"""
        from vendor.orcaview.colorbar import ColorBar
        holder = QWidget()
        holder.setStyleSheet(f"background: {VIEW_BG};")
        h = QGridLayout(holder)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)

        from modules.structure_viewer import StructureCanvas
        canvas = StructureCanvas(bg=VIEW_BG)
        h.addWidget(canvas.native, 0, 0)

        colorbar = ColorBar()
        def clear_visible_map():
            if self.canvas is not canvas:
                return
            if colorbar._compact:
                doc = self._doc_by_path(None)
                charges = (doc or {}).get("_charge_widget")
                if charges is not None and charges.chk_color_atoms.isChecked():
                    charges.chk_color_atoms.setChecked(False)
                else:
                    self._clear_charge_overlay()
            else:
                self._clear_color()
        colorbar.clearRequested.connect(clear_visible_map)
        colorbar.doubleClicked.connect(self._on_viewport_colorbar_double_clicked)
        colorbar.hide()
        # An overlay must not change the GL viewport or its camera projection.
        h.addWidget(colorbar, 0, 0, alignment=Qt.AlignRight)
        colorbar.raise_()

        canvas.selection_changed = self._on_selection_changed
        canvas.edit_requested = self._enter_edit_mode
        canvas.save_requested = self._save_current_structure
        canvas.appearance_requested = self._open_appearance_dialog
        canvas.settings_requested = lambda: self._open_settings("display")
        canvas.preset_changed_requested = self._on_preset_selected
        canvas.quality_requested = self._on_quality
        canvas.results_menu_requested = self._populate_results_menu
        canvas.export_requested = self._export_view
        canvas.export_svg_requested = self._export_svg
        canvas.export_pdf_requested = self._export_pdf
        canvas.job_submit_requested = self._open_job_submit
        canvas.help_requested = self._open_help_guide
        canvas.surface_progress = lambda request, stage, pct=-1: (
            self._show_task_hint(canvas, request, stage, pct) if self.canvas is canvas else None)
        canvas.surface_status_changed = lambda message: (
            self.lbl_status.setText(message) if self.canvas is canvas else None)

        def _on_surface_colorbar(info, cb=colorbar, cv=canvas):
            if info is None:
                if cv._attr_colors is None:
                    cb.hide()
                return
            from core import esp
            scale,unit,lut=info
            factor=esp.UNITS[unit]
            cb.set_data(lut,scale.low*factor,scale.high*factor,title="ESP",unit=unit,
                        fmt="{:.4g}",ticks=[(value*factor,pos) for value,pos in esp.ticks(scale)])
            cb.show()

        canvas.surface_colorbar_changed = _on_surface_colorbar
        return holder, canvas, colorbar

    def _ensure_doc_views(self, doc: dict) -> None:
        """为文档分配并切换到其专属的 3D 画布与数据面板（首次创建，后续直接秒切）。"""
        self._sidebar_dock.show()
        if doc.get("holder") is None:
            holder, canvas, colorbar = self._create_canvas_holder()
            self._canvas_stack.addWidget(holder)
            doc["holder"] = holder
            doc["canvas"] = canvas
            doc["colorbar"] = colorbar
            from app.style_session import attach
            attach(self,doc,canvas)
        # Spectral editors are constructed only for documents with spectra.
        bundle = doc.get("spectra_bundle")
        self._holder = doc["holder"]
        self.canvas = doc["canvas"]
        self.colorbar = doc["colorbar"]
        self._canvas_stack.setCurrentWidget(doc["holder"])
        self._refresh_selection_tools()
        self._bind_spectra_bundle(bundle)

    def _build_frame_bar(self):
        self.frame_bar = QWidget()
        self.frame_bar.setStyleSheet(
            f"background: {theme.SURFACE}; border-top: 1px solid {BORDER};")
        fl = QHBoxLayout(self.frame_bar)
        fl.setContentsMargins(10, 4, 10, 4)
        fl.setSpacing(6)
        # v2.0 显示模块：底部点线图式帧切换器（点击任意圆点直接跳转对应结构帧）
        from display.frame_strip import FrameDotStrip
        self.frame_dot_strip = FrameDotStrip(self.frame_bar)
        self.frame_dot_strip.frame_selected.connect(
            lambda idx: self._goto_frame(idx, playback=self.frame_dot_strip.is_playing()))
        self.frame_dot_strip.playback_changed.connect(self._on_frame_playback_changed)
        self.btn_prev = self.frame_dot_strip.btn_prev
        self.btn_next = self.frame_dot_strip.btn_next
        self.lbl_frame = self.frame_dot_strip.lbl_info
        fl.addWidget(self.frame_dot_strip, 1)
        self.frame_bar.hide()

    # ---------------------------------------------------------------- 右侧分析 dock

    @staticmethod
    def _attach_collapsible_title(dock: QDockWidget, title: str) -> None:
        """为 QDockWidget 装上统一 48px PanelHeader（仅保留标题与 × 关闭）。"""
        from display.workspace_docks import install_panel_header
        install_panel_header(dock, title)

    def _build_analysis_dock(self):
        """右侧统一单栏结果 dock（所有功能栏均以顶部标签页切换，不上下拆分成折叠板块）。"""
        parent = self._workspace or self
        # 保留隐藏兼容属性，防止外部旧测试或代码访问报错，但绝不作为独立 dock 停靠
        self.results_dock = QDockWidget("结果 / 性质", parent)
        self.results_dock.hide()
        self.top_pane = QWidget()
        self.top_pane_layout = QVBoxLayout(self.top_pane)
        self.top_pane_layout.setContentsMargins(0, 0, 0, 0)
        self.results_dock.setWidget(self.top_pane)

        self.opt_dock = QDockWidget(tr("优化曲线"), parent)
        self.opt_dock.hide()
        self.opt_pane = QWidget()
        self.opt_pane_layout = QVBoxLayout(self.opt_pane)
        self.opt_pane_layout.setContentsMargins(0, 0, 0, 0)
        self._opt_stack = QStackedWidget()
        self.opt_pane_layout.addWidget(self._opt_stack)
        self.opt_dock.setWidget(self.opt_pane)

        self.analysis_dock = self.results_dock
        self.bottom_pane = QWidget()
        self._ensure_v2_priority_dock()

    def _sync_analysis_dock(self):
        """右侧统一结果栏由 PriorityResultPanel 控制显隐，保持旧占位 dock 隐藏。"""
        if getattr(self, "results_dock", None) is not None:
            self.results_dock.hide()
        if getattr(self, "opt_dock", None) is not None:
            self.opt_dock.hide()
        if getattr(self, "_v2_priority_dock", None) is not None and getattr(self, "_v2_priority_panel", None) is not None:
            has_tabs = bool(self._v2_priority_panel.available_tab_ids())
            if not has_tabs:
                self._v2_priority_dock.hide()

    def _apply_default_dock_widths(self):
        self._ensure_right_dock_width()

    def _size_opt_dock(self, width=None):
        self._ensure_right_dock_width(width)

    @staticmethod
    def _pane_hint(layout, text: str):
        lbl = QLabel(text)
        lbl.setAlignment(Qt.AlignCenter)
        lbl.setWordWrap(True)
        lbl.setStyleSheet("color: #98A2B3; font-size: 10px; padding: 14px 10px;")
        layout.addWidget(lbl)
