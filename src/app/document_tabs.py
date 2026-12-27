"""Document tabs, disposal and background memory management."""
from __future__ import annotations

import gc
import os
import sys
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QApplication, QPushButton, QTabBar
from core import settings, sniff
from core.i18n import tr
from core.logs import swallowed
from app.window_constants import APP_NAME, TXT_DIM, VERSION


class DocumentTabsMixin:
    def _pick_file(self):
        from PySide6.QtWidgets import QFileDialog
        last = settings.get("last_dir", "")
        from core.i18n import tr
        patterns = (
            "*.out *.inp *.xyz *.trj *.mol *.sdf *.sd *.mol2 *.pdb *.ent *.cif *.mmcif *.cml *.gjf *.com "
            "*.mae *.c3xml *.c3d *.c3t *.cc1 *.cc2 *.alc *.ct *.mcm *.msm *.smd *.sml *.mop *.mopin "
            "*.int *.gro *.vasp *.cdxml *.cdx *.molden *.fch *.fchk *.cube *.gbw *.hess "
            "*.spectrum *.spectrum.root* *.log *.txt"
        )
        paths, _ = QFileDialog.getOpenFileNames(
            self, tr("打开结构或 ORCA 文件"), last,
            tr("ORCA / 结构文件") + f" ({patterns});;" + tr("所有文件") + " (*)")
        if paths:
            self.open_files(paths)

    def _add_file_tab(self, path: str) -> int | None:
        """为文件创建（或定位已有）标签页，不立即触发载入，供批量拖入与单文件打开复用。"""
        kind = sniff.sniff(path)
        if kind in (sniff.KIND_ESD, sniff.KIND_NMR_PEAKS):
            self._open_sampled_spectrum(path, nmr=kind == sniff.KIND_NMR_PEAKS)
            return None
        if kind == sniff.KIND_UNKNOWN:
            self.lbl_status.setText(tr("无法识别文件类型：{name}", name=os.path.basename(path)))
            return None

        key = os.path.abspath(path)
        for i, doc in enumerate(self._docs):
            if doc["path"] == key:
                return i

        doc = {"path": key, "kind": kind, "title": os.path.basename(path), "_opening": True,
               "orbital_win": None, "frame_idx": 0, "vib_offsets": {}}
        for window in getattr(self, "_child_windows", ()):
            remote = getattr(window, "remote", None)
            if remote is not None and self._same_file_key(remote.local) == self._same_file_key(key):
                from pathlib import PurePosixPath
                doc["_ssh_context"] = (remote.profile.host, *PurePosixPath(remote.path).parent.parts)
                doc["_ssh_mirror"] = remote.lease()
                doc["title"] = "SSH · " + remote.name
                break
        self._docs.append(doc)
        return self._add_chrome_tab(doc["title"], key)

    def _open_sampled_spectrum(self, path, *, nmr=False):
        from core.nmr_peaks import read_peaks
        from pathlib import Path
        from shiboken6 import isValid
        from core.esd import read_spectrum
        from core.tasks import run_in_background
        from modules.spectrum_viewer import build_specs, open_window

        def ready(curve, error):
            if not isValid(self) or getattr(self, "_closing", False):
                return
            if error:
                self.lbl_status.setText(tr("读取失败：{error}", error=error))
                return
            # A standalone Energy/TotalSpectrum table does not identify the process.
            specs = build_specs(curve) if nmr else build_specs(dict(esd=dict(kind="", state="ready"), esd_curves=[curve]))
            win = open_window(specs, parent=self, start="NMR" if nmr else "ESD")
            win.setWindowTitle(Path(path).name)
            win.allow_calc_input = False
            self._track_child_window(win)
            self.lbl_status.setText(tr("已载入光谱 {file}", file=Path(path).name if nmr else curve["file"]))

        run_in_background(read_peaks if nmr else read_spectrum, (path,), on_done=ready)

    def open_file(self, path: str):
        # Do not tear down the current editor until a supported tab exists.
        idx = self._add_file_tab(path)
        if idx is None or not 0 <= idx < len(self._docs):
            return
        self._refresh_document_tab_names()
        self._tab_strip.show()
        doc = self._docs[idx]
        if idx == self._active:
            if not doc.get("loaded") and not doc.get("loading"):
                self._activate_doc(idx)
            return
        # 切到新标签会触发 _on_tab_changed → 加载
        self._tabbar.setCurrentIndex(idx)
        if self._active != idx:
            self._on_tab_changed(idx)

    def _add_chrome_tab(self, title: str, tooltip: str) -> int:
        """向顶部 Chrome 标签栏添加一页，并挂载清晰可见的 × 关闭按钮。"""
        idx = self._tabbar.addTab(title)
        self._tabbar.setTabToolTip(idx, tooltip)
        btn = QPushButton("×")
        btn.setFixedSize(16, 16)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setToolTip(tr("关闭此标签页 (Ctrl+W)"))
        btn.setStyleSheet(
            f"QPushButton {{ background: transparent; color: {TXT_DIM}; border: none;"
            " border-radius: 8px; font-size: 12px; font-weight: 600; padding: 0px 0px 1px 0px; }"
            " QPushButton:hover { background: #E2E8F0; color: #DC2626; }")

        def _on_close(_checked=False, b=btn):
            for ti in range(self._tabbar.count()):
                if self._tabbar.tabButton(ti, QTabBar.RightSide) is b:
                    self._close_doc(ti)
                    return

        btn.clicked.connect(_on_close)
        self._tabbar.setTabButton(idx, QTabBar.RightSide, btn)
        return idx

    def _doc_by_path(self, path: str) -> dict | None:
        if not path:
            idx = getattr(self, "_active", -1)
            if 0 <= idx < len(self._docs):
                return self._docs[idx]
            return None
        key = os.path.normcase(os.path.abspath(path))
        active = self._doc_by_path(None)
        if active and active.get("path") and os.path.normcase(os.path.abspath(active["path"])) == key:
            return active
        for d in self._docs:
            if d.get("path") and os.path.normcase(os.path.abspath(d["path"])) == key:
                return d
        return None

    def _refresh_document_tab_names(self) -> None:
        from pathlib import Path

        groups = {}
        for idx, doc in enumerate(self._docs):
            groups.setdefault(doc["title"].casefold(), []).append((idx, doc))
        for group in groups.values():
            def context(doc):
                if doc.get("_ssh_context"):
                    return doc["_ssh_context"]
                parts = Path(doc["path"]).parent.parts if doc["path"] else ()
                if len(parts) >= 3 and parts[-3].startswith("ORCA_"):
                    molecule, sep, tag = parts[-1].rpartition("_")
                    if sep and len(tag) == 10 and all(c in "0123456789abcdef" for c in tag.lower()):
                        return (*parts[:-2], f"{parts[-2]} {molecule}", tag)
                return parts

            full = [context(doc) for _, doc in group]
            short = [parts[:-1] if len(parts) >= 2 and len(parts[-1]) == 10
                     and all(c in "0123456789abcdef" for c in parts[-1].lower()) else parts
                     for parts in full]
            for (idx, doc), parts, raw in zip(group, short, full):
                title = doc["title"]
                if len(group) > 1 and parts:
                    short_parts = parts
                    parents = short
                    if short.count(parts) > 1:
                        parts, parents = raw, full
                    depth = next((n for n in range(1, len(parts) + 1)
                                  if sum(p[-n:] == parts[-n:] for p in parents) == 1), len(parts))
                    suffix_parts = parts[-depth:]
                    if parts != short_parts and depth == 1:
                        suffix_parts = parts[-2:]
                    suffix = " / ".join(suffix_parts)
                    title = f"{suffix} · {title}"
                self._tabbar.setTabText(idx, title)

    def _save_active_state(self):
        """切换标签前快照当前文档的全部视图/分析状态（不销毁画布/曲线，切回时秒切）。"""
        idx = getattr(self, "_active", -1)
        if not (0 <= idx < len(self._docs)):
            return
        doc = self._docs[idx]
        if not doc.get("loaded"):
            return
        # 暂停正在跑的振动定时器（不清空用户已设的偏移量）
        if getattr(self, "_vib_timer", None) is not None and self._vib_timer.isActive():
            self._vib_timer.stop()
            if self.canvas is not None and getattr(self, "vib_panel", None) is not None:
                self.vib_panel.set_playing(False)
                self._on_vibration_changed()
        doc["frame_idx"] = getattr(self, "_frame_idx", 0)
        doc["frames"] = getattr(self, "_frames", [])
        doc["meta"] = getattr(self, "_meta", {})
        doc["vib_modes"] = getattr(self, "_vib_modes", [])
        doc["vib_base"] = getattr(self, "_vib_base", None)
        doc["vib_active"] = getattr(self, "_vib_active", None)
        doc["vib_signature"] = getattr(self, "_vib_signature", None)
        doc["status_text"] = self.lbl_status.text()
        doc["stats_text"] = self.lbl_stats.text()
        doc["window_title"] = self.windowTitle()
        if getattr(self, "spectra_panel", None) is not None:
            doc["has_spectra"] = not self.spectra_panel.isHidden()
        if getattr(self, "opt_dock", None) is not None:
            doc["has_opt"] = (doc.get("opt_widget") is not None
                              and not self.opt_dock.isHidden())
            if doc["has_opt"]:
                doc["opt_collapsed"] = self.opt_dock._is_collapsed()
                doc["opt_width"] = self.opt_dock.width()
        if getattr(self, "vib_panel", None) is not None:
            try:
                doc["vib_offsets"] = dict(self.vib_panel.offsets)
            except Exception:  # noqa: BLE001
                doc["vib_offsets"] = {}

    def _trim_process_memory(self) -> None:
        """显式处理延迟销毁的 Qt/OpenGL 对象，触发 GC 并向操作系统归还空闲内存。"""
        try:
            from PySide6.QtCore import QEvent
            QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        except Exception:  # noqa: BLE001
            swallowed("app.main._trim_process_memory")
        gc.collect()
        if sys.platform == "win32" and os.environ.get("ORCAVIEW_TRIM_WORKING_SET"):
            # 换出整个工作集会让下一次交互明显卡顿，仅在显式开启时执行
            try:
                import ctypes
                ctypes.windll.kernel32.SetProcessWorkingSetSize(-1, -1, -1)
            except Exception:  # noqa: BLE001
                swallowed("app.main._trim_process_memory")

    def _dispose_doc_widgets(self, doc: dict) -> None:
        """关闭标签页时彻底释放该页的 3D 画布 / 轨道缓存 / 数据面板 / 能量曲线，避免内存泄漏。"""
        if pending := doc.pop("_reload_token", None):
            pending.cancel()
        if wave_task := doc.pop("_wave_task", None):
            wave_task.stop(dispose=True)
        doc.pop("_wave_resume", None)
        token = doc.pop("_load_token", None)
        if token is not None:
            token.cancel()
        if getattr(self, "_v2_priority_panel", None) is not None and hasattr(self._v2_priority_panel, "dispose_owner"):
            try:
                self._v2_priority_panel.dispose_owner(id(doc))
            except Exception:  # noqa: BLE001
                swallowed("app.main._dispose_doc_widgets")
        win = doc.get("orbital_win")
        if win is not None:
            try:
                win.close()
                win.deleteLater()
            except Exception:  # noqa: BLE001
                swallowed("app.main._dispose_doc_widgets")
        orb_p = doc.get("orbital_panel")
        if orb_p is not None:
            sub = getattr(self, "_orbital_sub_sidebar", None)
            if sub is not None and sub.widget() is getattr(orb_p, "advanced_widget", None):
                sub.detach(self._workspace)
            try:
                orb_p.stop_background()
            except Exception:  # noqa: BLE001
                swallowed("app.main._dispose_doc_widgets")
            if getattr(self, "_v2_priority_panel", None) is not None:
                idx_m = self._v2_priority_panel.tabs.indexOf(orb_p)
                if idx_m >= 0:
                    self._v2_priority_panel.tabs.removeTab(idx_m)
            try:
                orb_p.setParent(None)
                orb_p.deleteLater()
            except Exception:  # noqa: BLE001
                swallowed("app.main._dispose_doc_widgets")
        orbital_page = doc.pop("orbital_page", None)
        if orbital_page is not None:
            orbital_page.deleteLater()
        symmetry_dock = doc.pop("symmetry_dock", None)
        if symmetry_dock is not None:
            symmetry_dock.detach(None)
            symmetry_dock.deleteLater()
        group_dock = doc.pop("group_dock", None)
        if group_dock is not None:
            doc.pop("view_groups")._closed = True
            if hasattr(group_dock, "detach"):
                group_dock.detach(None)
            else:
                group_dock.hide()
                self._workspace.removeDockWidget(group_dock)
            group_dock.deleteLater()
        canvas = doc.get("canvas")
        if canvas is not None:
            for card in list(getattr(self, "_structure_panels", {}).values()):
                if getattr(card, "_host", None) is getattr(canvas, "native", None) and hasattr(card, "detach"):
                    card.detach(self._workspace)
            try:
                if hasattr(canvas, "dispose"):
                    canvas.dispose()
                else:
                    canvas.set_surface(None)
                    canvas.close()
            except Exception:  # noqa: BLE001
                swallowed("app.main._dispose_doc_widgets")
        holder = doc.get("holder")
        if holder is not None and self._canvas_stack is not None:
            try:
                self._canvas_stack.removeWidget(holder)
                holder.setParent(None)
                holder.deleteLater()
            except Exception:  # noqa: BLE001
                swallowed("app.main._dispose_doc_widgets")
        bundle = doc.get("spectra_bundle")
        if bundle is not None:
            if getattr(self, "_v2_priority_panel", None) is not None:
                for w_tab in (bundle.get("vib_panel"), *bundle.get("spectrum_pages", {}).values()):
                    if w_tab is not None:
                        idx_t = self._v2_priority_panel.tabs.indexOf(w_tab)
                        if idx_t >= 0:
                            self._v2_priority_panel.tabs.removeTab(idx_t)
            if getattr(self, "_spectra_stack", None) is not None:
                try:
                    self._spectra_stack.removeWidget(bundle["body"])
                    bundle["body"].setParent(None)
                    bundle["body"].deleteLater()
                except Exception:  # noqa: BLE001
                    swallowed("app.main._dispose_doc_widgets")
            for w_sub in (bundle.get("vib_panel"), bundle.get("thermo_table"), *bundle.get("spectrum_pages", {}).values()):
                if w_sub is not None:
                    try:
                        w_sub.setParent(None)
                        w_sub.deleteLater()
                    except Exception:  # noqa: BLE001
                        swallowed("app.main._dispose_doc_widgets")
            bundle.clear()
        opt_w = doc.get("opt_widget")
        if opt_w is not None:
            if getattr(self, "_v2_priority_panel", None) is not None:
                idx_o = self._v2_priority_panel.tabs.indexOf(opt_w)
                if idx_o >= 0:
                    self._v2_priority_panel.tabs.removeTab(idx_o)
            try:
                opt_w.setParent(None)
                opt_w.deleteLater()
            except Exception:  # noqa: BLE001
                swallowed("app.main._dispose_doc_widgets")
        ov_w = doc.get("_overview_widget")
        if ov_w is not None:
            if getattr(self, "_v2_priority_panel", None) is not None:
                idx_ov = self._v2_priority_panel.tabs.indexOf(ov_w)
                if idx_ov >= 0:
                    self._v2_priority_panel.tabs.removeTab(idx_ov)
            if getattr(self, "_overview_widget", None) is ov_w:
                self._overview_widget = None
            try:
                ov_w.setParent(None)
                ov_w.deleteLater()
            except Exception:  # noqa: BLE001
                swallowed("app.main._dispose_doc_widgets")
        # 断开文档字典全部强引用（含 meta / frames / vib_modes / load_result）
        doc.clear()

    def _close_current_tab(self):
        if not 0 <= self._active < len(self._docs) or getattr(self, "_picking_atoms_active", False):
            return
        doc = self._docs[self._active]

        def close_requested():
            # Do not tear down the GL event receiver inside its own shortcut.
            if self._doc_by_path(None) is doc and not getattr(self, "_picking_atoms_active", False):
                self._close_doc(self._active)
        QTimer.singleShot(0, self, close_requested)

    def _next_document_tab(self):
        if len(self._docs) > 1 and not getattr(self, "_picking_atoms_active", False):
            self._tabbar.setCurrentIndex((self._active + 1) % len(self._docs))

    def _on_tab_changed(self, idx: int):
        if idx < 0 or idx >= len(self._docs) or idx == self._active:
            return
        if getattr(self, "_editing", False):
            self._exit_edit_mode()
        self._save_active_state()
        self._active = idx
        self._activate_doc(idx)

    def _on_tab_moved(self, source: int, destination: int):
        active = self._doc_by_path(None)
        self._docs.insert(destination, self._docs.pop(source))
        if active is not None:
            self._active = next(i for i, doc in enumerate(self._docs) if doc is active)

    def _cancel_active_load(self):
        doc = self._doc_by_path(None)
        if doc is not None and doc.get("_load_token") and self._doc_is_busy(doc):
            if task := doc.get("_wave_task"):
                task.stop()
            else:
                self._close_doc(self._active)

    def _file_open_failed(self, doc: dict, message: str) -> None:
        """Discard only a newly opened, unusable tab, never an edited or reloaded document."""
        idx = next((i for i, item in enumerate(self._docs) if item is doc), None)
        if idx is None:
            return
        active = self._active == idx
        if (doc.get("_opening") and not doc.get("loaded") and not doc.get("edited")
                and not doc.get("preview_loaded") and not doc.get("orbital_win")):
            self._close_doc(idx, failed_open=True)
        self._sync_v2_progress_visibility()
        if active:
            self.lbl_status.setText(message)

    def _close_doc(self, idx: int, *, failed_open: bool = False):
        if not self._confirm_unsaved(doc_idx=idx):
            return
        if idx == getattr(self, "_active", -1) and getattr(self, "_editing", False):
            self._exit_edit_mode()
        active = self._doc_by_path(None)
        closing_active = 0 <= idx < len(self._docs) and self._docs[idx] is active
        if closing_active:
            if getattr(self, "_spectrum_win", None) is not None:
                self._close_spectrum()
            if getattr(self, "_appearance_dlg", None) is not None:
                self._appearance_dlg.close()
            self._cancel_morph()
            self._close_structure_panels()
        if closing_active and getattr(self, "frame_dot_strip", None) is not None:
            self.frame_dot_strip.pause()
        if 0 <= idx < len(self._docs):
            doc = self._docs.pop(idx)
            self._dispose_doc_widgets(doc)
        self._tabbar.blockSignals(True)
        self._tabbar.removeTab(idx)
        self._refresh_document_tab_names()
        self._check_composite_thermo_pairs()
        if self._docs:
            new_idx = (min(idx, len(self._docs) - 1) if closing_active else
                       next(i for i, item in enumerate(self._docs) if item is active))
            if closing_active and failed_open:
                # A failed drop can be to the right of other open, inactive documents.
                new_idx = max(range(len(self._docs)),
                              key=lambda i: self._docs[i].get("_last_active_seq", -1))
            self._tabbar.setCurrentIndex(new_idx)
            self._tabbar.blockSignals(False)
            self._active = new_idx
            if closing_active:
                self._activate_doc(new_idx)
            elif not failed_open and not self._editing:
                self._refresh_v2_priority_panel(self._meta)
        else:
            self._tabbar.blockSignals(False)
            self._hide_loading()
            self._active = -1
            self._tab_strip.hide()
            self._sidebar_dock.hide()
            self._stop_vibration()
            self._clear_opt_widget()
            if getattr(self, "_v2_priority_panel", None) is not None:
                if hasattr(self._v2_priority_panel, "grip"):
                    self._v2_priority_panel.grip.set_collapsed(False)
                self._v2_priority_panel.clear_tabs()
            if getattr(self, "_v2_priority_dock", None) is not None:
                self._v2_priority_dock.hide()
            if getattr(self, "spectra_panel", None) is not None:
                self.spectra_panel.hide()
            if getattr(self, "frame_bar", None) is not None:
                self.frame_bar.hide()
            self.canvas = None
            self._holder = None
            self.colorbar = None
            self.vib_panel = None
            self.nmr_table = None
            self.raman_table = None
            self.uv_table = None
            self._spectrum_pages = {}
            self.thermo_table = None
            self._current_path = None
            self._meta = {}
            self._frames = []
            self._vib_modes = []
            self._vib_base = None
            self._vib_active = None
            self._opt_win = None
            self._body_stack.setCurrentWidget(self._page)
            self.setWindowTitle(f"{APP_NAME} {VERSION}")
            self.lbl_status.setText("当前无打开文档")
            self.lbl_stats.setText("")
            if hasattr(self, "lbl_symmetry"):
                self.lbl_symmetry.hide()
        if not hasattr(self,"_deferred_trim"):
            self._deferred_trim=QTimer(self)
            self._deferred_trim.setSingleShot(True)
            self._deferred_trim.timeout.connect(self._trim_process_memory)
        self._deferred_trim.start(140)

    def _hibernate_excess_background_tabs(self, *, active_doc: dict | None = None) -> None:
        """当已打开的三维文档标签数 > 4 时，自动将最久未激活的后台标签页重型二级 VBO 休眠（保留最近 4 页热缓存）。"""
        docs_3d = [d for d in self._docs if d.get("loaded") and d.get("canvas") is not None]
        from vendor.orcaview.device_budget import scratch
        from modules.orbital_viewer.cache import volume_budget
        from modules.structure_viewer.field_cache import cache as fields
        limit=volume_budget()
        hot=2 if scratch.available < (96<<20) or limit < (144<<20) else 4
        inactive = [d for d in docs_3d if d is not active_doc]
        inactive.sort(key=lambda d: int(d.get("_last_active_seq", 0)))
        sizes={}
        seen=set()
        for d in docs_3d:
            panel=d.get("orbital_panel")
            if panel is not None and hasattr(panel,"_cache_lock"):
                panel._inactive_document=d is not active_doc
                if panel._inactive_document:
                    panel._prefetch_gen+=1
                with panel._cache_lock:
                    arrays=list(panel._cache.values())
                    arrays.extend(a for meshes in panel._surf_cache.values()
                                  for mesh in meshes for a in getattr(mesh,"__dict__",{}).values())
                    for value in arrays:
                        if id(value) not in seen and hasattr(value,"nbytes"):
                            sizes[id(d)]=sizes.get(id(d),0)+value.nbytes
                            seen.add(id(value))
        total=sum(sizes.values())+fields.bytes
        for pos,old_doc in enumerate(inactive):
            if pos>=len(docs_3d)-hot and total<=limit:
                break
            panel=old_doc.get("orbital_panel")
            if panel is not None and hasattr(panel,"_cache_lock"):
                if getattr(panel,"_render_busy",False):
                    continue
                with panel._cache_lock:
                    panel._surf_cache.clear()
                    panel._cache.clear()
                    panel._values=None
                total-=sizes.get(id(old_doc),0)
            cv = old_doc.get("canvas")
            if cv is not None and hasattr(cv, "hibernate_secondary_buffers"):
                try:
                    cv.hibernate_secondary_buffers()
                except Exception:  # noqa: BLE001
                    swallowed("app.main._hibernate_excess_background_tabs")
