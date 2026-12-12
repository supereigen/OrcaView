# -*- coding: utf-8 -*-
"""app.v2_bridge_mixin —— 四大模块 v2.0 架构装配桥接 Mixin。

将以下 v2.0 新架构能力无侵入地接入 MainWindow：
- 左侧常驻 ChemDraw 式菜单栏（display.ChemToolSidebar）与全部 20 个功能模块入口；
- 右侧优先级动态结果栏（display.PriorityResultPanel，只展示当前文件实际有数据的标签页）；
- 多文件拖入 / 多选打开 + 解析模块热力学组合自动配对（parsing.detect_composite_pairs）；
- 底部点线图帧切换器（display.FrameDotStrip）与确定进度条（display.LoadingProgressOverlay）；
- 分子/表面图像与矢量导出走 file_output。
"""
from __future__ import annotations

import os
import time
from pathlib import Path

import numpy as np
from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QDialog, QDockWidget, QFileDialog, QVBoxLayout

from core import ui_tokens as T
from core.i18n import tr
from display.progress_overlay import LoadingProgressOverlay
from display.workspace_docks import (
    FloatingToolCard, RightFlushSubSidebar, activate_dock, install_panel_header,
)


class _ProgressSignalBridge(QObject):
    updated = Signal(int, str, object)


