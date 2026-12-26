"""File loading, preview, and activation of stored document views."""
from __future__ import annotations

import os
import numpy as np
from core import settings, sniff
from core.logs import swallowed
from core.i18n import tr
from core.elements import hill_formula
from core.tasks import run_in_background
from core.cancellation import CancellationToken
from pathlib import Path
from PySide6.QtCore import QTimer
from app.window_constants import APP_NAME


class DocumentLoadingMixin:
    def _stage_canvas(self, doc, token, continuation):
        """Give Qt paint opportunities between GL creation, mesh upload and result layout."""
        def step(create):
            if doc.get("_load_token") is not token or token.cancelled():
                return
            if self._doc_by_path(None) is not doc:
                continuation()
                return
            try:
                if create:
                    if self._workspace is None:
                        self._build_view()
                        self._ensure_v2_priority_dock()
                        QTimer.singleShot(1, self, lambda: step(True))
                        return
                    self._body_stack.setCurrentWidget(self._workspace)
                    self._ensure_doc_views(doc)
                else:
                    continuation()
                    return
            except Exception as exc:
                doc["loading"] = False
                self._file_open_failed(doc, tr("无法显示结构：{error}", error=str(exc)))
                return
            QTimer.singleShot(1, self, lambda: step(False))

        QTimer.singleShot(1, self, lambda: step(True))

    def _activate_doc(self, idx: int):
        if not (0 <= idx < len(self._docs)):
            return
        if getattr(self, "frame_dot_strip", None) is not None:
            self.frame_dot_strip.pause()
        self._cancel_morph()
        # The non-modal display dialog also owns document-specific surface controls.
        quick = getattr(self, "_appearance_dlg", None)
        if quick is not None:
            quick.close()
        doc = self._docs[idx]
        if "_load_token" not in doc:
            doc["_load_token"] = CancellationToken()
        token = doc["_load_token"]
        self._tab_touch_seq = getattr(self, "_tab_touch_seq", 0) + 1
        doc["_last_active_seq"] = self._tab_touch_seq
        self._close_structure_panels()
        self._sidebar.close_results()
        if getattr(self, "_spectrum_win", None) is not None:
            self._close_spectrum()
        if self._v2_priority_dock is not None:
            if hasattr(self._v2_priority_panel, "grip"):
                self._v2_priority_panel.grip.set_collapsed(False)
            self._v2_priority_dock.hide()
        self._hide_orbital_sub_sidebar(collapse_panel=True)
        if getattr(self, "_v2_priority_panel", None) is not None and hasattr(self._v2_priority_panel, "set_owner"):
            self._v2_priority_panel.set_owner(id(doc))
        appearance_dialog = getattr(self, "_appearance_dlg", None)
        if appearance_dialog is not None:
            appearance_dialog.close()
        self._task_hint.hide_progress()
        if not doc.pop("_continue_gbw", False):
            self._hide_loading()
        if getattr(self, "_v2_priority_panel", None) is not None:
            self._v2_priority_panel.set_loading(False)

        if resume := doc.pop("_wave_resume", None):
            QTimer.singleShot(0, self, resume)
            if not doc.get("loaded"):
                return

        # ---- 缓存切换快路径：该标签页已缓存 GPU 画布/数据/曲线/轨道面板，直接切栈 ----
        if queued:=doc.pop("_queued_snapshot",None):
            signature,data,kind,step=queued
            if self._file_signature(doc["path"])==signature and not (doc.get("dirty") or doc.get("edited")):
                QTimer.singleShot(0,self,lambda:self.reload_document(doc["path"],steal_focus=False,
                    target_opt_step=step,_prepared=(signature,data,kind)) if self._doc_by_path(None) is doc else None)
        if doc.get("loaded") and doc["kind"] != sniff.KIND_CUBE:
            if hasattr(self, "_sync_results_progress"):
                self._sync_results_progress(doc)
            if self._workspace is None:
                self._build_view()
            self._body_stack.setCurrentWidget(self._workspace)
            self._ensure_doc_views(doc)
            if self.canvas is not None and hasattr(self.canvas, "restore_secondary_buffers"):
                self.canvas.restore_secondary_buffers()
            self._hibernate_excess_background_tabs(active_doc=doc)
            self._current_path = doc["path"] or None
            self._meta = doc.get("meta") or {}
            self._frames = doc.get("frames") or []
            frame_idx = int(doc.get("frame_idx", 0))
            self._vib_modes = doc.get("vib_modes") or []
            self._vib_base = doc.get("vib_base")
            self._vib_active = doc.get("vib_active")
            self._vib_signature = doc.get("vib_signature")
            self._opt_win = doc.get("opt_widget")
            self._set_frames(self._frames)
            if self._frames:
                self._frame_idx = min(frame_idx, len(self._frames) - 1)
                self._update_frame_label()
            if getattr(self, "spectra_panel", None) is not None:
                self.spectra_panel.hide()
            self._refresh_v2_priority_panel(self._meta, doc=doc)
            self.lbl_status.setText(doc.get("status_text") or doc["title"])
            self.lbl_stats.setText(doc.get("stats_text") or "")
            self.setWindowTitle(doc.get("window_title") or f"{APP_NAME} — {doc['title']}")
            if self.canvas is not None:
                from core.atom_groups import frozen_atom_indices
                self.canvas.set_frozen_atoms(
                    frozen_atom_indices(doc.get("atom_groups"), len(self.canvas.symbols))
                )
            self._attach_companions(doc)
            if doc["kind"] == "blank" and not (self.canvas and len(self.canvas.symbols)):
                self._enter_edit_mode()
            return

        if doc["kind"] == "blank":
            if self._workspace is None:
                self._build_view()
            self._body_stack.setCurrentWidget(self._workspace)
            self._ensure_doc_views(doc)
            self._stop_vibration()
            self._clear_opt_widget()
            if getattr(self, "_v2_priority_panel", None) is not None:
                self._v2_priority_panel.clear_tabs()
            if getattr(self, "_v2_priority_dock", None) is not None:
                self._v2_priority_dock.hide()
            if getattr(self, "spectra_panel", None) is not None:
                self.spectra_panel.hide()
            self._current_path = None
            self._meta = {}
            self._frames = []
            self._vib_modes = []
            self._set_frames([])
            self.setWindowTitle(f"{APP_NAME} — {doc['title']}")
            self.canvas.load_structure([], np.zeros((0, 3)), self._quality)
            self._set_header("")
            doc.pop("_opening", None)
            doc["loaded"] = True
            doc["has_spectra"] = False
            doc["has_opt"] = False
            doc["status_text"] = doc["title"]
            doc["stats_text"] = ""
            doc["window_title"] = self.windowTitle()
            self._enter_edit_mode()
            return
        if doc["kind"] == "pasted":
            if "pasted_result" in doc:
                finish, result, error = doc.pop("pasted_result")
                finish(result, error)
                return
            if doc.get("loading"):
                self._on_v2_progress(
                    doc.get("_progress_pct", 15),
                    doc.get("_progress_stage") or tr("正在解析并生成三维分子构象…"),
                    owner_doc=doc,
                )
            return
        path = doc["path"]
        if doc["kind"] in (sniff.KIND_MOLDEN, sniff.KIND_FCHK):
            path = doc.get("molden_path", path)
            if "molden_result" in doc:
                finish, result, error = doc.pop("molden_result")
                finish(result, error)
                return
            if doc.get("loading"):
                self._on_v2_progress(
                    doc.get("_progress_pct", 3),
                    doc.get("_progress_stage") or f"正在解析轨道文件 {doc['title']} …",
                    owner_doc=doc,
                )
                return
            doc["loading"] = True
            doc["_file_sig"] = self._file_signature(doc.get("path"))
            self._on_v2_progress(3, f"正在解析轨道文件 {doc['title']} …", owner_doc=doc)

            quality_snap = settings.get("mesh_quality", "high")
            app_snap = settings.get("appearance", {})
            app_snap = dict(app_snap) if isinstance(app_snap, dict) else {}

            validated = doc.pop("_wave_parsed", None)
            original_wave=doc.get("wave_source") or doc["path"]

            def _load_molden(p):
                from modules.orbital_viewer.molden import parse_molden
                from modules.structure_viewer.viewer import precompute_structure_buffers
                parsed = validated or parse_molden(
                    p,
                    progress=lambda pct, st: self._emit_v2_progress(8 + min(76, int(pct * .76)), st, doc=doc),
                )
                from app.wave_tasks import prepare_wave
                if not parsed._prepared:
                    self._emit_v2_progress(85, tr("正在校验波函数…"), doc=doc)
                    prepare_wave(parsed)
                self._emit_v2_progress(88, f"正在构建分子三维结构网格（{len(parsed.atoms)} 原子）…", doc=doc)
                pre = precompute_structure_buffers(parsed.symbols, parsed.coords, quality_snap, app_snap)
                self._emit_v2_progress(97, "正在准备分子轨道面板…", doc=doc)
                context = dict(getattr(parsed, "metadata", {}))
                if getattr(parsed,"provenance","")=="fchk":
                    from core.fchk import orbital_rows
                    context["orbital_energies"] = orbital_rows(parsed)
                if str(original_wave).lower().endswith((".gbw",".molden",".molden.input")):
                    peer=Path(str(original_wave)[:-6] if str(original_wave).lower().endswith(".molden.input") else original_wave).with_suffix(".out")
                    try:
                        if peer.is_file() and peer.stat().st_size<=16*1024*1024:
                            from parsing.orca_out import parse_orca_out
                            data=parse_orca_out(peer)
                            atoms=data.get("geometry") or []
                            rows=data.get("orbital_energies") or []
                            if (rows and self._orbital_geometry_matches([a["symbol"] for a in atoms],
                                    [[a["x"],a["y"],a["z"]] for a in atoms],parsed)
                                    and self._orbital_table_matches(rows,parsed)
                                    and {str(r.get("spin","Alpha")).lower() for r in rows} ==
                                        {orb.spin.lower() for orb in parsed.orbitals}):
                                context={k:data.get(k) for k in ("charge","multiplicity","charges","orca_version","route","orbital_energies")}
                    except (OSError,ValueError,TypeError,IndexError,KeyError):
                        context={}
                return parsed, pre, context

            def _molden_done(res, err, prepared=False):
                if doc.get("_load_token") is not token or token.cancelled():
                    return
                if (not prepared and res is not None and err is None and self._doc_by_path(None) is doc):
                    self._stage_canvas(doc, token, lambda: _molden_done(res, err, True))
                    return
                doc["loading"] = False
                if not any(item is doc for item in self._docs):
                    self._sync_v2_progress_visibility()
                    return
                if err is not None or res is None:
                    self._file_open_failed(doc, tr("轨道文件解析失败：{err}", err=err))
                    return
                if self._doc_by_path(None) is not doc:
                    doc["molden_result"] = (_molden_done, res, err)
                    self._sync_v2_progress_visibility()
                    return
                parsed, pre, context = res
                settings.set("last_dir", os.path.dirname(path))
                if self._workspace is None:
                    self._build_view()
                self._body_stack.setCurrentWidget(self._workspace)
                self._ensure_doc_views(doc)
                self._current_path = doc["path"]
                self._meta = {}
                self._frames = []
                self._vib_modes = []
                self._set_frames([])
                self._show_spectra({})
                self._clear_opt_widget()

                self._quality = quality_snap
                self._meta.update(context)
                self.canvas.set_surface_context(source_path=original_wave, charges=context.get("charges"),
                                                net=context.get("charge"),reference=parsed.coords)
                self.canvas.load_structure(parsed.symbols, parsed.coords, quality_snap, precomputed=pre)
                self._restore_reload_camera(doc)
                # 等待三维画布首帧真正绘出后再收起加载遮罩，消除大分子 .molden 切入时的短暂白屏与闪烁
                self._reveal_after_first_frame(self.canvas)
                self.panel.set_quality(quality_snap)
                self.panel.set_elements(parsed.symbols)
                self.panel.show_selection("")

                counts: dict[str, int] = {}
                for s in parsed.symbols:
                    counts[s] = counts.get(s, 0) + 1
                formula = hill_formula(counts)
                self.setWindowTitle(f"{APP_NAME} — {doc['title']}")
                self._set_header(formula, context.get("charge"), context.get("multiplicity"),
                                 n_atoms=len(parsed.symbols), n_faces=self.canvas.face_count)
                self.lbl_status.setText(
                    tr("{name} · {atoms} 原子 · {count} 条分子轨道", name=doc["title"],
                       atoms=len(parsed.atoms), count=len(parsed.orbitals))
                )
                from display.right_panel import DeferredPage
                doc["orbital_page"] = DeferredPage(
                    lambda: self._attach_orbital_panel(doc, path, parsed, select_tab=False, mount=False),
                    persistent=True)
                self._refresh_v2_priority_panel(self._meta, doc=doc)
                doc.pop("_opening", None)
                doc["loaded"] = True
                self._save_active_state()

            run_in_background(_load_molden, (path,), on_done=_molden_done, token=token)
            return

        if doc["kind"] == sniff.KIND_CUBE:
            win = doc.get("orbital_win")
            if win is not None:
                try:
                    win.show()
                    win.raise_()
                except Exception:  # noqa: BLE001
                    win = None
            if win is None:
                if doc.get("loading"):
                    self._show_loading(
                        doc.get("_progress_stage") or f"正在解析格点文件 {doc['title']} …",
                        pct=doc.get("_progress_pct", 8),
                        doc=doc,
                    )
                    return
                doc["loading"] = True
                cube_sig = self._file_signature(path)
                self._show_loading(f"正在解析格点文件 {doc['title']} …", doc=doc)
                from modules.density_viewer import open_window as open_cube, parse_cube

                def _load_cube(p):
                    self._emit_v2_progress(25, f"读取三维格点数据：{os.path.basename(p)}", doc=doc)
                    c = parse_cube(p)
                    self._emit_v2_progress(95, "准备 ESP 静电势等值面…", doc=doc)
                    return c

                def _cube_done(cube_obj, err):
                    doc["loading"] = False
                    self._sync_v2_progress_visibility()
                    if not any(item is doc for item in self._docs):
                        return   # 标签已关闭：不再弹出孤立的 ESP 窗口
                    if err is not None or cube_obj is None:
                        self._file_open_failed(doc, tr("cube 解析失败：{err}", err=err))
                        return
                    w = open_cube(path, parent=None, cube=cube_obj)
                    doc.pop("_opening", None)
                    doc["orbital_win"] = w
                    doc["_file_sig"] = cube_sig
                    self._track_child_window(w, delete_on_close=True)
                    self.lbl_status.setText(tr("已打开 ESP 表面：{name}", name=doc["title"]))

                run_in_background(_load_cube, (path,), on_done=_cube_done, token=token)
                return
            self.lbl_status.setText(tr("已打开 ESP 表面：{name}", name=doc["title"]))
            return

        if doc["kind"] == sniff.KIND_GBW:
            from app.wave_tasks import start
            from core.wave import Request
            if not doc.get("_converting_gbw"):
                start(self, Request(path), doc=doc, opening=True)
            return

        self._current_path = None
        self.canvas = None
        self._meta = {}
        self._frames = []
        self._vib_modes = []
        self._vib_active = None
        self.lbl_stats.clear()
        self.setWindowTitle(f"{APP_NAME} — {doc['title']}")
        # Leave the welcome page for the no-document state only. The opaque
        # overlay masks the last canvas until the new one has actually drawn.
        self.lbl_status.setText(tr("载入中：{name}", name=doc["title"]))
        if "load_result" in doc:
            ready, result, error = doc.pop("load_result")
            ready(path, result, error)
            return
        if doc.get("preview_loaded") and doc.get("loading_results"):
            if "preview_pending" in doc:
                prev_data = doc.pop("preview_pending")
                self._out_preview_ready(path, prev_data, doc)
                return
            if self._workspace is None:
                self._build_view()
            self._body_stack.setCurrentWidget(self._workspace)
            self._ensure_doc_views(doc)
            self._current_path = path
            self._meta = doc.get("meta") or {}
            self.lbl_status.setText(doc.get("status_text") or tr("正在加载计算结果…"))
            self.lbl_stats.setText(doc.get("stats_text") or "")
            self.setWindowTitle(doc.get("window_title") or f"{APP_NAME} — {doc['title']}")
            if hasattr(self, "_sync_results_progress"):
                self._sync_results_progress(doc)
            return
        if doc.get("loading"):
            self._show_loading(
                doc.get("_progress_stage") or f"正在载入 {doc['title']} …",
                pct=doc.get("_progress_pct", 8),
                doc=doc,
            )
            return
        doc["loading"] = True
        doc["preview_loaded"] = False
        doc["loading_results"] = False
        doc.pop("_preview_geom_sig", None)
        doc.pop("_preview_rendered", None)
        doc.pop("preview_pending", None)
        load_gen = int(doc.get("_load_gen", 0)) + 1
        doc["_load_gen"] = load_gen
        doc["_file_sig"] = self._file_signature(doc.get("path"))
        if str(doc.get("path")).lower().endswith((".inp", ".xyz")):
            from core.file_guard import revision
            try:
                doc["_loaded_stamp"] = revision(doc["path"])
            except OSError:
                doc["_loaded_stamp"] = ()
            doc.pop("_saved_stamp", None)
        self._show_loading(f"正在载入 {doc['title']} …", doc=doc)

        quality_snap = settings.get("mesh_quality", "high")
        app_snap = settings.get("appearance", {})
        app_snap = dict(app_snap) if isinstance(app_snap, dict) else {}

        if doc["kind"] == sniff.KIND_ORCA_OUT:
            mirror = doc.get("_ssh_mirror")

            def _peek_loader(p):
                import parsing
                self._emit_v2_progress(16, tr("正在读取分子结构…"), doc=doc)
                preview = parsing.quick_peek_orca_out(p)
                if isinstance(preview, dict) and preview.get("geometry"):
                    self._emit_v2_progress(32, tr("正在构建分子三维结构网格…"), doc=doc)
                    from modules.structure_viewer.viewer import precompute_structure_buffers
                    syms = [a["symbol"] for a in preview["geometry"]]
                    crds = np.array([[a["x"], a["y"], a["z"]] for a in preview["geometry"]], dtype=np.float64)
                    preview["_precomputed_mesh"] = precompute_structure_buffers(syms, crds, quality_snap, app_snap)
                return preview

            def _full_loader(p, prev_sig):
                import parsing
                data = parsing.parse_file(
                    p, write_json=mirror is None, use_cache=mirror is None, async_write=True,
                    progress=lambda pct, st: self._emit_v2_progress(min(92, pct), st, doc=doc),
                )
                if isinstance(data, dict) and data.get("geometry"):
                    syms = [a["symbol"] for a in data["geometry"]]
                    crds = np.array([[a["x"], a["y"], a["z"]] for a in data["geometry"]], dtype=np.float64)
                    same_geom = (
                        prev_sig is not None
                        and tuple(syms) == prev_sig[0]
                        and crds.shape == prev_sig[1].shape
                        and np.allclose(crds, prev_sig[1], atol=1e-4)
                    )
                    if not same_geom:
                        self._emit_v2_progress(94, tr("正在构建分子三维结构网格…"), doc=doc)
                        from modules.structure_viewer.viewer import precompute_structure_buffers
                        data["_precomputed_mesh"] = precompute_structure_buffers(syms, crds, quality_snap, app_snap)
                    if data.get("frequencies"):
                        from modules.vibration_viewer import build_modes
                        self._emit_v2_progress(95, tr("正在准备振动模式…"), doc=doc)
                        data["_prepared_modes"] = build_modes(data)
                    self._emit_v2_progress(98, tr("正在整理分析结果…"), doc=doc)
                return data

            def _full_done(result, error, prepared=False):
                if doc.get("_load_gen") != load_gen or token.cancelled():
                    return
                if (not prepared and error is None and result and result.get("geometry")
                        and self._doc_by_path(None) is doc and not doc.get("spectra_bundle")
                        and any(result.get(k) for k in ("nmr","nmr_2d","uvvis","uvvis_tables","uvvis_soc","raman","frequencies","thermochemistry",
                                                    "esd","vcd","ecd","fluorescence","phosphorescence","xps","xas"))):
                    self._prepare_spectra_bundle(doc, result)
                    QTimer.singleShot(1, self, lambda: _full_done(result, error, True))
                    return
                doc["loading"] = False
                doc["loading_results"] = False
                doc.pop("preview_pending", None)
                if not any(item is doc for item in self._docs):
                    self._sync_v2_progress_visibility()
                    return
                if (error is not None or not (result or {}).get("geometry")) and not doc.get("preview_loaded"):
                    self._file_open_failed(doc, tr("解析失败：{err}", err=error or tr("输出文件中没有几何块")))
                    return
                if self._doc_by_path(None) is doc:
                    self._out_ready(path, result, error)
                else:
                    doc["load_result"] = (self._out_ready, result, error)
                    self._sync_v2_progress_visibility()

            def _peek_done(preview, _perr, prepared=False):
                if doc.get("_load_gen") != load_gen or not any(item is doc for item in self._docs):
                    self._sync_v2_progress_visibility()
                    return
                prev_sig = None
                if isinstance(preview, dict) and preview.get("geometry"):
                    if not prepared and self._doc_by_path(None) is doc:
                        self._on_v2_progress(58, tr("正在准备三维视图…"), doc)
                        self._stage_canvas(doc, token, lambda: _peek_done(preview, _perr, True))
                        return
                    syms = tuple(a["symbol"] for a in preview["geometry"])
                    crds = np.array([[a["x"], a["y"], a["z"]] for a in preview["geometry"]], dtype=np.float64)
                    prev_sig = (syms, crds)
                    doc["loading"] = False
                    doc["preview_loaded"] = True
                    doc["loading_results"] = True
                    doc["_results_pct"] = 8
                    doc["_results_stage"] = tr("正在解析优化曲线与计算详情…")
                    doc["_preview_geom_sig"] = prev_sig
                    if self._doc_by_path(None) is doc:
                        self._out_preview_ready(path, preview, doc)
                    else:
                        doc["preview_pending"] = preview
                        self._sync_v2_progress_visibility()
                def start_results():
                    if doc.get("_load_gen") == load_gen and not token.cancelled():
                        run_in_background(_full_loader, (path, prev_sig), on_done=_full_done, token=token)

                if doc.get("_preview_rendered"):
                    # Finish the first paint and remove the main overlay before
                    # decoding a large cache shard. Continue even after a tab switch.
                    QTimer.singleShot(16, self, start_results)
                else:
                    start_results()

            run_in_background(_peek_loader, (path,), on_done=_peek_done, token=token)
            return

        if doc["kind"] in (sniff.KIND_ORCA_HESS, sniff.KIND_GAUSSIAN_OUT):
            def loader(p):
                import parsing
                data = parsing.parse_file(
                    p, write_json=True, async_write=True,
                    progress=lambda pct, st: self._emit_v2_progress(min(82, pct), st, doc=doc),
                )
                if doc["kind"] == sniff.KIND_GAUSSIAN_OUT:
                    from core.fchk import companion
                    data["_associated_wave"] = companion(p, data)
                pre = None
                if isinstance(data, dict) and data.get("geometry"):
                    self._emit_v2_progress(86, f"正在构建分子三维结构网格（{len(data['geometry'])} 原子）…", doc=doc)
                    from modules.structure_viewer.viewer import precompute_structure_buffers
                    syms = [a["symbol"] for a in data["geometry"]]
                    crds = np.array([[a["x"], a["y"], a["z"]] for a in data["geometry"]], dtype=np.float64)
                    pre = precompute_structure_buffers(syms, crds, quality_snap, app_snap)
                    data["_precomputed_mesh"] = pre
                    self._emit_v2_progress(97, "上传 GPU 渲染…", doc=doc)
                return data
            ready = self._out_ready
        elif doc["kind"] == sniff.KIND_ORCA_INP:
            def loader(p, replacement=None):
                self._emit_v2_progress(35, tr("解析 ORCA 输入文件：{name}",name=os.path.basename(p)), doc=doc)
                from modules.structure_viewer.io import _read_text, read_orca_inp, read_orca_inp_meta
                from modules.structure_viewer.viewer import precompute_structure_buffers

                text = _read_text(p)
                struct = read_orca_inp(text, Path(p).parent, replacement=replacement)
                meta = {**read_orca_inp_meta(text), **struct.input_metadata}
                if replacement:
                    meta["external_geometry"] = replacement
                self._emit_v2_progress(75, f"正在构建分子三维结构网格（{len(struct.atoms)} 原子）…", doc=doc)
                syms = [a.symbol for a in struct.atoms]
                crds = np.array([[a.x, a.y, a.z] for a in struct.atoms], dtype=np.float64)
                pre = precompute_structure_buffers(syms, crds, quality_snap, app_snap)
                self._emit_v2_progress(97, "上传 GPU 渲染…", doc=doc)
                return struct, meta, pre
            ready = self._inp_ready
        elif doc["kind"] == sniff.KIND_STRUCTURE_2D:
            def loader(p):
                self._emit_v2_progress(25, f"转换二维结构为三维构象：{os.path.basename(p)}", doc=doc)
                from modules.structure_editor.structure2d import import_2d
                from modules.structure_viewer.model import Atom, Structure
                from modules.structure_viewer.viewer import precompute_structure_buffers
                ed_struct, _mol2d = import_2d(Path(p).read_bytes(), filename=p)
                struct = Structure([Atom(a.symbol, float(a.x), float(a.y), float(a.z)) for a in ed_struct.atoms])
                self._emit_v2_progress(78, f"正在构建分子三维结构网格（{len(struct.atoms)} 原子）…", doc=doc)
                syms = [a.symbol for a in struct.atoms]
                crds = np.array([[a.x, a.y, a.z] for a in struct.atoms], dtype=np.float64)
                bonds = ed_struct.bond_overrides()
                pre = precompute_structure_buffers(syms, crds, quality_snap, app_snap, bond_overrides=bonds)
                self._emit_v2_progress(97, "上传 GPU 渲染…", doc=doc)
                return struct, pre, [], bonds, int(getattr(ed_struct, "net_charge", 0) or 0)
            ready = self._structure_ready
        else:
            def loader(p):
                self._emit_v2_progress(35, f"读取结构文件：{os.path.basename(p)}", doc=doc)
                from modules.structure_viewer.io import load_frames
                from modules.structure_viewer.viewer import precompute_structure_buffers
                struct,xyz_frames=load_frames(p)
                self._emit_v2_progress(75, f"正在构建分子三维结构网格（{len(struct.atoms)} 原子）…", doc=doc)
                syms = [a.symbol for a in struct.atoms]
                crds = np.array([[a.x, a.y, a.z] for a in struct.atoms], dtype=np.float64)
                pre = precompute_structure_buffers(syms, crds, quality_snap, app_snap,
                                                    bond_overrides=getattr(struct,"input_bonds",None))
                self._emit_v2_progress(97, "上传 GPU 渲染…", doc=doc)
                return struct, pre, xyz_frames
            ready = self._structure_ready

        def loaded(result, error):
            doc["loading"] = False
            if not any(item is doc for item in self._docs):
                self._sync_v2_progress_visibility()
                return
            from core.orca_coordinates import MissingCoordinates

            if isinstance(error, MissingCoordinates):
                from PySide6.QtWidgets import QFileDialog

                self._hide_loading()
                self.lbl_status.setText(str(error))
                xyz, _ = QFileDialog.getOpenFileName(
                    self,
                    tr("缺少 {name} · 选择坐标文件", name=error.path.name),
                    str(error.path.parent if error.path.parent.is_dir() else Path(path).parent),
                    tr("XYZ 坐标文件 (*.xyz)"),
                )
                if not any(item is doc for item in self._docs):
                    return
                if xyz:
                    doc["loading"] = True
                    run_in_background(loader, (path, xyz), on_done=loaded, token=token)
                    return
            if error is not None or result is None:
                self._file_open_failed(doc, tr("解析失败：{err}", err=error or tr("未找到有效的分子结构")))
                return
            if self._doc_by_path(None) is doc:
                ready(path, result, error)
            else:
                doc["load_result"] = (ready, result, error)
                self._sync_v2_progress_visibility()

        run_in_background(loader, (path,), on_done=loaded, token=token)

    def _out_preview_ready(self, path: str, preview: dict, doc: dict | None = None) -> None:
        """阶段 1（秒开分子）：立即渲染三维分子并撤去全屏遮罩，右侧结果区转圈加载完整分析结果。"""
        if not preview or not preview.get("geometry"):
            return
        if not (doc or {}).get("_ssh_mirror"):
            settings.set("last_dir", os.path.dirname(path))
        self._current_path = path
        self._meta = preview
        self._vib_base = None
        self._vib_active = None
        self._frames = []

        symbols = [a["symbol"] for a in preview["geometry"]]
        coords = np.array([[a["x"], a["y"], a["z"]] for a in preview["geometry"]], dtype=np.float64)

        if self._workspace is None:
            self._build_view()
        self._body_stack.setCurrentWidget(self._workspace)
        self._set_frames([])
        self._clear_opt_widget()
        if getattr(self, "_v2_priority_panel", None) is not None:
            self._v2_priority_panel.clear_tabs()
        if doc is None:
            doc = self._doc_by_path(path)
        if doc is not None:
            self._ensure_doc_views(doc)
        precomputed = preview.pop("_precomputed_mesh", None)
        quality = settings.get("mesh_quality", "high")
        self._quality = quality
        self.canvas.set_surface_context(source_path=path, charges=None)
        self.canvas.load_structure(symbols, coords, quality, precomputed=precomputed)
        self.panel.set_quality(quality)
        self.panel.set_elements(symbols)
        self.panel.show_selection("")
        if not doc or not doc.get("_reload_display"):
            self._restore_reload_camera(doc)

        counts: dict[str, int] = {}
        for s in symbols:
            counts[s] = counts.get(s, 0) + 1
        formula = hill_formula(counts)
        e = preview.get("final_energy")
        energy_txt = f"E = {e:.8f} Eh" if e is not None else ""
        self._set_header(
            formula, preview.get("charge"), preview.get("multiplicity"), energy_txt,
            n_atoms=len(symbols),
        )
        ver = preview.get("orca_version") or "?"
        self.setWindowTitle(f"{APP_NAME} — {os.path.basename(path)}")
        self.lbl_status.setText(
            f"{os.path.basename(path)} · ORCA {ver} · {tr('正在加载计算结果…')}"
        )
        if doc is not None:
            doc["_preview_rendered"] = True
            doc["meta"] = preview
            doc["status_text"] = self.lbl_status.text()
            doc["stats_text"] = self.lbl_stats.text()
            doc["window_title"] = self.windowTitle()

        # The preview has no result tables yet. Build the tabs just once,
        # after the complete result arrives.
        if hasattr(self, "_sync_results_progress"):
            self._sync_results_progress(doc)
        if self.canvas is not None and getattr(self.canvas, "native", None) is not None:
            self.canvas.native.update()
        self._reveal_after_first_frame(self.canvas)

    def _out_ready(self, path, data, err):
        """.out 路线：中间 JSON -> 渲染（geometry 字段）。"""
        doc = self._doc_by_path(path)
        if doc is not None:
            doc["loading_results"] = False
        if err is not None or not data or not data.get("geometry"):
            self._sync_results_progress(doc)
            self._hide_loading()
            self.lbl_status.setText(
                tr("解析失败：{error}", error=tr(str(err)) if err else tr("输出文件中没有几何块")))
            return
        if not (doc or {}).get("_ssh_mirror"):
            settings.set("last_dir", os.path.dirname(path))
        self._current_path = path
        wave = data.pop("_associated_wave", None)
        if doc is not None and wave is not None:
            from display.right_panel import DeferredPage
            doc["gaussian_partner"] = wave.source
            doc["orbital_page"] = DeferredPage(
                lambda: self._attach_orbital_panel(doc, wave.source, wave, select_tab=False, mount=False),
                persistent=True)
        self._meta = data
        self._vib_base = None
        self._vib_active = None
        self._update_memory()

        symbols = [a["symbol"] for a in data["geometry"]]
        coords = np.array([[a["x"], a["y"], a["z"]] for a in data["geometry"]])

        if self._workspace is None:
            self._build_view()
        self._body_stack.setCurrentWidget(self._workspace)
        if doc is not None:
            self._ensure_doc_views(doc)
        precomputed = data.pop("_precomputed_mesh", None)
        quality = settings.get("mesh_quality", "high")
        self._quality = quality
        self.canvas.set_surface_context(source_path=path, charges=data.get("charges"), net=data.get("charge"), reference=coords)
        prev_sig = doc.get("_preview_geom_sig") if doc is not None else None
        skip_mesh_reload = bool(
            doc is not None
            and doc.get("_preview_rendered")
            and prev_sig is not None
            and tuple(symbols) == prev_sig[0]
            and coords.shape == prev_sig[1].shape
            and np.allclose(coords, prev_sig[1], atol=1e-4)
        )
        if not skip_mesh_reload:
            self.canvas.load_structure(symbols, coords, quality, precomputed=precomputed)
            self.panel.set_quality(quality)
            self.panel.set_elements(symbols)
            self.panel.show_selection("")
        if doc is not None:
            doc.pop("_preview_geom_sig", None)
            doc.pop("_preview_rendered", None)

        counts = {}
        for s in symbols:
            counts[s] = counts.get(s, 0) + 1
        formula = hill_formula(counts)

        # 帧导航（多帧分子：优化轨迹 / IRC / 扫描 / 频率位移）
        frames = data.get("frames") or []
        for f in frames:
            f.setdefault("energy", None)
        self._set_frames(frames)
        pending_step = None
        if doc is not None:
            pending_step = doc.pop("_pending_monitor_step", None)
        pending_map = getattr(self, "_pending_monitor_steps", None)
        if pending_map:
            popped = pending_map.pop(self._same_file_key(path), None)
            if pending_step is None:
                pending_step = popped
        if frames:
            target_f = (
                self._resolve_opt_step_frame(frames, int(pending_step))
                if pending_step is not None
                else None
            )
            previous=doc.pop("_reload_frame",None) if doc else None
            if pending_step is None and previous is not None:
                target_f=min(previous,len(frames)-1)
            if target_f is not None:
                self._frame_idx = -1
                self._goto_frame(target_f)
            else:
                self._frame_idx = len(frames) - 1
                self._update_frame_label()
                if pending_step is not None and doc is not None:
                    doc["_pending_path_step"] = int(pending_step)

        # 光谱面板（NMR 位移 / 振动频率）
        self._show_spectra(data)

        self.setWindowTitle(f"{APP_NAME} — {os.path.basename(path)}")

        # 底部信息条：分子式 / 电荷 / 多重度 / route / E / 收敛 / 原子 / 面（能量放回底栏）
        e = data.get("final_energy")
        energy_txt = f"E = {e:.8f} Eh" if e is not None else ""
        conv = "已收敛" if data.get("converged") else ""
        extra = " · ".join(x for x in [energy_txt, conv] if x)
        self._set_header(formula, data.get("charge"), data.get("multiplicity"), extra,
                         n_atoms=len(symbols))

        ver = data.get("orca_version") or "?"
        task = data.get("task") or "?"
        program = data.get("program", "ORCA")
        version = data.get("program_version") or (ver if program=="ORCA" else "")
        self.lbl_status.setText(f"{os.path.basename(path)} · {program} {version} · {task}")
        # opt / TS / IRC / SCAN / NEB 任务：自动弹出能量曲线；非此类任务则清空隐藏旧曲线避免残留
        if (data.get("is_opt") or data.get("is_ts") or data.get("is_irc")
                or data.get("is_scan") or data.get("is_neb")):
            self._open_optviewer(path)
        else:
            self._clear_opt_widget()

        self._restore_doc_state(path)
        # 该文档若被编辑过，用编辑结果覆盖刚重载的原始几何（切标签回来不丢编辑）
        self._apply_edited_doc(path)
        if doc is not None:
            doc.pop("_opening", None)
            doc["loaded"] = True
            self._save_active_state()
        self._check_composite_thermo_pairs()
        self._refresh_v2_priority_panel(self._meta)
        self._restore_reload_camera(doc)
        if getattr(self, "_v2_overlay", None) is not None and not self._v2_overlay.isHidden():
            self._v2_overlay.raise_()
        if self.canvas is not None and getattr(self.canvas, "native", None) is not None:
            self.canvas.native.update()
        # 等三维画布真正完成首帧绘制后再收起加载遮罩，彻底消除「上传 GPU 渲染」后的白屏空窗
        self._reveal_after_first_frame(self.canvas)

    def _inp_ready(self, path, result, err):
        """ORCA .inp 输入文件路线：解析几何 + route/电荷/多重度。"""
        if err is not None or not result:
            self._hide_loading()
            self.lbl_status.setText(tr("解析失败：{error}", error=tr(str(err)) if err else tr("无法解析输入文件")))
            return
        if len(result) == 3:
            struct, meta, precomputed = result
        else:
            struct, meta = result
            precomputed = None
        self._structure_ready(path, (struct, precomputed), None)
        self._meta = dict(meta or {})
        counts = {}
        for a in struct.atoms:
            if not getattr(getattr(a, "center", None), "ghost", False):
                counts[a.symbol] = counts.get(a.symbol, 0) + 1
        formula = hill_formula(counts)
        self._set_header(
            formula,
            self._meta.get("charge"),
            self._meta.get("multiplicity"),
            self._meta.get("route") or "",
            n_atoms=sum(counts.values()),
        )
        label = tr("{name} · ORCA 输入", name=os.path.basename(path))
        if len(struct.atoms) > sum(counts.values()):
            label += tr(" · {n} 个虚中心", n=len(struct.atoms) - sum(counts.values()))
        if self._meta.get("external_geometry"):
            label += " · " + str(self._meta["external_geometry"])
        self.lbl_status.setText(label)
        doc = self._doc_by_path(path)
        if doc is not None:
            doc.pop("_opening", None)
            doc["loaded"] = True
            self._save_active_state()
        self._refresh_v2_priority_panel(self._meta)
        if self.canvas is not None and getattr(self.canvas, "native", None) is not None:
            self.canvas.native.update()
        self._reveal_after_first_frame(self.canvas)

    def _structure_ready(self, path, struct, err):
        if err is not None:
            self._hide_loading()
            self.lbl_status.setText(tr("解析失败：{error}", error=tr(str(err))))
            return
        settings.set("last_dir", os.path.dirname(path))
        self._current_path = path
        self._meta = {}
        self._vib_base = None
        self._vib_active = None
        self._update_memory()

        xyz_frames = []
        bonds = []
        if isinstance(struct, tuple):
            if len(struct) == 5:
                struct, precomputed, xyz_frames, bonds, charge = struct
                from core.elements import lookup
                electrons = sum(int(lookup(a.symbol)["z"]) for a in struct.atoms) - charge
                self._meta = {"charge": charge, "multiplicity": 1 + (electrons % 2)}
            elif len(struct) == 3:
                struct, precomputed, xyz_frames = struct
                bonds = getattr(struct, "input_bonds", [])
                self._meta = dict(getattr(struct, "input_metadata", {}))
                if "charge" in self._meta and "multiplicity" not in self._meta:
                    from core.elements import lookup

                    electrons = sum(lookup(a.symbol)["z"] for a in struct.atoms) - self._meta["charge"]
                    self._meta["multiplicity"] = 1 + (electrons % 2)
                    self._meta["multiplicity_inferred"] = True
            elif len(struct) == 2:
                struct, precomputed = struct
            else:
                precomputed = None
        else:
            precomputed = None
        symbols = [a.symbol for a in struct.atoms]
        coords = np.array([[a.x, a.y, a.z] for a in struct.atoms])

        # 首次载入：建立 3D 布局；随后按标签独立画布缓存
        if self._workspace is None:
            self._build_view()
        self._body_stack.setCurrentWidget(self._workspace)
        doc = self._doc_by_path(path)
        if doc is not None:
            self._ensure_doc_views(doc)

        quality = settings.get("mesh_quality", "high")
        self._quality = quality
        self.canvas.set_surface_context(source_path=path, charges=None)
        self.canvas.explicit_graph=bool(self._meta.get("explicit_graph"))
        if self.canvas.explicit_graph and not bonds:
            precomputed=None
        self.canvas.load_structure(symbols, coords, quality, precomputed=precomputed, bond_overrides=bonds)
        self.panel.set_quality(quality)
        self.panel.set_elements(symbols)
        self.panel.show_selection("")

        # 单帧或多帧 .xyz 轨迹（多帧默认停留在最后一步）
        counts = {}
        for s in symbols:
            counts[s] = counts.get(s, 0) + 1
        formula = hill_formula(counts)
        for f in xyz_frames:
            f.setdefault("energy", None)
        self._set_frames(xyz_frames)
        if xyz_frames:
            previous=doc.pop("_reload_frame",None) if doc else None
            if previous is not None:
                self._frame_idx=-1
                self._goto_frame(min(previous,len(xyz_frames)-1))
            else:
                self._frame_idx = len(xyz_frames) - 1
                self._update_frame_label()
        self._show_spectra({})
        self._clear_opt_widget()

        self.setWindowTitle(f"{APP_NAME} — {os.path.basename(path)}")
        self._set_header(formula, self._meta.get("charge"), self._meta.get("multiplicity"), n_atoms=len(symbols))
        self.lbl_status.setText(os.path.basename(path) +
            (tr(" · 多重度由电子数推定，请核对") if self._meta.get("multiplicity_inferred") else ""))
        # 该文档若被编辑过，用编辑结果覆盖刚重载的原始几何
        self._apply_edited_doc(path)
        if doc is not None:
            doc.pop("_opening", None)
            doc["loaded"] = True
            self._save_active_state()
        self._refresh_v2_priority_panel(self._meta)
        self._restore_reload_camera(doc)
        if getattr(self, "_v2_overlay", None) is not None and not self._v2_overlay.isHidden():
            self._v2_overlay.raise_()
        if self.canvas is not None and getattr(self.canvas, "native", None) is not None:
            self.canvas.native.update()
        self._reveal_after_first_frame(self.canvas)

    def _restore_doc_state(self, path: str):
        """切换标签后恢复该文档保存的帧位置与振动偏移。"""
        doc = self._doc_by_path(path)
        if not doc:
            return
        if doc.get("frame_idx"):
            try:
                self._goto_frame(int(doc["frame_idx"]))
            except Exception:  # noqa: BLE001
                swallowed("app.main._restore_doc_state")
        offs = doc.get("vib_offsets")
        if offs and getattr(self, "vib_panel", None) is not None \
                and getattr(self, "_vib_modes", None):
            self.vib_panel.offsets = dict(offs)
            self.vib_panel.pause_preview()
            self.vib_panel.list.invalidate()
            self.vib_panel.list.set_offset_visible(True)
            self._on_vibration_changed()
