# -*- coding: utf-8 -*-
"""job_submit.dialog —— ORCA 输入文件生成器（5 步标签页 + 右侧实时 .inp 预览）。

遵循计算化学真实撰写 ORCA .inp 的自然顺序：
  1. 任务（计算类型与按任务动态展示的条件参数；对称性/坐标格式/标题收于高级设置）
  2. 方法与基组（按任务选择计算模板、电荷/多重度、方法、色散、基组、RI 加速与混合基组；SCF 收敛与积分网格收于高级设置）
  3. 溶剂化（气相 / CPCM / SMD + 高频溶剂快捷选择与自由输入）
  4. 资源与附加（%pal 核数、%maxcore 内存、附加 ! 关键词与自定义 % 块）
  5. 任务队列（ORCA $new_job 多任务串联）
右侧全程所见即所得预览并支持直接手动微调。
"""
from __future__ import annotations

from collections import Counter
import copy
import os
from pathlib import Path
import re

import numpy as np
from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QDoubleValidator, QFont
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QFrame,
    QGridLayout, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QListWidget,
    QMenu, QMessageBox, QPlainTextEdit, QPushButton, QRadioButton, QScrollArea,
    QSizePolicy, QSpinBox, QSplitter, QStackedWidget, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from core import ui_tokens as T
from core.elements import hill_formula, display_formula
from core.i18n import attach_retranslator, option_text, tr
from core.orca_scheduler import (
    get_shared_scheduler, set_shared_scheduler_interval,
)
from display.ui_kit import (
    FormGrid, GhostButton, PrimaryButton, SecondaryButton, SegmentedControl,
    SegmentedTabs, ToggleSwitch, make_font,
)

from .builder import (
    DISPERSION_KEYWORDS, build_geometry, build_multi_job_input,
    build_multi_job_summary, build_summary, default_geom_maxiter,
    n_electrons, parity_ok, parse_route_defaults, split_post_geometry_blocks,
)
from .data import (
    BASIS_FAMILIES, BASIS_FAMILY_MIN_VERSION, BASIS_MIN_VERSION, DEFAULT_BASIS,
    DEFAULT_ORCA_VERSION, DISPERSION_OPTIONS, GEOM_COORDSYS,
    GEOM_INHESS_OPTIONS, GEOM_STEP_ALGOS, GEOM_UPDATERS, GRID_LEVELS,
    IRC_DIRECTIONS, IRC_INITHESS, METHOD_MIN_VERSION, METHODS,
    MULTI_JOB_PRESETS, OPT_PRESET_THRESHOLDS, ORCA_VERSIONS, PNO_LEVELS, PRESETS,
    PRINT_LEVELS, QUICK_SOLVENTS, REFERENCE_TYPES,
    RELATIVISTIC_MIN_VERSION, RELATIVISTIC_OPTIONS, RI_OPTIONS, SCF_GUESSES,
    SCF_STRATEGIES, SCF_STRATEGY_MIN_VERSION, SOLVENT_INFO, SOLVENTS, SOLVENT_MODELS,
    SYMMETRY, TASK_MIN_VERSION, TASKS, basis_family_index,
    method_is_composite, normalize_orca_version, recommended_templates_for_task,
    version_supports,
)
from .memory import (
    clear_file_job_memory, load_file_job_memory, parse_inp_to_jobs,
    sanitize_memory_state_for_atoms, save_file_job_memory,
)
from .orca_keywords_help import (
    CATEGORY_LABEL_BY_KEY, KEYWORD_CATEGORIES, OrcaKeywordEntry, filter_orca_keywords,
)
from .subdialogs import (
    AuxBasisDialog, ConstraintsDialog, CustomBasisDialog, ScanDialog,
)
from .templates import (
    delete_template, load_templates, render_raw_template, save_template,
    strip_geometry_from_inp,
)

TASK_INDEX_BY_KEY = {key: i for i, (_l, _k, key) in enumerate(TASKS)}
_FGRID_W = 116  # Lower bound for a shared, font-dependent label column
_SPIN_NAMES = {
    1: "单重态", 2: "双重态", 3: "三重态", 4: "四重态",
    5: "五重态", 6: "六重态", 7: "七重态", 8: "八重态",
}

def _populate_versioned_combo(
    combo: QComboBox,
    entries: list[tuple[str, object, str | None]],
    ver: str,
    *,
    preserve_data: object = None,
    fallback_data: object = None,
) -> bool:
    """按目标 ORCA 版本填充下拉框：兼容项置顶保持原序，不兼容项标 [需 ORCA X.Y+] 置灰并沉至底部。

    返回是否因版本不兼容触发了自动回退。
    """
    compat: list[tuple[str, object]] = []
    incompat: list[tuple[str, object]] = []
    for label, data, min_v in entries:
        if version_supports(ver, min_v):
            compat.append((label, data))
        else:
            incompat.append((f"{label}  [{tr('需 ORCA')} {min_v}+]", data))

    combo.blockSignals(True)
    combo.clear()
    for label, data in compat:
        combo.addItem(option_text(label), data)
    model = combo.model()
    for label, data in incompat:
        combo.addItem(option_text(label), data)
        row = combo.count() - 1
        item = model.item(row) if hasattr(model, "item") else None
        if item is not None:
            item.setEnabled(False)
            item.setForeground(QBrush(QColor(T.TEXT_3)))

    fell_back = False
    target_idx = -1
    if preserve_data is not None:
        for i in range(combo.count() if fallback_data is None else len(compat)):
            if combo.itemData(i) == preserve_data:
                target_idx = i
                break
    if target_idx < 0 and fallback_data is not None:
        for i in range(len(compat)):
            if combo.itemData(i) == fallback_data:
                target_idx = i
                fell_back = True
                break
    if target_idx < 0 and compat:
        target_idx = 0
        fell_back = preserve_data is not None
    if target_idx >= 0:
        combo.setCurrentIndex(target_idx)
    combo.blockSignals(False)
    return fell_back


def _fmt_actual_number(val: float) -> str:
    """将收敛阈值格式化为直观的实际数值文本（如 5e-6 / 0.0003 / 0.004）。"""
    s = f"{float(val):.6g}"
    return re.sub(r"e([+-]?)0+(\d+)", r"e\1\2", s)


class _ActualFloatEdit(QLineEdit):
    """直接按实际数值（小数或科学计数法，如 0.0001 或 1e-4）填写的阈值输入框。"""

    valueChanged = Signal(float)

    def __init__(self, default: float, parent: QWidget | None = None):
        super().__init__(parent)
        self._val = float(default)
        self.setFixedHeight(28)
        val_guard = QDoubleValidator(0.0, 1e6, 12, self)
        val_guard.setNotation(QDoubleValidator.Notation.ScientificNotation)
        self.setValidator(val_guard)
        self.setText(_fmt_actual_number(self._val))
        self.textEdited.connect(self._on_text_edited)
        self.editingFinished.connect(self._normalize_text)

    def _on_text_edited(self, txt: str) -> None:
        s = (txt or "").strip()
        try:
            v = float(s)
        except ValueError:
            return
        if v > 0.0 and np.isfinite(v):
            self._val = v
            self.valueChanged.emit(v)

    def _normalize_text(self) -> None:
        s = (self.text() or "").strip()
        try:
            v = float(s)
        except ValueError:
            v = -1.0
        if v > 0.0 and np.isfinite(v):
            self._val = v
        else:
            self.blockSignals(True)
            self.setText(_fmt_actual_number(self._val))
            self.blockSignals(False)

    def value(self) -> float:
        s = (self.text() or "").strip()
        try:
            v = float(s)
            if v > 0.0 and np.isfinite(v):
                self._val = v
        except ValueError:
            pass
        return self._val

    def setValue(self, val: float) -> None:
        v = float(val)
        if v <= 0.0 or not np.isfinite(v):
            return
        changed = abs(v - self._val) > 1e-15 * max(1.0, abs(self._val))
        self._val = v
        self.blockSignals(True)
        self.setText(_fmt_actual_number(v))
        self.blockSignals(False)
        if changed:
            self.valueChanged.emit(v)

    def set_modified_highlight(self, modified: bool) -> None:
        if modified:
            self.setStyleSheet(
                f"QLineEdit {{ background: {T.ACCENT_SOFT}; color: {T.ACCENT_TEXT_DARK};"
                f" border: 1.5px solid {T.ACCENT_RING}; border-radius: 6px; padding: 0 6px; font-weight: 600; }}"
            )
        else:
            self.setStyleSheet("")


def _section_label(text: str, parent: QWidget) -> QLabel:
    lbl = QLabel(text, parent)
    lbl.setFont(make_font(T.FONT_CAPTION, 600))
    lbl.setStyleSheet(f"color: {T.TEXT_2}; background: transparent; padding-top: 2px;")
    return lbl


def _hline(parent: QWidget) -> QFrame:
    line = QFrame(parent)
    line.setFixedHeight(1)
    line.setStyleSheet(f"background: {T.LINE}; border: none;")
    return line


