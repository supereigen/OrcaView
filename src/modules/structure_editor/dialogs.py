# -*- coding: utf-8 -*-
"""modules.structure_editor.dialogs —— 建模弹窗与非阻塞浮层入口（周期表 / 片段库 / 2D 结构式导入）。

说明：
- 旧版无滑块、无实时预览的测量与键级模态框（_measure_dialog / _dihedral_dialog / _bond_type_dialog）
  已彻底废弃，所有几何参数编辑统一走悬浮 MeasurePanel。
"""
from __future__ import annotations

from .viewer import _chemistry, _qt


class DialogMixin:
    """周期表替换/放置浮层、环与片段库浮层以及 2D 结构式导入弹窗。"""

    def _popover_anchor(self, fallback_btn_attr: str | None = None):
        """选择浮层停靠锚点（优先对应顶部卡片，其次建模工具盘，最后三维画布）。"""
        if fallback_btn_attr:
            btn = getattr(self, fallback_btn_attr, None)
            if btn is not None and btn.isVisible():
                return btn
        palette = getattr(self, "_builder_dock", None)
        if palette is not None and palette.isVisible():
            return palette
        return self.canvas.native

    def _add_substituent(self):
        """选中 1 个原子后沿其自由价方向接上选定元素。"""
        if not self._selected:
            return
        anchor = self._selected[0]
        from .element_picker import pick_element

        pop = pick_element(
            self._popover_anchor("_preview_btn"),
            side="right",
            initial_symbol=getattr(self, "_active_element", "C"),
            initial_fragment=getattr(self, "_active_fragment", "tetrahedral"),
            initial_fill=self._placement_fill,
        )

        def _apply(sym: str, frag: str, fill: str) -> None:
            self._active_element = sym
            self._active_fragment = frag
            self._placement_fill = fill
            self._refresh_builder()
            self._place_element_at(hit_idx=anchor)

        pop.picked.connect(_apply)
        self._active_popover = pop

    def _element_dialog(self, atom_idx=None, *, indices=None, new: bool = False, on_pick=None):
        """非阻塞元素周期表浮层：支持构型放置、新增原子与单/多原子替换（保留底部配位构型栏）。"""
        from .element_picker import pick_element

        if indices is not None:
            replace_ids = [int(i) for i in indices if 0 <= int(i) < self.struct.n_atoms]
        elif atom_idx is not None:
            replace_ids = [int(atom_idx)]
        else:
            replace_ids = []
        replacing = bool(replace_ids) and not new and on_pick is None

        if replacing:
            cur = self.struct.symbol(replace_ids[0])
            init_frag = _chemistry().default_fragment(cur)
        else:
            cur = getattr(self, "_active_element", "C")
            init_frag = getattr(self, "_active_fragment", "tetrahedral")

        pop = pick_element(
            self._popover_anchor("_preview_btn"),
            side="right",
            initial_symbol=cur,
            initial_fragment=init_frag,
            initial_fill=self._placement_fill,
            replacing=replacing,
        )

        def _apply(sym: str, frag: str, fill: str) -> None:
            if replacing:
                self._replace_elements(replace_ids, sym, frag_key=frag)
                return
            self._active_element = sym
            if frag:
                self._active_fragment = frag
            if fill:
                self._placement_fill = fill
            self._refresh_builder()
            if on_pick is not None:
                on_pick(sym)
            elif new:
                cx, cy, cz = self.struct.center()
                self._mutate(f"新增 {sym}", lambda: self.struct.add_atom(sym, cx + 1.5, cy, cz))

        pop.picked.connect(_apply)
        self._active_popover = pop

    def _fragment_dialog(self, anchor: int | None = None):
        """片段库窗口（库列表、键线式预览与三维连接位点选择）；anchor 为直接接入的目标原子。"""
        from .fragment_picker import FragmentPickerPopover

        old = getattr(self, "_active_popover", None)
        if old is not None and type(old).__name__ == "FragmentPickerPopover":
            try:
                old.close()     # 同一时刻只保留一个片段库窗口
            except RuntimeError:
                pass
        if anchor is None:
            anchor = self._fragment_anchor()
        # 记录目标原子的身份（元素 + 坐标）：窗口打开期间若结构被编辑，确认时据此判定目标是否仍然有效
        anchor_sig = None
        if anchor is not None and 0 <= anchor < self.struct.n_atoms:
            anchor_sig = (self.struct.symbol(anchor), tuple(round(v, 4) for v in self.struct.atoms[anchor].position))
        else:
            anchor = None
        if self.struct.n_atoms == 0:
            action_hint = "放置后片段直接加入画布。"
        elif anchor is not None:
            action_hint = f"放置后通过连接位点接到 {self.struct.symbol(anchor)}{anchor + 1}。"
        else:
            action_hint = "放置后单击画布空白处或已有原子即可接入。"

        def _selection():
            return (self.struct, list(self._selected)) if self._selected else (None, [])

        pop = FragmentPickerPopover(
            self._popover_anchor("_ring_btn"),
            initial_tab=self._fragment_library_tab,
            action_hint=action_hint,
            selection_provider=_selection,
        )

        def _on_selected(name: str, smi: str, site=None) -> None:
            self._fragment_library_tab = pop.current_tab_index()
            target = anchor
            if target is not None:
                valid = (0 <= target < self.struct.n_atoms
                         and (self.struct.symbol(target),
                              tuple(round(v, 4) for v in self.struct.atoms[target].position)) == anchor_sig)
                if not valid:
                    target = None
                    self._status("目标原子已在编辑中改变，请在画布中单击要接入的原子")
            self._select_fragment_template(name, smi, target, site)

        pop.selected.connect(_on_selected)
        pop.open_at(self._popover_anchor("_ring_btn"), side="right", offset=8)
        self._active_popover = pop

    def _open_structure2d_dialog(self, *, modal: bool = True):
        """从 2D 结构式导入弹窗：粘贴绘图软件复制的结构，或输入 SMILES / Molfile / CDXML，或拖入/打开结构文件。"""
        import os

        QtW, QtC, _ = _qt()
        from core import ui_tokens as T
        from display.ui_kit import GhostButton, PrimaryButton, make_font
        from . import structure2d as s2d
        from .smiles_3d import smiles_to_3d_structure

        dlg = QtW.QDialog(self.canvas.native)
        dlg.setWindowTitle("从 2D 结构式导入")
        dlg.setFixedWidth(500)
        dlg.setAcceptDrops(True)
        dlg.setStyleSheet(
            f"QDialog {{ background: {T.SURFACE}; }}"
            f"QLabel {{ color: {T.TEXT}; background: transparent; }}"
            f"QPlainTextEdit {{ background: {T.SURFACE_SUNKEN}; color: {T.TEXT};"
            f"  border: 1px solid {T.LINE}; border-radius: {T.RADIUS_CONTROL}px;"
            f"  padding: 5px 7px; font-family: Consolas, 'Cascadia Mono', monospace; font-size: 9pt; }}"
            f"QPlainTextEdit:focus {{ background: {T.SURFACE}; border: 1.5px solid {T.ACCENT}; }}"
        )

        lay = QtW.QVBoxLayout(dlg)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(10)

        lbl = QtW.QLabel(
            "粘贴结构式编辑器中复制的结构，或输入 SMILES / Molfile / CDXML 文本，"
            "也可将结构文件拖入此窗口；导入后自动补氢并生成三维构象。",
            dlg,
        )
        lbl.setFont(make_font(T.FONT_LABEL))
        lbl.setWordWrap(True)
        lay.addWidget(lbl)

        edit = QtW.QPlainTextEdit(dlg)
        edit.setPlaceholderText("例如：CC(=O)Nc1ccc(O)cc1\n或粘贴 Molfile / CDXML 文本")
        edit.setFixedHeight(120)
        edit.setLineWrapMode(QtW.QPlainTextEdit.LineWrapMode.NoWrap)
        lay.addWidget(edit)

        tool_row = QtW.QHBoxLayout()
        tool_row.setSpacing(6)
        btn_paste = GhostButton("粘贴结构", dlg)
        btn_paste.setFixedHeight(30)
        btn_paste.setToolTip("读取剪贴板中的结构式（二进制结构、Molfile、CDXML 或 SMILES）")
        btn_file = GhostButton("打开文件…", dlg)
        btn_file.setFixedHeight(30)
        btn_file.setToolTip("打开 .mol / .sdf / .cdxml / .cdx / .smi 结构文件")
        tool_row.addWidget(btn_paste)
        tool_row.addWidget(btn_file)
        tool_row.addStretch(1)
        lay.addLayout(tool_row)

        info_lbl = QtW.QLabel("", dlg)
        info_lbl.setFont(make_font(T.FONT_CAPTION))
        info_lbl.setStyleSheet(f"color: {T.TEXT_2};")
        info_lbl.setWordWrap(True)
        lay.addWidget(info_lbl)

        chk_replace = QtW.QCheckBox("替换当前画布结构（不勾选则偏移追加并选中新分子）", dlg)
        chk_replace.setChecked(False)
        chk_replace.setVisible(self.struct.n_atoms > 0)
        chk_replace.setFont(make_font(T.FONT_CAPTION))
        chk_replace.setStyleSheet(f"color: {T.TEXT_2};")
        lay.addWidget(chk_replace)

        err_lbl = QtW.QLabel("", dlg)
        err_lbl.setFont(make_font(T.FONT_CAPTION))
        err_lbl.setStyleSheet(f"color: {T.DANGER};")
        err_lbl.setWordWrap(True)
        err_lbl.hide()
        lay.addWidget(err_lbl)

        btn_row = QtW.QHBoxLayout()
        btn_row.addStretch(1)
        btn_cancel = GhostButton("取消", dlg)
        btn_cancel.setFixedHeight(30)
        btn_cancel.clicked.connect(dlg.reject)
        btn_ok = PrimaryButton("导入 3D", dlg)
        btn_ok.setFixedHeight(30)
        btn_ok.setDefault(True)
        btn_row.addWidget(btn_cancel)
        btn_row.addWidget(btn_ok)
        lay.addLayout(btn_row)

        _FORMAT_NAMES = {
            "molfile": "Molfile", "molfile-v3000": "Molfile V3000", "mdlct": "剪贴板 Molfile",
            "cdxml": "CDXML", "cdx": "CDX 二进制结构", "smiles": "SMILES",
        }
        # 当前待导入的已解析结果：Mol2D 或 SMILES 字符串；binary=True 表示来源为剪贴板/文件中的二进制数据
        state: dict = {"parsed": None, "binary": False, "label": ""}

        def _show_error(msg: str) -> None:
            err_lbl.setText(msg)
            err_lbl.setVisible(bool(msg))

        def _describe(parsed, origin: str = "") -> str:
            if isinstance(parsed, str):
                return f"已识别：SMILES{origin}"
            n_heavy = sum(1 for a in parsed.atoms if a.symbol != "H")
            fmt = _FORMAT_NAMES.get(parsed.source_format, parsed.source_format or "结构")
            return f"已识别：{fmt}{origin} · {n_heavy} 个重原子 · {len(parsed.bonds)} 个化学键"

        def _set_parsed(parsed, *, binary: bool, origin: str = "", label: str = "") -> None:
            if binary:
                # 二进制来源接管时取消尚未触发的文本识别，避免空文本覆盖已解析结构
                detect_timer.stop()
            state["parsed"] = parsed
            state["binary"] = binary
            state["label"] = label or (parsed if isinstance(parsed, str) else (parsed.title or "2D 结构式"))
            info_lbl.setText(_describe(parsed, origin))
            _show_error("")

        def _load_payload(data, *, filename=None, origin: str = "") -> bool:
            try:
                parsed = s2d.parse_any(data, filename=filename)
            except Exception as exc:  # noqa: BLE001
                _show_error(str(exc) or "无法识别二维化学结构格式。")
                return False
            text_view = None
            if isinstance(data, str):
                text_view = data
            elif isinstance(parsed, str):
                text_view = parsed
            elif parsed.source_format in ("molfile", "molfile-v3000", "cdxml") and isinstance(data, bytes):
                try:
                    text_view = data.decode("utf-8")
                except UnicodeDecodeError:
                    text_view = None
            edit.blockSignals(True)
            edit.setPlainText(text_view or "")
            edit.blockSignals(False)
            label = os.path.splitext(os.path.basename(filename))[0] if filename else ""
            _set_parsed(parsed, binary=text_view is None, origin=origin, label=label)
            if text_view is None:
                edit.setPlaceholderText("已载入二进制结构，可直接导入；输入文本将替换该结构。")
            return True

        def _load_file(path: str) -> None:
            try:
                if os.path.getsize(path) > 20 * 1024 * 1024:
                    _show_error("文件过大，请选择 20 MB 以内的结构文件。")
                    return
                with open(path, "rb") as fh:
                    raw = fh.read()
            except OSError as exc:
                _show_error(f"无法读取文件：{exc}")
                return
            _load_payload(raw, filename=path, origin=f"（{os.path.basename(path)}）")

        def _paste_clip() -> None:
            cb = QtW.QApplication.clipboard()
            md = cb.mimeData() if cb is not None else None
            if md is None:
                _show_error("系统剪贴板为空，请先复制结构式。")
                return
            formats = [str(f) for f in md.formats()]

            def _find(*keys: str):
                for f in formats:
                    low = f.lower()
                    if any(k in low for k in keys):
                        return f
                return None

            # 优先级：二进制 CDX → MDLCT → CDXML → Molfile → 本地文件 → 纯文本
            candidates = (
                (("chemdraw interchange", "chemical/x-cdx"), "clipboard.cdx"),
                (("mdlct",), None),
                (("cdxml",), "clipboard.cdxml"),
                (("chemical/x-mdl-molfile", "molfile"), "clipboard.mol"),
            )
            for keys, fname in candidates:
                fmt = _find(*keys)
                if not fmt:
                    continue
                raw = bytes(md.data(fmt))
                if not raw:
                    continue
                if fname is None:
                    try:
                        parsed = s2d.parse_mdlct(raw)
                    except Exception:  # noqa: BLE001
                        continue
                    edit.blockSignals(True)
                    edit.clear()
                    edit.blockSignals(False)
                    edit.setPlaceholderText("已载入剪贴板结构，可直接导入；输入文本将替换该结构。")
                    _set_parsed(parsed, binary=True, origin="（剪贴板）")
                    return
                if _load_payload(raw, filename=fname, origin="（剪贴板）"):
                    return
            if md.hasUrls():
                for url in md.urls():
                    if url.isLocalFile():
                        _load_file(url.toLocalFile())
                        return
            txt = (md.text() or "").strip()
            if not txt:
                _show_error("剪贴板中未找到可识别的结构式。")
                return
            # 单行文本兼容 "SMILES 名称" 形式，仅取首个字段
            if "\n" not in txt and " " in txt and "<" not in txt:
                txt = txt.split()[0]
            _load_payload(txt, origin="（剪贴板）")

        def _open_file() -> None:
            path, _sel = QtW.QFileDialog.getOpenFileName(
                dlg, "打开结构文件", "",
                "结构文件 (*.mol *.sdf *.sd *.mdl *.cdxml *.cdx *.smi *.smiles);;所有文件 (*)",
            )
            if path:
                _load_file(path)

        detect_timer = QtC.QTimer(dlg)
        detect_timer.setSingleShot(True)
        detect_timer.setInterval(250)

        def _detect_text() -> None:
            txt = edit.toPlainText()
            if not txt.strip():
                state.update(parsed=None, binary=False, label="")
                info_lbl.setText("")
                _show_error("")
                return
            try:
                parsed = s2d.parse_any(txt)
            except Exception as exc:  # noqa: BLE001
                state.update(parsed=None, binary=False, label="")
                info_lbl.setText("")
                _show_error(str(exc) or "无法识别二维化学结构格式。")
                return
            _set_parsed(parsed, binary=False)

        def _on_text_changed() -> None:
            if state["binary"]:
                state.update(parsed=None, binary=False, label="")
                edit.setPlaceholderText("例如：CC(=O)Nc1ccc(O)cc1\n或粘贴 Molfile / CDXML 文本")
            detect_timer.start()

        detect_timer.timeout.connect(_detect_text)
        edit.textChanged.connect(_on_text_changed)
        btn_paste.clicked.connect(_paste_clip)
        btn_file.clicked.connect(_open_file)

        class _DropFilter(QtC.QObject):
            def eventFilter(self, obj, ev):  # noqa: N802
                et = ev.type()
                if et in (QtC.QEvent.Type.DragEnter, QtC.QEvent.Type.DragMove):
                    if ev.mimeData().hasUrls():
                        ev.acceptProposedAction()
                        return True
                elif et == QtC.QEvent.Type.Drop and ev.mimeData().hasUrls():
                    for url in ev.mimeData().urls():
                        if url.isLocalFile():
                            _load_file(url.toLocalFile())
                            ev.acceptProposedAction()
                            return True
                return False

        drop_filter = _DropFilter(dlg)
        dlg.installEventFilter(drop_filter)
        edit.viewport().installEventFilter(drop_filter)

        result_holder: dict = {}

        def _try_import() -> None:
            if detect_timer.isActive():
                detect_timer.stop()
                _detect_text()
            parsed = state["parsed"]
            if parsed is None:
                if not err_lbl.isVisible():
                    _show_error("请输入或粘贴有效的结构式。")
                edit.setFocus()
                return
            if state.get("converting"):
                return
            _show_error("")
            from core.tasks import run_in_background

            def _convert(obj):
                return smiles_to_3d_structure(obj) if isinstance(obj, str) else s2d.mol2d_to_structure(obj)

            token = object()
            state.update(converting=True, token=token)
            label = state["label"] or "2D 结构式"
            replace = bool(chk_replace.isChecked())
            for w in (btn_ok, btn_paste, btn_file, edit, chk_replace):
                w.setEnabled(False)
            prev_info = info_lbl.text()
            info_lbl.setText("正在补氢并生成三维构象…")

            def _done(frag, err):
                # 对话框已取消或已发起新的转换时丢弃过期结果
                if state.get("token") is not token or state.get("closed"):
                    return
                state["converting"] = False
                for w in (btn_ok, btn_paste, btn_file, edit, chk_replace):
                    w.setEnabled(True)
                if err is not None or frag is None:
                    info_lbl.setText(prev_info)
                    _show_error(str(err) if err else "结构转换失败。")
                    return
                result_holder["struct"] = frag
                result_holder["label"] = label
                result_holder["replace"] = replace
                dlg.accept()

            run_in_background(_convert, (parsed,), on_done=_done)

        def _finalize(result_code) -> None:
            # 释放弹窗：先卸下 Python 事件过滤器再延迟删除，避免每次打开累积隐藏对话框
            state["closed"] = True
            detect_timer.stop()
            try:
                dlg.removeEventFilter(drop_filter)
                edit.viewport().removeEventFilter(drop_filter)
            except RuntimeError:
                pass
            if getattr(self, "_structure2d_dialog", None) is dlg:
                self._structure2d_dialog = None
            dlg.deleteLater()
            if int(result_code) == 1 and "struct" in result_holder:
                self._apply_imported_smiles(
                    result_holder["struct"],
                    result_holder["label"],
                    replace=result_holder["replace"],
                )

        dlg.finished.connect(_finalize)
        btn_ok.clicked.connect(_try_import)
        self._structure2d_dialog = dlg  # 供测试与外部访问
        edit.setFocus()
        if modal:
            dlg.exec()
        else:
            dlg.setModal(False)
            dlg.show()
        return dlg

    def _structure2d_import_dialog(self):
        """「从 2D 结构式导入」入口（模态）。"""
        self._open_structure2d_dialog(modal=True)

    # 兼容旧入口名称
    _smiles_import_dialog = _structure2d_import_dialog