class V2BridgeMixin:
    """四大模块 v2.0 架构桥接层。"""

    def _init_v2_bridge(self) -> None:
        self._structure_panels = {}
        self._overview_timer = QTimer(self)
        self._overview_timer.setSingleShot(True)
        self._overview_timer.setInterval(150)
        self._overview_timer.timeout.connect(self._refresh_overview)
        self._v2_prog_bridge = _ProgressSignalBridge(self)
        self._v2_prog_bridge.updated.connect(self._on_v2_progress)
        self._v2_overlay = LoadingProgressOverlay(self)
        self._v2_priority_dock: QDockWidget | None = None
        self._v2_priority_panel = None
        self._orbital_sub_sidebar: RightFlushSubSidebar | None = None
        self._syncing_orbital_sub_sidebar: bool = False
        self._results_dock: QDockWidget | None = None
        self._results_drawer = None
        self._overview_widget = None
        self._refreshing_result_panel: bool = False
        self._v2_last_emit: tuple[int, int, str, float] = (-1, -1, "", 0.0)

    @staticmethod
    def _doc_is_busy(doc: dict | None) -> bool:
        return bool(
            doc is not None
            and (doc.get("loading") or doc.get("_loading_orbitals") or doc.get("_converting_gbw"))
        )

    def _v2_overlay_rect(self):
        """进度遮罩只覆盖顶栏以下的工作区（保持文档标签栏与顶栏始终可见、可操作）。"""
        from PySide6.QtCore import QPoint, QRect
        body = getattr(self, "_body_shell", None)
        if body is not None and body.isVisible():
            top_left = body.mapTo(self, QPoint(0, 0))
            return QRect(top_left, body.size())
        return self.rect()

    def _on_v2_progress(self, pct: int, stage: str, owner_doc: object = None) -> None:
        opaque = False
        if owner_doc is not None and isinstance(owner_doc, dict):
            if owner_doc.get("loading_results") and not owner_doc.get("loading"):
                owner_doc["_results_pct"] = int(pct)
                owner_doc["_results_stage"] = str(stage)
                active = self._doc_by_path(None) if hasattr(self, "_doc_by_path") else None
                if owner_doc is active and getattr(self, "_v2_priority_panel", None) is not None:
                    self._v2_priority_panel.set_loading(True, str(stage), pct=int(pct))
                return
            owner_doc["_progress_pct"] = int(pct)
            owner_doc["_progress_stage"] = str(stage)
            active = self._doc_by_path(None) if hasattr(self, "_doc_by_path") else None
            if owner_doc is not active or not self._doc_is_busy(owner_doc):
                return
            # 首次载入文件：使用不透明遮罩，进度走完直接显示分子（避免中途闪现空白页与画布初始化）
            opaque = bool(owner_doc.get("loading")) and not owner_doc.get("loaded")
        if getattr(self, "_v2_overlay", None) is not None:
            self._v2_overlay.show_progress(pct, stage, opaque=opaque, rect=self._v2_overlay_rect())

    def _sync_results_spinner(self, doc: dict | None = None) -> None:
        """同步右侧结果面板旋转加载指示器（分子已秒开、后台解析计算结果时显示）。"""
        if doc is None and hasattr(self, "_doc_by_path"):
            doc = self._doc_by_path(None)
        loading_res = bool(doc is not None and doc.get("loading_results") and not getattr(self, "_editing", False))
        if loading_res:
            self._ensure_v2_priority_dock()
            panel = getattr(self, "_v2_priority_panel", None)
            dock = getattr(self, "_v2_priority_dock", None)
            if panel is not None:
                panel.set_loading(
                    True,
                    str(doc.get("_results_stage") or ""),
                    pct=doc.get("_results_pct"),
                )
            from core import settings as _settings
            if (dock is not None
                    and bool(_settings.get("auto_show_results_on_open", True))
                    and not doc.get("_results_manually_closed")):
                dock.show()
                self._ensure_right_dock_width()
        else:
            panel = getattr(self, "_v2_priority_panel", None)
            if panel is not None and hasattr(panel, "set_loading"):
                panel.set_loading(False)

    def _emit_v2_progress(self, pct: int, stage: str, doc: dict | None = None) -> None:
        bridge = getattr(self, "_v2_prog_bridge", None)
        if bridge is None:
            return
        ipct = int(pct)
        sstage = str(stage)
        doc_id = id(doc) if doc is not None else 0
        now = time.monotonic()
        last_id, last_pct, last_stage, last_ts = getattr(self, "_v2_last_emit", (-1, -1, "", 0.0))
        if doc_id == last_id and ipct == last_pct and sstage == last_stage:
            return
        if doc_id == last_id and sstage == last_stage and ipct < 95 and (now - last_ts) < 0.04:
            return
        self._v2_last_emit = (doc_id, ipct, sstage, now)
        try:
            bridge.updated.emit(ipct, sstage, doc)
        except RuntimeError:
            pass

    def _hide_v2_progress(self) -> None:
        if getattr(self, "_v2_overlay", None) is not None:
            self._v2_overlay.hide_progress()

    def _sync_v2_progress_visibility(self) -> None:
        active = self._doc_by_path(None) if hasattr(self, "_doc_by_path") else None
        if not self._doc_is_busy(active):
            self._hide_v2_progress()

    def _reveal_after_first_frame(self, canvas=None, *, timeout_ms: int = 1500) -> None:
        """等新载入画布真正完成首帧绘制后再收起进度遮罩（替代固定延时，杜绝白屏空窗与闪烁）。"""
        canvas = canvas if canvas is not None else getattr(self, "canvas", None)
        token = object()
        self._reveal_token = token
        events = getattr(canvas, "events", None)
        draw_evt = getattr(events, "draw", None) if events is not None else None
        if draw_evt is None:
            QTimer.singleShot(30, self._sync_v2_progress_visibility)
            return
        state = {"done": False}

        def _finish() -> None:
            if state["done"]:
                return
            state["done"] = True
            try:
                draw_evt.disconnect(_on_draw)
            except Exception:  # noqa: BLE001
                pass
            if getattr(self, "_reveal_token", None) is token:
                self._sync_v2_progress_visibility()

        def _on_draw(_event=None) -> None:
            # 首帧已提交到画布纹理，下一轮事件循环再撤遮罩即可直接看到分子
            QTimer.singleShot(0, _finish)

        try:
            draw_evt.connect(_on_draw)
        except Exception:  # noqa: BLE001
            QTimer.singleShot(30, self._sync_v2_progress_visibility)
            return
        try:
            canvas.update()
        except Exception:  # noqa: BLE001
            pass
        QTimer.singleShot(int(timeout_ms), _finish)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if getattr(self, "_v2_overlay", None) is not None and not self._v2_overlay.isHidden():
            self._v2_overlay.setGeometry(self._v2_overlay_rect())

    # ------------------------------------------------------------ 多文件打开与组合热力学配对

    def open_files(self, paths: list[str]) -> None:
        """支持一次性拖入或 Ctrl+O 多选多个文件，批量建页并仅立即载入当前活动页（其余按需载入）。"""
        clean = [p for p in paths if p and os.path.isfile(p)]
        if not clean:
            return
        if len(clean) == 1:
            self.open_file(clean[0])
            return
        if getattr(self, "_editing", False):
            self._exit_edit_mode()
        self._save_active_state()
        target_idx = None
        self._tabbar.blockSignals(True)
        try:
            for p in clean:
                idx = self._add_file_tab(p)
                if idx is not None:
                    target_idx = idx
        finally:
            self._tabbar.blockSignals(False)
        if target_idx is None:
            return
        self._refresh_document_tab_names()
        self._tab_strip.show()
        self._tabbar.blockSignals(True)
        self._tabbar.setCurrentIndex(target_idx)
        self._tabbar.blockSignals(False)
        self._active = target_idx
        self._activate_doc(target_idx)

    def _check_composite_thermo_pairs(self) -> None:
        """仅为配对来源文档保存候选，避免改写页面状态与普通热力学数据。"""
        self._pair_generation = getattr(self, "_pair_generation", 0) + 1
        generation = self._pair_generation
        # Both callers redraw the active document after this check. Invalidate
        # references to a closed/reloaded source before a new worker can start.
        for doc in self._docs:
            doc["thermo_candidates"] = []
        sources = [(doc, doc.get("path"), doc.get("meta")) for doc in self._docs]
        metas = [dict(meta, source_path=path) for _, path, meta in sources
                 if meta and meta.get("geometry")]
        if (len(metas) < 2 or not any(m.get("thermochemistry") for m in metas)
                or not any(m.get("task") == "sp" for m in metas)):
            return
        import parsing
        from core.tasks import run_in_background

        def finished(pairs, err):
            if generation != self._pair_generation or err is not None:
                return
            if len(sources) != len(self._docs) or any(
                current is not doc or current.get("path") != path or current.get("meta") is not meta
                for current, (doc, path, meta) in zip(self._docs, sources)
            ):
                return
            for doc, path, _ in sources:
                doc["thermo_candidates"] = [
                    p for p in pairs if path in (p["low_level_path"], p["high_level_path"])
                ]
            active = self._docs[self._active] if 0 <= self._active < len(self._docs) else None
            if active and active["thermo_candidates"] and not self._editing:
                self._refresh_v2_priority_panel(active["meta"], doc=active)

        run_in_background(lambda: parsing.detect_composite_pairs(metas, single_point_only=True),
                          on_done=finished)

    # ------------------------------------------------------------ 右侧统一动态标签结果栏

    def _ensure_v2_priority_dock(self) -> None:
        if self._v2_priority_dock is not None or self._workspace is None:
            return
        from PySide6.QtWidgets import QWidget
        from display.right_panel import PriorityResultPanel
        dock = QDockWidget("检查器", self._workspace)
        dock.setObjectName("v2PriorityDock")
        dock.setFeatures(
            QDockWidget.DockWidgetMovable
            | QDockWidget.DockWidgetFloatable
            | QDockWidget.DockWidgetClosable
        )
        dock.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        dock.setMinimumWidth(260)
        # 检查器自带统一 48px 胶囊标签页眉，隐藏原生 Qt dock 标题栏避免双层标题
        empty_title = QWidget(dock)
        empty_title.setFixedHeight(0)
        dock.setTitleBarWidget(empty_title)
        panel = PriorityResultPanel(dock)
        panel.active_tab_changed.connect(self._on_result_tab_changed)
        panel.close_requested.connect(dock.hide)
        panel.dock_show_requested.connect(
            lambda d=dock: (
                activate_dock(self._workspace, d, Qt.RightDockWidgetArea),
                self._ensure_right_dock_width(),
            ) if self._workspace is not None else None
        )
        dock.setWidget(panel)
        dock.visibilityChanged.connect(self._on_priority_dock_visibility)
        self._workspace.addDockWidget(Qt.RightDockWidgetArea, dock)
        dock.hide()
        self._v2_priority_dock = dock
        self._v2_priority_panel = panel

    def _on_priority_dock_visibility(self, visible: bool = False) -> None:
        self._sync_rail_active()
        if not visible:
            self._hide_orbital_sub_sidebar(collapse_panel=True)
        else:
            self._sync_orbital_sub_sidebar()

    def _ensure_orbital_sub_sidebar(self) -> RightFlushSubSidebar:
        sub = getattr(self, "_orbital_sub_sidebar", None)
        if sub is None:
            sub = RightFlushSubSidebar(tr("高级渲染设置"), self._workspace, width=252)
            sub.visibilityChanged.connect(self._on_orbital_sub_sidebar_visibility)
            self._orbital_sub_sidebar = sub
        return sub

    def _on_orbital_sub_sidebar_visibility(self, visible: bool) -> None:
        if visible or getattr(self, "_syncing_orbital_sub_sidebar", False):
            return
        doc = self._doc_by_path(None) if hasattr(self, "_doc_by_path") else None
        orb_panel = doc.get("orbital_panel") if doc else None
        if orb_panel is not None and hasattr(orb_panel, "set_more_expanded"):
            orb_panel.set_more_expanded(False, emit=False)

    def _hide_orbital_sub_sidebar(self, *, collapse_panel: bool = False) -> None:
        sub = getattr(self, "_orbital_sub_sidebar", None)
        self._syncing_orbital_sub_sidebar = True
        try:
            if collapse_panel:
                doc = self._doc_by_path(None) if hasattr(self, "_doc_by_path") else None
                orb_panel = doc.get("orbital_panel") if doc else None
                if orb_panel is not None and hasattr(orb_panel, "set_more_expanded"):
                    orb_panel.set_more_expanded(False, emit=False)
            if sub is not None and not sub.isHidden():
                sub.hide()
        finally:
            self._syncing_orbital_sub_sidebar = False

    def _sync_orbital_sub_sidebar(self) -> None:
        """同步右侧轨道面板「‹ 更多」向左贴靠次级侧边栏的宿主位置与跨页显隐。"""
        doc = self._doc_by_path(None) if hasattr(self, "_doc_by_path") else None
        orb_panel = doc.get("orbital_panel") if doc else None
        dock = getattr(self, "_v2_priority_dock", None)
        panel = getattr(self, "_v2_priority_panel", None)
        dock_open = bool(dock is not None and not dock.isHidden())
        is_orb_tab = bool(panel is not None and panel.current_tab_id() == "orbitals")
        not_editing = not getattr(self, "_editing", False)
        expanded = bool(orb_panel is not None and getattr(orb_panel, "_more_expanded", False))

        if not (orb_panel is not None and dock_open and is_orb_tab and not_editing):
            self._hide_orbital_sub_sidebar(collapse_panel=True)
            return
        if not expanded:
            self._hide_orbital_sub_sidebar(collapse_panel=False)
            return

        host = getattr(self, "_holder", None) or self._active_canvas_host()
        if host is None:
            return
        sub = self._ensure_orbital_sub_sidebar()
        self._syncing_orbital_sub_sidebar = True
        try:
            sub.setTitle(tr("高级渲染设置"))
            sub.attach_to(host)
            sub.setWidget(orb_panel.advanced_widget)
            sub.show()
            sub.reposition()
        finally:
            self._syncing_orbital_sub_sidebar = False

    def _active_canvas_host(self):
        """返回当前活动的 3D 画布控件，用于挂载左侧悬浮工具卡片。"""
        if getattr(self, "_editing", False) and getattr(self, "_editor_vc", None) is not None:
            return self._editor_vc.canvas.native
        if getattr(self, "canvas", None) is not None:
            return self.canvas.native
        return self._workspace

    def _hide_left_floating_cards(self, *, except_widget=None) -> None:
        """互斥隐藏左侧其他悬浮工具卡，保证视口始终清爽整洁。"""
        if getattr(self, "_editing", False) and getattr(self, "_editor_vc", None) is not None:
            pal = getattr(self._editor_vc, "_builder_dock", None)
            if pal is not None and pal is not except_widget and not pal.isHidden():
                pal.hide()
                mp = getattr(self._editor_vc, "_measure_panel", None)
                if mp is not None and mp.isVisible():
                    mp.set_mode(None)
        for doc in getattr(self, "_docs", ()):
            gd = doc.get("group_dock")
            if gd is not None and gd is not except_widget and not gd.isHidden():
                gd.hide()
        for key in ("symmetry", "surfaces", "internals"):
            card = self._structure_panels.get(key)
            if card is not None and card is not except_widget and not card.isHidden():
                card.hide()

    def _sync_rail_active(self) -> None:
        """双向同步左侧悬浮工具栏高亮与当前打开的浮层/检查器。"""
        sb = getattr(self, "_sidebar", None)
        if sb is None:
            return
        active_left = None
        if getattr(self, "_editing", False) and self._editor_vc is not None:
            bd = getattr(self._editor_vc, "_builder_dock", None)
            if bd is not None and not bd.isHidden():
                active_left = "editor"
        doc = self._doc_by_path(None) if hasattr(self, "_doc_by_path") else None
        gd = doc.get("group_dock") if doc else None
        if active_left is None and gd is not None and not gd.isHidden():
            active_left = "atom_groups"
        if active_left is None:
            for key, rail_id in (("symmetry", "symmetry"), ("surfaces", "surfaces")):
                d = self._structure_panels.get(key)
                if d is not None and not d.isHidden():
                    active_left = rail_id
                    break
        if active_left is None and getattr(sb, "_result_menu", None) is not None and sb._result_menu.isVisible():
            active_left = "results"
        sb.set_active(active_left)

        inspector_open = (
            self._v2_priority_dock is not None
            and not self._v2_priority_dock.isHidden()
            and self._v2_priority_panel is not None
            and self._v2_priority_panel.current_tab_id() == "overview"
        )
        sb.set_item_active("mol_info", inspector_open)

    def _cleanup_left_result_tab(self, doc: dict | None, prev_tab: str) -> None:
        """切换分析功能页时，默认清理未勾选「叠加保留」的上一个三维视觉图层，防止叠加混乱。"""
        panel = getattr(self, "_v2_priority_panel", None)
        if prev_tab == "orbitals" and doc is not None:
            orb_panel = doc.get("orbital_panel")
            if orb_panel is not None and not (hasattr(orb_panel, "is_pinned") and orb_panel.is_pinned()):
                if getattr(orb_panel, "_orbitals_shown", False):
                    doc["_orbitals_auto_hidden"] = True
                    orb_panel.set_orbitals_shown(False, emit=True)
        elif prev_tab == "charges" and panel is not None:
            w_chg = panel.widget_for_tab("charges") if hasattr(panel, "widget_for_tab") else None
            if w_chg is not None and not (hasattr(w_chg, "is_pinned") and w_chg.is_pinned()):
                if hasattr(w_chg, "clear_3d_overlays"):
                    w_chg.clear_3d_overlays()
        elif prev_tab == "vib":
            vp = getattr(self, "vib_panel", None)
            if vp is not None and not (hasattr(vp, "is_pinned") and vp.is_pinned()):
                self._stop_vibration()
        elif prev_tab == "nmr":
            npnl = getattr(self, "nmr_panel", None)
            st = getattr(npnl, "_nmr_state", None) if npnl is not None else None
            if st is not None and not st["pin"].isChecked() and st["chk"].isChecked():
                st["chk"].blockSignals(True)
                st["chk"].setChecked(False)
                st["chk"].blockSignals(False)
                self._sync_nmr_3d_labels(st)
        elif prev_tab == "em" and panel is not None:
            w_em = panel.widget_for_tab("em") if hasattr(panel, "widget_for_tab") else None
            if w_em is not None and not (hasattr(w_em, "is_pinned") and w_em.is_pinned()):
                if hasattr(w_em, "clear_3d_overlays"):
                    w_em.clear_3d_overlays()

    def _on_result_tab_changed(self, tab_id: str) -> None:
        doc = self._doc_by_path(None) if hasattr(self, "_doc_by_path") else None
        prev_tab = doc.get("active_result_tab") if doc is not None else None
        if getattr(self, "_refreshing_result_panel", False) and doc is not None and doc.get("_reload_preferred_tab"):
            self._sync_rail_active()
            return
        if doc is not None and (tab_id or not getattr(self, "_refreshing_result_panel", False)):
            doc["active_result_tab"] = tab_id
        self._sync_rail_active()
        # 仅当用户主动点击切换分析标签页时执行图层切换清理与按需轨道加载
        if getattr(self, "_refreshing_result_panel", False) or getattr(self, "_auto_selecting_tab", False):
            return
        if doc is not None:
            doc["_user_picked_right_tab"] = True
        if prev_tab and prev_tab != tab_id:
            self._cleanup_left_result_tab(doc, prev_tab)
        self._sync_orbital_sub_sidebar()
        if tab_id == "orbitals" and doc is not None and doc.get("orbital_panel") is not None:
            orb_panel = doc["orbital_panel"]
            if not doc.get("orbitals_activated"):
                doc["orbitals_activated"] = True
                orb_panel.activate_initial()
            elif doc.pop("_orbitals_auto_hidden", False):
                orb_panel.set_orbitals_shown(True, emit=True)
            return
        if tab_id == "orbitals" and doc is not None and doc.get("orbital_panel") is None:
            panel = getattr(self, "_v2_priority_panel", None)
            w = panel.widget_for_tab("orbitals") if (panel is not None and hasattr(panel, "widget_for_tab")) else None
            if w is not None:
                mp = getattr(w, "companion_molden_path", "")
                if mp and os.path.isfile(mp) and not getattr(w, "_auto_triggered", False):
                    w._auto_triggered = True
                    self._load_orbital_into_current_doc(doc, mp)

    def _find_companion_orbital_files(self, path: str) -> tuple[str, str]:
        """为当前 .out/.log/.inp 探测同目录同名 .molden/.molden.input 与 .gbw。"""
        if not path:
            return "", ""
        p = Path(path)
        stem = p.with_suffix("")
        mld = ""
        for cand in (
            Path(f"{stem}.molden"),
            Path(f"{stem}.molden.input"),
        ):
            if cand.is_file():
                mld = str(cand)
                break
        gbw = str(Path(f"{stem}.gbw")) if Path(f"{stem}.gbw").is_file() else ""
        return mld, gbw

    def _load_orbital_into_current_doc(self, doc: dict | None, molden_path: str) -> None:
        """异步解析 .molden 并将原位三维 OrbitalPanel 挂载到当前文档（无需切换标签页）。"""
        if not molden_path or not os.path.isfile(molden_path):
            return
        if doc is None and hasattr(self, "_doc_by_path"):
            doc = self._doc_by_path(None)
        if doc is None or doc.get("_loading_orbitals"):
            return
        doc["_loading_orbitals"] = True
        self._on_v2_progress(8, f"正在解析分子轨道文件 {os.path.basename(molden_path)} …", owner_doc=doc)
        from core.tasks import run_in_background
        from modules.orbital_viewer.molden import parse_molden

        def _work(mp):
            return parse_molden(
                mp,
                progress=lambda pct, st: self._emit_v2_progress(min(92, pct), st, doc=doc),
            )

        def _done(parsed, err):
            doc["_loading_orbitals"] = False
            self._sync_v2_progress_visibility()
            if err is not None or parsed is None:
                if self._doc_by_path(None) is doc:
                    self.lbl_status.setText(f"轨道文件解析失败：{err}")
                return
            if not any(item is doc for item in getattr(self, "_docs", [])):
                return
            still_selected = (self._doc_by_path(None) is doc and self._v2_priority_dock.isVisible()
                              and self._v2_priority_panel.current_tab_id() == "orbitals")
            self._attach_orbital_panel(doc, molden_path, parsed, select_tab=still_selected)
            if self._doc_by_path(None) is doc:
                self.lbl_status.setText(
                    f"已原位载入分子轨道：{os.path.basename(molden_path)}（{len(parsed.orbitals)} 条轨道）"
                )

        run_in_background(_work, (molden_path,), on_done=_done)

    def _convert_gbw_into_current_doc(self, doc: dict | None, gbw_path: str) -> None:
        """从同名 .gbw 调用 orca_2mkl（缺路径自动弹窗选择 ORCA 目录）并原位载入三维轨道。"""
        if not gbw_path or not os.path.isfile(gbw_path):
            return
        if doc is None and hasattr(self, "_doc_by_path"):
            doc = self._doc_by_path(None)
        orca_dir = self._ensure_orca_dir(
            require_2mkl=True, reason=f"转换 {os.path.basename(gbw_path)} 以显示三维分子轨道"
        )
        if not orca_dir:
            self.lbl_status.setText("已取消轨道转换：未指定 ORCA 安装目录")
            return
        if doc is not None:
            doc["_converting_gbw"] = True
        self._on_v2_progress(15, f"正在调用 orca_2mkl 转换 {os.path.basename(gbw_path)} …", owner_doc=doc)
        from core.tasks import run_in_background
        from modules.job_runner.runner import run_orca_2mkl

        def _conv(gp, od):
            return run_orca_2mkl(gp, orca_dir=od, molden_mode="molden")

        def _done(molden_path, err):
            if doc is not None:
                doc["_converting_gbw"] = False
            self._sync_v2_progress_visibility()
            if err is not None or not molden_path or not os.path.isfile(molden_path):
                self.lbl_status.setText(f"GBW 转换 Molden 失败：{err or 'orca_2mkl 未生成输出文件'}")
                return
            self._load_orbital_into_current_doc(doc, molden_path)

        run_in_background(_conv, (gbw_path, orca_dir), on_done=_done)

    def _pick_orbital_into_current_doc(self, doc: dict | None) -> None:
        p, _ = QFileDialog.getOpenFileName(
            self, "选择 .molden 或 .gbw 轨道文件", "",
            "轨道与波函数 (*.molden *.molden.input *.gbw);;所有文件 (*)",
        )
        if not p:
            return
        if p.lower().endswith(".gbw"):
            self._convert_gbw_into_current_doc(doc, p)
        else:
            self._load_orbital_into_current_doc(doc, p)

    def _ensure_right_dock_width(self, target_width: int = 335) -> None:
        dock = getattr(self, "_v2_priority_dock", None)
        ws = getattr(self, "_workspace", None)
        if dock is None or ws is None or dock.isHidden() or dock.isFloating():
            return
        if dock.width() < 320:
            from PySide6.QtCore import QTimer
            QTimer.singleShot(
                0,
                lambda d=dock, w=ws, tw=target_width: (
                    w.resizeDocks([d], [tw], Qt.Horizontal)
                    if w is not None and d is not None and not d.isHidden() and not d.isFloating() else None
                ),
            )

    def _show_result_tab(self, tab_id: str) -> bool:
        """在右侧统一标签栏中切换到指定功能页并确保右栏可见。"""
        self._ensure_v2_priority_dock()
        panel = getattr(self, "_v2_priority_panel", None)
        dock = getattr(self, "_v2_priority_dock", None)
        if panel is None or dock is None:
            return False
        if panel.select_tab(tab_id):
            self._on_result_tab_changed(tab_id)
            if tab_id in panel._tab_ids:
                activate_dock(self._workspace, dock, Qt.RightDockWidgetArea)
                self._ensure_right_dock_width()
            return True
        return False

    def _refresh_v2_priority_panel(self, data: dict | None, *, doc: dict | None = None) -> None:
        """统一汇总当前文件全部可用分析/结果功能页至右侧单一顶栏标签组（无上下折叠拼接）。"""
        if self._workspace is None:
            return
        self._ensure_v2_priority_dock()
        if self._v2_priority_panel is None or self._v2_priority_dock is None:
            return
        d = data or {}
        if doc is None and hasattr(self, "_doc_by_path"):
            doc = self._doc_by_path(None)
        tabs: list[tuple[str, str, object]] = []

        # 0. 基本信息（默认首位展示，任何具有几何结构的文档均在第一位显示）
        overview_w = self._ensure_doc_overview_widget(doc=doc, data=d)
        if overview_w is not None:
            tabs.append(("overview", "基本信息", overview_w))

        # 1. 优化 / TS / IRC / SCAN / NEB 曲线（存在几何优化或路径任务时紧随基本信息置于第二位）
        opt_w = doc.get("opt_widget") if doc else getattr(self, "_opt_win", None)
        if opt_w is not None:
            tabs.append(("opt", opt_w.tab_title, opt_w))

        # 2. 分子轨道（已挂载原位 3D 面板时直接显示；.out 文件具备同目录 .molden/.gbw 或 ORBITAL ENERGIES 时亦显示「分子轨道」页）
        orb_panel = doc.get("orbital_panel") if doc else None
        if orb_panel is not None:
            tabs.append(("orbitals", "分子轨道", orb_panel))
        else:
            cur_p = (doc.get("path") if doc else None) or getattr(self, "_current_path", None) or ""
            comp_mld, comp_gbw = ("", "")
            if Path(cur_p).suffix.lower() in (".out", ".log", ".inp"):
                comp_mld, comp_gbw = self._find_companion_orbital_files(cur_p)
            orb_e = d.get("orbital_energies") or []
            if comp_mld or comp_gbw or orb_e:
                from modules.orbital_viewer.viewer import OrbitalOutBridgePanel
                w_mo = OrbitalOutBridgePanel(
                    orb_e, molden_path=comp_mld, gbw_path=comp_gbw,
                )
                w_mo.setProperty("_ephemeral_tab", True)
                w_mo.loadMoldenRequested.connect(lambda mp, _d=doc: self._load_orbital_into_current_doc(_d, mp))
                w_mo.convertGbwRequested.connect(lambda gp, _d=doc: self._convert_gbw_into_current_doc(_d, gp))
                w_mo.pickExternalRequested.connect(lambda _d=doc: self._pick_orbital_into_current_doc(_d))
                tabs.append(("orbitals", "分子轨道", w_mo))

        # 3. 振动频率与动画面板
        if getattr(self, "_vib_modes", None) and getattr(self, "vib_panel", None) is not None:
            tabs.append(("vib", "振动", self.vib_panel))

        # 4. 分子动力学轨迹
        if d.get("md_steps") or (d.get("is_md") and d.get("frames")):
            from modules.md_viewer import build_widget as build_md
            w_md = build_md(d)
            w_md.setProperty("_ephemeral_tab", True)
            w_md.frame_selected.connect(self._goto_frame)
            tabs.append(("md", "MD 轨迹", w_md))

        # 5. 热力学与组合计算（统一侧栏概要入口 + 展开振动频率校正详细窗口）
        candidates = doc.get("thermo_candidates") if doc else None
        vib_p = getattr(self, "vib_panel", None)
        has_detailed_thermo = bool(vib_p is not None and hasattr(vib_p, "has_thermo_context") and vib_p.has_thermo_context())
        if d.get("composite_thermochemistry") or d.get("thermochemistry") or candidates or has_detailed_thermo:
            from modules.thermochemistry import build_widget as build_thermo
            title = "热力学" if (d.get("thermochemistry") or has_detailed_thermo) else "组合候选" if candidates else "热力学组合"
            w_th = build_thermo(dict(d, _auto_candidates=candidates or []))
            w_th.setProperty("_ephemeral_tab", True)
            if hasattr(w_th, "set_detailed_available"):
                w_th.set_detailed_available(has_detailed_thermo)
            if hasattr(w_th, "set_freq_scale") and vib_p is not None and hasattr(vib_p, "freq_scale"):
                w_th.set_freq_scale(vib_p.freq_scale())
            if hasattr(w_th, "detailed_thermo_requested"):
                w_th.detailed_thermo_requested.connect(self._open_detailed_thermo)
            tabs.append(("thermo", title, w_th))

        # 6. 原子电荷（GaussView 6 对标：3D 原子标数值、实时色标条与着色、偶极矩箭头、保留全部方案）
        from modules.charge_analysis import build_widget as build_chg, extract_charges
        if extract_charges(d) or d.get("dipole"):
            w_chg = build_chg(d)
            w_chg.setProperty("_ephemeral_tab", True)
            self._wire_charge_widget(w_chg)
            if doc is not None:
                doc["_charge_widget"] = w_chg
            self._active_charge_widget = w_chg
            tabs.append(("charges", "电荷", w_chg))
        else:
            if doc is not None:
                doc["_charge_widget"] = None
            self._active_charge_widget = None

        # 7. NMR / Raman / UV-Vis 数据表
        nmr_w = getattr(self, "nmr_panel", None) or getattr(self, "nmr_table", None)
        if d.get("nmr") and nmr_w is not None:
            tabs.append(("nmr", "NMR", nmr_w))
        if d.get("raman") and getattr(self, "raman_table", None) is not None:
            tabs.append(("raman", "Raman", self.raman_table))
        if d.get("uvvis") and getattr(self, "uv_table", None) is not None:
            tabs.append(("uvvis", "UV-Vis", self.uv_table))

        # 8. 计算资源与执行详情（含未完成/进行中的 ORCA 输出，均始终展示当前已输出详情）
        if (d.get("file_kind") == "orca_out" or d.get("orca_version")
                or d.get("maxcore_mb") is not None or d.get("memory_mb") is not None
                or d.get("memory_modules") or d.get("nprocs") or d.get("timings")
                or d.get("detailed_timings") or d.get("total_seconds") is not None):
            from modules.compute_details import build_widget as build_comp
            w_comp = build_comp(d)
            w_comp.setProperty("_ephemeral_tab", True)
            tabs.append(("compute", "计算详情", w_comp))

        # 9. 电磁与磁共振性质
        from modules.em_properties import build_widget as build_em, has_em_data
        if has_em_data(d):
            w_em = build_em(d)
            w_em.setProperty("_ephemeral_tab", True)
            w_em.color_requested.connect(self._v2_color_hfc)
            w_em.clear_color_requested.connect(self._clear_color)
            w_em.labels_requested.connect(self._v2_set_atom_labels)
            w_em.atom_selected.connect(self._v2_highlight_atom)
            if hasattr(w_em, "calc_input_requested"):
                w_em.calc_input_requested.connect(lambda p: self._open_job_submit(preset_calc=p))
            tabs.append(("em", "电磁/EPR", w_em))

        # 10. 输入文件还原（还原提交时的 .inp；默认放右侧最后一位）
        from modules.input_viewer import build_widget as build_inp, reconstruct_input
        if reconstruct_input(d):
            w_inp = build_inp(d)
            w_inp.setProperty("_ephemeral_tab", True)
            tabs.append(("input", "输入文件还原", w_inp))

        route = (d.get("route") or "").upper()
        ids = {tab[0] for tab in tabs}
        primary = None
        if "overview" in ids:
            primary = "overview"
        elif opt_w is not None:
            primary = "opt"
        elif "uvvis" in ids and (d.get("task") == "tddft" or "TDDFT" in route):
            primary = "uvvis"
        elif "nmr" in ids:
            primary = "nmr"
        elif "vib" in ids and d.get("task") == "freq" and not d.get("is_irc"):
            primary = "vib"
        loading_res = bool(doc is not None and doc.get("loading_results") and not self._editing)
        reload_tab = doc.get("_reload_preferred_tab") if doc is not None else None
        user_tab = doc.get("active_result_tab") if (doc and doc.get("_user_picked_right_tab")) else None
        if reload_tab and reload_tab in ids:
            preferred = reload_tab
            if doc is not None:
                doc["active_result_tab"] = reload_tab
                doc["_user_picked_right_tab"] = True
                if not loading_res:
                    doc.pop("_reload_preferred_tab", None)
        else:
            if doc is not None and reload_tab and not loading_res:
                doc.pop("_reload_preferred_tab", None)
            preferred = user_tab or primary or (doc.get("active_result_tab") if doc else None)
        owner_key = id(doc) if doc is not None else "default"
        self._refreshing_result_panel = True
        try:
            self._v2_priority_panel.set_available_tabs(
                tabs, preferred_tab=preferred, owner_key=owner_key
            )
        finally:
            self._refreshing_result_panel = False
        from core import settings as _settings
        if loading_res:
            self._v2_priority_panel.set_loading(
                True,
                str(doc.get("_results_stage") or ""),
                pct=doc.get("_results_pct"),
            )
        else:
            self._v2_priority_panel.set_loading(False)
        if (not tabs and not loading_res) or self._editing:
            self._v2_priority_dock.hide()
        elif bool(_settings.get("auto_show_results_on_open", True)) and (
            doc is None or not doc.get("_results_manually_closed")
        ):
            self._v2_priority_dock.show()
            self._ensure_right_dock_width()
        self._sync_orbital_sub_sidebar()
        self._sync_result_actions()

    def _sync_result_actions(self):
        from modules.spectrum_viewer import build_specs
        panel = self._v2_priority_panel
        doc = self._doc_by_path(None)
        available = set(panel.available_tab_ids()) if panel and doc and doc.get("loaded") else set()
        available.discard("overview")
        available.discard("surface")
        if doc and doc.get("loaded") and build_specs(self._meta):
            available.add("spectra")
        data = self._meta or {}
        has_geom = bool(data.get("geometry") and len(data.get("geometry") or ()) >= 2)
        if doc and doc.get("loaded") and (
            has_geom or data.get("bond_orders") or any((data.get("bond_orders_by_type") or {}).values())
        ):
            available.add("bond_orders")
        if (
            doc
            and doc.get("loaded")
            and not doc.get("_opt_failed")
            and (
                data.get("is_opt")
                or data.get("is_ts")
                or data.get("is_irc")
                or data.get("is_scan")
                or data.get("is_neb")
            )
        ):
            available.add("opt")
        self._sidebar.set_results_available(available)
        if getattr(self, "_results_drawer", None) is not None:
            self._results_drawer.set_available(available)
        return available

    def _toggle_results_drawer(self) -> None:
        """在左侧「计算结果」图标旁弹出一横排纯图标快捷栏。"""
        self._sync_result_actions()
        self._sidebar.show_results()
        self._sync_rail_active()

    def _v2_color_hfc(self, rows: list[dict]) -> None:
        if self.canvas is None or not len(self.canvas.symbols):
            return
        from display.viewport3d import RDBU, map_diverging
        n = len(self.canvas.symbols)
        vals = np.zeros(n, dtype=np.float64)
        for r in rows or []:
            idx = int(r.get("index", 0))
            if 0 <= idx < n and r.get("a_iso") is not None:
                vals[idx] = float(r["a_iso"])
        vmax = float(np.abs(vals).max()) or 1.0
        self.canvas.set_attribute_colors(map_diverging(vals, vmax=vmax))
        self._show_colorbar(RDBU, -vmax, vmax, "A_iso", "MHz")
        self.lbl_status.setText(f"原子着色：EPR 超精细耦合 A_iso（范围 ±{vmax:.2f} MHz）")

    def _v2_highlight_atom(self, atom_idx: int) -> None:
        if self.canvas is not None and 0 <= int(atom_idx) < len(self.canvas.symbols):
            self.canvas.selected = [int(atom_idx)]
            self.canvas._draw_selection()

    def _wire_charge_widget(self, w_chg) -> None:
        w_chg.color_spec_requested.connect(self._v2_color_charge_spec)
        w_chg.clear_color_requested.connect(self._clear_color)
        w_chg.labels_requested.connect(self._v2_set_atom_labels)
        w_chg.dipole_requested.connect(self._v2_set_dipole)
        w_chg.atom_selected.connect(self._v2_highlight_atom)
        if hasattr(w_chg, "calc_input_requested"):
            w_chg.calc_input_requested.connect(lambda p: self._open_job_submit(preset_calc=p))

    def _v2_set_atom_labels(self, labels) -> None:
        if self.canvas is not None and hasattr(self.canvas, "set_custom_atom_labels"):
            self.canvas.set_custom_atom_labels(labels)

    def _v2_set_dipole(self, vec, scale: float = 1.0, origin_mode: str = "geometry") -> None:
        if self.canvas is None or not hasattr(self.canvas, "set_dipole"):
            return
        if vec is None:
            self.canvas.set_dipole(None)
            self.lbl_status.setText("已隐藏分子偶极矩矢量")
            return
        self.canvas.set_dipole(vec, scale=float(scale), origin_mode=str(origin_mode))
        dx, dy, dz = (float(v) * 2.541746473 for v in vec)
        origin_names = {"geometry": "几何中心", "mass": "质心", "nuclear": "核电荷中心"}
        oname = origin_names.get(str(origin_mode), "几何中心")
        self.lbl_status.setText(
            f"偶极矩矢量（{oname} · {scale:.2f}×）  X {dx:+.3f}  Y {dy:+.3f}  Z {dz:+.3f} D"
        )

    def _v2_color_charge_spec(
        self, scheme_key: str, rows: list[dict], vmin: float, vmax: float, field: str = "charge"
    ) -> None:
        if self.canvas is None or not len(self.canvas.symbols):
            return
        from core.table_colors import get_charge_polarity_summary
        from display.viewport3d import get_charge_lut, map_esp_range
        n = len(self.canvas.symbols)
        vals = np.zeros(n, dtype=np.float64)
        fld = "spin" if field == "spin" else "charge"
        for r in rows or []:
            idx = int(r.get("index", 0))
            if scheme_key == "nbo" and idx > 0:
                idx -= 1  # NBO 输出 1-based
            if 0 <= idx < n:
                vals[idx] = float(r.get(fld) or 0.0)
        lo, hi = float(vmin), float(vmax)
        if hi <= lo:
            m = float(np.abs(vals).max()) or 1.0
            lo, hi = -m, m
        lut = get_charge_lut()
        neg_lbl, pos_lbl = get_charge_polarity_summary()
        self.canvas.set_attribute_colors(map_esp_range(vals, lo, hi, lut))
        unit = "μ_B" if fld == "spin" else "e"
        from core.i18n import tr as _tr
        label = f"{scheme_key.upper()} {_tr('自旋')}" if fld == "spin" else scheme_key.upper()
        self._last_charge_color_args = ("spec", scheme_key, rows, lo, hi, fld)
        self._show_colorbar(lut, lo, hi, label, unit)
        self.lbl_status.setText(
            _tr(
                "原子着色：{label}（{neg}=负 / {pos}=正，范围 [{lo:+.3f}, {hi:+.3f}] {unit}）",
                label=label, neg=neg_lbl, pos=pos_lbl, lo=lo, hi=hi, unit=unit,
            )
        )

    def _on_viewport_colorbar_double_clicked(self, global_pos=None) -> None:
        """双击 3D 视口右侧垂直色标时打开电荷色标编辑菜单并同步刷新列表与 3D 配色。"""
        doc = self._doc_by_path(None) if hasattr(self, "_doc_by_path") else None
        w_chg = (doc.get("_charge_widget") if doc else None) or getattr(self, "_active_charge_widget", None)
        if w_chg is not None:
            w_chg.open_colorbar_menu(global_pos)
            return
        from modules.charge_analysis import ChargeAnalysisWidget
        helper = ChargeAnalysisWidget(parent=self)
        helper.style_changed.connect(self._reapply_last_charge_color)
        helper.open_colorbar_menu(global_pos)
        helper.deleteLater()

    def _reapply_last_charge_color(self) -> None:
        args = getattr(self, "_last_charge_color_args", None)
        if not args or self.canvas is None or getattr(self.canvas, "_attr_colors", None) is None:
            return
        if args[0] == "spec":
            _, sk, rows, lo, hi, fld = args
            self._v2_color_charge_spec(sk, rows, lo, hi, fld)
        elif args[0] == "kind":
            self._color_by(args[1])

    def _v2_color_charges(self, scheme_key: str, rows: list[dict], custom_vmax: float = 0.0) -> None:
        vmax = float(custom_vmax) if float(custom_vmax) > 1e-6 else 0.0
        self._v2_color_charge_spec(scheme_key, rows, -vmax, vmax, "charge")

    # ------------------------------------------------------------ 左侧 ChemDraw 式工具栏调度

    def _on_sidebar_action(self, action_id: str) -> None:
        if action_id == "open":
            self._pick_file()
        elif action_id == "save":
            self._save_current_structure()
        elif action_id == "results":
            self._toggle_results_drawer()
        elif action_id.startswith("result_"):
            key = action_id.removeprefix("result_")
            if key not in self._sync_result_actions():
                return
            if self._editing:
                self._exit_edit_mode()
            if key == "bond_orders":
                self._open_bond_analysis()
            elif key == "spectra":
                self._open_spectrum()
            elif key == "opt":
                if not self._show_result_tab("opt"):
                    doc_cur = self._doc_by_path(None)
                    if doc_cur is not None:
                        doc_cur["_reload_preferred_tab"] = "opt"
                    if getattr(self, "_current_path", None):
                        self._open_optviewer(self._current_path)
            else:
                self._show_result_tab(key)
        elif action_id == "editor":
            if getattr(self, "_editing", False):
                self._exit_edit_mode()
            else:
                if self.canvas is None:
                    self._new_document()
                else:
                    self._enter_edit_mode()
        elif action_id.startswith("ed_"):
            self._dispatch_editor_subtool(action_id)
        elif action_id == "forcefield":
            self._v2_run_forcefield()
        elif action_id == "atom_groups":
            self._open_atom_groups()
        elif action_id == "symmetry":
            self._v2_open_symmetry()
        elif action_id == "mol_info":
            self._v2_open_mol_info()
        elif action_id == "charges":
            if not self._show_result_tab("charges"):
                self._v2_open_widget_dialog("电荷显示", self._make_charge_widget())
        elif action_id == "surfaces":
            if self._editing:
                self._exit_edit_mode()
            self._v2_open_surfaces_menu()
        elif action_id == "orbitals":
            self._show_result_tab("orbitals")
        elif action_id == "spectra":
            self._open_spectrum()
        elif action_id == "thermo":
            if not self._show_result_tab("thermo"):
                from modules.thermochemistry import build_widget
                w_th = build_widget(self._meta)
                vib_p = getattr(self, "vib_panel", None)
                has_det = bool(vib_p is not None and hasattr(vib_p, "has_thermo_context") and vib_p.has_thermo_context())
                if hasattr(w_th, "set_detailed_available"):
                    w_th.set_detailed_available(has_det)
                if hasattr(w_th, "detailed_thermo_requested"):
                    w_th.detailed_thermo_requested.connect(self._open_detailed_thermo)
                self._v2_open_widget_dialog("热力学性质与组合计算", w_th)
        elif action_id == "compute":
            if not self._show_result_tab("compute"):
                from modules.compute_details import build_widget
                self._v2_open_widget_dialog("计算资源与执行详情", build_widget(self._meta))
        elif action_id == "job_submit":
            self._open_job_submit()
        elif action_id == "job_runner":
            self._open_job_monitor()
        elif action_id == "scheduler":
            has_mol = (
                (getattr(self, "_editing", False) and getattr(self, "_editor_vc", None) is not None and self._editor_vc.struct.n_atoms > 0)
                or (getattr(self, "canvas", None) is not None and len(self.canvas.symbols) > 0)
            )
            if has_mol:
                self._open_job_submit(initial_tab="chain", queue_mode="parallel")
            else:
                from modules.job_scheduler import open_dialog
                w = open_dialog(parent=self)
                self._track_child_window(w, delete_on_close=True)
        elif action_id == "processes":
            from modules.process_manager import open_dialog
            w = open_dialog(parent=self)
            self._track_child_window(w, delete_on_close=True)
        elif action_id == "md":
            if not self._show_result_tab("md"):
                from modules.md_viewer import build_widget
                w_md = build_widget(self._meta)
                w_md.frame_selected.connect(self._goto_frame)
                self._v2_open_widget_dialog("分子动力学轨迹", w_md)
        elif action_id == "em_props":
            if not self._show_result_tab("em"):
                from modules.em_properties import build_widget
                w_em = build_widget(self._meta)
                if hasattr(w_em, "calc_input_requested"):
                    w_em.calc_input_requested.connect(lambda p: self._open_job_submit(preset_calc=p))
                self._v2_open_widget_dialog("电磁与磁共振性质", w_em)
        elif action_id == "batch":
            from modules.batch_processor import open_dialog
            w = open_dialog(parent=self)
            self._track_child_window(w, delete_on_close=True)
        elif action_id == "help_guide":
            self._open_help_guide()

    def _open_help_guide(self) -> None:
        from display import open_help_guide
        w = open_help_guide(parent=self)
        self._track_child_window(w, delete_on_close=True)

    def _dispatch_editor_subtool(self, act: str) -> None:
        if not getattr(self, "_editing", False):
            self._enter_edit_mode()
        vc = getattr(self, "_editor_vc", None)
        if vc is None:
            return
        try:
            if act == "ed_element":
                vc._builder_pick_element()
            elif act == "ed_rings":
                vc._builder_ring_clicked()
            elif act == "ed_add_h":
                vc._run_add_hydrogens()
            elif act == "ed_bond_order":
                vc._builder_measure("order")
            elif act == "ed_measure":
                vc._builder_measure("bond")
            elif act == "ed_forcefield":
                vc._optimize()
            elif act == "ed_gimbal":
                vc.toggle_gimbal()
            elif act == "ed_delete":
                vc._builder_delete_clicked()
            elif act == "ed_undo":
                vc._undo()
            elif act == "ed_redo":
                vc._redo()
        except Exception as exc:  # noqa: BLE001
            self.lbl_status.setText(f"编辑工具执行失败：{exc}")

    def _make_charge_widget(self):
        from modules.charge_analysis import build_widget
        w = build_widget(self._meta)
        self._wire_charge_widget(w)
        return w

    def _v2_open_widget_dialog(self, title: str, widget, *, w: int = 620, h: int = 460) -> None:
        if self._workspace is not None:
            self._ensure_v2_priority_dock()
            panel = self._v2_priority_panel
            key = "detail_" + title
            widget.setProperty("_ephemeral_tab", True)
            panel.upsert_tab(key, title, widget, select=True)
            activate_dock(self._workspace, self._v2_priority_dock, Qt.RightDockWidgetArea)
            self._ensure_right_dock_width()
            return
        dlg = QDialog(self)
        dlg.setWindowTitle(title)
        dlg.resize(w, h)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.addWidget(widget, 1)
        dlg.show()
        self._track_child_window(dlg, delete_on_close=True)

    def _v2_run_forcefield(self) -> None:
        if self.canvas is None or not len(self.canvas.symbols):
            self.lbl_status.setText("请先打开分子结构再运行力场优化")
            return
        from core.atom_groups import frozen_atom_indices
        from modules.forcefield_optimizer import optimize_async
        syms = list(self.canvas.symbols)
        coords = np.array(self.canvas.coords, dtype=np.float64)
        sel = sorted(getattr(self.canvas, "selected", ())) or None
        doc = self._doc_by_path(None)
        frozen = frozen_atom_indices((doc or {}).get("atom_groups"), len(syms))
        target = set(sel) if sel else set(range(len(syms)))
        movable = sorted(target - frozen)
        if not movable:
            self.lbl_status.setText("所选目标原子均已冻结，未执行力场优化")
            return
        eff_indices = movable if (sel or frozen) else None
        frozen_snap = set(frozen)
        frozen_hint = f"（已固定 {len(frozen)} 个冻结原子）" if frozen else ""
        self._on_v2_progress(-1, f"正在执行全周期表力场优化（OV_UFF · L-BFGS）{frozen_hint}…")

        def _done(res, err):
            self._hide_v2_progress()
            if err is not None or res is None:
                self.lbl_status.setText(f"力场优化失败：{err}")
                return
            if self.canvas is not None:
                cur_doc = self._doc_by_path(None)
                if cur_doc is not doc or list(self.canvas.symbols) != syms:
                    self.lbl_status.setText("结构在优化期间已切换，已保留当前结构")
                    return
                if frozen_atom_indices((cur_doc or {}).get("atom_groups"), len(syms)) != frozen_snap:
                    self.lbl_status.setText("冻结状态在优化期间已变更，已保留当前结构")
                    return
                self.canvas.set_coords(res.coords)
                e_str = f" · E = {res.energy_kcal:.2f} kcal/mol" if res.energy_kcal is not None else ""
                self.lbl_status.setText(f"力场优化完成（{res.engine}）{frozen_hint}{e_str}")

        optimize_async(syms, coords, indices=eff_indices, on_done=_done)

    def _current_geometry(self):
        if self._editing:
            atoms = self._editor_vc.struct.atoms
            return [atom.symbol for atom in atoms], np.array([atom.position for atom in atoms], dtype=float).reshape(-1, 3)
        if self.canvas is None:
            return [], np.empty((0, 3))
        return list(self.canvas.symbols), np.array(self.canvas.coords, dtype=float, copy=True)

    def _geometry_update_handler(self, symbols, coords):
        doc = self._doc_by_path(None)
        expected = coords.copy()

        def apply(new_coords, message, *, rebond: bool = False):
            current_symbols, current = self._current_geometry()
            if (self._doc_by_path(None) is not doc or current_symbols != symbols
                    or not np.allclose(current, expected, atol=1e-6, rtol=0)):
                self.lbl_status.setText("结构已切换或修改，请重新打开此工具。")
                return
            if not self._editing:
                self._enter_edit_mode()
            vc = self._editor_vc

            def set_positions():
                for i, xyz in enumerate(new_coords):
                    vc.struct.set_position(i, *xyz)
                if rebond and hasattr(vc.struct, "clear_bond_overrides"):
                    vc.struct.clear_bond_overrides()

            vc._suppress_symmetry_constraint = True
            try:
                vc._mutate(message, set_positions, keep_selection=True, recenter=False)
            finally:
                vc._suppress_symmetry_constraint = False
            expected[:] = new_coords
            self.lbl_status.setText(message)
        return apply

    def _open_atom_groups(self):
        doc = self._doc_by_path(None)
        if doc is None or self.canvas is None:
            self.lbl_status.setText("请先打开分子结构")
            return
        card = doc.get("group_dock")
        if card is not None and not card.isHidden():
            card.hide()
            self._sync_rail_active()
            return
        if card is None:
            from modules.structure_editor.atom_groups import AtomGroupPanel
            from app.workspace_selection import ViewAtomGroups
            card = FloatingToolCard("原子群", width=740, anchor="bottom", external=True)
            card.setObjectName("atomGroupDock")
            doc["group_dock"] = card
            doc["view_groups"] = ViewAtomGroups(doc, self.lbl_status.setText)
            panel = AtomGroupPanel(
                doc["view_groups"],
                lambda: doc.get("atom_groups", {}),
                selection_mode_setter=self._set_canvas_selection_mode,
            )
            card.setWidget(panel)
            if hasattr(panel, "attach_header"):
                panel.attach_header(card)
            card.visibilityChanged.connect(panel.set_dock_visible)
            card.visibilityChanged.connect(lambda visible: self._activate_group_selection(doc) if visible else None)
            card.visibilityChanged.connect(lambda _v=False: self._sync_rail_active())
        if self._editing and self._editor_vc is not card.widget().editor:
            self._bind_editor_groups(doc, self._editor_vc)
        host = self._active_canvas_host()
        if host is not None:
            card.attach_to(host)
        self._hide_left_floating_cards(except_widget=card)
        card.show()
        self._activate_group_selection(doc)
        self._refresh_selection_tools()
        self._sync_rail_active()

    def _activate_group_selection(self, doc):
        if self._editing and self._doc_by_path(None) is doc:
            vc = self._editor_vc
            if (vc._place_mode or vc._atom_tool or vc.measure_mode or vc.gimbal_active()
                    or vc._tool_mode != self.canvas._tool_mode):
                vc._set_tool_mode(self.canvas._tool_mode)

    @staticmethod
    def _bind_editor_groups(doc, vc):
        dock = doc.get("group_dock")
        if dock is None:
            return
        widget = dock.widget()
        if vc is not None:
            vc._group_dock = dock
            widget.editor = vc
            widget.group_source = None
        else:
            widget.editor = doc["view_groups"]
            widget.group_source = lambda: doc.get("atom_groups", {})
        widget.reload()

    def _close_structure_panels(self):
        self._overview_timer.stop()
        for doc in self._docs:
            group_dock = doc.get("group_dock")
            if group_dock is not None and not group_dock.isHidden():
                group_dock.hide()
        pop = getattr(self, "_results_popover", None)
        if pop is not None and pop.isVisible():
            pop.close()
        for dock in tuple(self._structure_panels.values()):
            if hasattr(dock, "detach"):
                dock.detach(None)
            dock.close()
            dock.deleteLater()
        self._structure_panels.clear()
        if getattr(self, "_v2_priority_panel", None) is not None:
            self._v2_priority_panel.remove_tab("overview")
        self._overview_widget = None
        self._sync_rail_active()

    def _raise_structure_panel(self, key, symbols, coords, area):
        dock = self._structure_panels.get(key)
        if dock is None:
            return False
        if not dock.isHidden():
            dock.hide()
            self._sync_rail_active()
            return True
        old_symbols, old_coords = dock.geometry_source
        if old_symbols != symbols or not np.array_equal(old_coords, coords):
            return False
        if isinstance(dock, FloatingToolCard):
            host = self._active_canvas_host()
            if host is not None:
                dock.attach_to(host)
            self._hide_left_floating_cards(except_widget=dock)
            dock.show()
        else:
            activate_dock(self._workspace, dock, area)
        self._sync_rail_active()
        return True

    def _show_structure_panel(self, key, title, widget, area, geometry, *, subtitle=None):
        old = self._structure_panels.pop(key, None)
        if old is not None:
            if hasattr(old, "detach"):
                old.detach(None)
            old.close()
            old.deleteLater()

        if area == Qt.LeftDockWidgetArea:
            card_w = 296 if key == "symmetry" else (276 if key == "surfaces" else 320)
            card = FloatingToolCard(title, width=card_w)
            card.setObjectName(key + "Dock")
            card.geometry_source = geometry
            card.setWidget(widget)
            if hasattr(widget, "attach_header"):
                widget.attach_header(card)
            self._structure_panels[key] = card
            card.visibilityChanged.connect(lambda _v=False: self._sync_rail_active())
            host = self._active_canvas_host()
            if host is not None:
                card.attach_to(host)
            self._hide_left_floating_cards(except_widget=card)
            card.show()
            self._sync_rail_active()
            return

        dock = QDockWidget(title, self._workspace)
        dock.setObjectName(key + "Dock")
        dock.geometry_source = geometry
        dock.setAttribute(Qt.WA_DeleteOnClose)
        dock.setWidget(widget)
        dock.setMinimumWidth(260)
        hdr = install_panel_header(dock, title, subtitle)
        if hasattr(widget, "attach_header"):
            widget.attach_header(hdr)
        self._structure_panels[key] = dock

        def discard(*_):
            if self._structure_panels.get(key) is dock:
                self._structure_panels.pop(key, None)
            self._sync_rail_active()

        dock.destroyed.connect(discard)
        dock.visibilityChanged.connect(lambda _v=False: self._sync_rail_active())
        activate_dock(self._workspace, dock, area, width=T.INSPECTOR_W)
        self._sync_rail_active()

    def _refresh_symmetry_status_bar(self) -> None:
        lbl = getattr(self, "lbl_symmetry", None)
        if lbl is None:
            return
        doc = self._doc_by_path(None) if hasattr(self, "_doc_by_path") else None
        sess = doc.get("symmetry_session") if doc else None
        text = sess.status_text() if sess is not None else ""
        if text:
            lbl.setText(text)
            lbl.show()
        else:
            lbl.hide()

    def _on_symmetry_constraint_changed(self, doc, session) -> None:
        if doc is not None:
            doc["symmetry_session"] = session
        if getattr(self, "_editing", False) and self._editor_vc is not None:
            self._editor_vc._symmetry_session = session
            syms, pts = self._current_geometry()
            if syms:
                session.refresh_frame(syms, pts)
        self._refresh_symmetry_status_bar()

    def _on_editor_symmetry_changed(self, *, live: bool = False) -> None:
        doc = self._doc_by_path(None) if hasattr(self, "_doc_by_path") else None
        sess = doc.get("symmetry_session") if doc else None
        if sess is None or not sess.enabled:
            return
        if live and not sess.always_track:
            return
        syms, pts = self._current_geometry()
        if not syms:
            return
        card = self._structure_panels.get("symmetry")
        if card is not None and card.widget() is not None:
            card.geometry_source = (syms, pts)
            card.widget().set_structure(syms, pts)
        elif sess.always_track:
            from modules.symmetry_analyzer import detect_point_group
            try:
                res = detect_point_group(syms, pts, tolerance=sess.tolerance)
                sess.current_pg = res.point_group
                if sess.is_constraining():
                    sess.refresh_frame(syms, pts)
                self._refresh_symmetry_status_bar()
            except Exception:  # noqa: BLE001
                pass

    def _v2_open_symmetry(self) -> None:
        symbols, coords = self._current_geometry()
        if not symbols:
            self.lbl_status.setText("请先打开分子结构")
            return
        if self._raise_structure_panel("symmetry", symbols, coords, Qt.LeftDockWidgetArea):
            return
        from modules.symmetry_analyzer import build_widget
        from modules.symmetry_analyzer.constraint import SymmetryConstraintSession
        doc = self._doc_by_path(None)
        sess = doc.get("symmetry_session") if doc else None
        if sess is None:
            sess = SymmetryConstraintSession()
            sess.enabled = True
            if doc is not None:
                doc["symmetry_session"] = sess
        widget = build_widget(symbols, coords, session=sess)
        apply = self._geometry_update_handler(symbols, coords)
        widget.symmetrized.connect(
            lambda positions, pg, w=widget: apply(
                positions, f"已对称化至 {pg}", rebond=w.rebond_after_symmetrize()
            )
        )
        widget.constraint_changed.connect(
            lambda s, d=doc: self._on_symmetry_constraint_changed(d, s)
        )
        self._show_structure_panel("symmetry", "点群与对称性", widget, Qt.LeftDockWidgetArea, (symbols, coords))
        self._on_symmetry_constraint_changed(doc, sess)

    def _geometry_document_for(self, symbols, coords, *, doc: dict | None = None, data: dict | None = None):
        meta_src = data if data is not None else (self._meta or {})
        target_doc = doc if doc is not None else (self._doc_by_path(None) if hasattr(self, "_doc_by_path") else None)
        out = dict(meta_src)
        is_edited = bool(
            (target_doc or {}).get("edited")
            or (getattr(self, "_editing", False) and getattr(self, "_editor_vc", None) is not None and self._editor_vc._edited)
        )
        if is_edited:
            out = {key: out.get(key) for key in ("charge", "multiplicity")}
        out["geometry"] = [
            dict(symbol=symbol, x=float(x), y=float(y), z=float(z))
            for symbol, (x, y, z) in zip(symbols, coords)
        ]
        src_path = (target_doc.get("path") if target_doc else None) or getattr(self, "_current_path", None)
        out["source_name"] = Path(src_path).name if src_path else None
        return out

    def _geometry_document(self, symbols, coords):
        return self._geometry_document_for(symbols, coords)

    def _resolve_doc_geometry(self, doc: dict | None = None, data: dict | None = None) -> tuple[list[str], np.ndarray]:
        active_doc = self._doc_by_path(None) if hasattr(self, "_doc_by_path") else None
        if doc is None or doc is active_doc:
            syms, crds = self._current_geometry()
            if syms:
                return syms, crds
        if doc is not None and doc.get("edited"):
            ed = doc["edited"]
            syms = list(ed.get("symbols") or [])
            crds = np.asarray(ed.get("coords") or [], dtype=np.float64).reshape(-1, 3)
            if syms and len(crds) == len(syms):
                return syms, crds
        geom = (data or {}).get("geometry") or ((doc or {}).get("meta") or {}).get("geometry") or []
        if geom:
            return (
                [a["symbol"] for a in geom],
                np.array([[a["x"], a["y"], a["z"]] for a in geom], dtype=np.float64).reshape(-1, 3),
            )
        cv = (doc or {}).get("canvas")
        if cv is not None and len(cv.symbols):
            return list(cv.symbols), np.array(cv.coords, dtype=np.float64, copy=True).reshape(-1, 3)
        return [], np.empty((0, 3), dtype=np.float64)

    def _ensure_doc_overview_widget(self, *, doc: dict | None = None, data: dict | None = None):
        from modules.molecule_info import StructureOverview
        from shiboken6 import isValid

        symbols, coords = self._resolve_doc_geometry(doc=doc, data=data)
        if not symbols:
            return None
        doc_payload = self._geometry_document_for(symbols, coords, doc=doc, data=data)
        meta_sig = (
            doc_payload.get("source_name"),
            doc_payload.get("charge"),
            doc_payload.get("multiplicity"),
            doc_payload.get("final_energy"),
            doc_payload.get("orca_version"),
            doc_payload.get("route"),
            len(doc_payload.get("jobs") or ()),
            bool(doc_payload.get("casscf")),
            bool(doc_payload.get("nevpt2")),
        )
        widget = (doc.get("_overview_widget") if doc is not None else None) or getattr(self, "_overview_widget", None)
        if widget is None or not isValid(widget):
            widget = StructureOverview(doc_payload)
            widget._meta_sig = meta_sig
            self._identify_overview(widget, symbols, coords)
        else:
            old_symbols, old_coords = getattr(widget, "snapshot", (None, None))
            geom_changed = (
                old_symbols != symbols
                or old_coords is None
                or old_coords.shape != coords.shape
                or not np.array_equal(old_coords, coords)
            )
            if geom_changed or getattr(widget, "_meta_sig", None) != meta_sig:
                saved_pg = None
                if not geom_changed and "几何点群" in getattr(widget, "values", {}):
                    saved_pg = widget.values["几何点群"].text()
                widget.set_document(doc_payload)
                widget._meta_sig = meta_sig
                if geom_changed or not saved_pg or saved_pg == tr("正在识别…"):
                    self._identify_overview(widget, symbols, coords)
                elif "几何点群" in widget.values:
                    widget.values["几何点群"].setText(saved_pg)
        if doc is not None:
            doc["_overview_widget"] = widget
        active_doc = self._doc_by_path(None) if hasattr(self, "_doc_by_path") else None
        if doc is None or doc is active_doc:
            self._overview_widget = widget
        return widget

    def _open_internals(self):
        from modules.molecule_info import MoleculeInfoWidget
        symbols, coords = self._current_geometry()
        if self._raise_structure_panel("internals", symbols, coords, Qt.LeftDockWidgetArea):
            return
        widget = MoleculeInfoWidget(self._geometry_document(symbols, coords), section="internals")
        apply = self._geometry_update_handler(symbols, coords)
        widget.geometry_updated.connect(lambda positions: apply(positions, "已应用内坐标修改"))
        self._show_structure_panel("internals", "冗余内坐标", widget, Qt.LeftDockWidgetArea, (symbols, coords))

    def _open_bond_analysis(self):
        from modules.molecule_info import MoleculeInfoWidget
        panel = self._v2_priority_panel
        if "bond_orders" not in panel.available_tab_ids():
            widget = MoleculeInfoWidget(self._meta, section="bonds")
            widget.setProperty("_ephemeral_tab", True)
            if hasattr(widget, "calc_input_requested"):
                widget.calc_input_requested.connect(lambda p: self._open_job_submit(preset_calc=p))
            panel.upsert_tab("bond_orders", "键级分析", widget)
        self._show_result_tab("bond_orders")

    def _v2_open_mol_info(self) -> None:
        """在右侧检查器首个标签页「基本信息」展示分子基本信息；若已打开则收起检查器。"""
        symbols, coords = self._current_geometry()
        if not symbols:
            self.lbl_status.setText("请先打开分子结构")
            return
        self._ensure_v2_priority_dock()
        panel = self._v2_priority_panel
        dock = self._v2_priority_dock
        if panel is None or dock is None:
            return

        doc = self._doc_by_path(None) if hasattr(self, "_doc_by_path") else None
        # 再次点击且当前正展示基本信息 → 收起右侧检查器
        if not dock.isHidden() and panel.current_tab_id() == "overview":
            if doc is not None:
                doc["_results_manually_closed"] = True
            dock.hide()
            self._sync_rail_active()
            return

        if doc is not None:
            doc.pop("_results_manually_closed", None)
        widget = self._ensure_doc_overview_widget(doc=doc, data=self._meta)
        if widget is None:
            return
        panel.upsert_tab("overview", "基本信息", widget, priority=-10, select=True)
        activate_dock(self._workspace, dock, Qt.RightDockWidgetArea, width=T.INSPECTOR_W)
        self._sync_rail_active()

    def _identify_overview(self, widget, symbols, coords):
        from core.tasks import run_in_background
        from modules.symmetry_analyzer import detect_point_group
        from shiboken6 import isValid
        widget.snapshot = (symbols, coords)

        def done(result, error):
            if isValid(widget) and widget.snapshot[1] is coords:
                value = widget.values["几何点群"]
                value.setText("识别失败" if error else f"{result.point_group}（0.05 Å）")
                if error:
                    value.setToolTip(str(error))
        if symbols:
            run_in_background(lambda: detect_point_group(symbols, coords), on_done=done)
        else:
            widget.values["几何点群"].setText("无原子")

    def _refresh_overview(self):
        from shiboken6 import isValid
        widget = getattr(self, "_overview_widget", None)
        if widget is None or not isValid(widget):
            return
        symbols, coords = self._current_geometry()
        old_symbols, old_coords = getattr(widget, "snapshot", (None, None))
        if symbols != old_symbols or old_coords is None or not np.array_equal(coords, old_coords):
            widget.set_document(self._geometry_document(symbols, coords))
            self._identify_overview(widget, symbols, coords)

    def _v2_open_surfaces_menu(self) -> None:
        """左侧活动栏「分子表面」：直接以左侧工具抽屉切换显示，不再弹出右键菜单。"""
        dock = self._structure_panels.get("surfaces")
        if dock is not None and not dock.isHidden():
            dock.hide()
            self._sync_rail_active()
            return
        self._v2_open_surfaces()

    def _v2_open_surfaces(self, initial_kind: str | None = None) -> None:
        """在左侧工具抽屉打开「分子表面」控制页，表面直接原位叠加在主三维画布上。"""
        from modules.surface_viewer import build_widget
        w = build_widget()

        if self.canvas is not None:
            cur_kind = initial_kind if initial_kind is not None else (getattr(self.canvas, "_surface_kind", None) or "none")
            cur_q = getattr(self.canvas, "_surface_quality", "fine") or "fine"
            cur_op = float(getattr(self.canvas, "_surface_opacity", 0.68))
            cur_pr = float(getattr(self.canvas, "_surface_probe_radius", 1.40))
            cur_style = str(getattr(self.canvas, "_surface_style", "edgy_glass"))
            cur_cmap = str(getattr(self.canvas, "_esp_colormap", "bwr"))
            cur_vmax = float(getattr(self.canvas, "_esp_vmax_override", 0.0))
            cur_ext = bool(getattr(self.canvas, "_esp_show_extrema", False))
            if hasattr(w, "sync_state"):
                w.sync_state(
                    kind=cur_kind, quality=cur_q, opacity=cur_op,
                    probe_radius=cur_pr, show_surface=(cur_kind != "none"),
                    show_atoms=bool(getattr(self.canvas, "_atoms_visible", True)),
                    style=cur_style, colormap=cur_cmap, esp_vmax=cur_vmax,
                    show_extrema=cur_ext, skeleton_preset="",
                )
            else:
                for widget in (w.combo_kind, w.combo_q, w.slider_op, w.spin_probe, w.chk_surface, w.chk_atoms):
                    widget.blockSignals(True)
                ik = w.combo_kind.findData(cur_kind)
                if ik >= 0:
                    w.combo_kind.setCurrentIndex(ik)
                iq = w.combo_q.findData(cur_q)
                if iq >= 0:
                    w.combo_q.setCurrentIndex(iq)
                w.slider_op.setValue(int(round(cur_op * 100)))
                w.lbl_op.setText(f"{w.slider_op.value()}%")
                w.spin_probe.setValue(cur_pr)
                w.chk_surface.setChecked(cur_kind != "none")
                w.chk_atoms.setChecked(bool(getattr(self.canvas, "_atoms_visible", True)))
                for widget in (w.combo_kind, w.combo_q, w.slider_op, w.spin_probe, w.chk_surface, w.chk_atoms):
                    widget.blockSignals(False)

        def _open_cube():
            p, _ = QFileDialog.getOpenFileName(self, "选择 .cube 文件", "", "Gaussian Cube (*.cube);;所有文件 (*)")
            if p:
                self.open_file(p)

        def _on_cfg(cfg):
            if self.canvas is None:
                return
            if cfg.kind == "density":
                _open_cube()
                return
            sk_p = getattr(cfg, "skeleton_preset", "")
            if sk_p and sk_p != getattr(self.canvas, "display_preset", None):
                if hasattr(self, "_sync_appearance_to_all_views"):
                    self._sync_appearance_to_all_views(preset=str(sk_p), persist=True, skip_surface=w)
                elif hasattr(self.canvas, "set_display_preset"):
                    self.canvas.set_display_preset(sk_p)
            if hasattr(self.canvas, "set_surface_style"):
                self.canvas.set_surface_style(getattr(cfg, "style", "edgy_glass"))
            if hasattr(self.canvas, "set_esp_colormap"):
                self.canvas.set_esp_colormap(getattr(cfg, "colormap", "bwr"))
            if hasattr(self.canvas, "set_esp_vmax"):
                self.canvas.set_esp_vmax(float(getattr(cfg, "esp_vmax", 0.0)))
            if hasattr(self.canvas, "set_esp_extrema_visible"):
                self.canvas.set_esp_extrema_visible(bool(getattr(cfg, "show_extrema", False)))
            if hasattr(self.canvas, "set_surface_quality"):
                self.canvas.set_surface_quality(cfg.quality)
            if hasattr(self.canvas, "set_surface_opacity"):
                self.canvas.set_surface_opacity(cfg.opacity)
            if hasattr(self.canvas, "set_surface_probe_radius"):
                self.canvas.set_surface_probe_radius(cfg.probe_radius)
            active = None if (not cfg.show_surface or cfg.kind == "none") else cfg.kind
            if active is not None and hasattr(self.canvas, "show_atoms") and w.chk_atoms.isChecked():
                self.canvas.show_atoms(True)
            self.canvas.set_surface(active)
            w.set_status("已关闭分子表面" if active is None else f"已在主视图原位显示 {active.upper()} 表面")

        def _export_esp_cube():
            if self.canvas is None or not len(self.canvas.symbols):
                return
            from pathlib import Path as _P
            from PySide6.QtWidgets import QFileDialog
            from core.tasks import run_in_background
            from modules.structure_viewer.surfaces import default_esp_cube_path, molecular_surface

            default_p = str(default_esp_cube_path(self._current_path))
            out_p, _ = QFileDialog.getSaveFileName(
                self, tr("导出 ESP Gaussian .cube 文件"), default_p, tr("Gaussian Cube (*.cube);;所有文件 (*)"),
            )
            if not out_p:
                return
            syms_snap = list(self.canvas.symbols)
            coords_snap = self.canvas.coords.copy()
            q_snap = getattr(self.canvas, "_surface_quality", "medium")
            chg_snap = getattr(self.canvas, "_surface_charges", None)
            src_snap = self._current_path
            w.set_status(tr("正在后台计算并导出 ESP .cube 文件…"))

            def _work():
                return molecular_surface(
                    syms_snap, coords_snap, "esp",
                    quality=q_snap, charges=chg_snap,
                    source_path=src_snap, cube_path=out_p, export_cube=True,
                )

            def _done(res, err):
                if err is not None or not res or not res.get("cube_path"):
                    w.set_status(tr("导出 ESP .cube 失败：{err}").format(err=err or "unknown"))
                    return
                saved_name = _P(res["cube_path"]).name
                w.set_status(tr("已导出 ESP .cube：{name}").format(name=saved_name))
                self.lbl_status.setText(tr("已导出 ESP 格点文件：{path}").format(path=res["cube_path"]))

            run_in_background(_work, on_done=_done)

        w.config_changed.connect(_on_cfg)
        w.atoms_visibility_changed.connect(
            lambda on: self.canvas.show_atoms(on) if (self.canvas is not None and hasattr(self.canvas, "show_atoms")) else None
        )
        w.open_cube_requested.connect(_open_cube)
        if hasattr(w, "export_esp_cube_requested"):
            w.export_esp_cube_requested.connect(_export_esp_cube)
        if hasattr(w, "export_image_requested"):
            w.export_image_requested.connect(
                lambda trans=True: self._export_view(ask_path=True, default_transparent=bool(trans))
            )

        if getattr(self, "_workspace", None) is not None:
            symbols, coords = self._current_geometry()
            self._show_structure_panel("surfaces", "分子表面", w, Qt.LeftDockWidgetArea, (symbols, coords))
            if initial_kind is not None:
                w._emit()
            return

        self._v2_open_widget_dialog(tr("分子表面设置"), w, w=420, h=320)
        if initial_kind is not None:
            w._emit()