class _FullGeomDialog(QDialog):
    """查看完整几何坐标块的只读非模态窗口（避免大分子撑卡主预览框且不阻塞输入参数调整）。"""

    def __init__(self, text: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("完整几何坐标块预览"))
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.setModal(False)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.resize(560, 440)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(10)
        self._view = QPlainTextEdit(self)
        self._view.setReadOnly(True)
        self._view.setFont(_mono_font(9.0))
        self._view.setPlainText(text)
        lay.addWidget(self._view, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        btn = PrimaryButton(tr("关闭"), self)
        btn.clicked.connect(self.close)
        row.addWidget(btn)
        lay.addLayout(row)

    def set_text(self, text: str) -> None:
        self._view.setPlainText(text)


def _run_pickable_dialog(dlg: QDialog) -> int:
    """模态运行对话框且允许 3D 点选期间临时 hide()/show() 而不中止对话框会话。"""
    from PySide6.QtCore import QEventLoop

    loop = QEventLoop(dlg)
    outcome = {"code": int(QDialog.DialogCode.Rejected)}

    def _on_finished(code: int) -> None:
        outcome["code"] = int(code)
        if loop.isRunning():
            loop.quit()

    dlg.finished.connect(_on_finished)
    dlg.setWindowModality(Qt.WindowModality.ApplicationModal)
    dlg.show()
    dlg.raise_()
    dlg.activateWindow()
    loop.exec()
    try:
        dlg.finished.disconnect(_on_finished)
    except (RuntimeError, TypeError):
        pass
    return outcome["code"]


class _WheelGuard(QObject):
    """防止滚轮浏览参数页时误滚下拉框或数字框导致输入文件混入多余关键词。"""

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.Type.Wheel and not obj.hasFocus():
            event.ignore()
            return True
        return False



from modules.job_submit.form_rules import (
    TASK_KEYWORDS,
    _BAD_COMBO_QSS,
    _BAD_SPIN_QSS,
    _FREQ_TASKS,
    _GEOM_PLACEHOLDER_RE,
    _NEB_TASKS,
    _OPT_TASKS,
    _TD_TASKS,
    _TS_TASKS,
    _mono_font,
)
from modules.job_submit.job_preview import JobPreviewMixin
from modules.job_submit.parallel_queue import ParallelQueueMixin
from .job_chain import JobChainMixin
from .cluster_submit import TargetMixin
from .keyword_options import KeywordOptionsMixin
from .keyword_help import KeywordHelpMixin
from modules.job_submit.input_generation import InputGenerationMixin
from modules.job_submit.submission import SubmissionMixin


class JobSubmitDialog(
    JobPreviewMixin,
    TargetMixin,
    KeywordOptionsMixin,
    ParallelQueueMixin,
    JobChainMixin,
    KeywordHelpMixin,
    InputGenerationMixin,
    SubmissionMixin,
    QDialog,
):
    """ORCA 计算输入生成器：左侧 6 个一级平行标签 + 右侧实时 .inp 预览。"""

    inputSaved = Signal(str)

    def __init__(self, structure: dict, parent=None, *, run_requested=None, cluster_monitor=None,
                 pick_atoms=None, initial_tab: str | None = None,
                 memory_path: Path | None = None):
        super().__init__(parent)
        self.setWindowTitle(tr("创建 ORCA 输入文件"))
        usable = self.screen().availableGeometry()
        self.resize(min(1080, usable.width()-24), min(680, usable.height()-64))
        self.setMinimumSize(870, 414)
        self.setStyleSheet(
            f"QDialog {{ background: {T.SURFACE}; }}"
            " QWidget#jsTrans { background: transparent; border: none; }"
            f" QWidget#jsLeftPane {{ background: {T.SURFACE}; }}"
        )
        self._run_requested = run_requested
        self._cluster_monitor = cluster_monitor
        self._pick_atoms = pick_atoms
        self._memory_store_path: Path | None = Path(memory_path) if memory_path else None

        # 归一化结构快照
        self.structure = dict(structure)
        self.structure["symbols"] = list(structure.get("symbols") or [])
        raw_coords = structure.get("coords")
        self.structure["coords"] = np.asarray(
            raw_coords if raw_coords is not None else [], dtype=float
        )
        self._coords = self.structure["coords"]
        raw_geometry = structure.get("restored_input") or structure.get("save_draft")
        if raw_geometry:
            self._adopt_cartesian(raw_geometry)
        self.structure["charge"] = int(structure.get("charge") or 0)
        self.structure["mult"] = int(structure.get("mult") or 1)
        self.n_atoms = len(self.structure["symbols"])
        self._default_geom_maxiter = default_geom_maxiter(self.n_atoms)
        self._selected_atoms: list[int] = [
            int(i) for i in (structure.get("selected_atoms") or [])
            if 0 <= int(i) < self.n_atoms
        ]
        self._atom_groups: dict = dict(structure.get("atom_groups") or {})
        self._memory_source_path: str = str(structure.get("source_path") or "").strip()
        self._initial_saved_state: dict | None = structure.get("saved_job_state")
        if structure.get("record_specific"):
            self._memory_source_path = ""
        if structure.get("geometry_edited") and self._initial_saved_state:
            state=copy.deepcopy(self._initial_saved_state)
            if state.get("jobs"):
                state["jobs"][0].update(charge=structure.get("charge",0),mult=structure.get("mult",1))
            self._initial_saved_state=state

        raw_orca_ver = str(structure.get("orca_version") or "").strip()
        self._initial = {
            "route": structure.get("initial_route") or "",
            "task": structure.get("initial_task") or "",
            "symmetry": structure.get("initial_symmetry") or "",
            "orca_version": normalize_orca_version(raw_orca_ver) if raw_orca_ver else DEFAULT_ORCA_VERSION,
            "orca_version_detected": raw_orca_ver,
        }

        self._aux_basis = ""
        self._custom_basis: list[dict] = []
        self._constraints: list[str] = []
        self._scan: dict | None = None
        self._basis_hidden = False
        self._summary_user_edited = False
        self._echo_baseline = None
        self._updating_summary = False
        self._syncing_controls = False
        self._opt_base_preset: str = "none"
        self._user_modified_any: bool = False
        self._memory_cleared_by_reset: bool = False
        self._jobs: list[dict] = []
        self._active_job_idx: int = 0
        self._templates_path: Path | None = None
        self._user_templates: list[dict] = []
        self._active_raw_template: str | None = None
        self._verbatim_input = False
        self._filtered_help_entries: list[OrcaKeywordEntry] = []

        import file_output as _fo
        self._scheduler = get_shared_scheduler(
            inp_writer=lambda p, txt: _fo.export_inp(p, txt, overwrite=False)
        )

        self._build_ui()
        self._target_changed()
        self._wheel_guard = _WheelGuard(self)
        for _cls in (QComboBox, QSpinBox, QDoubleSpinBox):
            for _w in self.findChildren(_cls):
                _w.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
                _w.installEventFilter(self._wheel_guard)
        self._connect_signals()
        self._scheduler.add_listener(self._refresh_parallel_queue_table)
        self._prefill_frozen_constraints()
        self._initial_sync()
        self._user_modified_any = False
        self._validate_charge_mult()
        self._validate_basis_covers()
        self._update_mol_badge()
        self._update_mem_hint()
        self._refresh_parallel_queue_table()
        if initial_tab and initial_tab in self._tab_order:
            self._tabs.set_current(initial_tab, emit=True)
        attach_retranslator(self)
        self._fit_form_labels()

    def _fit_form_labels(self):
        from display.ui_kit import align_field_labels

        for i in range(self._stack.count()):
            page = self._stack.widget(i)
            labels = [lb for lb in page.findChildren(QLabel) if lb.property("formCaption")]
            align_field_labels(labels,floor=_FGRID_W,limit=180)

    def _set_iteration_hint(self):
        self.geom_maxiter_spin.setToolTip(
            tr("默认最大优化步数为 {n} 步（取 3 倍原子数与 50 的较大值）；等于默认步数时不在输入文件中写出。",
               n=self._default_geom_maxiter)
        )

    def on_language_changed(self):
        self._help_button.setAccessibleName(tr("使用帮助"))
        self._fit_form_labels()
        if getattr(self,"_preview_checked",False):
            self._refresh_version_marks()
        self.method_options.refresh()
        if self.method_combo.panel is not None and self.method_combo.panel.isVisible():
            self.method_combo.panel.refresh()
        # Only refresh presentation. Do not regenerate a manually edited input.
        self._set_iteration_hint()
        self._show_method_version()
        self._rerank_basis()
        self._validate_basis_covers()
        if self.uses_ssh:
            self._target_available()
            if hasattr(self,"_ssh_batch_note"):
                self._ssh_batch_note.setText(self.target_note.text())
        self._update_mol_badge()
        self._update_mem_hint()
        self._update_geom_preview(self.collect_settings())
        self._rebuild_job_selector()
        self._refresh_parallel_queue_table()
        for name, button in self._quick_solv_btns.items():
            label = option_text(SOLVENT_INFO.get(name, (name,))[0])
            button.setText(label)
            button.setToolTip(label if label == name else f"{label} ({name})")
        self._refresh_solvent_card_meta()
        if not hasattr(self,"kw_table"):
            return
        entry = self._selected_help_entry()
        self._refresh_help_table()
        if entry:
            for index, item in enumerate(self._filtered_help_entries):
                if item.keyword == entry.keyword:
                    self.kw_table.selectRow(index)
                    break

    def apply_calc_preset(self, preset_key: str) -> str | None:
        """按未计算性质/光谱一键预选对应计算任务、波函数性质开关或输入块，并切换至对应配置标签页。"""
        key = (preset_key or "").strip()
        if not key:
            return None

        def _set_task(tkey: str) -> None:
            ti = self.task_combo.findData(tkey)
            if ti >= 0 and (self.task_combo.model().item(ti) is None or self.task_combo.model().item(ti).isEnabled()):
                self.task_combo.setCurrentIndex(ti)

        def _add_kw(tok: str) -> None:
            cur_toks = self.extra_kw_edit.text().split()
            if tok and tok not in cur_toks:
                cur_toks.append(tok)
                self.extra_kw_edit.setText(" ".join(cur_toks))

        def _add_block(block_txt: str) -> None:
            if not self.chk_adv_res.isChecked():
                self.chk_adv_res.setChecked(True)
            self._res_adv_box.setVisible(True)
            cur_blk = self.extra_blocks_edit.toPlainText().strip()
            raw_lines = [ln.rstrip() for ln in block_txt.strip().splitlines() if ln.strip()]
            if not raw_lines:
                return
            head = raw_lines[0].strip()
            body_lines = [ln.strip() for ln in raw_lines[1:-1] if ln.strip()]
            pat = re.compile(rf"(?ims)(^\s*{re.escape(head)}\b.*?)(^\s*end\b)")
            m = pat.search(cur_blk)
            if m:
                existing_body = m.group(1)
                to_add = [f"  {bl}" for bl in body_lines if bl.lower() not in existing_body.lower()]
                if to_add:
                    new_blk = (
                        cur_blk[:m.start(2)]
                        + "\n".join(to_add) + "\n"
                        + cur_blk[m.start(2):]
                    )
                    self.extra_blocks_edit.setPlainText(new_blk.strip())
            else:
                joined = f"{cur_blk}\n\n{block_txt.strip()}".strip() if cur_blk else block_txt.strip()
                self.extra_blocks_edit.setPlainText(joined)

        def _open_res_adv() -> None:
            if not self.chk_adv_res.isChecked():
                self.chk_adv_res.setChecked(True)
            self._res_adv_box.setVisible(True)

        unique_elems = list(dict.fromkeys(
            str(el).strip().capitalize()
            for el in (self.structure.get("symbols") or ["H", "C", "N"])
            if str(el).strip()
        )) or ["H", "C"]

        k_low = key.lower().replace("spec:uv-vis", "spec:uvvis").replace("spec:2d nmr", "spec:nmr2d")
        target_tab = "task"
        if k_low == "charge:nbo":
            _set_task("sp")
            _open_res_adv()
            self.chk_pop_npa.setChecked(True)
            target_tab = "resources"
        elif k_low == "bond:wiberg":
            _set_task("sp")
            _open_res_adv()
            self.chk_pop_npa.setChecked(True)
            _add_kw("NBO")
            target_tab = "resources"
        elif k_low == "charge:hirshfeld":
            _set_task("sp")
            _open_res_adv()
            self.chk_pop_hirshfeld.setChecked(True)
            target_tab = "resources"
        elif k_low == "charge:mbis":
            _set_task("sp")
            _add_kw("MBIS")
            target_tab = "resources"
        elif k_low in ("charge:mulliken", "charge:loewdin"):
            _set_task("sp")
            pli = self.print_level_combo.findData("NormalPrint")
            if pli >= 0:
                self.print_level_combo.setCurrentIndex(pli)
            target_tab = "resources"
        elif k_low == "bond:mayer":
            _set_task("sp")
            _open_res_adv()
            self.chk_pop_mayer.setChecked(True)
            target_tab = "resources"
        elif k_low == "bond:loewdin":
            _set_task("sp")
            _add_block("%output\n  Print[P_BondOrder_L] 1\n  Print[P_Loewdin] 1\nend")
            target_tab = "resources"
        elif k_low == "em:pol":
            _set_task("sp")
            _add_block("%elprop\n  Polar 1\nend")
            target_tab = "resources"
        elif k_low == "em:mag":
            _set_task("sp")
            _add_block("%eprnmr\n  Magnetizability true\nend")
            target_tab = "resources"
        elif k_low == "spec:nmr":
            _set_task("nmr")
            target_tab = "task"
        elif k_low == "em:epr":
            _set_task("sp")
            nuc_lines = "\n".join(f"  Nuclei = all {el} {{ aiso, adip }}" for el in unique_elems)
            _add_block(f"%eprnmr\n  gtensor 1\n{nuc_lines}\nend")
            target_tab = "resources"
        elif k_low == "spec:ir":
            _set_task("freq")
            target_tab = "task"
        elif k_low == "spec:raman":
            _set_task("numfreq")
            _add_block("%elprop\n  Polar 1\nend")
            target_tab = "task"
        elif k_low in ("spec:uvvis", "spec:ecd"):
            _set_task("tddft")
            self.nroots_spin.setValue(max(20, int(self.nroots_spin.value())))
            target_tab = "task"
        elif k_low == "spec:xas":
            _set_task("tddft")
            self.nroots_spin.setValue(max(20, int(self.nroots_spin.value())))
            _add_block("%tddft\n  OrbWin[0] = 0,0,-1,-1\n  DoQuad true\nend")
            target_tab = "resources"
        elif k_low == "spec:xps":
            _set_task("sp")
            pli = self.print_level_combo.findData("NormalPrint")
            if pli >= 0:
                self.print_level_combo.setCurrentIndex(pli)
            _add_block("%output\n  Print[P_OrbEn] 2\nend")
            target_tab = "resources"
        elif k_low == "spec:uvvis_soc":
            _set_task("tddft")
            self.nroots_spin.setValue(max(20, int(self.nroots_spin.value())))
            _add_block("%tddft\n  DoSOC true\nend")
            target_tab = "task"
        elif k_low == "spec:vcd":
            _set_task("freq")
            _add_block("%freq\n  DoVCD true\nend")
            target_tab = "task"
        elif k_low == "spec:nmr2d":
            from .nmr_options import request
            _set_task("nmr")
            _add_block(request(unique_elems, (), 5.))
            target_tab = "task"
        elif k_low in ("spec:fluorescence", "spec:phosphorescence", "spec:esd_abs"):
            from .esd_options import BLOCK
            task = {"spec:fluorescence":"FLUOR", "spec:phosphorescence":"PHOSP",
                    "spec:esd_abs":"ABS"}[k_low]
            _set_task("tddft")
            self.chk_adv_task.setChecked(True)
            self._task_adv_panel.setVisible(True)
            self.nroots_spin.setValue(max(20 if task=="PHOSP" else 5, self.nroots_spin.value()))
            self.tddft_iroot_spin.setValue(1)
            self.tddft_triplets_check.setChecked(task=="PHOSP")
            self.extra_kw_edit.setText(re.sub(r"(?i)\bESD\((?:FLUOR|PHOSP|ABS)\)", "",
                                               self.extra_kw_edit.text()).strip())
            _add_kw(f"ESD({task})")
            _open_res_adv()
            raw = BLOCK.sub("", self.extra_blocks_edit.toPlainText()).strip()
            self.extra_blocks_edit.setPlainText(raw)
            if task == "PHOSP":
                self.tda_check.setChecked(False)
                _add_block('%esd\n  GSHessian "gs.hess"\n  TSHessian "ts.hess"\n  # DELE (cm^-1)\nend')
            else:
                _add_block('%esd\n  GSHessian "gs.hess"\n  HessFlag VG\nend')
            self.esd_options.sync()
            target_tab = "resources"

        self._sync_active_job()
        self._refresh_summary()
        if target_tab in self._tab_order:
            self._tabs.set_current(target_tab, emit=True)
        self._user_modified_any = True
        return target_tab

    # ------------------------------------------------------------ 主体布局

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---- 1. 顶部快捷方案与分子摘要栏 ----
        top_bar = QFrame(self)
        top_bar.setObjectName("jobTopBar")
        top_bar.setFixedHeight(50)
        top_bar.setStyleSheet(
            f"QFrame#jobTopBar {{ background: {T.SURFACE}; border: none;"
            f" border-bottom: 1px solid {T.LINE}; }}"
        )
        tb = QHBoxLayout(top_bar)
        tb.setContentsMargins(16, 0, 16, 0)
        tb.setSpacing(8)

        lbl_pre = QLabel(tr("快捷方案"), top_bar)
        lbl_pre.setFont(make_font(T.FONT_LABEL, 600))
        lbl_pre.setStyleSheet(f"color: {T.TEXT_2}; background: transparent;")
        tb.addWidget(lbl_pre)

        self.preset_combo = QComboBox(top_bar)
        self.preset_combo.setFixedHeight(30)
        self.preset_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.preset_combo.setMinimumWidth(145)
        self.preset_combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        tb.addWidget(self.preset_combo)

        self.btn_save_tpl = SecondaryButton(tr("存为模板"), top_bar)
        self.btn_save_tpl.setFixedHeight(28)
        self.btn_save_tpl.setToolTip(tr("将当前配置或手动编辑的输入文件保存为个人模板，下次一键复用"))
        self.btn_save_tpl.clicked.connect(self._save_current_as_template)
        tb.addWidget(self.btn_save_tpl)

        self.btn_tpl_menu = GhostButton(tr("模板管理"), top_bar)
        self.btn_tpl_menu.setFixedHeight(28)
        self.btn_tpl_menu.setToolTip(tr("从已有 .inp 导入为模板，或删除已保存的个人模板"))
        self.btn_tpl_menu.clicked.connect(self._show_template_menu)
        tb.addWidget(self.btn_tpl_menu)

        btn_reset = GhostButton(tr("恢复默认"), top_bar)
        btn_reset.setFixedHeight(28)
        btn_reset.clicked.connect(self._reset_defaults)
        tb.addWidget(btn_reset)

        self._reload_preset_combo()

        tb.addStretch(1)

        self._mol_formula = QLabel("", top_bar)
        self._mol_formula.setTextFormat(Qt.PlainText)
        self._mol_formula.setFont(make_font(T.FONT_BODY, 600))
        self._mol_formula.setStyleSheet(f"color:{T.TEXT}; background:transparent;")
        tb.addWidget(self._mol_formula)
        divider = QFrame(top_bar)
        divider.setFixedSize(1, 15)
        divider.setStyleSheet(f"background:{T.LINE_STRONG};")
        tb.addWidget(divider)
        self._mol_badge = QLabel("", top_bar)
        self._mol_badge.setFont(make_font(T.FONT_CAPTION))
        self._mol_badge.setStyleSheet(f"background:transparent; color:{T.TEXT_2};")
        tb.addWidget(self._mol_badge)
        root.addWidget(top_bar)

        # ---- 2. 左右分栏主工作区（左：5 步标签配置 | 右：实时 .inp 预览） ----
        from .preview_splitter import PreviewSplitter
        splitter = self._preview_splitter = PreviewSplitter(self)

        left_pane = QWidget(splitter)
        left_pane.setObjectName("jsLeftPane")
        left_pane.setMinimumWidth(520)
        left_lay = QVBoxLayout(left_pane)
        left_lay.setContentsMargins(16, 11, 5, 9)
        left_lay.setSpacing(7)

        from display.ui_kit import draw_line_icon
        self._tabs = SegmentedControl(
            [
                ("task", tr("任务")),
                ("method", tr("方法与基组")),
                ("solvent", tr("溶剂化")),
                ("resources", tr("资源与附加")),
                ("chain", tr("任务队列")),
                ("help", "", draw_line_icon("help", 17, T.TEXT_2)),
            ],
            left_pane,
            compact=True,
        )
        self._tabs.set_current("task", emit=False)
        self._tabs.currentChanged.connect(self._on_tab_changed)
        tabs_row = QHBoxLayout()
        tabs_row.setSpacing(6)
        tabs_row.addWidget(self._tabs, 1)
        # Keep "help" addressable for keyboard navigation and lazy loading,
        # while displaying it separately from the calculation controls.
        self._help_button = self._tabs.take_button("help", left_pane)
        self._help_button.setToolTip(tr("使用帮助"))
        self._help_button.setAccessibleName(tr("使用帮助"))
        self._help_button.setFixedSize(32, 28)
        tabs_row.addWidget(self._help_button)
        left_lay.addLayout(tabs_row)

        self._stack = QStackedWidget(left_pane)
        self._tab_order = ("task", "method", "solvent", "resources", "chain", "help")
        self._stack.addWidget(self._wrap_scroll(self._build_tab_task()))
        self._stack.addWidget(self._wrap_scroll(self._build_tab_method()))
        self._stack.addWidget(self._wrap_scroll(self._build_tab_solvent()))
        self._stack.addWidget(self._wrap_scroll(self._build_tab_resources()))
        self._stack.addWidget(self._wrap_scroll(self._build_tab_chain()))
        self._stack.addWidget(QWidget())
        left_lay.addWidget(self._stack, 1)

        right_pane = self._build_preview_pane(splitter)
        splitter.addWidget(left_pane)
        splitter.addWidget(right_pane)
        handle = splitter.handle(1)
        self._btn_to_form = handle.to_form
        self._btn_resync = handle.to_preview
        splitter.setSizes([608, 448])
        splitter.setStretchFactor(0, 57)
        splitter.setStretchFactor(1, 43)
        root.addWidget(splitter, 1)

        # ---- 3. 底部状态与动作栏 ----
        footer = QFrame(self)
        footer.setObjectName("jobFooter")
        footer.setFixedHeight(54)
        footer.setStyleSheet(
            f"QFrame#jobFooter {{ background: {T.SURFACE}; border: none;"
            f" border-top: 1px solid {T.LINE}; }}"
        )
        fb = QHBoxLayout(footer)
        fb.setContentsMargins(16, 0, 16, 0)
        fb.setSpacing(8)

        self.err_label = QLabel("", footer)
        self.err_label.setFont(make_font(T.FONT_CAPTION, 500))
        self.err_label.setStyleSheet(f"color: {T.DANGER}; background: transparent;")
        self.err_label.setWordWrap(True)
        fb.addWidget(self.err_label, 1)

        self.btn_cancel = GhostButton(tr("关闭"), footer)
        self.btn_cancel.clicked.connect(self.reject)
        fb.addWidget(self.btn_cancel)

        self.btn_generate = PrimaryButton(tr("生成 .inp"), footer)
        self.btn_generate.setAutoDefault(False)
        self.btn_generate.clicked.connect(lambda: self._on_generate(run=False))
        fb.addWidget(self.btn_generate)

        self.btn_run = None
        if self._run_requested is not None:
            self.btn_run = SecondaryButton(tr("保存并运行 ORCA"), footer)
            self.btn_run.setObjectName("runOrcaButton")
            self.btn_run.setAutoDefault(False)
            self.btn_run.setFont(make_font(T.FONT_BODY, 600))
            self.btn_run.setStyleSheet(
                f"QPushButton#runOrcaButton {{ background: {T.SUCCESS}; color: {T.SURFACE};"
                f" border: 1px solid {T.SUCCESS}; border-radius: {T.RADIUS_CONTROL}px;"
                f" padding: 0 14px; font-weight: 600; }}"
                f"QPushButton#runOrcaButton:hover {{ background: {T.SUCCESS_HOVER};"
                f" border-color: {T.SUCCESS_HOVER}; }}"
                f"QPushButton#runOrcaButton:pressed {{ background: {T.SUCCESS_PRESSED};"
                f" border-color: {T.SUCCESS_PRESSED}; }}"
                f"QPushButton#runOrcaButton:disabled {{ background: {T.HOVER};"
                f" color: {T.TEXT_3}; border-color: {T.LINE}; }}"
            )
            self.btn_run.setToolTip(tr("保存输入文件并立即启动实时作业监控"))
            self.btn_run.clicked.connect(lambda: self._on_generate(run=True))
            fb.addWidget(self.btn_run)

        root.addWidget(footer)

    @staticmethod
    def _make_adv_checkbox(parent: QWidget) -> QCheckBox:
        """创建低调简洁的 4 字「高级设置」复选框（始终固定在常规设置正下方，不喧宾夺主）。"""
        chk = QCheckBox(tr("高级设置"), parent)
        chk.setObjectName("advToggleCheck")
        chk.setChecked(False)
        chk.setCursor(Qt.CursorShape.PointingHandCursor)
        chk.setFont(make_font(T.FONT_CAPTION, 500))
        chk.setStyleSheet(
            f"QCheckBox#advToggleCheck {{ color: {T.TEXT_3}; background: transparent; spacing: 6px; padding: 2px 0; }}"
            f"QCheckBox#advToggleCheck:hover {{ color: {T.TEXT_2}; }}"
            f"QCheckBox#advToggleCheck:checked {{ color: {T.TEXT_2}; }}"
        )
        return chk

    @staticmethod
    def _make_adv_panel(parent: QWidget) -> QFrame:
        """创建位于「高级设置」复选框下方的独立折叠卡片，避免扩充上方常规表单。"""
        panel = QFrame(parent)
        panel.setObjectName("advPanelCard")
        panel.setStyleSheet(
            f"QFrame#advPanelCard {{ background: {T.SURFACE_SUNKEN};"
            f" border: 1px solid {T.LINE}; border-radius: 8px; }}"
        )
        panel.hide()
        return panel

    @staticmethod
    def _wrap_scroll(page: QWidget) -> QScrollArea:
        for cb in page.findChildren(QComboBox):
            cb.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            cb.setMinimumContentsLength(8)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.Shape.NoFrame)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        sc.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        sc.viewport().setObjectName("jsTrans")
        sc.setWidget(page)
        return sc

    def _on_tab_changed(self, key: str) -> None:
        if key in self._tab_order:
            index=self._tab_order.index(key)
            if key=="help" and not hasattr(self,"kw_table"):
                old=self._stack.widget(index)
                self._stack.removeWidget(old)
                old.deleteLater()
                self._stack.insertWidget(index,self._build_tab_help())
            self._stack.setCurrentIndex(index)

    # ------------------------------------------------------------ Tab 1: 任务

    def _add_frequency_controls(self,page,lay):
        # 常规条件区 B：频率计算（默认仅展示：温度 T / 压强 P / 校正因子；默认值不写入 %freq）
        self._freq_section = QWidget(page)
        self._freq_section.setObjectName("jsTrans")
        fv = QVBoxLayout(self._freq_section)
        fv.setContentsMargins(0, 0, 0, 0)
        fv.setSpacing(8)
        fv.addWidget(_hline(self._freq_section))
        fv.addWidget(_section_label(tr("振动频率"), self._freq_section))
        fform = FormGrid(self._freq_section, label_width=_FGRID_W)

        tp_wrap = QWidget(self._freq_section)
        tp_lay = QHBoxLayout(tp_wrap)
        tp_lay.setContentsMargins(0, 0, 0, 0)
        tp_lay.setSpacing(6)
        self.freq_temp_spin = QDoubleSpinBox(tp_wrap)
        self.freq_temp_spin.setFixedHeight(28)
        self.freq_temp_spin.setDecimals(2)
        self.freq_temp_spin.setRange(1.0, 5000.0)
        self.freq_temp_spin.setValue(298.15)
        self.freq_temp_spin.setSuffix(" K")
        tp_lay.addWidget(self.freq_temp_spin, 1)
        lbl_pr = QLabel(tr("压强"), tp_wrap)
        lbl_pr.setStyleSheet(f"color: {T.TEXT_2}; background: transparent;")
        tp_lay.addWidget(lbl_pr)
        self.freq_press_spin = QDoubleSpinBox(tp_wrap)
        self.freq_press_spin.setFixedHeight(28)
        self.freq_press_spin.setDecimals(2)
        self.freq_press_spin.setRange(0.01, 1000.0)
        self.freq_press_spin.setValue(1.00)
        self.freq_press_spin.setSuffix(" atm")
        tp_lay.addWidget(self.freq_press_spin, 1)
        fform.add_row(tr("温度 / 压强"), tp_wrap)

        self.freq_scale_spin = QDoubleSpinBox(self._freq_section)
        self.freq_scale_spin.setFixedHeight(28)
        self.freq_scale_spin.setDecimals(4)
        self.freq_scale_spin.setRange(0.5, 1.5)
        self.freq_scale_spin.setSingleStep(0.005)
        self.freq_scale_spin.setValue(1.0000)
        fform.add_row(tr("校正因子"), self.freq_scale_spin)
        fv.addWidget(fform)
        self._freq_section.hide()
        lay.addWidget(self._freq_section)

    def _add_excited_state_and_path_controls(self,page,lay):
        # 常规条件区 C：激发态选项
        self.nroots_row = QWidget(page)
        self.nroots_row.setObjectName("jsTrans")
        tv = QVBoxLayout(self.nroots_row)
        tv.setContentsMargins(0, 0, 0, 0)
        tv.setSpacing(8)
        tv.addWidget(_hline(self.nroots_row))
        tv.addWidget(_section_label(tr("电子激发态设置"), self.nroots_row))
        tform = FormGrid(self.nroots_row, label_width=_FGRID_W)
        self.nroots_spin = QSpinBox(self.nroots_row)
        self.nroots_spin.setFixedHeight(30)
        self.nroots_spin.setRange(1, 200)
        self.nroots_spin.setValue(10)
        tform.add_row(tr("激发态数目"), self.nroots_spin)

        self.tda_check = ToggleSwitch(tr("启用单激发截断近似"), self.nroots_row)
        self.tda_check.setChecked(False)
        tform.add_row(tr("近似方式"), self.tda_check)
        tv.addWidget(tform)
        self.nroots_row.hide()
        lay.addWidget(self.nroots_row)

        # 常规条件区 D：弹性带终点结构
        self._neb_section = QWidget(page)
        self._neb_section.setObjectName("jsTrans")
        nv = QVBoxLayout(self._neb_section)
        nv.setContentsMargins(0, 0, 0, 0)
        nv.setSpacing(8)
        nv.addWidget(_hline(self._neb_section))
        nv.addWidget(_section_label(tr("弹性带过渡态路径"), self._neb_section))
        nform = FormGrid(self._neb_section, label_width=_FGRID_W)
        neb_end_wrap = QWidget(self._neb_section)
        ne_lay = QHBoxLayout(neb_end_wrap)
        ne_lay.setContentsMargins(0, 0, 0, 0)
        ne_lay.setSpacing(6)
        self.neb_end_edit = QLineEdit(neb_end_wrap)
        self.neb_end_edit.setFixedHeight(28)
        self.neb_end_edit.setPlaceholderText(tr("产物结构文件路径，例如：product.xyz"))
        ne_lay.addWidget(self.neb_end_edit, 1)
        btn_neb_end = GhostButton(tr("浏览…"), neb_end_wrap)
        btn_neb_end.setFixedHeight(28)
        btn_neb_end.clicked.connect(self._browse_neb_end_xyz)
        ne_lay.addWidget(btn_neb_end)
        nform.add_row(tr("终点结构文件"), neb_end_wrap)
        nv.addWidget(nform)
        self._neb_section.hide()
        lay.addWidget(self._neb_section)

        # 常规条件区 E：柔性扫描坐标
        self.scan_row = QWidget(page)
        self.scan_row.setObjectName("jsTrans")
        sv = QVBoxLayout(self.scan_row)
        sv.setContentsMargins(0, 0, 0, 0)
        sv.setSpacing(8)
        sv.addWidget(_hline(self.scan_row))
        sv.addWidget(_section_label(tr("势能面扫描坐标"), self.scan_row))
        s_inner = QHBoxLayout()
        s_inner.setContentsMargins(0, 0, 0, 0)
        s_inner.setSpacing(8)
        self.scan_button = SecondaryButton(tr("定义扫描坐标…"), self.scan_row)
        self.scan_button.setFixedHeight(28)
        self.scan_button.clicked.connect(self._open_scan)
        self.scan_label = QLabel(tr("未定义"), self.scan_row)
        self.scan_label.setFont(make_font(T.FONT_CAPTION))
        self.scan_label.setStyleSheet(f"color: {T.TEXT_3}; background: transparent;")
        s_inner.addWidget(self.scan_button)
        s_inner.addWidget(self.scan_label, 1)
        sv.addLayout(s_inner)
        self.scan_row.hide()
        lay.addWidget(self.scan_row)
        from .nmr_options import NmrOptions
        self.nmr_options = NmrOptions(self, page)
        lay.addWidget(self.nmr_options)
        self.nmr_options.hide()

    def _build_tab_task(self) -> QWidget:
        page = QWidget()
        page.setObjectName("jsTrans")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(2, 2, 10, 4)
        lay.setSpacing(8)
        lay.setAlignment(Qt.AlignmentFlag.AlignTop)

        # ---- 常规设置区（ORCA 版本位于计算任务正上方；始终位于「高级设置」上方） ----
        form = FormGrid(page, label_width=_FGRID_W)
        self.orca_version_combo = QComboBox(page)
        self.orca_version_combo.setFixedHeight(32)
        for v_lbl, v_key in ORCA_VERSIONS:
            self.orca_version_combo.addItem(option_text(v_lbl), v_key)
        vi_init = max(0, self.orca_version_combo.findData(self._initial["orca_version"]))
        self.orca_version_combo.setCurrentIndex(vi_init)
        form.add_row(tr("ORCA 版本"), self.orca_version_combo)

        self.task_combo = QComboBox(page)
        self.task_combo.setFixedHeight(32)
        for label, _kw, key in TASKS:
            self.task_combo.addItem(option_text(label), key)
        form.add_row(tr("计算任务"), self.task_combo)
        lay.addWidget(form)

        # 多任务第 2+ 步：是否继承上一步最终构型
        self._inherit_geom_row = QWidget(page)
        self._inherit_geom_row.setObjectName("jsTrans")
        ig_lay = QHBoxLayout(self._inherit_geom_row)
        ig_lay.setContentsMargins(0, 2, 0, 2)
        ig_lay.setSpacing(6)
        self.inherit_geom_check = ToggleSwitch(
            tr("继承上一步最终优化构型"),
            self._inherit_geom_row,
        )
        self.inherit_geom_check.setChecked(True)
        ig_lay.addWidget(self.inherit_geom_check)
        ig_lay.addStretch(1)
        self._inherit_geom_row.hide()
        lay.addWidget(self._inherit_geom_row)

        # 过渡态提示横幅
        self._ts_hint_lbl = QLabel(
            tr("提示：过渡态优化可在下方勾选「高级设置」将「重算二阶导数」设为 5–10 步，并可通过「过渡态 + 频率」一次确认唯一虚频。"),
            page,
        )
        self._ts_hint_lbl.setWordWrap(True)
        self._ts_hint_lbl.setFont(make_font(T.FONT_CAPTION))
        self._ts_hint_lbl.setStyleSheet(
            f"background: {T.ACCENT_SOFT}; color: {T.ACCENT};"
            f" border-radius: 6px; padding: 6px 10px;"
        )
        self._ts_hint_lbl.hide()
        lay.addWidget(self._ts_hint_lbl)

        # 常规条件区 A：几何优化（主界面仅保留优化步数与几何约束；收敛判据收于高级设置）
        self._opt_section = QWidget(page)
        self._opt_section.setObjectName("jsTrans")
        ov = QVBoxLayout(self._opt_section)
        ov.setContentsMargins(0, 0, 0, 0)
        ov.setSpacing(8)
        ov.addWidget(_hline(self._opt_section))
        ov.addWidget(_section_label(tr("几何优化"), self._opt_section))

        opt_basic_form = FormGrid(self._opt_section, label_width=_FGRID_W)
        self.geom_maxiter_spin = QSpinBox(self._opt_section)
        self.geom_maxiter_spin.setFixedHeight(30)
        self.geom_maxiter_spin.setRange(1, 10000)
        self.geom_maxiter_spin.setValue(self._default_geom_maxiter)
        self.geom_maxiter_spin.setSuffix(tr(" 步"))
        self._set_iteration_hint()
        opt_basic_form.add_row(tr("优化步数"), self.geom_maxiter_spin)

        # 约束 / 固定原子行（常驻精简入口，仅用户设置约束时才写入 %geom Constraints）
        con_wrap = QWidget(self._opt_section)
        con_row = QHBoxLayout(con_wrap)
        con_row.setContentsMargins(0, 0, 0, 0)
        con_row.setSpacing(6)
        self.fix_button = SecondaryButton(tr("固定原子 / 约束…"), con_wrap)
        self.fix_button.setFixedHeight(28)
        self.fix_button.clicked.connect(self._open_constraints)
        con_row.addWidget(self.fix_button)

        self._btn_import_freeze = GhostButton(tr("从原子群导入"), con_wrap)
        self._btn_import_freeze.setFixedHeight(28)
        self._btn_import_freeze.setToolTip(tr("将「几何约束」类原子群自动导入为固定原子约束"))
        self._btn_import_freeze.clicked.connect(self._import_constraints_from_groups)
        has_geom_groups = any(
            g.get("atoms") for g in self._atom_groups.values()
        )
        self._btn_import_freeze.setVisible(has_geom_groups)
        con_row.addWidget(self._btn_import_freeze)

        self.constraints_label = QLabel(tr("未设置"), con_wrap)
        self.constraints_label.setFont(make_font(T.FONT_CAPTION))
        self.constraints_label.setStyleSheet(f"color: {T.TEXT_3}; background: transparent;")
        con_row.addWidget(self.constraints_label, 1)
        opt_basic_form.add_row(tr("几何约束"), con_wrap)
        ov.addWidget(opt_basic_form)
        lay.addWidget(self._opt_section)

        self._add_frequency_controls(page,lay)
        self._add_excited_state_and_path_controls(page,lay)

        # ---- 固定于常规设置正下方的低调 4 字「高级设置」复选框 ----
        lay.addWidget(_hline(page))
        self.chk_adv_task = self._make_adv_checkbox(page)
        lay.addWidget(self.chk_adv_task)

        # ---- 独立高级设置面板（展开后单独列在复选框正下方，不扩充上方常规区） ----
        self._task_adv_panel = self._make_adv_panel(page)
        tap = QVBoxLayout(self._task_adv_panel)
        tap.setContentsMargins(10, 10, 10, 10)
        tap.setSpacing(8)

        # 通用任务高级项：作业标题 + 坐标格式 + 对称性 / 点群（原「收敛与对称」合并至此）
        tap.addWidget(_section_label(tr("标题、坐标与对称性"), self._task_adv_panel))
        meta_form = FormGrid(self._task_adv_panel, label_width=_FGRID_W)
        self.title_edit = QLineEdit(self._task_adv_panel)
        self.title_edit.setFixedHeight(28)
        self.title_edit.setPlaceholderText(tr("可选，作为首行 # 注释写入输入文件"))
        meta_form.add_row(tr("作业标题"), self.title_edit)

        self.rb_none = QRadioButton(tr("笛卡尔坐标"), self._task_adv_panel)
        self.rb_int = QRadioButton(tr("内坐标"), self._task_adv_panel)
        self.rb_none.setChecked(True)
        self.rb_none.hide()
        self.rb_int.hide()
        self._seg_coord = SegmentedControl(
            [("xyz", tr("笛卡尔坐标")), ("int", tr("内坐标"))],
            self._task_adv_panel,
            compact=True,
        )
        self._seg_coord.set_current("xyz", emit=False)
        self._seg_coord.currentChanged.connect(self._on_seg_coord)
        meta_form.add_row(tr("坐标格式"), self._seg_coord)

        self.symmetry_combo = QComboBox(self._task_adv_panel)
        self.symmetry_combo.setFixedHeight(28)
        for label, key in SYMMETRY:
            self.symmetry_combo.addItem(option_text(label), key)
        meta_form.add_row(tr("对称性 / 点群"), self.symmetry_combo)
        tap.addWidget(meta_form)

        # 任务专属高级子区 1：几何优化收敛判据与高级控制
        self._geom_adv_box = QWidget(self._task_adv_panel)
        self._geom_adv_box.setObjectName("jsTrans")
        gav = QVBoxLayout(self._geom_adv_box)
        gav.setContentsMargins(0, 2, 0, 0)
        gav.setSpacing(8)
        gav.addWidget(_hline(self._geom_adv_box))
        gav.addWidget(_section_label(tr("几何优化收敛判据与高级选项"), self._geom_adv_box))

        # 收敛等级 + 5 项分类别逐项实际数值编辑卡
        conv_top = FormGrid(self._geom_adv_box, label_width=_FGRID_W)
        conv_hdr_wrap = QWidget(self._geom_adv_box)
        conv_hdr_row = QHBoxLayout(conv_hdr_wrap)
        conv_hdr_row.setContentsMargins(0, 0, 0, 0)
        conv_hdr_row.setSpacing(6)
        self.opt_combo = QComboBox(conv_hdr_wrap)
        self.opt_combo.setFixedHeight(28)
        for label, key in (
            (tr("标准收敛"), "none"),
            (tr("宽松收敛"), "LooseOpt"),
            (tr("严格收敛"), "TightOpt"),
            (tr("极严收敛"), "VeryTightOpt"),
            (tr("自定义判据"), "custom"),
        ):
            self.opt_combo.addItem(option_text(label), key)
        conv_hdr_row.addWidget(self.opt_combo, 1)
        self._btn_reset_opt_tols = GhostButton(tr("重置判据"), conv_hdr_wrap)
        self._btn_reset_opt_tols.setFixedHeight(26)
        self._btn_reset_opt_tols.setToolTip(tr("将下方 5 项收敛阈值恢复为当前收敛等级的标准数值"))
        self._btn_reset_opt_tols.clicked.connect(self._reset_opt_tolerances_to_preset)
        conv_hdr_row.addWidget(self._btn_reset_opt_tols)
        conv_top.add_row(tr("收敛等级"), conv_hdr_wrap)
        gav.addWidget(conv_top)

        self.opt_custom_frame = QFrame(self._geom_adv_box)
        self.opt_custom_frame.setStyleSheet(
            f"QFrame {{ background: {T.SURFACE}; border: 1px solid {T.LINE}; border-radius: 8px; }}"
        )
        og = QGridLayout(self.opt_custom_frame)
        og.setContentsMargins(10, 8, 10, 8)
        og.setHorizontalSpacing(10)
        og.setVerticalSpacing(6)
        norm_tols = OPT_PRESET_THRESHOLDS["none"]
        self.opt_energy = _ActualFloatEdit(norm_tols["energy"], self.opt_custom_frame)
        self.opt_maxgrad = _ActualFloatEdit(norm_tols["maxgrad"], self.opt_custom_frame)
        self.opt_rmsgrad = _ActualFloatEdit(norm_tols["rmsgrad"], self.opt_custom_frame)
        self.opt_maxstep = _ActualFloatEdit(norm_tols["maxstep"], self.opt_custom_frame)
        self.opt_rmsstep = _ActualFloatEdit(norm_tols["rmsstep"], self.opt_custom_frame)
        self._opt_tol_widgets: dict[str, _ActualFloatEdit] = {
            "energy": self.opt_energy,
            "maxgrad": self.opt_maxgrad,
            "rmsgrad": self.opt_rmsgrad,
            "maxstep": self.opt_maxstep,
            "rmsstep": self.opt_rmsstep,
        }
        tol_specs = (
            ("energy", tr("能量变化"), tr("单位 Eh，标准默认 5e-6；仅修改项写入输入文件")),
            ("maxgrad", tr("最大梯度"), tr("单位 Eh/Bohr，标准默认 3e-4；仅修改项写入输入文件")),
            ("rmsgrad", tr("均方根梯度"), tr("单位 Eh/Bohr，标准默认 1e-4；仅修改项写入输入文件")),
            ("maxstep", tr("最大位移"), tr("单位 Bohr，标准默认 0.004；仅修改项写入输入文件")),
            ("rmsstep", tr("均方根位移"), tr("单位 Bohr，标准默认 0.002；仅修改项写入输入文件")),
        )
        for i, (_k, lab, tip) in enumerate(tol_specs):
            w = self._opt_tol_widgets[_k]
            w.setToolTip(tip)
            lbl = QLabel(lab, self.opt_custom_frame)
            lbl.setFont(make_font(T.FONT_CAPTION))
            lbl.setToolTip(tip)
            lbl.setStyleSheet(f"color: {T.TEXT_2}; border: none; background: transparent;")
            og.addWidget(lbl, i // 2, (i % 2) * 2)
            og.addWidget(w, i // 2, (i % 2) * 2 + 1)
        og.setColumnStretch(1, 1)
        og.setColumnStretch(3, 1)
        gav.addWidget(self.opt_custom_frame)

        opt_form = FormGrid(self._geom_adv_box, label_width=_FGRID_W)

        self.recalc_hess_spin = QSpinBox(self._geom_adv_box)
        self.recalc_hess_spin.setFixedHeight(28)
        self.recalc_hess_spin.setRange(0, 1000)
        self.recalc_hess_spin.setValue(0)
        self.recalc_hess_spin.setSpecialValueText(tr("不重算"))
        self.recalc_hess_spin.setSuffix(tr(" 步"))
        self.recalc_hess_spin.setToolTip(tr("每隔指定步数重算一次精确二阶导数（过渡态优化常用 5–10 步）"))
        opt_form.add_row(tr("重算二阶导数"), self.recalc_hess_spin)

        step_num_wrap = QWidget(self._geom_adv_box)
        sn_row = QHBoxLayout(step_num_wrap)
        sn_row.setContentsMargins(0, 0, 0, 0)
        sn_row.setSpacing(6)
        self.geom_maxstep_spin = QDoubleSpinBox(step_num_wrap)
        self.geom_maxstep_spin.setFixedHeight(28)
        self.geom_maxstep_spin.setDecimals(2)
        self.geom_maxstep_spin.setRange(0.0, 2.0)
        self.geom_maxstep_spin.setSingleStep(0.05)
        self.geom_maxstep_spin.setValue(0.0)
        self.geom_maxstep_spin.setSpecialValueText(tr("默认步长"))
        self.geom_maxstep_spin.setSuffix(" Bohr")
        self.geom_maxstep_spin.setToolTip(tr("内坐标最大单步步长（默认 0.30 Bohr，难收敛可减小至 0.10–0.20）"))
        sn_row.addWidget(self.geom_maxstep_spin, 1)

        lbl_tr = QLabel(tr("信任半径"), step_num_wrap)
        lbl_tr.setStyleSheet(f"color: {T.TEXT_2}; background: transparent;")
        sn_row.addWidget(lbl_tr)
        self.geom_trust_spin = QDoubleSpinBox(step_num_wrap)
        self.geom_trust_spin.setFixedHeight(28)
        self.geom_trust_spin.setDecimals(2)
        self.geom_trust_spin.setRange(-2.0, 2.0)
        self.geom_trust_spin.setSingleStep(0.05)
        self.geom_trust_spin.setValue(0.0)
        self.geom_trust_spin.setToolTip(tr("信任半径（0 为自动更新，负值如 -0.15 表示固定信任半径）"))
        sn_row.addWidget(self.geom_trust_spin, 1)
        opt_form.add_row(tr("步长与信任半径"), step_num_wrap)

        self.geom_step_combo = QComboBox(self._geom_adv_box)
        self.geom_step_combo.setFixedHeight(28)
        for lbl_s, key_s in GEOM_STEP_ALGOS:
            self.geom_step_combo.addItem(option_text(lbl_s), key_s)
        opt_form.add_row(tr("优化步长算法"), self.geom_step_combo)

        self.geom_update_combo = QComboBox(self._geom_adv_box)
        self.geom_update_combo.setFixedHeight(28)
        for lbl_u, key_u in GEOM_UPDATERS:
            self.geom_update_combo.addItem(option_text(lbl_u), key_u)
        opt_form.add_row(tr("二阶导数更新"), self.geom_update_combo)

        self.geom_coordsys_combo = QComboBox(self._geom_adv_box)
        self.geom_coordsys_combo.setFixedHeight(28)
        for lbl_c, key_c in GEOM_COORDSYS:
            self.geom_coordsys_combo.addItem(option_text(lbl_c), key_c)
        opt_form.add_row(tr("优化坐标系"), self.geom_coordsys_combo)

        self.geom_inhess_combo = QComboBox(self._geom_adv_box)
        self.geom_inhess_combo.setFixedHeight(28)
        for lbl_h, key_h in GEOM_INHESS_OPTIONS:
            self.geom_inhess_combo.addItem(option_text(lbl_h), key_h)
        opt_form.add_row(tr("初始二阶导数"), self.geom_inhess_combo)

        self._inhess_file_row = QWidget(self._geom_adv_box)
        ih_lay = QHBoxLayout(self._inhess_file_row)
        ih_lay.setContentsMargins(0, 0, 0, 0)
        ih_lay.setSpacing(6)
        self.geom_inhess_name_edit = QLineEdit(self._inhess_file_row)
        self.geom_inhess_name_edit.setFixedHeight(28)
        self.geom_inhess_name_edit.setPlaceholderText(tr("例如：prev.hess"))
        ih_lay.addWidget(self.geom_inhess_name_edit, 1)
        btn_hess = GhostButton(tr("浏览…"), self._inhess_file_row)
        btn_hess.setFixedHeight(28)
        btn_hess.clicked.connect(self._browse_hess_file)
        ih_lay.addWidget(btn_hess)
        self._inhess_file_row.hide()
        opt_form.add_row(tr("外部二阶导数文件"), self._inhess_file_row)

        h_flags_wrap = QWidget(self._geom_adv_box)
        hf_lay = QGridLayout(h_flags_wrap)
        hf_lay.setContentsMargins(0, 0, 0, 0)
        hf_lay.setHorizontalSpacing(10)
        hf_lay.setVerticalSpacing(4)
        self.geom_numhess_check = ToggleSwitch(tr("数值二阶导数"), h_flags_wrap)
        self.opt_h_check = ToggleSwitch(tr("仅优化氢原子"), h_flags_wrap)
        self.freeze_h_check = ToggleSwitch(tr("冻结氢原子"), h_flags_wrap)
        hf_lay.addWidget(self.geom_numhess_check, 0, 0, 1, 2)
        hf_lay.addWidget(self.opt_h_check, 1, 0)
        hf_lay.addWidget(self.freeze_h_check, 1, 1)
        opt_form.add_row(tr("优化开关"), h_flags_wrap)
        gav.addWidget(opt_form)

        # 过渡态专有选项
        self._ts_extra_box = QWidget(self._geom_adv_box)
        ts_lay = QVBoxLayout(self._ts_extra_box)
        ts_lay.setContentsMargins(0, 0, 0, 0)
        ts_lay.setSpacing(6)
        ts_form = FormGrid(self._ts_extra_box, label_width=_FGRID_W)
        self.hybrid_hess_edit = QLineEdit(self._ts_extra_box)
        self.hybrid_hess_edit.setFixedHeight(28)
        self.hybrid_hess_edit.setPlaceholderText(tr("从 0 起算的原子序号，空格分隔，例如：0 1 5 6"))
        ts_form.add_row(tr("局部精确二阶导数"), self.hybrid_hess_edit)
        self.ts_mode_edit = QLineEdit(self._ts_extra_box)
        self.ts_mode_edit.setFixedHeight(28)
        self.ts_mode_edit.setPlaceholderText(tr("例如：{M 0} 或 {B 0 1}"))
        ts_form.add_row(tr("过渡态追踪模式"), self.ts_mode_edit)
        ts_lay.addWidget(ts_form)
        self._ts_extra_box.hide()
        gav.addWidget(self._ts_extra_box)

        self._geom_adv_box.hide()
        tap.addWidget(self._geom_adv_box)

        # 任务专属高级子区 2：频率与热化学高级选项
        self._freq_adv_box = QWidget(self._task_adv_panel)
        self._freq_adv_box.setObjectName("jsTrans")
        fav = QVBoxLayout(self._freq_adv_box)
        fav.setContentsMargins(0, 2, 0, 0)
        fav.setSpacing(8)
        fav.addWidget(_hline(self._freq_adv_box))
        fav.addWidget(_section_label(tr("频率与热化学高级选项"), self._freq_adv_box))
        fform_adv = FormGrid(self._freq_adv_box, label_width=_FGRID_W)

        self.freq_cutoff_spin = QDoubleSpinBox(self._freq_adv_box)
        self.freq_cutoff_spin.setFixedHeight(28)
        self.freq_cutoff_spin.setDecimals(1)
        self.freq_cutoff_spin.setRange(0.0, 500.0)
        self.freq_cutoff_spin.setValue(0.0)
        self.freq_cutoff_spin.setSpecialValueText(tr("默认"))
        self.freq_cutoff_spin.setSuffix(" cm⁻¹")
        fform_adv.add_row(tr("低频截断"), self.freq_cutoff_spin)

        self.freq_qrrho_combo = QComboBox(self._freq_adv_box)
        self.freq_qrrho_combo.setFixedHeight(28)
        self.freq_qrrho_combo.addItem(tr("默认热化学模型"), "")
        self.freq_qrrho_combo.addItem(tr("准刚性转子谐振子"), "true")
        self.freq_qrrho_combo.addItem(tr("标准刚性转子谐振子"), "false")
        fform_adv.add_row(tr("热化学模型"), self.freq_qrrho_combo)

        self.mass2016_check = ToggleSwitch(tr("使用 2016 同位素精确质量"), self._freq_adv_box)
        fform_adv.add_row(tr("原子质量"), self.mass2016_check)
        fav.addWidget(fform_adv)
        self._freq_adv_box.hide()
        tap.addWidget(self._freq_adv_box)

        # 任务专属高级子区 3：激发态高级选项
        self._td_adv_box = QWidget(self._task_adv_panel)
        self._td_adv_box.setObjectName("jsTrans")
        td_adv_lay = QVBoxLayout(self._td_adv_box)
        td_adv_lay.setContentsMargins(0, 2, 0, 0)
        td_adv_lay.setSpacing(6)
        td_adv_lay.addWidget(_hline(self._td_adv_box))
        td_adv_lay.addWidget(_section_label(tr("激发态高级选项"), self._td_adv_box))
        tform_adv = FormGrid(self._td_adv_box, label_width=_FGRID_W)
        td_num_wrap = QWidget(self._td_adv_box)
        tdn = QHBoxLayout(td_num_wrap)
        tdn.setContentsMargins(0, 0, 0, 0)
        tdn.setSpacing(6)
        self.tddft_iroot_spin = QSpinBox(td_num_wrap)
        self.tddft_iroot_spin.setFixedHeight(28)
        self.tddft_iroot_spin.setRange(0, 200)
        self.tddft_iroot_spin.setValue(0)
        self.tddft_iroot_spin.setSpecialValueText(tr("不指定"))
        tdn.addWidget(self.tddft_iroot_spin, 1)
        lbl_md = QLabel(tr("子空间倍数"), td_num_wrap)
        lbl_md.setStyleSheet(f"color: {T.TEXT_2}; background: transparent;")
        tdn.addWidget(lbl_md)
        self.tddft_maxdim_spin = QSpinBox(td_num_wrap)
        self.tddft_maxdim_spin.setFixedHeight(28)
        self.tddft_maxdim_spin.setRange(0, 50)
        self.tddft_maxdim_spin.setValue(0)
        self.tddft_maxdim_spin.setSpecialValueText(tr("默认"))
        tdn.addWidget(self.tddft_maxdim_spin, 1)
        tform_adv.add_row(tr("追踪目标激发态"), td_num_wrap)

        td_fl_wrap = QWidget(self._td_adv_box)
        tdf = QGridLayout(td_fl_wrap)
        tdf.setContentsMargins(0, 0, 0, 0)
        tdf.setHorizontalSpacing(10)
        tdf.setVerticalSpacing(4)
        self.tddft_triplets_check = ToggleSwitch(tr("同时计算三重态"), td_fl_wrap)
        self.tddft_donto_check = ToggleSwitch(tr("输出自然跃迁轨道"), td_fl_wrap)
        tdf.addWidget(self.tddft_triplets_check, 0, 0)
        tdf.addWidget(self.tddft_donto_check, 1, 0)
        tform_adv.add_row(tr("激发态选项"), td_fl_wrap)
        td_adv_lay.addWidget(tform_adv)
        self._td_adv_box.hide()
        tap.addWidget(self._td_adv_box)

        # 任务专属高级子区 4：内禀反应坐标选项
        self._irc_section = QWidget(self._task_adv_panel)
        self._irc_section.setObjectName("jsTrans")
        iv = QVBoxLayout(self._irc_section)
        iv.setContentsMargins(0, 2, 0, 0)
        iv.setSpacing(8)
        iv.addWidget(_hline(self._irc_section))
        iv.addWidget(_section_label(tr("内禀反应坐标高级选项"), self._irc_section))
        iform = FormGrid(self._irc_section, label_width=_FGRID_W)
        self.irc_maxiter_spin = QSpinBox(self._irc_section)
        self.irc_maxiter_spin.setFixedHeight(28)
        self.irc_maxiter_spin.setRange(0, 500)
        self.irc_maxiter_spin.setValue(0)
        self.irc_maxiter_spin.setSpecialValueText(tr("默认步数"))
        self.irc_maxiter_spin.setSuffix(tr(" 步"))
        iform.add_row(tr("每侧最大步数"), self.irc_maxiter_spin)
        self.irc_dir_combo = QComboBox(self._irc_section)
        self.irc_dir_combo.setFixedHeight(28)
        for lbl_d, key_d in IRC_DIRECTIONS:
            self.irc_dir_combo.addItem(option_text(lbl_d), key_d)
        iform.add_row(tr("追踪方向"), self.irc_dir_combo)
        self.irc_hess_combo = QComboBox(self._irc_section)
        self.irc_hess_combo.setFixedHeight(28)
        for lbl_ih, key_ih in IRC_INITHESS:
            self.irc_hess_combo.addItem(option_text(lbl_ih), key_ih)
        iform.add_row(tr("初始二阶导数"), self.irc_hess_combo)
        iv.addWidget(iform)
        self._irc_section.hide()
        tap.addWidget(self._irc_section)

        # 任务专属高级子区 5：弹性带路径高级选项
        self._neb_adv_box = QWidget(self._task_adv_panel)
        self._neb_adv_box.setObjectName("jsTrans")
        nav = QVBoxLayout(self._neb_adv_box)
        nav.setContentsMargins(0, 2, 0, 0)
        nav.setSpacing(6)
        nav.addWidget(_hline(self._neb_adv_box))
        nav.addWidget(_section_label(tr("弹性带路径高级选项"), self._neb_adv_box))
        nform_adv = FormGrid(self._neb_adv_box, label_width=_FGRID_W)
        self.neb_nimages_spin = QSpinBox(self._neb_adv_box)
        self.neb_nimages_spin.setFixedHeight(28)
        self.neb_nimages_spin.setRange(0, 64)
        self.neb_nimages_spin.setValue(0)
        self.neb_nimages_spin.setSpecialValueText(tr("默认点数"))
        nform_adv.add_row(tr("路径插值点数"), self.neb_nimages_spin)
        self.neb_preopt_check = ToggleSwitch(tr("预优化反应物与产物端点"), self._neb_adv_box)
        nform_adv.add_row(tr("端点预优化"), self.neb_preopt_check)
        nav.addWidget(nform_adv)
        self._neb_adv_box.hide()
        tap.addWidget(self._neb_adv_box)

        lay.addWidget(self._task_adv_panel)
        lay.addStretch(1)
        return page

    # ------------------------------------------------------------ Tab 2: 方法与基组

    def _build_tab_method(self) -> QWidget:
        page = QWidget()
        page.setObjectName("jsTrans")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(2, 1, 10, 2)
        lay.setSpacing(4)
        lay.setAlignment(Qt.AlignmentFlag.AlignTop)

        # ---- 顶部单行：按任务类型选择的计算模板（位于电子态上方） ----
        tpl_form = FormGrid(page, label_width=_FGRID_W)
        self.method_template_combo = QComboBox(page)
        self.method_template_combo.setFixedHeight(28)
        self.method_template_combo.setToolTip(tr("按任务列出常用的方法与基组，选择后填入表单。"))
        tpl_form.add_row(tr("计算模板"), self.method_template_combo)
        lay.addWidget(tpl_form)

        lay.addWidget(_hline(page))

        # 电子态（紧贴理论方法，符合化学直觉）
        lay.addWidget(_section_label(tr("电子态（电荷与自旋）"), page))
        state_row = QHBoxLayout()
        state_row.setContentsMargins(0, 0, 0, 0)
        state_row.setSpacing(10)

        lbl_q = QLabel(tr("净电荷"), page)
        lbl_q.setStyleSheet(f"color: {T.TEXT_2};")
        self.charge_spin = QSpinBox(page)
        self.charge_spin.setFixedSize(84, 28)
        self.charge_spin.setRange(-20, 20)
        self.charge_spin.setValue(self.structure["charge"])

        lbl_m = QLabel(tr("多重度"), page)
        lbl_m.setStyleSheet(f"color: {T.TEXT_2};")
        self.mult_spin = QSpinBox(page)
        self.mult_spin.setFixedSize(84, 28)
        self.mult_spin.setRange(1, 40)
        self.mult_spin.setValue(max(1, self.structure["mult"]))

        self._spin_hint = QLabel("", page)
        self._spin_hint.setFont(make_font(T.FONT_CAPTION, 500))
        self._spin_hint.setStyleSheet(f"color: {T.TEXT_2}; background: transparent;")

        state_row.addWidget(lbl_q)
        state_row.addWidget(self.charge_spin)
        state_row.addSpacing(8)
        state_row.addWidget(lbl_m)
        state_row.addWidget(self.mult_spin)
        state_row.addWidget(self._spin_hint, 1)
        lay.addLayout(state_row)

        lay.addWidget(_hline(page))
        lay.addWidget(_section_label(tr("理论方法"), page))

        self._method_ver_hint = QLabel("", page)
        self._method_ver_hint.setWordWrap(True)
        self._method_ver_hint.setFont(make_font(T.FONT_CAPTION))
        self._method_ver_hint.setStyleSheet(
            f"background: {T.SURFACE_ALT}; color: {T.TEXT_2}; border-radius: 6px; padding: 3px 9px;"
        )
        lay.addWidget(self._method_ver_hint)

        mform = FormGrid(page, label_width=_FGRID_W)
        mform.layout().setVerticalSpacing(5)
        from .method_picker import MethodCombo, MethodOptions
        self.method_combo = MethodCombo(self, page)
        self.method_combo.setFixedHeight(28)
        self.method_engine = QComboBox(page)
        self.method_engine.addItems([tr("内置"), "LibXC"])
        self.method_engine.setFixedHeight(28)
        self.method_options = MethodOptions(self, page)
        self.method_engine.currentIndexChanged.connect(self.method_options._changed)
        mform.add_row(tr("计算方法"), self.method_combo)
        mform.add_full(self.method_options)

        self.dispersion_combo = QComboBox(page)
        self.dispersion_combo.setFixedHeight(28)
        for lbl_dp, key_dp in DISPERSION_OPTIONS:
            self.dispersion_combo.addItem(option_text(lbl_dp), key_dp)
        mform.add_row(tr("色散校正"), self.dispersion_combo)
        lay.addWidget(mform)

        # 复合方法说明提示
        self._composite_banner = QLabel(tr("该复合方法已内置匹配基组与色散校正，无需另行指定基组。"), page)
        self._composite_banner.setFont(make_font(T.FONT_CAPTION))
        self._composite_banner.setStyleSheet(
            f"background: {T.ACCENT_SOFT}; color: {T.ACCENT};"
            f" border-radius: 6px; padding: 6px 10px;"
        )
        self._composite_banner.hide()
        lay.addWidget(self._composite_banner)

        # 基组与 RI 拟合区（默认保留基组家族 / 基组 / RI 加速 / 辅助基组 / 混合基组）
        self.basis_widget = QWidget(page)
        self.basis_widget.setObjectName("jsTrans")
        bv = QVBoxLayout(self.basis_widget)
        bv.setContentsMargins(0, 0, 0, 0)
        bv.setSpacing(5)
        bv.addWidget(_hline(self.basis_widget))
        bv.addWidget(_section_label(tr("基组与加速拟合"), self.basis_widget))

        bform = FormGrid(self.basis_widget, label_width=_FGRID_W)
        bform.layout().setVerticalSpacing(5)
        self.family_combo = QComboBox(self.basis_widget)
        self.family_combo.setFixedHeight(28)
        for fi, (fam, _names) in enumerate(BASIS_FAMILIES):
            self.family_combo.addItem(option_text(fam), fi)
        bform.add_row(tr("基组家族"), self.family_combo)

        self.basis_combo = QComboBox(self.basis_widget)
        self.basis_combo.setFixedHeight(28)
        from .basis_panel import BasisPanel
        self.basis_advice = BasisPanel(self)
        bform.add_row(tr("基组"), self.basis_advice)

        self.def2j_check = ToggleSwitch(tr("启用密度拟合与链球交换加速"), self.basis_widget)
        bform.add_row(tr("积分加速"), self.def2j_check)

        aux_wrap = QWidget(self.basis_widget)
        ar = QHBoxLayout(aux_wrap)
        ar.setContentsMargins(0, 0, 0, 0)
        ar.setSpacing(8)
        self.aux_button = SecondaryButton(tr("选择辅助基组…"), aux_wrap)
        self.aux_button.setFixedHeight(28)
        self.aux_button.clicked.connect(self._open_aux)
        self.aux_label = QLabel(tr("未指定"), aux_wrap)
        self.aux_label.setFont(make_font(T.FONT_CAPTION))
        self.aux_label.setStyleSheet(f"color: {T.TEXT_3}; background: transparent;")
        ar.addWidget(self.aux_button)
        ar.addWidget(self.aux_label, 1)
        bform.add_row(tr("辅助基组"), aux_wrap)

        cust_wrap = QWidget(self.basis_widget)
        cr = QHBoxLayout(cust_wrap)
        cr.setContentsMargins(0, 0, 0, 0)
        cr.setSpacing(8)
        self.custom_button = SecondaryButton(tr("编辑分配…"), cust_wrap)
        self.custom_button.setFixedHeight(28)
        self.custom_button.clicked.connect(self._open_custom_basis)
        self.custom_label = QLabel(tr("未设置"), cust_wrap)
        self.custom_label.setFont(make_font(T.FONT_CAPTION))
        self.custom_label.setStyleSheet(f"color: {T.TEXT_3}; background: transparent;")
        cr.addWidget(self.custom_button)
        cr.addWidget(self.custom_label, 1)
        bform.add_row(tr("混合基组"), cust_wrap)
        bv.addWidget(bform)
        lay.addWidget(self.basis_widget)

        # ---- 固定于常规设置正下方的低调 4 字「高级设置」复选框 ----
        lay.addWidget(_hline(page))
        self.chk_adv_method = self._make_adv_checkbox(page)
        lay.addWidget(self.chk_adv_method)

        # ---- 独立高级设置面板（方法高级项 + 合并后的 SCF 收敛与积分网格） ----
        self._method_adv_panel = self._make_adv_panel(page)
        map_lay = QVBoxLayout(self._method_adv_panel)
        map_lay.setContentsMargins(10, 10, 10, 10)
        map_lay.setSpacing(8)

        map_lay.addWidget(_section_label(tr("方法与拟合高级选项"), self._method_adv_panel))
        mform_adv = FormGrid(self._method_adv_panel, label_width=_FGRID_W)
        self._engine_form = FormGrid(self._method_adv_panel, label_width=_FGRID_W)
        self._engine_form.add_row(tr("泛函实现"), self.method_engine)
        map_lay.addWidget(self._engine_form)
        self._populate_methods()

        self.ref_type_combo = QComboBox(self._method_adv_panel)
        self.ref_type_combo.setFixedHeight(28)
        for lbl_rf, key_rf in REFERENCE_TYPES:
            self.ref_type_combo.addItem(option_text(lbl_rf), key_rf)
        mform_adv.add_row(tr("参考态 / 限制"), self.ref_type_combo)

        rel_wrap = QWidget(self._method_adv_panel)
        rel_lay = QHBoxLayout(rel_wrap)
        rel_lay.setContentsMargins(0, 0, 0, 0)
        rel_lay.setSpacing(8)
        self.rel_combo = QComboBox(rel_wrap)
        self.rel_combo.setFixedHeight(28)
        for lbl_rl, key_rl in RELATIVISTIC_OPTIONS:
            self.rel_combo.addItem(option_text(lbl_rl), key_rl)
        rel_lay.addWidget(self.rel_combo, 1)
        self.finite_nuc_check = ToggleSwitch(tr("有限核模型"), rel_wrap)
        rel_lay.addWidget(self.finite_nuc_check)
        mform_adv.add_row(tr("相对论哈密顿"), rel_wrap)

        self.pno_combo = QComboBox(self._method_adv_panel)
        self.pno_combo.setFixedHeight(28)
        for lbl_pn, key_pn in PNO_LEVELS:
            self.pno_combo.addItem(option_text(lbl_pn), key_pn)
        mform_adv.add_row(tr("局部相关精度"), self.pno_combo)

        self.ri_combo = QComboBox(self._method_adv_panel)
        self.ri_combo.setFixedHeight(28)
        for lbl_ri, key_ri in RI_OPTIONS:
            self.ri_combo.addItem(option_text(lbl_ri), key_ri)
        mform_adv.add_row(tr("密度拟合算法"), self.ri_combo)

        self.autoaux_check = ToggleSwitch(tr("自动生成辅助基组"), self._method_adv_panel)
        mform_adv.add_row(tr("自动辅助基组"), self.autoaux_check)
        map_lay.addWidget(mform_adv)

        # 合并自原「收敛与对称」页的自洽场收敛与积分网格控制
        map_lay.addWidget(_hline(self._method_adv_panel))
        map_lay.addWidget(_section_label(tr("自洽场收敛与积分网格"), self._method_adv_panel))
        cform_adv = FormGrid(self._method_adv_panel, label_width=_FGRID_W)

        self.scf_combo = QComboBox(self._method_adv_panel)
        self.scf_combo.setFixedHeight(28)
        for label, key in (
            (tr("默认自动"), "none"),
            ("LooseSCF", "LooseSCF"),
            ("NormalSCF", "NormalSCF"),
            ("TightSCF", "TightSCF"),
            ("VeryTightSCF", "VeryTightSCF"),
            ("ExtremeSCF", "ExtremeSCF"),
            (tr("自定义阈值…"), "custom"),
        ):
            self.scf_combo.addItem(option_text(label), key)
        cform_adv.add_row(tr("自洽场收敛"), self.scf_combo)

        self.scf_maxiter_spin = QSpinBox(self._method_adv_panel)
        self.scf_maxiter_spin.setFixedHeight(28)
        self.scf_maxiter_spin.setRange(0, 10000)
        self.scf_maxiter_spin.setValue(0)
        self.scf_maxiter_spin.setSpecialValueText(tr("默认步数"))
        self.scf_maxiter_spin.setSuffix(tr(" 步"))
        cform_adv.add_row(tr("最大迭代步数"), self.scf_maxiter_spin)

        self.scf_strategy_combo = QComboBox(self._method_adv_panel)
        self.scf_strategy_combo.setFixedHeight(28)
        for lbl_st, key_st in SCF_STRATEGIES:
            self.scf_strategy_combo.addItem(option_text(lbl_st), key_st)
        cform_adv.add_row(tr("收敛策略"), self.scf_strategy_combo)

        self.scf_guess_combo = QComboBox(self._method_adv_panel)
        self.scf_guess_combo.setFixedHeight(28)
        for lbl_g, key_g in SCF_GUESSES:
            self.scf_guess_combo.addItem(option_text(lbl_g), key_g)
        cform_adv.add_row(tr("波函数初猜"), self.scf_guess_combo)

        self._moinp_row = QWidget(self._method_adv_panel)
        mo_lay = QHBoxLayout(self._moinp_row)
        mo_lay.setContentsMargins(0, 0, 0, 0)
        mo_lay.setSpacing(6)
        self.moinp_edit = QLineEdit(self._moinp_row)
        self.moinp_edit.setFixedHeight(28)
        self.moinp_edit.setPlaceholderText(tr("例如：prev.gbw"))
        mo_lay.addWidget(self.moinp_edit, 1)
        btn_gbw = GhostButton(tr("浏览…"), self._moinp_row)
        btn_gbw.setFixedHeight(28)
        btn_gbw.clicked.connect(self._browse_gbw_file)
        mo_lay.addWidget(btn_gbw)
        self._moinp_row.hide()
        cform_adv.add_row(tr("外部轨道文件"), self._moinp_row)

        bs_wrap = QWidget(self._method_adv_panel)
        bs_lay = QHBoxLayout(bs_wrap)
        bs_lay.setContentsMargins(0, 0, 0, 0)
        bs_lay.setSpacing(8)
        self.broken_sym_edit = QLineEdit(bs_wrap)
        self.broken_sym_edit.setFixedHeight(28)
        self.broken_sym_edit.setPlaceholderText(tr("破缺对称自旋对，如 1,1"))
        bs_lay.addWidget(self.broken_sym_edit, 1)
        self.stability_check = ToggleSwitch(tr("稳定性检查"), bs_wrap)
        bs_lay.addWidget(self.stability_check)
        cform_adv.add_row(tr("破缺对称与稳定"), bs_wrap)

        self.grid_combo = QComboBox(self._method_adv_panel)
        self.grid_combo.setFixedHeight(28)
        for g in GRID_LEVELS:
            lbl = tr("默认网格") if g == "" else g
            self.grid_combo.addItem(lbl, g)
        cform_adv.add_row(tr("积分网格"), self.grid_combo)
        map_lay.addWidget(cform_adv)

        # 自定义 SCF 面板（仅选「自定义阈值…」时显示）
        self.scf_custom_frame = QFrame(self._method_adv_panel)
        self.scf_custom_frame.setStyleSheet(
            f"QFrame {{ background: {T.SURFACE}; border: 1px solid {T.LINE}; border-radius: 6px; }}"
        )
        sg = QGridLayout(self.scf_custom_frame)
        sg.setContentsMargins(10, 8, 10, 8)
        sg.setHorizontalSpacing(8)
        sg.setVerticalSpacing(6)
        self.scf_etol = self._dspin(1e-6, 12)
        self.scf_rtol = self._dspin(1e-7, 12)
        self.scf_diis = self._dspin(1e-5, 8)
        self.scf_maxdisk = QSpinBox(self.scf_custom_frame)
        self.scf_maxdisk.setRange(0, 10_000)
        self.scf_maxdisk.setValue(0)
        self.scf_maxdisk.setSpecialValueText(tr("默认"))
        self.scf_extra = self._dspin(0.0, 7)
        for i, (lab, w) in enumerate((
            ("TolE", self.scf_etol), ("TolRMSP", self.scf_rtol),
            ("TolG", self.scf_diis), ("MaxIter", self.scf_maxdisk),
            ("TolMaxP", self.scf_extra),
        )):
            lbl = QLabel(lab, self.scf_custom_frame)
            lbl.setFont(make_font(T.FONT_CAPTION))
            lbl.setStyleSheet(f"color: {T.TEXT_2}; border: none; background: transparent;")
            sg.addWidget(lbl, i // 2, (i % 2) * 2)
            sg.addWidget(w, i // 2, (i % 2) * 2 + 1)
        self.scf_custom_frame.hide()
        map_lay.addWidget(self.scf_custom_frame)

        lay.addWidget(self._method_adv_panel)
        lay.addStretch(1)
        return page

    # ------------------------------------------------------------ Tab 3: 溶剂化

    def _build_tab_solvent(self) -> QWidget:
        page = QWidget()
        page.setObjectName("jsTrans")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(2, 2, 10, 4)
        lay.setSpacing(10)
        lay.setAlignment(Qt.AlignmentFlag.AlignTop)

        # 隐藏兼容下拉
        self.solvent_model_combo = QComboBox(page)
        for m in SOLVENT_MODELS:
            self.solvent_model_combo.addItem(m or tr("无"), m)
        self.solvent_model_combo.hide()

        # 一体化溶剂化主卡片（表头选择器 + 始终充实的下方内容体，彻底消除气相空白割裂感）
        solv_card = QFrame(page)
        solv_card.setObjectName("solvationMainCard")
        solv_card.setStyleSheet(
            f"QFrame#solvationMainCard {{ background: {T.SURFACE};"
            f" border: 1px solid {T.LINE}; border-radius: 10px; }}"
        )
        card_lay = QVBoxLayout(solv_card)
        card_lay.setContentsMargins(0, 0, 0, 0)
        card_lay.setSpacing(0)

        # 卡片顶部头栏：计算相态与隐式溶剂模型选择
        hdr_bar = QFrame(solv_card)
        hdr_bar.setObjectName("solvationCardHeader")
        hdr_bar.setStyleSheet(
            f"QFrame#solvationCardHeader {{ background: {T.SURFACE_SUNKEN};"
            f" border: none; border-bottom: 1px solid {T.LINE};"
            f" border-top-left-radius: 10px; border-top-right-radius: 10px; }}"
        )
        hdr_lay = QVBoxLayout(hdr_bar)
        hdr_lay.setContentsMargins(14, 10, 14, 10)
        hdr_lay.setSpacing(8)

        hdr_top = QHBoxLayout()
        hdr_top.setContentsMargins(0, 0, 0, 0)
        lbl_solv_title = QLabel(tr("计算相态与隐式溶剂模型"), hdr_bar)
        lbl_solv_title.setFont(make_font(T.FONT_LABEL, 600))
        lbl_solv_title.setStyleSheet(f"color: {T.TEXT}; background: transparent; border: none;")
        hdr_top.addWidget(lbl_solv_title)
        hdr_top.addStretch(1)
        hdr_lay.addLayout(hdr_top)

        self._seg_solv_model = SegmentedControl(
            [("", tr("气相（无）")), ("CPCM", "CPCM"), ("SMD", "SMD")],
            hdr_bar,
        )
        self._seg_solv_model.set_current("", emit=False)
        self._seg_solv_model.currentChanged.connect(self._on_seg_solvent_model)
        hdr_lay.addWidget(self._seg_solv_model)
        card_lay.addWidget(hdr_bar)

        # 卡片内容栈：Page 0 = 气相概览与一键切溶液；Page 1 = 隐式溶剂详细参数
        self._solv_body_stack = QStackedWidget(solv_card)

        # ---- Page 0: 气相模式内容面板 ----
        self._gas_phase_box = QWidget(self._solv_body_stack)
        self._gas_phase_box.setObjectName("jsTrans")
        gp_lay = QVBoxLayout(self._gas_phase_box)
        gp_lay.setContentsMargins(14, 14, 14, 14)
        gp_lay.setSpacing(10)

        gp_desc = QLabel(
            tr("真空孤立分子体系：不施加连续介质极化场，直接求解气相电子结构、几何构型与理想气体热力学性质，适用于气相反应机理与高精度基准能量标定。"),
            self._gas_phase_box,
        )
        gp_desc.setWordWrap(True)
        gp_desc.setFont(make_font(T.FONT_CAPTION))
        gp_desc.setStyleSheet(
            f"background: {T.SURFACE_ALT}; color: {T.TEXT_2};"
            f" border: 1px solid {T.BORDER_SUBTLE}; border-radius: 8px; padding: 10px 12px;"
        )
        gp_lay.addWidget(gp_desc)

        gp_meta = FormGrid(self._gas_phase_box, label_width=_FGRID_W)
        lbl_gp_eps = QLabel(tr("ε = 1.00（真空无极化连续介质）"), self._gas_phase_box)
        lbl_gp_eps.setFont(make_font(T.FONT_CAPTION))
        lbl_gp_eps.setStyleSheet(f"color: {T.TEXT_2}; background: transparent;")
        gp_meta.add_row(tr("介电环境"), lbl_gp_eps)

        lbl_gp_kw = QLabel(tr("不附加溶剂关键词，保持纯净输入文件"), self._gas_phase_box)
        lbl_gp_kw.setFont(make_font(T.FONT_CAPTION))
        lbl_gp_kw.setStyleSheet(f"color: {T.TEXT_3}; background: transparent;")
        gp_meta.add_row(tr("输入文件输出"), lbl_gp_kw)
        gp_lay.addWidget(gp_meta)

        gp_lay.addWidget(_hline(self._gas_phase_box))
        gp_lay.addWidget(_section_label(tr("常用溶液环境一键切换"), self._gas_phase_box))
        gp_quick = QGridLayout()
        gp_quick.setContentsMargins(0, 0, 0, 0)
        gp_quick.setSpacing(6)
        for idx_q, (q_lbl, q_mod, q_solv) in enumerate((
            (tr("水相 · CPCM"), "CPCM", "Water"),
            (tr("二氯甲烷 · CPCM"), "CPCM", "DCM"),
            (tr("乙腈 · CPCM"), "CPCM", "Acetonitrile"),
            (tr("四氢呋喃 · CPCM"), "CPCM", "THF"),
            (tr("水相 · SMD"), "SMD", "Water"),
            (tr("二甲基亚砜 · SMD"), "SMD", "DMSO"),
        )):
            b_q = QPushButton(q_lbl, self._gas_phase_box)
            b_q.setFixedHeight(28)
            b_q.setCursor(Qt.CursorShape.PointingHandCursor)
            b_q.setStyleSheet(
                f"QPushButton {{ background: {T.SURFACE}; color: {T.TEXT_2};"
                f" border: 1px solid {T.LINE}; border-radius: 7px; padding: 0 8px; }}"
                f"QPushButton:hover {{ background: {T.ACCENT_SOFT}; color: {T.ACCENT};"
                f" border-color: {T.ACCENT_RING}; }}"
            )
            b_q.clicked.connect(lambda _=False, m=q_mod, s=q_solv: self._quick_switch_solution(m, s))
            gp_quick.addWidget(b_q, idx_q // 3, idx_q % 3)
        gp_lay.addLayout(gp_quick)
        gp_lay.addStretch(1)
        self._solv_body_stack.addWidget(self._gas_phase_box)

        # ---- Page 1: 隐式溶剂配置面板 ----
        self._solvent_picker_box = QWidget(self._solv_body_stack)
        self._solvent_picker_box.setObjectName("jsTrans")
        sv = QVBoxLayout(self._solvent_picker_box)
        sv.setContentsMargins(14, 12, 14, 14)
        sv.setSpacing(10)

        sform = FormGrid(self._solvent_picker_box, label_width=_FGRID_W)
        solv_sel_wrap = QWidget(self._solvent_picker_box)
        ss_row = QHBoxLayout(solv_sel_wrap)
        ss_row.setContentsMargins(0, 0, 0, 0)
        ss_row.setSpacing(8)
        self.solvent_combo = QComboBox(solv_sel_wrap)
        self.solvent_combo.setEditable(True)
        self.solvent_combo.setInsertPolicy(QComboBox.NoInsert)
        self.solvent_combo.setFixedHeight(30)
        self.solvent_combo.addItems(SOLVENTS)
        if self.solvent_combo.lineEdit() is not None:
            self.solvent_combo.lineEdit().setPlaceholderText(tr("下拉选择或自由输入溶剂名称"))
        ss_row.addWidget(self.solvent_combo, 1)
        self._solvent_prop_lbl = QLabel("", solv_sel_wrap)
        self._solvent_prop_lbl.setFont(make_font(T.FONT_CAPTION))
        self._solvent_prop_lbl.setStyleSheet(f"color: {T.TEXT_2}; background: transparent;")
        ss_row.addWidget(self._solvent_prop_lbl)
        sform.add_row(tr("选择溶剂"), solv_sel_wrap)
        sv.addWidget(sform)

        sv.addWidget(_section_label(tr("常用溶剂快捷选择"), self._solvent_picker_box))
        qgrid = QGridLayout()
        qgrid.setContentsMargins(0, 0, 0, 0)
        qgrid.setSpacing(6)
        self._quick_solv_btns: dict[str, QPushButton] = {}
        for i, name in enumerate(QUICK_SOLVENTS):
            zh_nm = option_text(SOLVENT_INFO.get(name, (name, 0.0, 0.0))[0])
            btn = QPushButton(zh_nm, self._solvent_picker_box)
            btn.setCheckable(True)
            btn.setFixedHeight(28)
            btn.setToolTip(zh_nm if zh_nm == name else f"{zh_nm} ({name})")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet(
                f"QPushButton {{ background: {T.SURFACE}; color: {T.TEXT_2};"
                f" border: 1px solid {T.LINE}; border-radius: 7px; padding: 0 8px; }}"
                f"QPushButton:hover {{ background: {T.HOVER}; color: {T.TEXT}; }}"
                f"QPushButton:checked {{ background: {T.ACCENT_SOFT}; color: {T.ACCENT};"
                f" border: 1.5px solid {T.ACCENT_RING}; font-weight: 600; }}"
            )
            btn.clicked.connect(lambda _=False, n=name: self._pick_quick_solvent(n))
            qgrid.addWidget(btn, i // 4, i % 4)
            self._quick_solv_btns[name] = btn
        sv.addLayout(qgrid)

        sv.addWidget(_hline(self._solvent_picker_box))
        self.chk_adv_solv = self._make_adv_checkbox(self._solvent_picker_box)
        sv.addWidget(self.chk_adv_solv)

        self._solv_adv_box = self._make_adv_panel(self._solvent_picker_box)
        sav = QVBoxLayout(self._solv_adv_box)
        sav.setContentsMargins(10, 10, 10, 10)
        sav.setSpacing(8)
        sav.addWidget(_section_label(tr("高级溶剂参数"), self._solv_adv_box))
        adv_s = FormGrid(self._solv_adv_box, label_width=_FGRID_W)
        er_wrap = QWidget(self._solv_adv_box)
        er_lay = QHBoxLayout(er_wrap)
        er_lay.setContentsMargins(0, 0, 0, 0)
        er_lay.setSpacing(6)
        self.cpcm_eps_spin = QDoubleSpinBox(er_wrap)
        self.cpcm_eps_spin.setFixedHeight(28)
        self.cpcm_eps_spin.setDecimals(2)
        self.cpcm_eps_spin.setRange(0.0, 500.0)
        self.cpcm_eps_spin.setValue(0.0)
        self.cpcm_eps_spin.setSpecialValueText(tr("默认"))
        er_lay.addWidget(self.cpcm_eps_spin, 1)
        lbl_rfx = QLabel(tr("折射率"), er_wrap)
        lbl_rfx.setStyleSheet(f"color: {T.TEXT_2}; background: transparent;")
        er_lay.addWidget(lbl_rfx)
        self.cpcm_refrac_spin = QDoubleSpinBox(er_wrap)
        self.cpcm_refrac_spin.setFixedHeight(28)
        self.cpcm_refrac_spin.setDecimals(4)
        self.cpcm_refrac_spin.setRange(0.0, 5.0)
        self.cpcm_refrac_spin.setValue(0.0)
        self.cpcm_refrac_spin.setSpecialValueText(tr("默认"))
        er_lay.addWidget(self.cpcm_refrac_spin, 1)
        adv_s.add_row(tr("介电常数"), er_wrap)
        self.cpcm_draco_check = ToggleSwitch(tr("启用动态空腔半径校正"), self._solv_adv_box)
        adv_s.add_row(tr("动态半径校正"), self.cpcm_draco_check)
        sav.addWidget(adv_s)
        sv.addWidget(self._solv_adv_box)
        sv.addStretch(1)
        self._solv_body_stack.addWidget(self._solvent_picker_box)

        self._solv_body_stack.setCurrentIndex(0)
        card_lay.addWidget(self._solv_body_stack)
        lay.addWidget(solv_card)

        lay.addStretch(1)
        return page

    # ------------------------------------------------------------ Tab 4: 资源与附加

    def _build_tab_resources(self) -> QWidget:
        page = QWidget()
        page.setObjectName("jsTrans")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(2, 2, 10, 4)
        lay.setSpacing(8)
        lay.setAlignment(Qt.AlignmentFlag.AlignTop)

        from core.save_locations import resources
        def_nprocs, def_maxcore = resources()
        self._default_nprocs = def_nprocs
        self._default_maxcore = def_maxcore

        self._build_target(lay, page)
        lay.addWidget(_section_label(tr("并行核数与单核内存"), page))
        rform = FormGrid(page, label_width=_FGRID_W)

        np_wrap = QWidget(page)
        npr = QHBoxLayout(np_wrap)
        npr.setContentsMargins(0, 0, 0, 0)
        npr.setSpacing(8)
        self.nprocs_spin = QSpinBox(np_wrap)
        self.nprocs_spin.setFixedHeight(30)
        self.nprocs_spin.setFixedWidth(136)
        self.nprocs_spin.setRange(1, 1024)
        self.nprocs_spin.setSuffix(tr(" 核"))
        self.nprocs_spin.setValue(def_nprocs)
        npr.addWidget(self.nprocs_spin)
        lbl_np_hint = QLabel(tr("可直接输入核数或微调"), np_wrap)
        lbl_np_hint.setFont(make_font(T.FONT_CAPTION))
        lbl_np_hint.setStyleSheet(f"color: {T.TEXT_3}; background: transparent;")
        npr.addWidget(lbl_np_hint, 1)
        rform.add_row(tr("并行核数"), np_wrap)

        mem_wrap = QWidget(page)
        mr = QHBoxLayout(mem_wrap)
        mr.setContentsMargins(0, 0, 0, 0)
        mr.setSpacing(8)
        self.maxcore_spin = QSpinBox(mem_wrap)
        self.maxcore_spin.setFixedHeight(30)
        self.maxcore_spin.setFixedWidth(136)
        self.maxcore_spin.setRange(128, 1_000_000)
        self.maxcore_spin.setSingleStep(100)
        self.maxcore_spin.setSuffix(" MB")
        self.maxcore_spin.setValue(def_maxcore)
        mr.addWidget(self.maxcore_spin)
        self._mem_total_lbl = QLabel("", mem_wrap)
        self._mem_total_lbl.setFont(make_font(T.FONT_CAPTION))
        self._mem_total_lbl.setStyleSheet(f"color: {T.TEXT_3}; background: transparent;")
        mr.addWidget(self._mem_total_lbl, 1)
        rform.add_row(tr("单核内存"), mem_wrap)
        lay.addWidget(rform)

        lay.addWidget(_hline(page))
        lay.addWidget(_section_label(tr("输出详略与附加关键词"), page))

        eform = FormGrid(page, label_width=_FGRID_W)
        self.print_level_combo = QComboBox(page)
        self.print_level_combo.setFixedHeight(30)
        for lbl_pl, key_pl in PRINT_LEVELS:
            self.print_level_combo.addItem(tr(lbl_pl), key_pl)
        eform.add_row(tr("输出详略级别"), self.print_level_combo)

        self.extra_kw_edit = QLineEdit(page)
        self.extra_kw_edit.setFixedHeight(30)
        self.extra_kw_edit.setPlaceholderText(tr("空格分隔，如 EField SlowConv PrintBasis"))
        eform.add_row(tr("附加关键词"), self.extra_kw_edit)
        lay.addWidget(eform)
        self._build_keyword_parameters(lay, page, _FGRID_W)
        self._keyword_grid(lay, page, 0, 12)

        lay.addWidget(_hline(page))
        self.chk_adv_res = self._make_adv_checkbox(page)
        lay.addWidget(self.chk_adv_res)

        self._res_adv_box = self._make_adv_panel(page)
        rv = QVBoxLayout(self._res_adv_box)
        rv.setContentsMargins(10, 10, 10, 10)
        rv.setSpacing(8)
        self._keyword_grid(rv, self._res_adv_box, 12, None)
        self.extra_kw_edit.textChanged.connect(self._sync_keyword_options)
        self._restore_keyword_options({})

        lbl_blk = QLabel(tr("附加输入块（可选）"), self._res_adv_box)
        lbl_blk.setFont(make_font(T.FONT_CAPTION))
        lbl_blk.setStyleSheet(f"color: {T.TEXT_2}; background: transparent;")
        rv.addWidget(lbl_blk)

        self.extra_blocks_edit = QPlainTextEdit(self._res_adv_box)
        self.extra_blocks_edit.setFont(_mono_font(8.8))
        self.extra_blocks_edit.setFixedHeight(104)
        self.nmr_options.bind(self.extra_blocks_edit)
        self.extra_blocks_edit.setPlaceholderText("%output\n  Print[P_Basis] 2\nend")
        from .esd_options import EsdOptions
        self.esd_options = EsdOptions(self.extra_kw_edit, self.extra_blocks_edit, self._res_adv_box)
        rv.addWidget(self.esd_options)
        rv.addWidget(self.extra_blocks_edit)
        lay.addWidget(self._res_adv_box)

        lay.addStretch(1)
        return page

    # ------------------------------------------------------------ Tab 5: 任务队列（串联队列 + 动态并联调度合并管理）

    def _build_tab_chain(self) -> QWidget:
        page = QWidget()
        page.setObjectName("jsTrans")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(2, 2, 10, 4)
        lay.setSpacing(10)
        lay.setAlignment(Qt.AlignmentFlag.AlignTop)

        self.queue_target = SegmentedControl([("local", tr("本机")), ("ssh", tr("超算集群 · SSH"))], page)
        self.queue_target.currentChanged.connect(lambda key: self.target.set_current(key, emit=True))
        lay.addWidget(self.queue_target)
        self._seg_queue_mode = SegmentedControl(
            [
                ("serial", tr("单文件串联队列")),
                ("parallel", tr("多作业动态调度")),
            ],
            page,
        )
        self._seg_queue_mode.set_current("serial", emit=False)
        lay.addWidget(self._seg_queue_mode)

        self._queue_mode_stack = QStackedWidget(page)
        self._seg_queue_mode.currentChanged.connect(self._switch_queue_page)

        # ---- 子页 0：单文件多步串联执行 ----
        serial_page = QWidget(self._queue_mode_stack)
        serial_page.setObjectName("jsTrans")
        slay = QVBoxLayout(serial_page)
        slay.setContentsMargins(0, 2, 0, 0)
        slay.setSpacing(10)

        hint = QLabel(
            tr("串联模式：将多个计算步骤写入同一份输入文件依次执行，后续步骤可自动承接前一步收敛的优化几何构型（如先优化与频率，再计算高精度单点能、激发态或核磁）。"),
            serial_page,
        )
        hint.setWordWrap(True)
        hint.setFont(make_font(T.FONT_CAPTION))
        hint.setStyleSheet(
            f"background: {T.SURFACE_SUNKEN}; color: {T.TEXT_2};"
            f" border: 1px solid {T.LINE}; border-radius: 6px; padding: 8px 10px;"
        )
        slay.addWidget(hint)

        cform = FormGrid(serial_page, label_width=_FGRID_W)

        sel_wrap = QWidget(serial_page)
        sel_row = QHBoxLayout(sel_wrap)
        sel_row.setContentsMargins(0, 0, 0, 0)
        sel_row.setSpacing(6)
        self.job_selector = QComboBox(serial_page)
        self.job_selector.setMinimumHeight(30)
        self.job_selector.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.job_selector.setMinimumContentsLength(12)
        self.job_selector.currentTextChanged.connect(self.job_selector.setToolTip)
        self.job_selector.setAccessibleName(tr("当前编辑步骤"))
        self.job_selector.setProperty("literalText", True)
        cform.add_row(tr("当前编辑步骤"), self.job_selector)
        sel_row.addStretch(1)
        self.btn_add_job = SecondaryButton(tr("+ 串联步骤"), sel_wrap)
        self.btn_add_job.setFixedHeight(30)
        self.btn_add_job.setToolTip(tr("在同一份输入文件中追加后续串联步骤"))
        self.btn_add_job.clicked.connect(self._add_chained_job)
        sel_row.addWidget(self.btn_add_job)
        self.btn_remove_job = GhostButton(tr("移除"), sel_wrap)
        self.btn_remove_job.setFixedHeight(30)
        self.btn_remove_job.setEnabled(False)
        self.btn_remove_job.clicked.connect(self._remove_current_job)
        sel_row.addWidget(self.btn_remove_job)

        self.chain_preset_combo = QComboBox(serial_page)
        self.chain_preset_combo.setFixedHeight(30)
        self.chain_preset_combo.addItem(tr("选择常用串联计算流程…"), None)
        for lbl_mp, jobs_mp in MULTI_JOB_PRESETS:
            self.chain_preset_combo.addItem(option_text(lbl_mp), jobs_mp)
        cform.add_row(tr("串联流程模板"), self.chain_preset_combo)
        slay.addWidget(cform)
        slay.addWidget(sel_wrap)

        slay.addWidget(_section_label(tr("当前串联步骤一览（点击切换正在编辑的步骤）"), serial_page))
        self.serial_step_list = QListWidget(serial_page)
        self.serial_step_list.setFixedHeight(150)
        self.serial_step_list.setStyleSheet(
            f"QListWidget {{ background: {T.SURFACE}; border: 1px solid {T.LINE}; border-radius: 8px; padding: 4px; }}"
            f"QListWidget::item {{ padding: 6px 8px; border-radius: 5px; }}"
            f"QListWidget::item:selected {{ background: {T.ACCENT_SOFT}; color: {T.ACCENT_TEXT_DARK}; font-weight: 600; }}"
        )
        self.serial_step_list.currentRowChanged.connect(self._on_serial_list_clicked)
        slay.addWidget(self.serial_step_list)
        slay.addStretch(1)
        self._queue_mode_stack.addWidget(serial_page)

        lay.addWidget(self._queue_mode_stack,1)
        return page

    def _build_batch_pages(self):
        # ---- 子页 1：多作业动态装箱并联调度 ----
        par_page = QWidget(self._queue_mode_stack)
        par_page.setObjectName("jsTrans")
        play = QVBoxLayout(par_page)
        play.setContentsMargins(0, 2, 0, 0)
        play.setSpacing(8)

        par_hint = QLabel(
            tr("动态调度模式：按本机总核数与总内存配额自动装箱并联运行多个输入文件；任一作业完成后立即自动补位启动下一排队作业，关闭本窗口后后台调度仍持续运行。"),
            par_page,
        )
        par_hint.setWordWrap(True)
        par_hint.setFont(make_font(T.FONT_CAPTION))
        par_hint.setStyleSheet(
            f"background: {T.SURFACE_SUNKEN}; color: {T.TEXT_2};"
            f" border: 1px solid {T.LINE}; border-radius: 6px; padding: 8px 10px;"
        )
        play.addWidget(par_hint)

        lim_row = QHBoxLayout()
        lim_row.setContentsMargins(0, 0, 0, 0)
        lim_row.setSpacing(6)
        lim_row.addWidget(QLabel(tr("总核数上限"), par_page))
        self.spin_sched_max_cores = QSpinBox(par_page)
        self.spin_sched_max_cores.setFixedHeight(28)
        self.spin_sched_max_cores.setRange(1, 512)
        self.spin_sched_max_cores.setSuffix(tr(" 核"))
        self.spin_sched_max_cores.setValue(self._scheduler.max_cores)
        self.spin_sched_max_cores.valueChanged.connect(
            lambda v: (setattr(self._scheduler, "max_cores", int(v)), self._refresh_parallel_queue_table())
        )
        lim_row.addWidget(self.spin_sched_max_cores)

        lim_row.addWidget(QLabel(tr("总内存上限"), par_page))
        self.spin_sched_max_mem = QSpinBox(par_page)
        self.spin_sched_max_mem.setFixedHeight(28)
        self.spin_sched_max_mem.setRange(512, 2_000_000)
        self.spin_sched_max_mem.setSingleStep(1024)
        self.spin_sched_max_mem.setSuffix(" MB")
        self.spin_sched_max_mem.setValue(self._scheduler.max_memory_mb)
        self.spin_sched_max_mem.valueChanged.connect(
            lambda v: (setattr(self._scheduler, "max_memory_mb", int(v)), self._refresh_parallel_queue_table())
        )
        lim_row.addWidget(self.spin_sched_max_mem)

        lim_row.addWidget(QLabel(tr("轮询"), par_page))
        self.spin_sched_interval = QSpinBox(par_page)
        self.spin_sched_interval.setFixedHeight(28)
        self.spin_sched_interval.setRange(1, 60)
        self.spin_sched_interval.setSuffix(" s")
        self.spin_sched_interval.setValue(self._scheduler.poll_interval_sec)
        self.spin_sched_interval.valueChanged.connect(set_shared_scheduler_interval)
        lim_row.addWidget(self.spin_sched_interval)
        lim_row.addStretch(1)
        play.addLayout(lim_row)

        ovr_row = QHBoxLayout()
        ovr_row.setContentsMargins(0, 0, 0, 0)
        ovr_row.setSpacing(6)
        self.chk_sched_override = QCheckBox(tr("覆盖新加作业核数与内存"), par_page)
        self.chk_sched_override.setChecked(False)
        ovr_row.addWidget(self.chk_sched_override)
        self.spin_sched_job_cores = QSpinBox(par_page)
        self.spin_sched_job_cores.setFixedHeight(26)
        self.spin_sched_job_cores.setRange(1, 256)
        self.spin_sched_job_cores.setSuffix(tr(" 核"))
        self.spin_sched_job_cores.setValue(4)
        self.spin_sched_job_cores.setEnabled(False)
        ovr_row.addWidget(self.spin_sched_job_cores)
        self.spin_sched_job_mem = QSpinBox(par_page)
        self.spin_sched_job_mem.setFixedHeight(26)
        self.spin_sched_job_mem.setRange(256, 512_000)
        self.spin_sched_job_mem.setSingleStep(512)
        self.spin_sched_job_mem.setSuffix(" MB")
        self.spin_sched_job_mem.setValue(1500)
        self.spin_sched_job_mem.setEnabled(False)
        ovr_row.addWidget(self.spin_sched_job_mem)
        self.chk_sched_override.toggled.connect(lambda on: (
            self.spin_sched_job_cores.setEnabled(on),
            self.spin_sched_job_mem.setEnabled(on),
        ))
        self.chk_sched_ext = QCheckBox(tr("计入外部进程"), par_page)
        self.chk_sched_ext.setChecked(self._scheduler.count_external)
        self.chk_sched_ext.toggled.connect(lambda on: setattr(self._scheduler, "count_external", bool(on)))
        ovr_row.addStretch(1)
        ovr_row.addWidget(self.chk_sched_ext)
        play.addLayout(ovr_row)

        act_row1 = QHBoxLayout()
        act_row1.setContentsMargins(0, 0, 0, 0)
        act_row1.setSpacing(6)
        self.btn_sched_add_current = SecondaryButton(tr("保存当前输入并加入队列…"), par_page)
        self.btn_sched_add_current.setFixedHeight(28)
        self.btn_sched_add_current.clicked.connect(self._enqueue_current_input_to_scheduler)
        act_row1.addWidget(self.btn_sched_add_current)

        self.btn_sched_add_files = GhostButton(tr("批量添加文件…"), par_page)
        self.btn_sched_add_files.setFixedHeight(28)
        self.btn_sched_add_files.clicked.connect(self._add_files_to_scheduler)
        act_row1.addWidget(self.btn_sched_add_files)

        self.btn_sched_toggle = PrimaryButton(tr("启动动态调度"), par_page)
        self.btn_sched_toggle.setFixedHeight(28)
        self.btn_sched_toggle.clicked.connect(self._toggle_parallel_scheduler)
        act_row1.addWidget(self.btn_sched_toggle)
        act_row1.addStretch(1)
        play.addLayout(act_row1)

        act_row2 = QHBoxLayout()
        act_row2.setContentsMargins(0, 0, 0, 0)
        act_row2.setSpacing(4)
        for lbl_b, slot_b in (
            (tr("上移"), lambda: self._move_sched_row(-1)),
            (tr("下移"), lambda: self._move_sched_row(1)),
            (tr("终止选中"), self._cancel_sched_row),
            (tr("移除选中"), self._remove_sched_row),
            (tr("清理已结束"), lambda: self._scheduler.clear_finished()),
        ):
            b_op = GhostButton(lbl_b, par_page)
            b_op.setFixedHeight(25)
            b_op.clicked.connect(slot_b)
            act_row2.addWidget(b_op)
        act_row2.addStretch(1)
        self.lbl_sched_usage = QLabel("", par_page)
        self.lbl_sched_usage.setFont(make_font(T.FONT_CAPTION, 600))
        self.lbl_sched_usage.setStyleSheet(f"color: {T.ACCENT_HOVER}; background: transparent;")
        act_row2.addWidget(self.lbl_sched_usage)
        play.addLayout(act_row2)

        self.sched_table = QTableWidget(0, 5, par_page)
        self.sched_table.setMinimumHeight(175)
        self.sched_table.setHorizontalHeaderLabels([
            tr("输入文件"), tr("核数"), tr("单核内存"), tr("总内存"), tr("状态"),
        ])
        self.sched_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col_i in range(1, 5):
            self.sched_table.horizontalHeader().setSectionResizeMode(col_i, QHeaderView.ResizeMode.ResizeToContents)
        self.sched_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.sched_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.sched_table.verticalHeader().setVisible(False)
        self.sched_table.setStyleSheet(
            f"QTableWidget {{ background: {T.SURFACE}; border: 1px solid {T.LINE}; border-radius: 8px; }}"
        )
        play.addWidget(self.sched_table, 1)
        self._queue_mode_stack.addWidget(par_page)
        self._queue_mode_stack.addWidget(self._build_ssh_batch())
        self._refresh_parallel_queue_table()
        for w in self._queue_mode_stack.findChildren(QSpinBox):
            w.setFocusPolicy(Qt.StrongFocus)
            w.installEventFilter(self._wheel_guard)

    # ------------------------------------------------------------ Tab 6: 使用帮助（ORCA 6 关键词速查手册）

    def _build_tab_help(self) -> QWidget:
        page = QWidget()
        page.setObjectName("jsTrans")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(2, 2, 4, 4)
        lay.setSpacing(8)

        # 搜索与分类筛选栏
        filter_row = QHBoxLayout()
        filter_row.setContentsMargins(0, 0, 0, 0)
        filter_row.setSpacing(6)

        self.kw_search_edit = QLineEdit(page)
        self.kw_search_edit.setFixedHeight(30)
        self.kw_search_edit.setClearButtonEnabled(True)
        self.kw_search_edit.setPlaceholderText(tr("搜索关键词、指令或中文功能（如：过渡态、色散、核磁、收敛）…"))
        filter_row.addWidget(self.kw_search_edit, 1)

        self.kw_cat_combo = QComboBox(page)
        self.kw_cat_combo.setFixedHeight(30)
        self.kw_cat_combo.setMinimumWidth(148)
        for cat_key, cat_lbl in KEYWORD_CATEGORIES:
            self.kw_cat_combo.addItem(option_text(cat_lbl), cat_key)
        filter_row.addWidget(self.kw_cat_combo)

        self.lbl_kw_count = QLabel("", page)
        self.lbl_kw_count.setFont(make_font(T.FONT_CAPTION, 500))
        self.lbl_kw_count.setStyleSheet(f"color: {T.TEXT_3}; background: transparent;")
        filter_row.addWidget(self.lbl_kw_count)
        lay.addLayout(filter_row)

        # 关键词速查主表
        self.kw_table = QTableWidget(0, 3, page)
        self.kw_table.setHorizontalHeaderLabels([tr("关键词 / 指令"), tr("所属分类"), tr("功能说明")])
        self.kw_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.kw_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.kw_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.kw_table.verticalHeader().setVisible(False)
        self.kw_table.verticalHeader().setDefaultSectionSize(28)
        self.kw_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.kw_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.kw_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.kw_table.setStyleSheet(
            f"QTableWidget {{ background: {T.SURFACE}; border: 1px solid {T.LINE}; border-radius: 8px; }}"
            f"QTableWidget::item:selected {{ background: {T.ACCENT_SOFT}; color: {T.ACCENT_TEXT_DARK}; }}"
        )
        lay.addWidget(self.kw_table, 1)

        # 底部详情与一键插入卡片
        detail_card = QFrame(page)
        detail_card.setObjectName("kwDetailCard")
        detail_card.setStyleSheet(
            f"QFrame#kwDetailCard {{ background: {T.SURFACE_SUNKEN};"
            f" border: 1px solid {T.LINE}; border-radius: 8px; }}"
        )
        dv = QVBoxLayout(detail_card)
        dv.setContentsMargins(12, 9, 12, 10)
        dv.setSpacing(6)

        dhdr = QHBoxLayout()
        dhdr.setContentsMargins(0, 0, 0, 0)
        dhdr.setSpacing(6)
        self.lbl_kw_title = QLabel("", detail_card)
        self.lbl_kw_title.setFont(_mono_font(10.0))
        self.lbl_kw_title.setStyleSheet(f"color: {T.TEXT}; font-weight: 700; background: transparent;")
        dhdr.addWidget(self.lbl_kw_title)

        self.lbl_kw_badge = QLabel("", detail_card)
        self.lbl_kw_badge.setFont(make_font(7.8, 600))
        self.lbl_kw_badge.setStyleSheet(
            f"background: {T.ACCENT_SOFT}; color: {T.ACCENT}; border-radius: 8px; padding: 1px 7px;"
        )
        dhdr.addWidget(self.lbl_kw_badge)
        dhdr.addStretch(1)

        self.btn_kw_copy = GhostButton(tr("复制"), detail_card)
        self.btn_kw_copy.setFixedHeight(26)
        self.btn_kw_copy.clicked.connect(self._copy_selected_help_keyword)
        dhdr.addWidget(self.btn_kw_copy)

        self.btn_kw_insert = SecondaryButton(tr("插入到当前输入"), detail_card)
        self.btn_kw_insert.setFixedHeight(26)
        self.btn_kw_insert.clicked.connect(self._insert_selected_help_keyword)
        dhdr.addWidget(self.btn_kw_insert)
        dv.addLayout(dhdr)

        self.lbl_kw_detail = QLabel("", detail_card)
        self.lbl_kw_detail.setWordWrap(True)
        self.lbl_kw_detail.setFont(make_font(T.FONT_CAPTION))
        self.lbl_kw_detail.setStyleSheet(f"color: {T.TEXT_2}; background: transparent;")
        dv.addWidget(self.lbl_kw_detail)

        self.lbl_kw_syntax = QLabel("", detail_card)
        self.lbl_kw_syntax.setFont(_mono_font(8.5))
        self.lbl_kw_syntax.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.lbl_kw_syntax.setStyleSheet(
            f"background: {T.SURFACE}; color: {T.TEXT}; border: 1px solid {T.LINE};"
            f" border-radius: 6px; padding: 5px 8px;"
        )
        dv.addWidget(self.lbl_kw_syntax)
        lay.addWidget(detail_card)

        self.kw_search_edit.textChanged.connect(lambda *_: self._refresh_help_table())
        self.kw_cat_combo.currentIndexChanged.connect(lambda *_: self._refresh_help_table())
        self.kw_table.currentCellChanged.connect(lambda row, *_: self._on_help_row_selected(row))
        self.kw_table.cellDoubleClicked.connect(lambda _r, _c: self._insert_selected_help_keyword())
        self._refresh_help_table()
        return page

    # ------------------------------------------------------------ 右栏：实时 .inp 预览

    def _build_preview_pane(self, parent: QWidget) -> QWidget:
        pane = QFrame(parent)
        pane.setMinimumWidth(340)
        pane.setObjectName("inpPreviewPane")
        pane.setStyleSheet(f"QFrame#inpPreviewPane {{ background: {T.SURFACE_SUNKEN}; border: none; }}")
        lay = QVBoxLayout(pane)
        lay.setContentsMargins(5, 12, 14, 12)
        lay.setSpacing(8)

        hdr = QHBoxLayout()
        hdr.setContentsMargins(0, 0, 0, 0)
        hdr.setSpacing(6)

        lbl = QLabel(tr("ORCA 输入预览"), pane)
        lbl.setFont(make_font(T.FONT_LABEL, 600))
        lbl.setStyleSheet(f"color: {T.TEXT}; background: transparent;")
        hdr.addWidget(lbl)

        self._sync_badge = QLabel(tr("实时同步"), pane)
        self._sync_badge.setFont(make_font(7.8, 500))
        self._sync_badge.setStyleSheet(
            f"background: {T.SUCCESS_SOFT}; color: {T.SUCCESS}; border-radius: 9px; padding: 1px 7px;"
        )
        hdr.addWidget(self._sync_badge)
        hdr.addStretch(1)

        self.chk_compact = QCheckBox(tr("紧凑模式"), pane)
        self.chk_compact.setFont(make_font(T.FONT_CAPTION))
        self.chk_compact.toggled.connect(self._on_compact_changed)
        hdr.addWidget(self.chk_compact)

        btn_copy = GhostButton(tr("复制"), pane)
        btn_copy.setFixedHeight(26)
        btn_copy.clicked.connect(self._copy_preview)
        hdr.addWidget(btn_copy)

        lay.addLayout(hdr)

        from .preview_edit import PreviewEdit
        self.summary_edit = PreviewEdit(pane)
        self.summary_edit.setFont(_mono_font(9.2))
        self.summary_edit.setStyleSheet(
            f"QPlainTextEdit {{ background: {T.SURFACE}; color: {T.TEXT};"
            f" border: 1px solid {T.LINE}; border-radius: 8px; padding: 8px; }}"
            f"QPlainTextEdit:focus {{ border: 1.5px solid {T.ACCENT}; }}"
        )
        lay.addWidget(self.summary_edit, 1)

        # 紧凑几何坐标预览区（不拖慢大分子）
        geom_card = self._geom_card = QFrame(pane)
        geom_card.setObjectName("geomPreviewCard")
        geom_card.setStyleSheet(
            f"QFrame#geomPreviewCard {{ background: {T.SURFACE};"
            f" border: 1px solid {T.LINE}; border-radius: 8px; }}"
        )
        gv = QVBoxLayout(geom_card)
        gv.setContentsMargins(10, 7, 10, 7)
        gv.setSpacing(4)

        gh = QHBoxLayout()
        gh.setContentsMargins(0, 0, 0, 0)
        self._geom_header_lbl = QLabel(tr("几何坐标块"), geom_card)
        self._geom_header_lbl.setFont(make_font(T.FONT_CAPTION, 600))
        self._geom_header_lbl.setStyleSheet(f"color: {T.TEXT_2}; background: transparent; border: none;")
        gh.addWidget(self._geom_header_lbl, 1)

        btn_full_geom = GhostButton(tr("查看完整坐标"), geom_card)
        btn_full_geom.setFixedHeight(22)
        btn_full_geom.clicked.connect(self._show_full_geometry)
        gh.addWidget(btn_full_geom)
        gv.addLayout(gh)

        self._geom_preview = QLabel("", geom_card)
        self._geom_preview.setMinimumWidth(0)
        self._geom_preview.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._geom_preview.setFont(_mono_font(8.2))
        self._geom_preview.setStyleSheet(f"color: {T.TEXT_3}; background: transparent; border: none;")
        self._geom_preview.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        gv.addWidget(self._geom_preview)
        lay.addWidget(geom_card)
        return pane

    def _dspin(self, default: float, decimals: int) -> QDoubleSpinBox:
        sp = QDoubleSpinBox()
        sp.setFixedHeight(28)
        sp.setDecimals(decimals)
        sp.setRange(-1e6, 1e6)
        sp.setValue(default)
        return sp

    # ------------------------------------------------------------ 信号与联动

    def _connect_signals(self) -> None:
        self.orca_version_combo.currentIndexChanged.connect(self._on_orca_version_changed)
        self.preset_combo.currentIndexChanged.connect(self._on_preset_changed)
        self.job_selector.currentIndexChanged.connect(self._on_job_selected)
        self.chain_preset_combo.currentIndexChanged.connect(self._on_chain_preset_changed)
        self.inherit_geom_check.toggled.connect(self._refresh_summary)
        self.task_combo.currentIndexChanged.connect(self._on_task_combo_changed)
        self.method_template_combo.currentIndexChanged.connect(self._on_method_template_changed)
        self.method_combo.currentIndexChanged.connect(self._on_method_changed)
        self.family_combo.currentIndexChanged.connect(self._on_family_changed)
        self.basis_combo.currentIndexChanged.connect(self._on_basis_changed)
        self.scf_combo.currentIndexChanged.connect(self._on_scf_changed)
        self.opt_combo.currentIndexChanged.connect(self._on_opt_changed)

        for w in (
            self.nprocs_spin, self.maxcore_spin, self.symmetry_combo,
            self.recalc_hess_spin, self.grid_combo,
            self.solvent_model_combo, self.solvent_combo,
            self.nroots_spin, self.dispersion_combo,
            self.scf_etol, self.scf_rtol, self.scf_diis, self.scf_maxdisk, self.scf_extra,
            # ORCA 6.1.1 扩展控件
            self.geom_maxiter_spin, self.geom_maxstep_spin, self.geom_trust_spin,
            self.geom_step_combo, self.geom_update_combo, self.geom_coordsys_combo,
            self.geom_inhess_combo,
            self.freq_temp_spin, self.freq_press_spin, self.freq_scale_spin,
            self.freq_cutoff_spin, self.freq_qrrho_combo,
            self.tddft_iroot_spin, self.tddft_maxdim_spin,
            self.irc_maxiter_spin, self.irc_dir_combo, self.irc_hess_combo,
            self.neb_nimages_spin,
            self.ref_type_combo, self.rel_combo, self.pno_combo, self.ri_combo,
            self.cpcm_eps_spin, self.cpcm_refrac_spin,
            self.scf_maxiter_spin, self.scf_strategy_combo, self.scf_guess_combo,
            self.print_level_combo,
        ):
            if hasattr(w, "currentIndexChanged"):
                w.currentIndexChanged.connect(self._refresh_summary)
            else:
                w.valueChanged.connect(self._refresh_summary)

        for tol_w in self._opt_tol_widgets.values():
            tol_w.valueChanged.connect(self._on_opt_tol_edited)

        self.chk_adv_task.toggled.connect(self._on_adv_task_toggled)
        self.chk_adv_method.toggled.connect(self._on_adv_method_toggled)
        self.chk_adv_solv.toggled.connect(self._on_adv_solv_toggled)
        self.chk_adv_res.toggled.connect(self._on_adv_res_toggled)
        self.solvent_combo.editTextChanged.connect(self._on_solvent_text_changed)
        self.geom_inhess_combo.currentIndexChanged.connect(
            lambda *_: self._inhess_file_row.setVisible(self.geom_inhess_combo.currentData() == "Read")
        )
        self.scf_guess_combo.currentIndexChanged.connect(
            lambda *_: self._moinp_row.setVisible(self.scf_guess_combo.currentData() == "MORead")
        )
        self.nprocs_spin.valueChanged.connect(lambda *_: self._update_mem_hint())
        self.maxcore_spin.valueChanged.connect(lambda *_: self._update_mem_hint())
        self.solvent_model_combo.currentIndexChanged.connect(self._on_solvent_model_combo)
        self.solvent_combo.currentTextChanged.connect(self._sync_quick_solvent_chips)

        for chk in (
            self.def2j_check, self.autoaux_check, self.finite_nuc_check,
            self.tda_check, self.tddft_triplets_check, self.tddft_donto_check,
            self.geom_numhess_check, self.opt_h_check, self.freeze_h_check,
            self.mass2016_check, self.neb_preopt_check, self.cpcm_draco_check,
            self.stability_check,
            self.rb_int,
        ):
            chk.toggled.connect(self._refresh_summary)

        for ed in (
            self.title_edit, self.extra_kw_edit,
            self.geom_inhess_name_edit, self.hybrid_hess_edit, self.ts_mode_edit,
            self.neb_end_edit, self.moinp_edit, self.broken_sym_edit,
        ):
            ed.textChanged.connect(self._refresh_summary)
        self.extra_blocks_edit.textChanged.connect(self._refresh_summary)

        self.charge_spin.valueChanged.connect(self._on_charge_mult_changed)
        self.mult_spin.valueChanged.connect(self._on_charge_mult_changed)
        self.summary_edit.textChanged.connect(self._on_summary_text_changed)

    def current_orca_version(self) -> str:
        return str(self.orca_version_combo.currentData() or DEFAULT_ORCA_VERSION)

    def _select_task_by_key(self, task_key: str) -> None:
        ti = self.task_combo.findData(task_key)
        if ti < 0:
            ti = self.task_combo.findData("optfreq")
        if ti >= 0:
            self.task_combo.blockSignals(True)
            self.task_combo.setCurrentIndex(ti)
            self.task_combo.blockSignals(False)

    def _select_basis_by_name(self, basis: str) -> None:
        basis = next((n for _, names in BASIS_FAMILIES for n in names
                      if n.casefold() == basis.strip().casefold()), basis)
        fi = basis_family_index(basis)
        fci = self.family_combo.findData(fi)
        if fci < 0:
            fi = basis_family_index(DEFAULT_BASIS)
            fci = max(0, self.family_combo.findData(fi))
        self.family_combo.blockSignals(True)
        self.family_combo.setCurrentIndex(fci)
        self.family_combo.blockSignals(False)
        self._populate_basis(fi, select_basis=basis)
        bi = self.basis_combo.findData(basis)
        if bi >= 0:
            self.basis_combo.blockSignals(True)
            self.basis_combo.setCurrentIndex(bi)
            self.basis_combo.blockSignals(False)

    def _refresh_version_constraints(self, *, allow_fallback: bool = True) -> None:
        ver = self.current_orca_version()
        fell_back = False

        cur_task = str(self.task_combo.currentData() or "optfreq")
        task_entries = [(lbl, key, TASK_MIN_VERSION.get(key)) for lbl, _kw, key in TASKS]
        fell_back |= _populate_versioned_combo(
            self.task_combo,
            task_entries,
            ver,
            preserve_data=cur_task,
            fallback_data="optfreq" if allow_fallback else None,
        )

        cur_method = str(self.method_combo.currentData() or self.method_combo.currentText() or "B3LYP")
        if allow_fallback and not version_supports(ver, METHOD_MIN_VERSION.get(cur_method)):
            self._select_method_by_name("B3LYP")
            fell_back = True
        else:
            self._populate_methods(select_name=cur_method)

        cur_fi = self.family_combo.currentData()
        if cur_fi is None:
            cur_fi = 0
        cur_basis = str(self.basis_combo.currentData() or DEFAULT_BASIS)
        self.family_combo.blockSignals(True)
        self.family_combo.clear()
        for fi, (fam, _) in enumerate(BASIS_FAMILIES):
            self.family_combo.addItem(option_text(fam), fi)
        self.family_combo.setCurrentIndex(cur_fi)
        self.family_combo.blockSignals(False)
        self._populate_basis(cur_fi, select_basis=cur_basis)

        cur_rel = str(self.rel_combo.currentData() or "")
        rel_entries = [(lbl, key, RELATIVISTIC_MIN_VERSION.get(key)) for lbl, key in RELATIVISTIC_OPTIONS]
        fell_back |= _populate_versioned_combo(
            self.rel_combo,
            rel_entries,
            ver,
            preserve_data=cur_rel,
            fallback_data="" if allow_fallback else None,
        )

        cur_scf = str(self.scf_strategy_combo.currentData() or "")
        scf_entries = [(lbl, key, SCF_STRATEGY_MIN_VERSION.get(key)) for lbl, key in SCF_STRATEGIES]
        fell_back |= _populate_versioned_combo(
            self.scf_strategy_combo,
            scf_entries,
            ver,
            preserve_data=cur_scf,
            fallback_data="" if allow_fallback else None,
        )

        self._version_fell_back = fell_back
        self._show_method_version()

    def _show_method_version(self):
        ver = self.current_orca_version()
        warning = getattr(self, "_preview_version_note", "")
        msg = tr("目标版本 ORCA {ver}", ver=ver)
        if getattr(self, "_version_fell_back", False):
            msg += tr(" · 已自动切换不兼容选项")
        self._method_ver_hint.setText(warning or msg)
        self._method_ver_hint.setToolTip(warning)
        if not hasattr(self,"_version_hint_style"):
            self._version_hint_style = self._method_ver_hint.styleSheet()
        self._method_ver_hint.setStyleSheet(
            f"background:{T.WARNING_SOFT};color:{T.WARNING_TEXT};border-radius:5px;padding:4px 7px;"
            if warning else self._version_hint_style)

    def _on_orca_version_changed(self, *_a) -> None:
        if self._summary_user_edited:
            self._refresh_version_constraints(allow_fallback=False)
            self._refresh_task_method_templates()
            self._refresh_version_marks()
            return
        self._refresh_version_constraints(allow_fallback=True)
        self._on_method_changed()
        self._on_task_changed()
        self._refresh_task_method_templates()
        self._force_refresh()

    def _populate_methods(self, select_name=None):
        names = [m for m, _ in METHODS]
        cur = select_name or str(self.method_combo.currentData() or self.method_combo.currentText() or "")
        ver = self.current_orca_version()
        entries = [(nm, nm, METHOD_MIN_VERSION.get(nm)) for nm in names]
        fallback = "B3LYP" if any(nm == "B3LYP" for nm in names) else None
        _populate_versioned_combo(
            self.method_combo,
            entries,
            ver,
            preserve_data=cur,
            fallback_data=fallback,
        )
        # A restored or explicitly selected draft retains the original method.
        idx = self.method_combo.findData(cur)
        if idx >= 0 and self.method_combo.currentIndex() != idx:
            self.method_combo.blockSignals(True)
            self.method_combo.setCurrentIndex(idx)
            self.method_combo.blockSignals(False)

    def _refresh_task_method_templates(self, task_key: str | None = None) -> None:
        """按当前计算任务刷新方法与基组页顶部的常用计算模板。"""
        tk = task_key or str(self.task_combo.currentData() or "optfreq")
        recs = recommended_templates_for_task(tk)
        self.method_template_combo.blockSignals(True)
        self.method_template_combo.clear()
        self.method_template_combo.addItem(tr("选择常用计算模板…"), None)
        for label, cfg in recs:
            self.method_template_combo.addItem(option_text(label), cfg)
        self.method_template_combo.setCurrentIndex(0)
        self.method_template_combo.blockSignals(False)

    def _on_method_template_changed(self, _idx: int) -> None:
        cfg = self.method_template_combo.currentData()
        if not cfg:
            return
        self._active_raw_template = None
        self._select_method_by_name(cfg["method"])
        disp = cfg.get("dispersion", "")
        di = self.dispersion_combo.findData(disp)
        self.dispersion_combo.blockSignals(True)
        self.dispersion_combo.setCurrentIndex(max(0, di))
        self.dispersion_combo.blockSignals(False)
        basis = cfg.get("basis")
        if basis:
            self._select_basis_by_name(basis)
        self._on_method_changed()
        self._validate_basis_covers()
        self._force_refresh()

    def _select_method_by_name(self, name: str) -> None:
        from .method_catalog import CANON, norm
        self._populate_methods(select_name=CANON.get(norm(name or ""), "B3LYP"))
        self.method_options.set_config({})

    def _apply_restored_memory_state(self, state: dict) -> bool:
        jobs = state.get("jobs")
        if not isinstance(jobs, list) or not jobs:
            return False
        saved_ver = state.get("orca_version")
        if saved_ver:
            vi = self.orca_version_combo.findData(normalize_orca_version(str(saved_ver)))
            if vi >= 0:
                self.orca_version_combo.blockSignals(True)
                self.orca_version_combo.setCurrentIndex(vi)
                self.orca_version_combo.blockSignals(False)
        self.chk_compact.blockSignals(True)
        self.chk_compact.setChecked(bool(state.get("compact", False)))
        self.chk_compact.blockSignals(False)
        self._jobs = copy.deepcopy(jobs)
        init_sym = self._initial.get("symmetry") or ""
        if init_sym and not self._jobs[0].get("symmetry"):
            self._jobs[0]["symmetry"] = init_sym
        if self._constraints and not self._jobs[0].get("constraints"):
            self._jobs[0]["constraints"] = list(self._constraints)
        self._active_job_idx = max(0, min(int(state.get("active_job_idx") or 0), len(self._jobs) - 1))
        self._rebuild_job_selector()
        self._load_job_into_controls(self._jobs[self._active_job_idx])
        if state.get("session_input") and self.structure.get("geometry_edited"):
            from .builder import with_current_coordinates
            updated=with_current_coordinates(state["session_input"],self.structure)
            state=dict(state,session_input=updated,raw_summary=updated)
        if state.get("session_input"):
            self._echo_baseline = self.collect_settings()
            self._verbatim_input = True
            self._geom_card.hide()
            state = dict(state, raw_summary=state["session_input"])
        if state.get("summary_user_edited") and state.get("raw_summary"):
            raw_s = str(state["raw_summary"])
            self._summary_user_edited = True
            self._updating_summary = True
            self.summary_edit.setPlainText(raw_s)
            self._updating_summary = False
            self._echo_baseline = self.collect_settings()
            self._parsed_controls = None
            self._sync_badge.setText(tr("已恢复上次编辑"))
            self._sync_badge.setStyleSheet(
                f"background: {T.ACCENT_SOFT}; color: {T.ACCENT}; border-radius: 9px; padding: 1px 7px;"
            )
        else:
            self._force_refresh()
        return True

    def _initial_sync(self) -> None:
        import re
        seed = self.structure.get("save_draft")
        if seed:
            # A save preview supplies editable defaults and geometry, not an
            # output-file echo. Keep the usual split form and geometry card.
            try:
                jobs = parse_inp_to_jobs(seed, default_nprocs=self._default_nprocs,
                                         default_maxcore=self._default_maxcore)
            except (ValueError, IndexError, TypeError, OverflowError):
                jobs = []
            simple = re.search(r"(?ims)^[ \t]*\*[ \t]*xyz[ \t]+[+-]?\d+[ \t]+\d+[^\n]*\n"
                               r"(.*?)^[ \t]*\*[ \t]*(?:#[^\n]*)?$", seed)
            if jobs:
                self._apply_restored_memory_state({"jobs":jobs})
            if jobs and len(jobs)==1 and simple and not re.search(r"(?im)^\s*\$new_job\b", seed):
                self._update_geom_preview(self.collect_settings())
                if self.structure.get("draft_edited"):
                    original = (seed[:simple.start()]+seed[simple.end():]).strip()
                    # Preserve comments, custom blocks and manual spelling on subsequent edits.
                    self.summary_edit.setPlainText(original)
                return
            self.summary_edit.setPlainText(seed)
            self._verbatim_input = True
            self._geom_card.hide()
            return

        # An explicit handoff takes precedence over a previous calculation on this document.
        original = self.structure.get("restored_input")
        if original:
            try:
                jobs = parse_inp_to_jobs(original, default_nprocs=self._default_nprocs,
                                         default_maxcore=self._default_maxcore)
            except (ValueError, IndexError, TypeError, OverflowError):
                jobs = []
            if not jobs:
                jobs = [self.collect_settings()]
            self._apply_restored_memory_state({"jobs": jobs, "summary_user_edited": True,
                                               "raw_summary": original})
            self._echo_baseline = self.collect_settings()
            self._verbatim_input = True
            self._geom_card.hide()
            self._sync_badge.setText(tr("还原原文"))
            self._sync_badge.setToolTip(tr("可直接编辑原文，或调整面板参数重新生成输入。"))
            return
        # A new job based on an output uses its final geometry and echoed settings.
        # Explicit edits made in this document take precedence over source defaults.
        source = self.structure.get("source_input")
        if source and not self._initial_saved_state:
            try:
                jobs = parse_inp_to_jobs(source, default_nprocs=self._default_nprocs,
                                         default_maxcore=self._default_maxcore)
            except (ValueError, IndexError, TypeError, OverflowError):
                jobs = []
            if jobs:
                if not re.search(r"(?im)^\s*\*\s*(?:xyz|xyzfile|int|gzmt)\b", source):
                    for job in jobs:
                        job.update(charge=self.structure["charge"], mult=self.structure["mult"])
                if self.structure.get("geometry_edited"):
                    jobs[0].update(charge=self.structure["charge"],mult=self.structure["mult"])
                if re.search(r"(?im)^[ \t]*\*[ \t]*(?:xyz|xyzfile|int)\b", source):
                    from .builder import with_current_coordinates
                    raw = with_current_coordinates(source, self.structure)
                    if raw:
                        self._apply_restored_memory_state({"jobs": jobs, "summary_user_edited": True, "raw_summary": raw})
                        self._verbatim_input = True
                        self._echo_baseline = self.collect_settings()
                        self._geom_card.hide()
                        self._sync_badge.setText(tr("已同步"))
                        return
                if self._apply_restored_memory_state({"jobs": jobs}):
                    return

        # 1) 优先恢复同一文件上次保存的计算参数记忆（GaussView 式记忆）
        restored = sanitize_memory_state_for_atoms(self._initial_saved_state, self.n_atoms)
        if restored is None and self._memory_source_path and not self.structure.get("vibration_geometry"):
            restored = load_file_job_memory(
                self._memory_source_path,
                n_atoms=self.n_atoms,
                store_path=self._memory_store_path,
            )
        # A saved input may contain directives not represented by controls.
        # Use its current contents before an older disk-only form snapshot.
        if (self._initial_saved_state is None and self._memory_source_path
                and Path(self._memory_source_path).suffix.lower() == ".inp"
                and Path(self._memory_source_path).is_file()):
            restored = None
        if restored:
            if self.structure.get("geometry_edited") and restored.get("jobs"):
                restored["jobs"][0].update(charge=self.structure.get("charge",0),mult=self.structure.get("mult",1))
            from .mixed_basis import atom_rule,signature
            for cfg in restored.get("jobs",[]):
                for assignment in cfg.get("custom_basis") or ():
                    if atom_rule(assignment) and assignment.get("signature")!=signature(self.structure):
                        assignment["stale"]=True
        if restored is not None and self._apply_restored_memory_state(restored):
            return

        # 2) 若打开的是已有 .inp 文件（首次打开无记忆），直接解析其完整计算设置与 $new_job 队列
        if self._memory_source_path:
            src_p = Path(self._memory_source_path)
            if src_p.suffix.lower() == ".inp" and src_p.is_file():
                try:
                    from core.textio import read_text
                    inp_source=read_text(src_p)[0].lstrip("\ufeff")
                    parsed_jobs = parse_inp_to_jobs(
                        inp_source,
                        default_nprocs=self._default_nprocs,
                        default_maxcore=self._default_maxcore,
                    )
                except OSError:
                    parsed_jobs = []
                if parsed_jobs:
                    from .builder import with_current_coordinates

                    raw = inp_source
                    if self.structure.get("geometry_edited"):
                        parsed_jobs[0].update(charge=self.structure["charge"],mult=self.structure["mult"])
                    if self.structure.get("external_geometry"):
                        # A user-selected replacement is authoritative. Inline the
                        # verified coordinates, never write the original missing path.
                        from core.orca_coordinates import HEADER
                        from .builder import build_geometry

                        head = HEADER.search(raw)
                        if head and head[1].lower() == "xyzfile":
                            raw=raw[:head.start()]+"\n".join(build_geometry(parsed_jobs[0],self.structure))+raw[head.end():]
                    if re.search(r"(?im)^[ \t]*\*[ \t]*(?:xyz|xyzfile|int|gzmt)\b", raw):
                        raw = with_current_coordinates(raw, self.structure)
                    else:
                        raw = None
                    if self._apply_restored_memory_state({"jobs": parsed_jobs, "active_job_idx": 0,
                                                          "summary_user_edited": bool(raw), "raw_summary": raw}):
                        if raw:
                            self._verbatim_input = True
                            self._echo_baseline = self.collect_settings()
                            self._geom_card.hide()
                        return

        # 3) 新结构文件默认任务类型设为最常用的几何优化+频率（Opt Freq）
        defaults = parse_route_defaults(self._initial.get("route"))
        method = defaults.get("method") or "B3LYP"
        basis = defaults.get("basis") or DEFAULT_BASIS
        raw_task = (self._initial.get("task") or "").strip().lower()
        task = raw_task if raw_task in TASK_INDEX_BY_KEY else "optfreq"
        init_sym = self._initial.get("symmetry") or ""

        self._select_method_by_name(method)
        self.method_options.set_config(defaults)

        self._select_task_by_key(task)
        self._refresh_task_method_templates(task)

        self._select_basis_by_name(basis)
        self._refresh_version_constraints(allow_fallback=False)

        if init_sym:
            si = self.symmetry_combo.findData(init_sym)
            if si >= 0:
                self.symmetry_combo.setCurrentIndex(si)

        self._on_method_changed()
        self._on_task_changed()
        self._on_scf_changed()
        self._on_opt_changed()
        self._refresh_solvent_card_meta()
        self._sync_quick_solvent_chips()
        self._jobs = [self.collect_settings()]
        self._active_job_idx = 0
        self._rebuild_job_selector()
        self._update_chain_controls()
        self._force_refresh()

    def _reset_defaults(self) -> None:
        self._syncing_controls = True
        self.chk_compact.setChecked(False)
        try:
            self.preset_combo.blockSignals(True)
            self.preset_combo.setCurrentIndex(0)
            self.preset_combo.blockSignals(False)
            self._aux_basis = ""
            self._aux_auto = True
            self._custom_basis = []
            self._constraints = []
            self._scan = None
            self.aux_label.setText(tr("未指定"))
            self.custom_label.setText(tr("未设置"))
            self.constraints_label.setText(tr("未设置"))
            self.scan_label.setText(tr("未定义"))
            self.dispersion_combo.setCurrentIndex(0)
            self.scf_combo.setCurrentIndex(0)
            for _chk in (
                self.chk_adv_task, self.chk_adv_method, self.chk_adv_solv, self.chk_adv_res,
            ):
                _chk.setChecked(False)
            self._opt_base_preset = "none"
            self.opt_combo.setCurrentIndex(0)
            self._fill_opt_tolerances(OPT_PRESET_THRESHOLDS["none"])
            self.grid_combo.setCurrentIndex(0)
            self.recalc_hess_spin.setValue(0)
            self.geom_maxiter_spin.setValue(self._default_geom_maxiter)
            self.geom_maxstep_spin.setValue(0.0)
            self.geom_trust_spin.setValue(0.0)
            self.geom_step_combo.setCurrentIndex(0)
            self.geom_update_combo.setCurrentIndex(0)
            self.geom_coordsys_combo.setCurrentIndex(0)
            self.geom_inhess_combo.setCurrentIndex(0)
            self.geom_inhess_name_edit.clear()
            self._inhess_file_row.hide()
            self.geom_numhess_check.setChecked(False)
            self.opt_h_check.setChecked(False)
            self.freeze_h_check.setChecked(False)
            self.hybrid_hess_edit.clear()
            self.ts_mode_edit.clear()
            self.freq_temp_spin.setValue(298.15)
            self.freq_press_spin.setValue(1.0)
            self.freq_scale_spin.setValue(1.0)
            self.freq_cutoff_spin.setValue(0.0)
            self.freq_qrrho_combo.setCurrentIndex(0)
            self.mass2016_check.setChecked(False)
            self.tddft_iroot_spin.setValue(0)
            self.tddft_maxdim_spin.setValue(0)
            self.tddft_triplets_check.setChecked(False)
            self.tddft_donto_check.setChecked(False)
            self.irc_maxiter_spin.setValue(0)
            self.irc_dir_combo.setCurrentIndex(0)
            self.irc_hess_combo.setCurrentIndex(0)
            self.neb_end_edit.clear()
            self.neb_nimages_spin.setValue(0)
            self.neb_preopt_check.setChecked(False)
            self.ref_type_combo.setCurrentIndex(0)
            self.rel_combo.setCurrentIndex(0)
            self.finite_nuc_check.setChecked(False)
            self.pno_combo.setCurrentIndex(0)
            self.ri_combo.setCurrentIndex(0)
            self.def2j_check.setChecked(False)
            self.autoaux_check.setChecked(False)
            self.cpcm_eps_spin.setValue(0.0)
            self.cpcm_refrac_spin.setValue(0.0)
            self.cpcm_draco_check.setChecked(False)
            self.scf_maxiter_spin.setValue(0)
            self.scf_strategy_combo.setCurrentIndex(0)
            self.scf_guess_combo.setCurrentIndex(0)
            self.moinp_edit.clear()
            self._moinp_row.hide()
            self.broken_sym_edit.clear()
            self.stability_check.setChecked(False)
            self.nprocs_spin.setValue(self._default_nprocs)
            self.maxcore_spin.setValue(self._default_maxcore)
            self.print_level_combo.setCurrentIndex(0)
            for chk in (
            ):
                chk.setChecked(False)
            self.tda_check.setChecked(False)
            self.inherit_geom_check.setChecked(True)
            self._seg_solv_model.set_current("", emit=True)
            self._seg_coord.set_current("xyz", emit=True)
            self.symmetry_combo.setCurrentIndex(0)
            self.title_edit.clear()
            self._restore_keyword_options({})
            self.extra_blocks_edit.clear()
            self._select_method_by_name("B3LYP")
            self._select_task_by_key("optfreq")
            self._refresh_task_method_templates("optfreq")
            self._select_basis_by_name(DEFAULT_BASIS)
            self._refresh_version_constraints(allow_fallback=False)
            self._on_method_changed()
            self._on_task_changed()
        finally:
            self._syncing_controls = False
        self._active_job_idx = 0
        self._active_raw_template = None
        self._jobs = [self.collect_settings()]
        self._rebuild_job_selector()
        self._update_chain_controls()
        self._force_refresh()
        self._memory_cleared_by_reset = True
        self._user_modified_any = False
        if self._memory_source_path:
            clear_file_job_memory(self._memory_source_path, store_path=self._memory_store_path)

    def _populate_basis(
        self,
        family_idx: int,
        *,
        select_basis: str | None = None,
        allow_fallback: bool = True,
    ) -> None:
        safe_fi = max(0, min(int(family_idx), len(BASIS_FAMILIES) - 1))
        _fam, names = BASIS_FAMILIES[safe_fi]
        cur = select_basis or str(self.basis_combo.currentData() or "")
        from .basis_panel import fill
        if select_basis and all(select_basis not in group for _, group in BASIS_FAMILIES):
            names = [*names, select_basis]
        fill(self.basis_combo, self.basis_advice.rank(names), cur)

    def _reload_preset_combo(self, select_tpl_name: str | None = None) -> None:
        self._user_templates = load_templates(self._templates_path)
        self.preset_combo.blockSignals(True)
        self.preset_combo.clear()
        self.preset_combo.addItem(tr("（手动配置）"), None)
        target_idx = 0
        for tpl in self._user_templates:
            tag = tr("★ [我的模板] {name}").format(name=tpl["name"])
            self.preset_combo.addItem(tag, {"__user_template__": tpl})
            if select_tpl_name and tpl["name"] == select_tpl_name:
                target_idx = self.preset_combo.count() - 1
        for label, cfg in PRESETS:
            self.preset_combo.addItem(option_text(label), cfg)
        self.preset_combo.setCurrentIndex(target_idx)
        self.preset_combo.blockSignals(False)

    def _apply_user_template(self, tpl: dict) -> None:
        kind = tpl.get("kind") or "structured"
        if kind == "raw":
            raw_tpl = str(tpl.get("raw_template") or "")
            self._verbatim_input = False
            self._geom_card.show()
            self._active_raw_template = raw_tpl
            self._echo_baseline = self.collect_settings()
            self._summary_user_edited = True
            self._updating_summary = True
            self.summary_edit.setPlainText(raw_tpl)
            self._updating_summary = False
            self._sync_badge.setText(tr("自定义模板"))
            self._sync_badge.setStyleSheet(
                f"background: {T.ACCENT_SOFT}; color: {T.ACCENT}; border-radius: 9px; padding: 1px 7px;"
            )
            return

        tpl_jobs = tpl.get("jobs") or []
        if not tpl_jobs:
            return
        self._active_raw_template = None
        base = self._sync_active_job()
        new_jobs: list[dict] = []
        for idx, spec in enumerate(tpl_jobs):
            merged = copy.deepcopy(base)
            merged.update(copy.deepcopy(spec))
            # 沿用当前分子的电荷/多重度（若模板未特别改变或首次打开），保留结构安全
            merged["charge"] = int(spec.get("charge", base.get("charge", 0)))
            merged["mult"] = max(1, int(spec.get("mult", base.get("mult", 1))))
            if idx == 0:
                merged["inherit_geometry"] = False
                merged["constraints"] = list(base.get("constraints") or [])
            else:
                merged["constraints"] = []
                merged["scan"] = None
            new_jobs.append(merged)
        self._jobs = new_jobs
        self._active_job_idx = 0
        self._rebuild_job_selector()
        self._load_job_into_controls(self._jobs[0])
        self._force_refresh()

    def _save_current_as_template(self, *, name: str | None = None) -> bool:
        self._sync_active_job()
        if name is None:
            default_name = (self.title_edit.text() or "").strip()
            if not default_name:
                j0 = self._jobs[0] if self._jobs else self.collect_settings()
                m = j0.get("method") or "B3LYP"
                b = j0.get("basis") or ""
                tk = TASK_KEYWORDS.get(j0.get("task") or "sp") or "SP"
                suffix = tr("（{n}步串联）").format(n=len(self._jobs)) if len(self._jobs) > 1 else ""
                default_name = f"{m}/{b} {tk}{suffix}" if b else f"{m} {tk}{suffix}"
            text, ok = QInputDialog.getText(
                self,
                tr("保存为输入文件模板"),
                tr("请输入模板名称（支持单任务、多任务 $new_job 及手动编辑内容）："),
                text=default_name,
            )
            if not ok or not text.strip():
                return False
            name = text.strip()

        from .mixed_basis import atom_rule
        if any(atom_rule(entry) for cfg in self._jobs for entry in cfg.get("custom_basis") or []):
            if QMessageBox.question(self, tr("混合基组"), tr("通用模板仅保留元素规则。忽略单原子和原子群规则并继续？"),
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return False
        existing_names = {t["name"] for t in self._user_templates}
        if name in existing_names and os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            ans = QMessageBox.question(
                self,
                tr("覆盖已有模板"),
                tr("模板「{name}」已存在，是否覆盖更新？").format(name=name),
            )
            if ans != QMessageBox.StandardButton.Yes:
                return False

        if self._summary_user_edited:
            raw_tpl = strip_geometry_from_inp(self.summary_edit.toPlainText())
            save_template(name, kind="raw", raw_template=raw_tpl, path=self._templates_path)
        else:
            save_template(name, kind="structured", jobs=self._jobs, path=self._templates_path)
        self._reload_preset_combo(select_tpl_name=name)
        self._sync_badge.setText(tr("已存为模板"))
        return True

    def _import_inp_as_template(self, *, inp_path: str | None = None, name: str | None = None) -> bool:
        if inp_path is None:
            inp_path, _ = QFileDialog.getOpenFileName(
                self, tr("选择要保存为模板的 ORCA 输入文件"), "", tr("ORCA 输入 (*.inp);;所有文件 (*)")
            )
        if not inp_path:
            return False
        try:
            raw_text = Path(inp_path).read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            QMessageBox.warning(self, tr("读取失败"), str(exc))
            return False
        raw_tpl = strip_geometry_from_inp(raw_text)
        if not raw_tpl.strip():
            return False
        if name is None:
            default_name = Path(inp_path).stem
            text, ok = QInputDialog.getText(
                self,
                tr("导入 .inp 为模板"),
                tr("已自动剥离原分子坐标，请为该模板命名："),
                text=default_name,
            )
            if not ok or not text.strip():
                return False
            name = text.strip()
        save_template(name, kind="raw", raw_template=raw_tpl, path=self._templates_path)
        self._reload_preset_combo(select_tpl_name=name)
        for tpl in self._user_templates:
            if tpl["name"] == name:
                self._apply_user_template(tpl)
                break
        return True

    def _delete_user_template(self, name: str) -> None:
        delete_template(name, path=self._templates_path)
        self._reload_preset_combo()

    def _show_template_menu(self) -> None:
        menu = QMenu(self)
        menu.addAction(tr("从已有 .inp 文件导入为模板…"), self._import_inp_as_template)
        if self._user_templates:
            menu.addSeparator()
            del_sub = menu.addMenu(tr("删除已保存模板"))
            for tpl in self._user_templates:
                nm = tpl["name"]
                del_sub.addAction(nm, lambda _=False, n=nm: self._delete_user_template(n))
        else:
            act_empty = menu.addAction(tr("（暂无已保存的个人模板）"))
            act_empty.setEnabled(False)
        menu.exec(self.btn_tpl_menu.mapToGlobal(self.btn_tpl_menu.rect().bottomLeft()))

    def _on_preset_changed(self, _idx: int) -> None:
        cfg = self.preset_combo.currentData()
        if not cfg:
            return
        if isinstance(cfg, dict) and "__user_template__" in cfg:
            self._apply_user_template(cfg["__user_template__"])
            return
        self._active_raw_template = None
        self._select_task_by_key(str(cfg.get("task") or "optfreq"))
        self._select_method_by_name(cfg["method"])
        disp = cfg.get("dispersion", "")
        di = self.dispersion_combo.findData(disp)
        self.dispersion_combo.blockSignals(True)
        self.dispersion_combo.setCurrentIndex(max(0, di))
        self.dispersion_combo.blockSignals(False)
        basis = cfg.get("basis")
        if basis:
            self._select_basis_by_name(basis)
        self._on_method_changed()
        self._refresh_task_method_templates()
        self._on_task_changed()
        self._validate_basis_covers()
        self._force_refresh()

    def _on_adv_task_toggled(self, *_a) -> None:
        self._task_adv_panel.setVisible(self.chk_adv_task.isChecked())
        self._on_task_changed()

    def _on_adv_method_toggled(self, *_a) -> None:
        self._method_adv_panel.setVisible(self.chk_adv_method.isChecked())
        self._refresh_summary()

    def _on_adv_solv_toggled(self, *_a) -> None:
        self._solv_adv_box.setVisible(self.chk_adv_solv.isChecked())
        self._refresh_summary()

    def _on_adv_res_toggled(self, *_a) -> None:
        self._res_adv_box.setVisible(self.chk_adv_res.isChecked())
        self._refresh_summary()

    def _on_task_combo_changed(self, *_a) -> None:
        # 切换任务类型时，自动收起任务页的「高级设置」，并刷新方法页的智能计算模板
        if not self._syncing_controls and self.chk_adv_task.isChecked():
            self.chk_adv_task.blockSignals(True)
            self.chk_adv_task.setChecked(False)
            self.chk_adv_task.blockSignals(False)
            self._task_adv_panel.hide()
        self._refresh_task_method_templates()
        self._on_task_changed()

    def _on_task_changed(self, *_a) -> None:
        key = self.task_combo.currentData()
        adv_task = self.chk_adv_task.isChecked()
        # 上方常规设置区（严格按任务展示精简项）
        self._opt_section.setVisible(key in _OPT_TASKS)
        self._ts_hint_lbl.setVisible(key in _TS_TASKS)
        self._freq_section.setVisible(key in _FREQ_TASKS)
        self.nroots_row.setVisible(key in _TD_TASKS)
        self._neb_section.setVisible(key in _NEB_TASKS)
        self.scan_row.setVisible(key in ("scan", "scants"))
        self.nmr_options.setVisible(key == "nmr")
        # 下方独立高级设置面板（展开时单列于复选框下方）
        self._task_adv_panel.setVisible(adv_task)
        self._geom_adv_box.setVisible(key in _OPT_TASKS)
        self._ts_extra_box.setVisible(key in _TS_TASKS)
        self._freq_adv_box.setVisible(key in _FREQ_TASKS)
        self._td_adv_box.setVisible(key in _TD_TASKS)
        self._irc_section.setVisible(key == "irc")
        self._neb_adv_box.setVisible(key in _NEB_TASKS)
        self._refresh_summary()

    def _browse_hess_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, tr("选择外部 Hessian 文件"), "", tr("ORCA Hessian (*.hess *.opt *.carthess);;所有文件 (*)")
        )
        if path:
            self.geom_inhess_name_edit.setText(Path(path).name)

    def _browse_neb_end_xyz(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, tr("选择 NEB 产物结构文件"), "", tr("分子结构 (*.xyz);;所有文件 (*)")
        )
        if path:
            self.neb_end_edit.setText(Path(path).name)

    def _browse_gbw_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, tr("选择初始轨道 .gbw 文件"), "", tr("ORCA 波函数 (*.gbw);;所有文件 (*)")
        )
        if path:
            self.moinp_edit.setText(Path(path).name)

    def _on_method_changed(self, *_a) -> None:
        name = str(self.method_combo.currentData() or self.method_combo.currentText())
        from .method_catalog import GROUPS, D3
        self.method_options.refresh()
        self._basis_hidden = method_is_composite(name)
        self._composite_banner.setText(tr("此方法无需单独选择轨道基组。") if GROUPS.get(name) in ("semi","ff")
            else tr("该复合方法已内置匹配基组与色散校正，无需另行指定基组。"))
        self.basis_widget.setVisible(not self._basis_hidden)
        self._composite_banner.setVisible(self._basis_hidden)
        self.dispersion_combo.setEnabled(not self._basis_hidden and name not in D3)
        self._rerank_basis()
        self._validate_basis_covers()
        self._refresh_summary()

    def _rerank_basis(self):
        if self.basis_combo.currentData():
            self._populate_basis(self.family_combo.currentData() or 0, select_basis=self.basis_combo.currentData())

    def _on_family_changed(self, idx: int) -> None:
        fi = self.family_combo.itemData(idx)
        self._populate_basis(int(fi if fi is not None else idx))
        self._validate_basis_covers()
        self._refresh_summary()

    def _on_basis_changed(self, *_a) -> None:
        self._validate_basis_covers()
        self._refresh_summary()

    def _on_scf_changed(self, *_a) -> None:
        self.scf_custom_frame.setVisible(self.scf_combo.currentData() == "custom")
        self._refresh_summary()

    def _fill_opt_tolerances(self, tols: dict[str, float]) -> None:
        for k, w in self._opt_tol_widgets.items():
            if k in tols:
                w.blockSignals(True)
                w.setValue(float(tols[k]))
                w.set_modified_highlight(False)
                w.blockSignals(False)

    def _current_opt_overrides(self) -> list[str]:
        base = OPT_PRESET_THRESHOLDS.get(self._opt_base_preset, OPT_PRESET_THRESHOLDS["none"])
        out: list[str] = []
        for k, w in self._opt_tol_widgets.items():
            val = float(w.value())
            bval = float(base[k])
            if abs(val - bval) > 1e-12 * max(1.0, abs(bval)):
                out.append(k)
        return out

    def _sync_opt_tol_highlights(self) -> list[str]:
        overrides = self._current_opt_overrides()
        ov_set = set(overrides)
        for k, w in self._opt_tol_widgets.items():
            w.set_modified_highlight(k in ov_set)
        return overrides

    def _reset_opt_tolerances_to_preset(self) -> None:
        base = OPT_PRESET_THRESHOLDS.get(self._opt_base_preset, OPT_PRESET_THRESHOLDS["none"])
        self._fill_opt_tolerances(base)
        if self.opt_combo.currentData() == "custom":
            idx = self.opt_combo.findData(self._opt_base_preset)
            if idx >= 0:
                self.opt_combo.blockSignals(True)
                self.opt_combo.setCurrentIndex(idx)
                self.opt_combo.blockSignals(False)
        self._refresh_summary()

    def _on_opt_changed(self, *_a) -> None:
        mode = str(self.opt_combo.currentData() or "none")
        if mode in OPT_PRESET_THRESHOLDS:
            self._opt_base_preset = mode
            if not self._syncing_controls:
                self._fill_opt_tolerances(OPT_PRESET_THRESHOLDS[mode])
        self._sync_opt_tol_highlights()
        self._refresh_summary()

    def _on_opt_tol_edited(self, *_a) -> None:
        if self._syncing_controls:
            return
        overrides = self._sync_opt_tol_highlights()
        cur_mode = str(self.opt_combo.currentData() or "none")
        if cur_mode == "none" and overrides:
            ci = self.opt_combo.findData("custom")
            if ci >= 0:
                self.opt_combo.blockSignals(True)
                self.opt_combo.setCurrentIndex(ci)
                self.opt_combo.blockSignals(False)
        elif cur_mode == "custom" and self._opt_base_preset == "none" and not overrides:
            ni = self.opt_combo.findData("none")
            if ni >= 0:
                self.opt_combo.blockSignals(True)
                self.opt_combo.setCurrentIndex(ni)
                self.opt_combo.blockSignals(False)
        self._refresh_summary()

    def _quick_switch_solution(self, model: str, solvent: str) -> None:
        self._on_seg_solvent_model(model)
        self._pick_quick_solvent(solvent)

    def _refresh_solvent_card_meta(self) -> None:
        model = str(self.solvent_model_combo.currentData() or "")
        self._solv_body_stack.setCurrentIndex(1 if model else 0)
        cur_solv = (self.solvent_combo.currentText() or "").strip()
        info = SOLVENT_INFO.get(cur_solv)
        if info:
            self._solvent_prop_lbl.setText(f"{option_text(info[0])} · ε = {info[1]:.2f} · n = {info[2]:.3f}")
        else:
            self._solvent_prop_lbl.setText("")

    def _on_solvent_text_changed(self, *_a) -> None:
        self._refresh_solvent_card_meta()
        self._refresh_summary()

    def _on_seg_solvent_model(self, model: str) -> None:
        idx = self.solvent_model_combo.findData(model)
        if idx >= 0:
            self.solvent_model_combo.setCurrentIndex(idx)

    def _on_solvent_model_combo(self, _idx: int) -> None:
        model = str(self.solvent_model_combo.currentData() or "")
        self._seg_solv_model.set_current(model, emit=False)
        self._refresh_solvent_card_meta()
        self._refresh_summary()

    def _pick_quick_solvent(self, name: str) -> None:
        idx = self.solvent_combo.findText(name)
        if idx >= 0:
            self.solvent_combo.setCurrentIndex(idx)
        self._sync_quick_solvent_chips()
        self._refresh_solvent_card_meta()

    def _sync_quick_solvent_chips(self, *_a) -> None:
        cur = self.solvent_combo.currentText()
        for name, btn in self._quick_solv_btns.items():
            btn.setChecked(name == cur)
        self._refresh_solvent_card_meta()

    def _on_seg_coord(self, key: str) -> None:
        if key == "int" and (
            self.structure.get("xyz_labels", self.structure["symbols"]) != self.structure["symbols"]
            or any(self.structure.get("xyz_annotations", []))
        ):
            self._seg_coord.set_current("xyz", emit=False)
            self.rb_none.setChecked(True)
            QMessageBox.warning(self, tr("坐标格式"), tr("片段、虚中心或同位素需要笛卡尔坐标。"))
            return
        if key == "int":
            self.rb_int.setChecked(True)
        else:
            self.rb_none.setChecked(True)
        self._refresh_summary()

    def _on_charge_mult_changed(self, *_a) -> None:
        self._validate_charge_mult()
        self._update_mol_badge()
        self._refresh_summary()

    def _update_mol_badge(self) -> None:
        syms = self.structure["symbols"]
        labels = self.structure.get("xyz_labels") or syms
        nuclei = [s for s, label in zip(syms, labels) if ":" not in label]
        formula = hill_formula(Counter(nuclei)) if nuclei else tr("空结构")
        from .builder import active_electrons

        ne = n_electrons(labels, self.charge_spin.value())
        explicit = active_electrons(
            labels,
            self.charge_spin.value(),
            str(self.basis_combo.currentData() or ""),
            self._custom_basis,
        )
        mult = self.mult_spin.value()
        spin_lbl = tr(_SPIN_NAMES[mult]) if mult in _SPIN_NAMES else tr("{mult} 重态", mult=mult)
        formula = display_formula(formula)
        fm = self._mol_formula.fontMetrics()
        self._mol_formula.setText(
            fm.elidedText(formula, Qt.ElideMiddle, max(52, min(176, self.width() - 840)))
        )
        self._mol_formula.setToolTip(formula)
        badge = tr("{n} 原子 · {ne} 电子", n=len(nuclei), ne=ne)
        if len(nuclei) != self.n_atoms:
            badge += tr(" · {n} 个虚中心", n=self.n_atoms - len(nuclei))
        self._mol_badge.setText(badge)
        self._spin_hint.setText(
            tr("{spin}（{ne} 电子）", spin=spin_lbl, ne=ne)
            if explicit == ne
            else tr("{spin} · 显式电子 {n}", spin=spin_lbl, n=explicit)
        )

    def _update_mem_hint(self) -> None:
        nprocs = int(self.nprocs_spin.value() or 1)
        mb = int(self.maxcore_spin.value())
        gb = (nprocs * mb) / 1024.0
        self._mem_total_lbl.setText(tr("总计约 {gb:.1f} GB").format(gb=gb))



    def _update_geom_preview(self, settings: dict) -> None:
        mode = "int" if settings.get("coord_mode") == "int" else "xyz"
        q = int(settings.get("charge") or 0)
        m = int(settings.get("mult") or 1)
        self._geom_header_lbl.setText(f"* {mode} {q} {m}   " + tr("（共 {n} 个原子）", n=self.n_atoms))
        lines = build_geometry(settings, self.structure)
        if len(lines) <= 6:
            preview = "\n".join(lines)
        else:
            preview = "\n".join(lines[:4] + [tr("  … 省略其余 {n} 个原子 …", n=self.n_atoms - 3), "*"])
        self._geom_preview.setText(preview)

    def _copy_preview(self) -> None:
        if getattr(self, "_echo_conflict", False) and not self._validate_all_jobs():
            return
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(self._final_text())
            self._sync_badge.setText(tr("已复制 .inp"))

    def _show_full_geometry(self) -> None:
        geom = "\n".join(build_geometry(self.collect_settings(), self.structure))
        dlg = getattr(self, "_full_geom_dlg", None)
        try:
            if dlg is not None and dlg.isVisible():
                dlg.set_text(geom)
                dlg.raise_()
                dlg.activateWindow()
                return
        except RuntimeError:
            dlg = None
        dlg = _FullGeomDialog(geom, self)
        self._full_geom_dlg = dlg
        dlg.destroyed.connect(lambda *_a: setattr(self, "_full_geom_dlg", None))
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    # ------------------------------------------------------------ 校验

    def _set_submit_enabled(self, enabled: bool) -> None:
        self.btn_generate.setEnabled(enabled)
        if self.btn_run is not None:
            self.btn_run.setEnabled(enabled)


    # ------------------------------------------------------------ 子对话框与原子群导入

    def _prefill_frozen_constraints(self) -> None:
        """打开输入文件构建器时，自动将当前冻结群（kind='geometry'）预同步为 ORCA %geom Constraints。"""
        from core.atom_groups import frozen_atom_indices
        frozen = sorted(frozen_atom_indices(self._atom_groups, self.n_atoms))
        if not frozen:
            return
        existing = set(self._constraints)
        for idx in frozen:
            line = f"{{ C {idx} C }}"
            if line not in existing:
                self._constraints.append(line)
                existing.add(line)
        self.constraints_label.setText(tr("已自动同步 {n} 条冻结约束", n=len(self._constraints)))

    def _import_constraints_from_groups(self) -> None:
        geom_atoms: set[int] = set()
        for g in self._atom_groups.values():
            if g.get("kind") == "geometry":
                geom_atoms.update(int(i) for i in g.get("atoms", ()))
        if not geom_atoms:
            # 兜底：若用户建了群但未改用途，导入全部群的原子并提示
            for g in self._atom_groups.values():
                geom_atoms.update(int(i) for i in g.get("atoms", ()))
        if not geom_atoms:
            return
        existing = set(self._constraints)
        for idx in sorted(geom_atoms):
            line = f"{{ C {idx} C }}"
            if line not in existing:
                self._constraints.append(line)
                existing.add(line)
        self.constraints_label.setText(tr("已设 {n} 条约束", n=len(self._constraints)))
        self._refresh_summary()

    def _open_aux(self) -> None:
        dlg = AuxBasisDialog(self._aux_basis, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._aux_basis = dlg.selected
            self._aux_auto = not bool(dlg.selected)
            self.aux_label.setText(self._aux_basis or tr("未指定"))
            self._refresh_summary()

    def _open_custom_basis(self, checked=False, *, element=None) -> None:
        from .mixed_basis import summary, read_section
        before = self.collect_settings()
        if self._summary_user_edited and self._echo_baseline is None:
            import re
            parts = re.split(r"(?im)^[ \t]*\$new_job\b[^\n]*\n?", self.summary_edit.toPlainText())
            if self._active_job_idx >= len(parts):
                self._echo_conflict = True
                return
            section = parts[self._active_job_idx]
            if re.search(r"(?im)^\s*\*\s*(xyz|int)\b", section):
                before["custom_basis"] = read_section(section)[0]
        dlg = CustomBasisDialog(
            self.structure, before.get("custom_basis"), self, primary=self.basis_combo.currentData(),
            method=self.method_combo.currentData(), version=self.current_orca_version(),
            pick_atoms=self._pick_atoms, owner_dialogs=[self], focus_element=element,
        )
        code = _run_pickable_dialog(dlg) if self._pick_atoms is not None else dlg.exec()
        if code == QDialog.DialogCode.Accepted:
            if self._summary_user_edited and self._echo_baseline is None:
                self._echo_baseline = before
            self._custom_basis = dlg.entries()
            self._rerank_basis()
            self.custom_label.setText(summary(self._custom_basis,self.structure["symbols"]))
            self._validate_basis_covers()
            self._refresh_summary()
        dlg.deleteLater()

    def _open_scan(self) -> None:
        dlg = ScanDialog(
            self.n_atoms, self.structure["symbols"], self._scan, self,
            coords=self._coords,
            pick_atoms=self._pick_atoms,
            owner_dialogs=[self],
            initial_atoms=(self._selected_atoms if self._scan is None else None),
        )
        code = _run_pickable_dialog(dlg) if self._pick_atoms is not None else dlg.exec()
        if code == QDialog.DialogCode.Accepted:
            self._scan = dlg.result()
            if self._scan:
                kind = {"D": "二面角", "A": "键角", "B": "键长"}[self._scan["kind"]]
                atoms = " ".join(str(a + 1) for a in self._scan["atoms"])
                self.scan_label.setText(
                    f"{kind} 原子 {atoms} · {self._scan['start']}→{self._scan['end']} "
                    f"× {self._scan['steps']} 步"
                )
            self._refresh_summary()

    def _open_constraints(self) -> None:
        dlg = ConstraintsDialog(
            self.n_atoms, self.structure["symbols"], self._constraints, self,
            coords=self._coords,
            pick_atoms=self._pick_atoms,
            owner_dialogs=[self],
            initial_atoms=(self._selected_atoms if not self._constraints else None),
        )
        code = _run_pickable_dialog(dlg) if self._pick_atoms is not None else dlg.exec()
        if code == QDialog.DialogCode.Accepted:
            self._constraints = dlg.result()
            self.constraints_label.setText(
                tr("已设 {n} 条约束", n=len(self._constraints)) if self._constraints else tr("未设置")
            )
            self._refresh_summary()


    def showEvent(self, event) -> None:
        self._close_finalized = False
        self._scheduler.add_listener(self._refresh_parallel_queue_table)
        super().showEvent(event)

    def _finalize_dialog_close(self, *, accepted: bool) -> None:
        if getattr(self, "_close_finalized", False):
            return
        self._close_finalized = True
        self._scheduler.remove_listener(self._refresh_parallel_queue_table)
        if accepted and getattr(self, "_run_started", False):
            # The successful save already persisted the source and target together.
            return
        if not self._memory_cleared_by_reset and (accepted or self._user_modified_any):
            extra = [self.saved_path] if hasattr(self, "saved_path") else []
            self._persist_job_memory(extra_paths=extra)

    def done(self, result: int) -> None:
        if getattr(getattr(self,"_launch_progress",None),"waiting",False):
            return
        self._finalize_dialog_close(accepted=(result == int(QDialog.DialogCode.Accepted)))
        super().done(result)

    def closeEvent(self, event) -> None:
        if getattr(self,"_launch_progress",None):
            event.ignore()
            return
        self._finalize_dialog_close(accepted=False)
        super().closeEvent(event)

    def _on_generate(self, *, run: bool = False) -> None:
        if getattr(self, "_generating", False):
            return
        from concurrent.futures import CancelledError
        self._generating = True
        self._launch_progress = None
        self._run_started=False
        self._monitor_failed=False
        self._pending_monitor=None
        self._written_stamp=None
        try:
            if run and not self.uses_ssh:
                from .launch_progress import LaunchProgress

                self._launch_progress = LaunchProgress(self)
            self._save_and_submit(run=run)
        except CancelledError:
            if self._launch_progress:
                self._launch_progress.pause()
            self.target_note.setText(tr("输入已保存，已取消启动。") if self._written_stamp else tr("已取消启动。"))
            self.target_note.show()
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, tr("无法启动计算") if run else tr("写入失败"), str(exc))
        finally:
            if self._launch_progress:
                self._launch_progress.dispose()
                self._launch_progress = None
            self._generating = False

    def _save_and_submit(self, *, run: bool) -> None:
        progress = self._launch_progress
        if run and not self._target_available(warn=True):
            return
        if progress:
            progress.stage(18,tr("正在检查计算设置…"))
        from contextlib import nullcontext
        with progress.measure("validation") if progress else nullcontext():
            if not self._validate_all_jobs(check_basis=run):
                return
            text = self._final_text()
            if run:
                from .builder import validate_centers
                validate_centers(text)
        if progress:
            progress.pause()
        suggested = self._suggested_input()
        with progress.measure("user_path") if progress else nullcontext():
            path, _ = QFileDialog.getSaveFileName(
                self, tr("保存 ORCA 输入"), suggested, tr("ORCA 输入 (*.inp);;所有文件 (*)"),
                options=QFileDialog.DontConfirmOverwrite
            )
        if not path:
            return
        if not path.lower().endswith(".inp"):
            path += ".inp"
        target = Path(path)
        from .overwrite import confirm
        approved = confirm(self, target, run=run and not self.uses_ssh, allow_queue=not run)
        if approved is None:
            return
        target = approved.path
        path = str(target)
        from .builder import relocate_references
        if not self.uses_ssh:
            text=relocate_references(text,self.structure.get("source_path"),target)
        if run and not self.uses_ssh:
            from core.esd import kind
            from core.esd_input import prepare
            if kind(text):
                if progress:
                    progress.stage(24, tr("正在核对 Hessian…"))
                    progress.run(lambda: prepare(text, target),phase="hessian")
                    progress.pause()
                else:
                    prepare(text, target)
        import file_output

        if progress:
            progress.stage(28, tr("正在保存输入文件…"))
            def write_input():
                result=file_output.export_inp(target,text,overwrite=True,target=approved.target)
                if result.ok:
                    approved.written(text)
                return result
            res=progress.run(write_input,phase="write",cancellable=False)
        else:
            res = file_output.export_inp(target, text, overwrite=True, target=approved.target)
        if not res.ok:
            QMessageBox.warning(self, tr("写入失败"), res.message)
            return
        if progress:
            progress.stage(46,tr("正在准备计算…"))
        try:
            if not progress:
                approved.written(text)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, tr("已写入，文件已变化"), str(exc))
            return
        self.saved_path = path
        self._written_stamp=approved.input_stamp
        self._input_written(path)
        self._memory_cleared_by_reset = False
        self._persist_job_memory(extra_paths=[path])
        if run and self.uses_ssh:
            self._submit_remote([(target, text)], expected={target: approved.input_stamp})
            return
        if run:
            if progress:
                progress.stage(58,tr("正在启动 ORCA…"))
            try:
                self._run_requested(path, overwrite=approved)
                self._run_started=True
            except (OSError, ValueError) as exc:
                if progress:
                    progress.pause()
                QMessageBox.warning(self, tr("输入已保存，启动失败"), f"{path}\n{exc}")
                return
            if progress:
                progress.finish()
        self.accept()


def build_dialog(parent, structure: dict, *, run_requested=None, pick_atoms=None, cluster_monitor=None,
                 initial_tab: str | None = None, memory_path: Path | None = None) -> QDialog:
    """对 UI 壳暴露的唯一入口：构建作业提交对话框（未 exec，由调用方决定）。"""
    return JobSubmitDialog(
        structure, parent=parent, run_requested=run_requested, pick_atoms=pick_atoms,
        initial_tab=initial_tab, memory_path=memory_path, cluster_monitor=cluster_monitor,
    )
