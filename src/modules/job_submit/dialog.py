# -*- coding: utf-8 -*-
"""job_submit.dialog —— ORCA 输入文件生成器（5 步标签页 + 右侧实时 .inp 预览）。

遵循计算化学真实撰写 ORCA .inp 的自然顺序：
  1. 任务（计算类型与按任务动态展示的条件参数；对称性/坐标格式/标题收于高级设置）
  2. 方法与基组（按任务智能推荐计算模板、电荷/多重度、方法、色散、基组、RI 加速与混合基组；SCF 收敛与积分网格收于高级设置）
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
from core.elements import hill_formula
from core.i18n import tr
from core.orca_scheduler import (
    find_orca_exe, get_shared_scheduler, set_shared_scheduler_interval,
    set_shared_scheduler_running,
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
    IRC_DIRECTIONS, IRC_INITHESS, METHOD_CATEGORIES, METHOD_MIN_VERSION, METHODS,
    MULTI_JOB_PRESETS, OPT_PRESET_THRESHOLDS, ORCA_VERSIONS, PNO_LEVELS, PRESETS,
    PRINT_LEVELS, QUICK_EXTRA_KEYWORDS, QUICK_SOLVENTS, REFERENCE_TYPES,
    RELATIVISTIC_MIN_VERSION, RELATIVISTIC_OPTIONS, RI_OPTIONS, SCF_GUESSES,
    SCF_STRATEGIES, SCF_STRATEGY_MIN_VERSION, SOLVENT_INFO, SOLVENTS, SOLVENT_MODELS,
    SYMMETRY, TASK_MIN_VERSION, TASKS, basis_covers, basis_family_index,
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

TASK_KEYWORDS = {key: kw for _label, kw, key in TASKS}
TASK_INDEX_BY_KEY = {key: i for i, (_l, _k, key) in enumerate(TASKS)}
_OPT_TASKS = {"opt", "copt", "lopt", "lopth", "optfreq", "optts", "opttsfreq", "scan", "scants"}
_FREQ_TASKS = {"freq", "numfreq", "optfreq", "opttsfreq"}
_TS_TASKS = {"optts", "opttsfreq", "scants"}
_TD_TASKS = {"tddft", "optci"}
_FGRID_W = 116  # 统一表单左列标签宽度，防止中文/英文关键词标签截断
_NEB_TASKS = {"neb", "nebci"}
_GEOM_PLACEHOLDER_RE = re.compile(r"^# <<< GEOMETRY_JOB_(\d+): .*? >>>$", re.MULTILINE)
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
        combo.addItem(label, data)
    model = combo.model()
    for label, data in incompat:
        combo.addItem(label, data)
        row = combo.count() - 1
        item = model.item(row) if hasattr(model, "item") else None
        if item is not None:
            item.setEnabled(False)
            item.setForeground(QBrush(QColor(T.TEXT_3)))

    fell_back = False
    target_idx = -1
    if preserve_data is not None:
        for i in range(len(compat)):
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


_BAD_SPIN_QSS = (
    f"QSpinBox {{ border: 1.5px solid {T.DANGER}; background: {T.DANGER_SOFT}; border-radius: 6px; }}"
)
_BAD_COMBO_QSS = (
    f"QComboBox {{ border: 1.5px solid {T.DANGER}; background: {T.DANGER_SOFT}; border-radius: 6px; }}"
)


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


def _mono_font(size: float = 9.0) -> QFont:
    f = QFont()
    try:
        f.setFamilies(list(T.MONO_FAMILIES))
    except AttributeError:
        f.setFamily("Cascadia Mono")
    f.setPointSizeF(size)
    return f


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
        self.setWindowTitle("完整几何坐标块预览")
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
        btn = PrimaryButton("关闭", self)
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


class JobSubmitDialog(QDialog):
    """ORCA 计算输入生成器：左侧 6 个一级平行标签 + 右侧实时 .inp 预览。"""

    def __init__(self, structure: dict, parent=None, *, run_requested=None,
                 pick_atoms=None, initial_tab: str | None = None,
                 memory_path: Path | None = None):
        super().__init__(parent)
        self.setWindowTitle(tr("创建 ORCA 输入文件"))
        self.resize(1080, 680)
        self.setMinimumSize(900, 560)
        self.setStyleSheet(
            f"QDialog {{ background: {T.SURFACE}; }}"
            " QWidget#jsTrans { background: transparent; border: none; }"
            f" QWidget#jsLeftPane {{ background: {T.SURFACE}; }}"
        )
        self._run_requested = run_requested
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
        self._filtered_help_entries: list[OrcaKeywordEntry] = []

        import file_output as _fo
        self._scheduler = get_shared_scheduler(
            inp_writer=lambda p, txt: _fo.export_inp(p, txt, overwrite=True)
        )

        self._build_ui()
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
            _set_task("nmr")
            nuc_lines = "\n".join(f"  Nuclei = all {el} {{ shift, ssall }}" for el in unique_elems)
            _add_block(f"%eprnmr\n{nuc_lines}\nend")
            target_tab = "resources"
        elif k_low == "spec:fluorescence":
            _set_task("tddft")
            _add_kw("Freq")
            _add_kw("ESD(FLUOR)")
            _add_block('%esd\n  GSHessian "gs.hess"\n  HessFlag VG\n  DoHT true\nend')
            target_tab = "resources"
        elif k_low == "spec:phosphorescence":
            _set_task("tddft")
            if not self.chk_adv_task.isChecked():
                self.chk_adv_task.setChecked(True)
            self._task_adv_panel.setVisible(True)
            self.tddft_triplets_check.setChecked(True)
            _add_kw("ESD(PHOSP)")
            _add_block("%tddft\n  DoSOC true\nend")
            _add_block('%esd\n  GSHessian "gs.hess"\n  TSHessian "ts.hess"\n  DoHT true\nend')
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

        lbl_pre = QLabel("快捷方案", top_bar)
        lbl_pre.setFont(make_font(T.FONT_LABEL, 600))
        lbl_pre.setStyleSheet(f"color: {T.TEXT_2}; background: transparent;")
        tb.addWidget(lbl_pre)

        self.preset_combo = QComboBox(top_bar)
        self.preset_combo.setFixedHeight(30)
        self.preset_combo.setMinimumWidth(240)
        tb.addWidget(self.preset_combo)

        self.btn_save_tpl = SecondaryButton(tr("存为模板"), top_bar)
        self.btn_save_tpl.setFixedHeight(28)
        self.btn_save_tpl.setToolTip(tr("将当前配置或手动编辑的输入文件保存为个人模板，下次一键复用"))
        self.btn_save_tpl.clicked.connect(self._save_current_as_template)
        tb.addWidget(self.btn_save_tpl)

        self.btn_tpl_menu = GhostButton(tr("模板管理 ▾"), top_bar)
        self.btn_tpl_menu.setFixedHeight(28)
        self.btn_tpl_menu.setToolTip(tr("从已有 .inp 导入为模板，或删除已保存的个人模板"))
        self.btn_tpl_menu.clicked.connect(self._show_template_menu)
        tb.addWidget(self.btn_tpl_menu)

        btn_reset = GhostButton("恢复默认", top_bar)
        btn_reset.setFixedHeight(28)
        btn_reset.clicked.connect(self._reset_defaults)
        tb.addWidget(btn_reset)

        self._reload_preset_combo()

        tb.addStretch(1)

        self._mol_badge = QLabel("", top_bar)
        self._mol_badge.setFixedHeight(28)
        self._mol_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._mol_badge.setFont(make_font(T.FONT_CAPTION, 500))
        self._mol_badge.setStyleSheet(
            f"background: {T.SURFACE_SUNKEN}; color: {T.TEXT_2};"
            f" border: 1px solid {T.LINE}; border-radius: 14px; padding: 0 12px;"
        )
        tb.addWidget(self._mol_badge)
        root.addWidget(top_bar)

        # ---- 2. 左右分栏主工作区（左：5 步标签配置 | 右：实时 .inp 预览） ----
        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        splitter.setHandleWidth(1)
        splitter.setStyleSheet(f"QSplitter::handle {{ background: {T.LINE}; }}")

        left_pane = QWidget(splitter)
        left_pane.setObjectName("jsLeftPane")
        left_pane.setMinimumWidth(520)
        left_lay = QVBoxLayout(left_pane)
        left_lay.setContentsMargins(16, 12, 16, 12)
        left_lay.setSpacing(10)

        self._tabs = SegmentedControl(
            [
                ("task", tr("任务")),
                ("method", tr("方法与基组")),
                ("solvent", tr("溶剂化")),
                ("resources", tr("资源与附加")),
                ("chain", tr("任务队列")),
                ("help", tr("使用帮助")),
            ],
            left_pane,
            compact=True,
        )
        self._tabs.set_current("task", emit=False)
        self._tabs.currentChanged.connect(self._on_tab_changed)
        left_lay.addWidget(self._tabs)

        self._stack = QStackedWidget(left_pane)
        self._tab_order = ("task", "method", "solvent", "resources", "chain", "help")
        self._stack.addWidget(self._wrap_scroll(self._build_tab_task()))
        self._stack.addWidget(self._wrap_scroll(self._build_tab_method()))
        self._stack.addWidget(self._wrap_scroll(self._build_tab_solvent()))
        self._stack.addWidget(self._wrap_scroll(self._build_tab_resources()))
        self._stack.addWidget(self._wrap_scroll(self._build_tab_chain()))
        self._stack.addWidget(self._build_tab_help())
        left_lay.addWidget(self._stack, 1)

        right_pane = self._build_preview_pane(splitter)
        splitter.addWidget(left_pane)
        splitter.addWidget(right_pane)
        splitter.setSizes([620, 460])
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

        self.btn_cancel = GhostButton("关闭", footer)
        self.btn_cancel.clicked.connect(self.reject)
        fb.addWidget(self.btn_cancel)

        self.btn_generate = PrimaryButton("生成 .inp", footer)
        self.btn_generate.setAutoDefault(False)
        self.btn_generate.clicked.connect(lambda: self._on_generate(run=False))
        fb.addWidget(self.btn_generate)

        self.btn_run = None
        if self._run_requested is not None:
            self.btn_run = SecondaryButton("保存并运行 ORCA", footer)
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
            self.btn_run.setToolTip("保存输入文件并立即启动实时作业监控")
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
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        sc.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        sc.viewport().setObjectName("jsTrans")
        sc.setWidget(page)
        return sc

    def _on_tab_changed(self, key: str) -> None:
        if key in self._tab_order:
            self._stack.setCurrentIndex(self._tab_order.index(key))

    # ------------------------------------------------------------ Tab 1: 任务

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
            self.orca_version_combo.addItem(v_lbl, v_key)
        vi_init = max(0, self.orca_version_combo.findData(self._initial["orca_version"]))
        self.orca_version_combo.setCurrentIndex(vi_init)
        form.add_row(tr("ORCA 版本"), self.orca_version_combo)

        self.task_combo = QComboBox(page)
        self.task_combo.setFixedHeight(32)
        for label, _kw, key in TASKS:
            self.task_combo.addItem(label, key)
        form.add_row("计算任务", self.task_combo)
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
        self.geom_maxiter_spin.setToolTip(
            tr("默认最大优化步数为 {n} 步（取 3 倍原子数与 50 的较大值）；等于默认步数时不在输入文件中写出。").format(
                n=self._default_geom_maxiter
            )
        )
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
        sv.addWidget(_section_label("势能面扫描坐标", self.scan_row))
        s_inner = QHBoxLayout()
        s_inner.setContentsMargins(0, 0, 0, 0)
        s_inner.setSpacing(8)
        self.scan_button = SecondaryButton("定义扫描坐标…", self.scan_row)
        self.scan_button.setFixedHeight(28)
        self.scan_button.clicked.connect(self._open_scan)
        self.scan_label = QLabel("未定义", self.scan_row)
        self.scan_label.setFont(make_font(T.FONT_CAPTION))
        self.scan_label.setStyleSheet(f"color: {T.TEXT_3}; background: transparent;")
        s_inner.addWidget(self.scan_button)
        s_inner.addWidget(self.scan_label, 1)
        sv.addLayout(s_inner)
        self.scan_row.hide()
        lay.addWidget(self.scan_row)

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
        self.title_edit.setPlaceholderText("可选，作为首行 # 注释写入输入文件")
        meta_form.add_row("作业标题", self.title_edit)

        self.rb_none = QRadioButton("Cartesian", self._task_adv_panel)
        self.rb_int = QRadioButton("Internal", self._task_adv_panel)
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
            self.symmetry_combo.addItem(label, key)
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
            self.opt_combo.addItem(label, key)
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
            self.geom_step_combo.addItem(lbl_s, key_s)
        opt_form.add_row(tr("优化步长算法"), self.geom_step_combo)

        self.geom_update_combo = QComboBox(self._geom_adv_box)
        self.geom_update_combo.setFixedHeight(28)
        for lbl_u, key_u in GEOM_UPDATERS:
            self.geom_update_combo.addItem(lbl_u, key_u)
        opt_form.add_row(tr("二阶导数更新"), self.geom_update_combo)

        self.geom_coordsys_combo = QComboBox(self._geom_adv_box)
        self.geom_coordsys_combo.setFixedHeight(28)
        for lbl_c, key_c in GEOM_COORDSYS:
            self.geom_coordsys_combo.addItem(lbl_c, key_c)
        opt_form.add_row(tr("优化坐标系"), self.geom_coordsys_combo)

        self.geom_inhess_combo = QComboBox(self._geom_adv_box)
        self.geom_inhess_combo.setFixedHeight(28)
        for lbl_h, key_h in GEOM_INHESS_OPTIONS:
            self.geom_inhess_combo.addItem(lbl_h, key_h)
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
            self.irc_dir_combo.addItem(lbl_d, key_d)
        iform.add_row(tr("追踪方向"), self.irc_dir_combo)
        self.irc_hess_combo = QComboBox(self._irc_section)
        self.irc_hess_combo.setFixedHeight(28)
        for lbl_ih, key_ih in IRC_INITHESS:
            self.irc_hess_combo.addItem(lbl_ih, key_ih)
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
        lay.setContentsMargins(2, 2, 10, 4)
        lay.setSpacing(8)
        lay.setAlignment(Qt.AlignmentFlag.AlignTop)

        # ---- 顶部单行：按任务类型智能推荐的计算模板（位于电子态上方） ----
        tpl_form = FormGrid(page, label_width=_FGRID_W)
        self.method_template_combo = QComboBox(page)
        self.method_template_combo.setFixedHeight(30)
        self.method_template_combo.setToolTip(tr("根据当前计算任务智能推荐方法与基组组合，选择后自动填充"))
        tpl_form.add_row(tr("计算模板"), self.method_template_combo)
        lay.addWidget(tpl_form)

        lay.addWidget(_hline(page))

        # 电子态（紧贴理论方法，符合化学直觉）
        lay.addWidget(_section_label("电子态（电荷与自旋）", page))
        state_row = QHBoxLayout()
        state_row.setContentsMargins(0, 0, 0, 0)
        state_row.setSpacing(10)

        lbl_q = QLabel("净电荷", page)
        lbl_q.setStyleSheet(f"color: {T.TEXT_2};")
        self.charge_spin = QSpinBox(page)
        self.charge_spin.setFixedSize(84, 30)
        self.charge_spin.setRange(-20, 20)
        self.charge_spin.setValue(self.structure["charge"])

        lbl_m = QLabel("多重度", page)
        lbl_m.setStyleSheet(f"color: {T.TEXT_2};")
        self.mult_spin = QSpinBox(page)
        self.mult_spin.setFixedSize(84, 30)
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
        lay.addWidget(_section_label("理论方法", page))

        self._method_ver_hint = QLabel("", page)
        self._method_ver_hint.setWordWrap(True)
        self._method_ver_hint.setFont(make_font(T.FONT_CAPTION))
        self._method_ver_hint.setStyleSheet(
            f"background: {T.SURFACE_ALT}; color: {T.TEXT_2}; border-radius: 6px; padding: 5px 9px;"
        )
        lay.addWidget(self._method_ver_hint)

        mform = FormGrid(page, label_width=_FGRID_W)
        self.method_combo = QComboBox(page)
        self.method_combo.setFixedHeight(30)
        mform.add_row("计算方法", self.method_combo)

        self.dispersion_combo = QComboBox(page)
        self.dispersion_combo.setFixedHeight(30)
        for lbl_dp, key_dp in DISPERSION_OPTIONS:
            self.dispersion_combo.addItem(lbl_dp, key_dp)
        mform.add_row("色散修正", self.dispersion_combo)
        lay.addWidget(mform)

        # 复合方法说明提示
        self._composite_banner = QLabel("该复合方法已内置匹配基组与色散修正，无需另行指定基组。", page)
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
        bv.setSpacing(8)
        bv.addWidget(_hline(self.basis_widget))
        bv.addWidget(_section_label("基组与加速拟合", self.basis_widget))

        bform = FormGrid(self.basis_widget, label_width=_FGRID_W)
        self.family_combo = QComboBox(self.basis_widget)
        self.family_combo.setFixedHeight(30)
        for fi, (fam, _names) in enumerate(BASIS_FAMILIES):
            self.family_combo.addItem(fam, fi)
        bform.add_row("基组家族", self.family_combo)

        self.basis_combo = QComboBox(self.basis_widget)
        self.basis_combo.setFixedHeight(30)
        bform.add_row("基组", self.basis_combo)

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
        self.custom_button = SecondaryButton(tr("自定义基组与赝势…"), cust_wrap)
        self.custom_button.setFixedHeight(28)
        self.custom_button.clicked.connect(self._open_custom_basis)
        self.custom_label = QLabel("未设置", cust_wrap)
        self.custom_label.setFont(make_font(T.FONT_CAPTION))
        self.custom_label.setStyleSheet(f"color: {T.TEXT_3}; background: transparent;")
        cr.addWidget(self.custom_button)
        cr.addWidget(self.custom_label, 1)
        bform.add_row("混合基组", cust_wrap)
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
        self.method_cat_combo = QComboBox(self._method_adv_panel)
        self.method_cat_combo.setFixedHeight(28)
        for cat_name, _items in METHOD_CATEGORIES:
            self.method_cat_combo.addItem(cat_name, cat_name)
        mform_adv.add_row(tr("方法分类筛选"), self.method_cat_combo)
        self._populate_methods(0)

        self.ref_type_combo = QComboBox(self._method_adv_panel)
        self.ref_type_combo.setFixedHeight(28)
        for lbl_rf, key_rf in REFERENCE_TYPES:
            self.ref_type_combo.addItem(lbl_rf, key_rf)
        mform_adv.add_row(tr("参考态 / 限制"), self.ref_type_combo)

        rel_wrap = QWidget(self._method_adv_panel)
        rel_lay = QHBoxLayout(rel_wrap)
        rel_lay.setContentsMargins(0, 0, 0, 0)
        rel_lay.setSpacing(8)
        self.rel_combo = QComboBox(rel_wrap)
        self.rel_combo.setFixedHeight(28)
        for lbl_rl, key_rl in RELATIVISTIC_OPTIONS:
            self.rel_combo.addItem(lbl_rl, key_rl)
        rel_lay.addWidget(self.rel_combo, 1)
        self.finite_nuc_check = ToggleSwitch(tr("有限核模型"), rel_wrap)
        rel_lay.addWidget(self.finite_nuc_check)
        mform_adv.add_row(tr("相对论哈密顿"), rel_wrap)

        self.pno_combo = QComboBox(self._method_adv_panel)
        self.pno_combo.setFixedHeight(28)
        for lbl_pn, key_pn in PNO_LEVELS:
            self.pno_combo.addItem(lbl_pn, key_pn)
        mform_adv.add_row(tr("局部相关精度"), self.pno_combo)

        self.ri_combo = QComboBox(self._method_adv_panel)
        self.ri_combo.setFixedHeight(28)
        for lbl_ri, key_ri in RI_OPTIONS:
            self.ri_combo.addItem(lbl_ri, key_ri)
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
            self.scf_combo.addItem(label, key)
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
            self.scf_strategy_combo.addItem(lbl_st, key_st)
        cform_adv.add_row(tr("收敛策略"), self.scf_strategy_combo)

        self.scf_guess_combo = QComboBox(self._method_adv_panel)
        self.scf_guess_combo.setFixedHeight(28)
        for lbl_g, key_g in SCF_GUESSES:
            self.scf_guess_combo.addItem(lbl_g, key_g)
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
        self.scf_etol = self._dspin(1e-6, 7)
        self.scf_rtol = self._dspin(1e-7, 9)
        self.scf_diis = self._dspin(1e-5, 8)
        self.scf_maxdisk = QSpinBox(self.scf_custom_frame)
        self.scf_maxdisk.setRange(0, 10_000)
        self.scf_maxdisk.setValue(0)
        self.scf_maxdisk.setSpecialValueText("默认")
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
        self._solv_state_badge = QLabel(tr("当前：气相真空"), hdr_bar)
        self._solv_state_badge.setFont(make_font(T.FONT_CAPTION, 500))
        self._solv_state_badge.setStyleSheet(
            f"background: {T.SURFACE}; color: {T.TEXT_2}; border: 1px solid {T.LINE};"
            f" border-radius: 9px; padding: 1px 9px;"
        )
        hdr_top.addWidget(self._solv_state_badge)
        hdr_lay.addLayout(hdr_top)

        self._seg_solv_model = SegmentedControl(
            [("", tr("气相")), ("CPCM", "CPCM"), ("SMD", "SMD")],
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

        self._solv_model_desc_lbl = QLabel("", self._solvent_picker_box)
        self._solv_model_desc_lbl.setWordWrap(True)
        self._solv_model_desc_lbl.setFont(make_font(T.FONT_CAPTION))
        self._solv_model_desc_lbl.setStyleSheet(
            f"background: {T.ACCENT_SOFT}; color: {T.ACCENT_TEXT_DARK};"
            f" border: 1px solid {T.ACCENT_BORDER}; border-radius: 7px; padding: 7px 10px;"
        )
        sv.addWidget(self._solv_model_desc_lbl)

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
            zh_nm = SOLVENT_INFO.get(name, (name, 0.0, 0.0))[0]
            btn = QPushButton(zh_nm, self._solvent_picker_box)
            btn.setCheckable(True)
            btn.setFixedHeight(28)
            btn.setToolTip(f"{zh_nm} ({name})")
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

        from core import settings as _settings
        def_nprocs = max(1, min(1024, int(_settings.get("default_nprocs", 16) or 16)))
        def_maxcore = max(128, min(1_000_000, int(_settings.get("default_maxcore_mb", 1500) or 1500)))
        self._default_nprocs = def_nprocs
        self._default_maxcore = def_maxcore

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
            self.print_level_combo.addItem(lbl_pl, key_pl)
        eform.add_row(tr("输出详略级别"), self.print_level_combo)

        self.extra_kw_edit = QLineEdit(page)
        self.extra_kw_edit.setFixedHeight(30)
        self.extra_kw_edit.setPlaceholderText(tr("追加到关键词行末尾，例如：SlowConv KDIIS PrintBasis"))
        eform.add_row(tr("附加关键词"), self.extra_kw_edit)
        lay.addWidget(eform)

        lay.addWidget(_hline(page))
        self.chk_adv_res = self._make_adv_checkbox(page)
        lay.addWidget(self.chk_adv_res)

        # 独立高级设置面板（波函数性质开关、快捷芯片与自定义输入块）
        self._res_adv_box = self._make_adv_panel(page)
        rv = QVBoxLayout(self._res_adv_box)
        rv.setContentsMargins(10, 10, 10, 10)
        rv.setSpacing(8)
        rv.addWidget(_section_label(tr("波函数性质与附加输入块"), self._res_adv_box))

        prop_grid = QGridLayout()
        prop_grid.setContentsMargins(0, 0, 0, 0)
        prop_grid.setHorizontalSpacing(10)
        prop_grid.setVerticalSpacing(4)
        self.chk_print_basis = ToggleSwitch(tr("输出基组参数"), self._res_adv_box)
        self.chk_print_mos = ToggleSwitch(tr("输出轨道系数"), self._res_adv_box)
        self.chk_keep_dens = ToggleSwitch(tr("保留电子密度"), self._res_adv_box)
        self.chk_output_aim = ToggleSwitch(tr("波函数拓扑文件"), self._res_adv_box)
        self.chk_pop_hirshfeld = ToggleSwitch("Hirshfeld", self._res_adv_box)
        self.chk_pop_chelpg = ToggleSwitch("CHELPG", self._res_adv_box)
        self.chk_pop_mayer = ToggleSwitch("Mayer", self._res_adv_box)
        self.chk_pop_npa = ToggleSwitch("NPA", self._res_adv_box)
        for idx_p, chk in enumerate((
            self.chk_print_basis, self.chk_print_mos, self.chk_keep_dens, self.chk_output_aim,
            self.chk_pop_hirshfeld, self.chk_pop_chelpg, self.chk_pop_mayer, self.chk_pop_npa,
        )):
            prop_grid.addWidget(chk, idx_p // 4, idx_p % 4)
        rv.addLayout(prop_grid)

        # 常用 ORCA 关键词快捷点选芯片
        kw_grid = QGridLayout()
        kw_grid.setContentsMargins(0, 0, 0, 0)
        kw_grid.setSpacing(4)
        for idx_k, (kw_tok, kw_tip) in enumerate(QUICK_EXTRA_KEYWORDS):
            btn_k = QPushButton(kw_tok, self._res_adv_box)
            btn_k.setFixedHeight(24)
            btn_k.setToolTip(kw_tip)
            btn_k.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_k.setStyleSheet(
                f"QPushButton {{ background: {T.SURFACE}; color: {T.TEXT_2};"
                f" border: 1px solid {T.LINE}; border-radius: 6px; padding: 0 6px; font-size: 11px; }}"
                f"QPushButton:hover {{ background: {T.ACCENT_SOFT}; color: {T.ACCENT}; border-color: {T.ACCENT_RING}; }}"
            )
            btn_k.clicked.connect(lambda _=False, tok=kw_tok: self._toggle_extra_keyword(tok))
            kw_grid.addWidget(btn_k, idx_k // 4, idx_k % 4)
        rv.addLayout(kw_grid)

        lbl_blk = QLabel(tr("附加输入块（可选）"), self._res_adv_box)
        lbl_blk.setFont(make_font(T.FONT_CAPTION))
        lbl_blk.setStyleSheet(f"color: {T.TEXT_2}; background: transparent;")
        rv.addWidget(lbl_blk)

        self.extra_blocks_edit = QPlainTextEdit(self._res_adv_box)
        self.extra_blocks_edit.setFont(_mono_font(8.8))
        self.extra_blocks_edit.setFixedHeight(104)
        self.extra_blocks_edit.setPlaceholderText("例如：\n%output\n  Print[P_Basis] 2\nend")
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
        self._seg_queue_mode.currentChanged.connect(
            lambda key: self._queue_mode_stack.setCurrentIndex(1 if key == "parallel" else 0)
        )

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
        self.job_selector = QComboBox(sel_wrap)
        self.job_selector.setFixedHeight(30)
        sel_row.addWidget(self.job_selector, 1)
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
        cform.add_row(tr("当前编辑步骤"), sel_wrap)

        self.chain_preset_combo = QComboBox(serial_page)
        self.chain_preset_combo.setFixedHeight(30)
        self.chain_preset_combo.addItem(tr("选择常用串联计算流程…"), None)
        for lbl_mp, jobs_mp in MULTI_JOB_PRESETS:
            self.chain_preset_combo.addItem(lbl_mp, jobs_mp)
        cform.add_row(tr("串联流程模板"), self.chain_preset_combo)
        slay.addWidget(cform)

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

        lay.addWidget(self._queue_mode_stack, 1)
        return page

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
            self.kw_cat_combo.addItem(cat_lbl, cat_key)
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
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)

        hdr = QHBoxLayout()
        hdr.setContentsMargins(0, 0, 0, 0)
        hdr.setSpacing(6)

        lbl = QLabel("ORCA 输入预览", pane)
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

        btn_copy = GhostButton("复制", pane)
        btn_copy.setFixedHeight(26)
        btn_copy.clicked.connect(self._copy_preview)
        hdr.addWidget(btn_copy)

        self._btn_resync = GhostButton("重新同步", pane)
        self._btn_resync.setFixedHeight(26)
        self._btn_resync.setEnabled(False)
        self._btn_resync.clicked.connect(self._force_refresh)
        hdr.addWidget(self._btn_resync)
        lay.addLayout(hdr)

        self.summary_edit = QPlainTextEdit(pane)
        self.summary_edit.setFont(_mono_font(9.2))
        self.summary_edit.setStyleSheet(
            f"QPlainTextEdit {{ background: {T.SURFACE}; color: {T.TEXT};"
            f" border: 1px solid {T.LINE}; border-radius: 8px; padding: 8px; }}"
            f"QPlainTextEdit:focus {{ border: 1.5px solid {T.ACCENT}; }}"
        )
        lay.addWidget(self.summary_edit, 1)

        # 紧凑几何坐标预览区（不拖慢大分子）
        geom_card = QFrame(pane)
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
        self._geom_header_lbl = QLabel("几何坐标块", geom_card)
        self._geom_header_lbl.setFont(make_font(T.FONT_CAPTION, 600))
        self._geom_header_lbl.setStyleSheet(f"color: {T.TEXT_2}; background: transparent; border: none;")
        gh.addWidget(self._geom_header_lbl, 1)

        btn_full_geom = GhostButton("查看完整坐标", geom_card)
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
        self.method_cat_combo.currentIndexChanged.connect(self._on_method_cat_changed)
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
            self.chk_print_basis, self.chk_print_mos, self.chk_keep_dens, self.chk_output_aim,
            self.chk_pop_hirshfeld, self.chk_pop_chelpg, self.chk_pop_mayer, self.chk_pop_npa,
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
        if bi < 0:
            fi = basis_family_index(DEFAULT_BASIS)
            fci = max(0, self.family_combo.findData(fi))
            self.family_combo.blockSignals(True)
            self.family_combo.setCurrentIndex(fci)
            self.family_combo.blockSignals(False)
            self._populate_basis(fi, select_basis=DEFAULT_BASIS)
            bi = self.basis_combo.findData(DEFAULT_BASIS)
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
            self._populate_methods(self.method_cat_combo.currentIndex(), select_name=cur_method)

        cur_fi = self.family_combo.currentData()
        if cur_fi is None:
            cur_fi = 0
        cur_basis = str(self.basis_combo.currentData() or DEFAULT_BASIS)
        fam_entries = [(fam, fi, BASIS_FAMILY_MIN_VERSION.get(fam)) for fi, (fam, _names) in enumerate(BASIS_FAMILIES)]
        fb_fam = _populate_versioned_combo(
            self.family_combo,
            fam_entries,
            ver,
            preserve_data=cur_fi,
            fallback_data=basis_family_index(DEFAULT_BASIS) if allow_fallback else None,
        )
        fell_back |= fb_fam
        new_fi = self.family_combo.currentData()
        if new_fi is None:
            new_fi = 0
        self._populate_basis(
            int(new_fi),
            select_basis=(DEFAULT_BASIS if (fb_fam and allow_fallback) else cur_basis),
            allow_fallback=allow_fallback,
        )
        if allow_fallback and not version_supports(ver, BASIS_MIN_VERSION.get(str(self.basis_combo.currentData() or ""))):
            self._select_basis_by_name(DEFAULT_BASIS)
            fell_back = True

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

        if version_supports(ver, DEFAULT_ORCA_VERSION):
            msg = tr("当前目标版本：ORCA 7.0（全部方法、基组与 SmartSCF 等新特性均可用）")
        else:
            msg = tr("当前目标版本：ORCA {ver}（低版本不可用选项已置灰并移至列表底部）").format(ver=ver)
            if fell_back:
                msg += tr(" · 已自动切换不兼容选项")
        self._method_ver_hint.setText(msg)

    def _on_orca_version_changed(self, *_a) -> None:
        self._refresh_version_constraints(allow_fallback=True)
        self._on_method_changed()
        self._on_task_changed()
        self._refresh_task_method_templates()
        self._force_refresh()

    def _populate_methods(self, cat_idx: int, select_name: str | None = None) -> None:
        _, names = METHOD_CATEGORIES[max(0, min(cat_idx, len(METHOD_CATEGORIES) - 1))]
        # 默认首项「常用推荐」将常用方法置顶并附带其余全部方法，免去普通用户切分类的麻烦
        if cat_idx == 0:
            seen = set(names)
            names = list(names) + [m for m, _ in METHODS if m not in seen]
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

    def _refresh_task_method_templates(self, task_key: str | None = None) -> None:
        """按当前计算任务刷新方法与基组页顶部的智能推荐「计算模板」。"""
        tk = task_key or str(self.task_combo.currentData() or "optfreq")
        recs = recommended_templates_for_task(tk)
        self.method_template_combo.blockSignals(True)
        self.method_template_combo.clear()
        self.method_template_combo.addItem(tr("按当前任务智能推荐…"), None)
        for label, cfg in recs:
            self.method_template_combo.addItem(label, cfg)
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
        """定位方法所属分类并选中该方法；不在推荐类中则自动切至对应分类或全部方法。"""
        upper = (name or "B3LYP").strip().upper()
        canonical = next((m for m, _ in METHODS if m.upper() == upper), "B3LYP")
        target_cat = len(METHOD_CATEGORIES) - 1
        for ci, (_cname, items) in enumerate(METHOD_CATEGORIES):
            if canonical in items:
                target_cat = ci
                break
        self.method_cat_combo.blockSignals(True)
        self.method_cat_combo.setCurrentIndex(target_cat)
        self.method_cat_combo.blockSignals(False)
        self._populate_methods(target_cat, select_name=canonical)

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
        self._jobs = copy.deepcopy(jobs)
        init_sym = self._initial.get("symmetry") or ""
        if init_sym and not self._jobs[0].get("symmetry"):
            self._jobs[0]["symmetry"] = init_sym
        if self._constraints and not self._jobs[0].get("constraints"):
            self._jobs[0]["constraints"] = list(self._constraints)
        self._active_job_idx = max(0, min(int(state.get("active_job_idx") or 0), len(self._jobs) - 1))
        self._rebuild_job_selector()
        self._load_job_into_controls(self._jobs[self._active_job_idx])
        if state.get("summary_user_edited") and state.get("raw_summary"):
            raw_s = str(state["raw_summary"])
            self._summary_user_edited = True
            self._updating_summary = True
            self.summary_edit.setPlainText(raw_s)
            self._updating_summary = False
            self._sync_badge.setText(tr("已恢复上次编辑"))
            self._sync_badge.setStyleSheet(
                f"background: {T.ACCENT_SOFT}; color: {T.ACCENT}; border-radius: 9px; padding: 1px 7px;"
            )
            self._btn_resync.setEnabled(True)
        else:
            self._force_refresh()
        return True

    def _initial_sync(self) -> None:
        # 1) 优先恢复同一文件上次保存的计算参数记忆（GaussView 式记忆）
        restored = sanitize_memory_state_for_atoms(self._initial_saved_state, self.n_atoms)
        if restored is None and self._memory_source_path:
            restored = load_file_job_memory(
                self._memory_source_path,
                n_atoms=self.n_atoms,
                store_path=self._memory_store_path,
            )
        if restored is not None and self._apply_restored_memory_state(restored):
            return

        # 2) 若打开的是已有 .inp 文件（首次打开无记忆），直接解析其完整计算设置与 $new_job 队列
        if self._memory_source_path:
            src_p = Path(self._memory_source_path)
            if src_p.suffix.lower() == ".inp" and src_p.is_file():
                try:
                    parsed_jobs = parse_inp_to_jobs(
                        src_p.read_text(encoding="utf-8", errors="replace"),
                        default_nprocs=self._default_nprocs,
                        default_maxcore=self._default_maxcore,
                    )
                except OSError:
                    parsed_jobs = []
                if parsed_jobs and self._apply_restored_memory_state({"jobs": parsed_jobs, "active_job_idx": 0}):
                    return

        # 3) 新结构文件默认任务类型设为最常用的几何优化+频率（Opt Freq）
        defaults = parse_route_defaults(self._initial.get("route"))
        method = defaults.get("method") or "B3LYP"
        basis = defaults.get("basis") or DEFAULT_BASIS
        raw_task = (self._initial.get("task") or "").strip().lower()
        task = raw_task if raw_task in TASK_INDEX_BY_KEY else "optfreq"
        init_sym = self._initial.get("symmetry") or ""

        self._select_method_by_name(method)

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
        try:
            self.preset_combo.blockSignals(True)
            self.preset_combo.setCurrentIndex(0)
            self.preset_combo.blockSignals(False)
            self._aux_basis = ""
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
                self.chk_print_basis, self.chk_print_mos, self.chk_keep_dens, self.chk_output_aim,
                self.chk_pop_hirshfeld, self.chk_pop_chelpg, self.chk_pop_mayer, self.chk_pop_npa,
            ):
                chk.setChecked(False)
            self.tda_check.setChecked(False)
            self.inherit_geom_check.setChecked(True)
            self._seg_solv_model.set_current("", emit=True)
            self._seg_coord.set_current("xyz", emit=True)
            self.symmetry_combo.setCurrentIndex(0)
            self.title_edit.clear()
            self.extra_kw_edit.clear()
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
        ver = self.current_orca_version()
        entries = [(nm, nm, BASIS_MIN_VERSION.get(nm)) for nm in names]
        fallback = (names[0] if names else None) if allow_fallback else None
        _populate_versioned_combo(
            self.basis_combo,
            entries,
            ver,
            preserve_data=cur,
            fallback_data=fallback,
        )

    def _on_method_cat_changed(self, idx: int) -> None:
        self._populate_methods(idx)
        self._on_method_changed()

    def _reload_preset_combo(self, select_tpl_name: str | None = None) -> None:
        self._user_templates = load_templates(self._templates_path)
        self.preset_combo.blockSignals(True)
        self.preset_combo.clear()
        self.preset_combo.addItem("（手动配置）", None)
        target_idx = 0
        for tpl in self._user_templates:
            tag = tr("★ [我的模板] {name}").format(name=tpl["name"])
            self.preset_combo.addItem(tag, {"__user_template__": tpl})
            if select_tpl_name and tpl["name"] == select_tpl_name:
                target_idx = self.preset_combo.count() - 1
        for label, cfg in PRESETS:
            self.preset_combo.addItem(label, cfg)
        self.preset_combo.setCurrentIndex(target_idx)
        self.preset_combo.blockSignals(False)

    def _apply_user_template(self, tpl: dict) -> None:
        kind = tpl.get("kind") or "structured"
        if kind == "raw":
            raw_tpl = str(tpl.get("raw_template") or "")
            self._active_raw_template = raw_tpl
            self._summary_user_edited = True
            self._updating_summary = True
            self.summary_edit.setPlainText(raw_tpl)
            self._updating_summary = False
            self._sync_badge.setText(tr("自定义模板"))
            self._sync_badge.setStyleSheet(
                f"background: {T.ACCENT_SOFT}; color: {T.ACCENT}; border-radius: 9px; padding: 1px 7px;"
            )
            self._btn_resync.setEnabled(True)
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

    def _toggle_extra_keyword(self, token: str) -> None:
        toks = self.extra_kw_edit.text().split()
        if token in toks:
            toks = [t for t in toks if t != token]
        else:
            toks.append(token)
        self.extra_kw_edit.setText(" ".join(toks))

    def _on_method_changed(self, *_a) -> None:
        name = str(self.method_combo.currentData() or self.method_combo.currentText())
        self._basis_hidden = method_is_composite(name)
        self.basis_widget.setVisible(not self._basis_hidden)
        self._composite_banner.setVisible(self._basis_hidden)
        self.dispersion_combo.setEnabled(not self._basis_hidden)
        self._validate_basis_covers()
        self._refresh_summary()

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
        if not model:
            self._solv_state_badge.setText(tr("当前：气相真空"))
            self._solv_state_badge.setStyleSheet(
                f"background: {T.SURFACE}; color: {T.TEXT_2}; border: 1px solid {T.LINE};"
                f" border-radius: 9px; padding: 1px 9px;"
            )
            return
        zh_nm = info[0] if info else (cur_solv or tr("未指定"))
        self._solv_state_badge.setText(f"{model} · {zh_nm}")
        self._solv_state_badge.setStyleSheet(
            f"background: {T.ACCENT_SOFT}; color: {T.ACCENT_TEXT_DARK}; border: 1px solid {T.ACCENT_BORDER};"
            f" border-radius: 9px; padding: 1px 9px; font-weight: 600;"
        )
        if model == "SMD":
            self._solv_model_desc_lbl.setText(
                tr("基于电子密度的通用溶剂化自由能模型：同时包含静电极化与空穴-色散-溶剂结构重排非静电项，适合精确计算溶液相自由能。")
            )
        else:
            self._solv_model_desc_lbl.setText(
                tr("导体类极化连续介质模型：数值平滑、收敛极快，适合常规溶液相几何结构优化、振动频率分析与激发态光谱计算。")
            )
        if info:
            self._solvent_prop_lbl.setText(f"{info[0]} · ε = {info[1]:.2f} · n = {info[2]:.3f}")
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
        formula = hill_formula(Counter(syms)) if syms else "空结构"
        ne = n_electrons(syms, self.charge_spin.value())
        mult = self.mult_spin.value()
        spin_lbl = _SPIN_NAMES.get(mult, f"{mult} 重态")
        self._mol_badge.setText(f"{formula} · {self.n_atoms} 原子 · {ne} 电子")
        self._spin_hint.setText(f"{spin_lbl}（{ne} 电子）")

    def _update_mem_hint(self) -> None:
        nprocs = int(self.nprocs_spin.value() or 1)
        mb = int(self.maxcore_spin.value())
        gb = (nprocs * mb) / 1024.0
        self._mem_total_lbl.setText(tr("总计约 {gb:.1f} GB").format(gb=gb))

    def _on_summary_text_changed(self, *_a) -> None:
        if self._updating_summary:
            return
        self._user_modified_any = True
        self._memory_cleared_by_reset = False
        self._summary_user_edited = True
        self._sync_badge.setText(tr("已手动编辑"))
        self._sync_badge.setStyleSheet(
            f"background: {T.WARNING_SOFT}; color: {T.ORANGE_ACCENT}; border-radius: 9px; padding: 1px 7px;"
        )
        self._btn_resync.setEnabled(True)

    def _force_refresh(self) -> None:
        self._active_raw_template = None
        self._summary_user_edited = False
        self._sync_badge.setText(tr("实时同步"))
        self._sync_badge.setStyleSheet(
            f"background: {T.SUCCESS_SOFT}; color: {T.SUCCESS}; border-radius: 9px; padding: 1px 7px;"
        )
        self._btn_resync.setEnabled(False)
        self._refresh_summary()

    def _refresh_summary(self, *_a) -> None:
        if self._syncing_controls:
            return
        self._user_modified_any = True
        self._memory_cleared_by_reset = False
        settings = self._sync_active_job()
        self._update_geom_preview(settings)
        if self._summary_user_edited:
            return
        self._updating_summary = True
        self.summary_edit.setPlainText(build_multi_job_summary(self._jobs, self.n_atoms))
        self._updating_summary = False

    # ------------------------------------------------------------ 多任务串联（$new_job）

    def _job_display_label(self, idx: int, cfg: dict) -> str:
        task_key = cfg.get("task") or "sp"
        task_kw = TASK_KEYWORDS.get(task_key) or (task_key.upper() if task_key else "SP")
        method = (cfg.get("method") or "B3LYP").strip()
        basis = (cfg.get("basis") or "").strip()
        lvl = f"{method}/{basis}" if basis else method
        return tr("任务 {idx} · {task} ({lvl})").format(idx=idx + 1, task=task_kw, lvl=lvl)

    def _sync_active_job(self) -> dict:
        settings = self.collect_settings()
        if not self._jobs:
            self._jobs = [settings]
            self._active_job_idx = 0
        else:
            idx = max(0, min(self._active_job_idx, len(self._jobs) - 1))
            self._active_job_idx = idx
            self._jobs[idx] = settings
        if self.job_selector.count() == len(self._jobs):
            lbl = self._job_display_label(self._active_job_idx, settings)
            self.job_selector.setItemText(self._active_job_idx, lbl)
            if self.serial_step_list.count() == len(self._jobs):
                it = self.serial_step_list.item(self._active_job_idx)
                if it is not None:
                    it.setText(lbl)
        return settings

    def _rebuild_job_selector(self) -> None:
        self.job_selector.blockSignals(True)
        self.serial_step_list.blockSignals(True)
        self.job_selector.clear()
        self.serial_step_list.clear()
        for i, cfg in enumerate(self._jobs):
            lbl = self._job_display_label(i, cfg)
            self.job_selector.addItem(lbl, i)
            self.serial_step_list.addItem(lbl)
        if self._jobs:
            self._active_job_idx = max(0, min(self._active_job_idx, len(self._jobs) - 1))
            self.job_selector.setCurrentIndex(self._active_job_idx)
            self.serial_step_list.setCurrentRow(self._active_job_idx)
        self.serial_step_list.blockSignals(False)
        self.job_selector.blockSignals(False)

    def _on_serial_list_clicked(self, row: int) -> None:
        if 0 <= row < self.job_selector.count() and row != self.job_selector.currentIndex():
            self.job_selector.setCurrentIndex(row)

    # ------------------------------------------------------------ 多作业动态并联调度（合并至「任务队列」）

    def _enqueue_current_input_to_scheduler(self) -> None:
        if not self._validate_all_jobs():
            return
        text = self._final_text()
        active_queued_paths = {
            os.path.normcase(os.path.abspath(str(j.inp_path)))
            for j in self._scheduler.jobs
            if j.status in ("queued", "running")
        }
        suggested = self.structure.get("suggested_input", "job.inp")
        sug_p = Path(suggested)
        seq = 2
        while os.path.normcase(os.path.abspath(str(sug_p))) in active_queued_paths:
            sug_p = Path(suggested).with_name(f"{Path(suggested).stem}_{seq}{Path(suggested).suffix or '.inp'}")
            seq += 1
        path, _ = QFileDialog.getSaveFileName(
            self, tr("保存输入文件并加入动态调度队列"), str(sug_p), tr("ORCA 输入 (*.inp);;所有文件 (*)")
        )
        if not path:
            return
        if not path.lower().endswith(".inp"):
            path += ".inp"
        if os.path.normcase(os.path.abspath(path)) in active_queued_paths:
            QMessageBox.warning(
                self,
                tr("文件已在调度队列中"),
                tr("该输入文件正处于排队或运行状态，请另存为新文件名以免覆盖待运行输入。"),
            )
            return
        import file_output
        res = file_output.export_inp(Path(path), text, overwrite=True)
        if not res.ok:
            QMessageBox.warning(self, tr("写入失败"), res.message)
            return
        self._persist_job_memory(extra_paths=[path])
        self._scheduler.add_job(
            path,
            override=self.chk_sched_override.isChecked(),
            nprocs=self.spin_sched_job_cores.value(),
            maxcore_mb=self.spin_sched_job_mem.value(),
        )
        self._refresh_parallel_queue_table()

    def _add_files_to_scheduler(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self, tr("选择要加入动态调度队列的输入文件"), "", tr("ORCA 输入 (*.inp);;所有文件 (*)")
        )
        for p in paths:
            self._scheduler.add_job(
                p,
                override=self.chk_sched_override.isChecked(),
                nprocs=self.spin_sched_job_cores.value(),
                maxcore_mb=self.spin_sched_job_mem.value(),
            )
        self._refresh_parallel_queue_table()

    def _toggle_parallel_scheduler(self) -> None:
        from core import settings as _settings
        if not self._scheduler.is_running:
            if not find_orca_exe():
                exe, _ = QFileDialog.getOpenFileName(
                    self, tr("指定 ORCA 可执行文件"), "", "ORCA (orca.exe orca);;All Files (*)"
                )
                if not exe:
                    return
                _settings.set("orca_exe", exe)
            set_shared_scheduler_running(True)
        else:
            set_shared_scheduler_running(False)
        self._refresh_parallel_queue_table()

    def _move_sched_row(self, delta: int) -> None:
        row = self.sched_table.currentRow()
        if row < 0:
            return
        new_row = self._scheduler.move_job(row, delta)
        self._refresh_parallel_queue_table()
        if 0 <= new_row < self.sched_table.rowCount():
            self.sched_table.selectRow(new_row)

    def _cancel_sched_row(self) -> None:
        row = self.sched_table.currentRow()
        if row < 0:
            return
        if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            ans = QMessageBox.question(
                self, tr("终止作业"), tr("确定终止所选作业吗？正在运行的进程将被停止。"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            if ans != QMessageBox.StandardButton.Yes:
                return
        self._scheduler.cancel_job(row)
        self._refresh_parallel_queue_table()

    def _remove_sched_row(self) -> None:
        row = self.sched_table.currentRow()
        if row < 0:
            return
        self._scheduler.remove_job(row)
        self._refresh_parallel_queue_table()

    def _refresh_parallel_queue_table(self) -> None:
        if not hasattr(self, "sched_table"):
            return
        self.btn_sched_toggle.setText(
            tr("暂停动态调度") if self._scheduler.is_running else tr("启动动态调度")
        )
        used_c, used_m = self._scheduler.used_resources()
        self.lbl_sched_usage.setText(
            tr("占用：{uc}/{mc} 核 · {um}/{mm} MB").format(
                uc=used_c, mc=self._scheduler.max_cores,
                um=used_m, mm=self._scheduler.max_memory_mb,
            )
        )
        status_map = {
            "queued": tr("排队中"),
            "running": tr("运行中"),
            "done": tr("已完成"),
            "failed": tr("失败"),
            "cancelled": tr("已取消"),
        }
        self.sched_table.setRowCount(len(self._scheduler.jobs))
        for i, job in enumerate(self._scheduler.jobs):
            vals = (
                job.inp_path.name,
                f"{job.nprocs}",
                f"{job.maxcore_mb} MB",
                f"{job.total_mem_mb} MB",
                status_map.get(job.status, job.status),
            )
            for c, txt in enumerate(vals):
                it = QTableWidgetItem(txt)
                it.setTextAlignment(
                    Qt.AlignmentFlag.AlignCenter if c > 0
                    else (Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                )
                self.sched_table.setItem(i, c, it)

    # ------------------------------------------------------------ 使用帮助（第 6 标签页）

    def _refresh_help_table(self) -> None:
        query = self.kw_search_edit.text() if hasattr(self, "kw_search_edit") else ""
        cat = str(self.kw_cat_combo.currentData() or "all") if hasattr(self, "kw_cat_combo") else "all"
        entries = filter_orca_keywords(query, cat)
        self._filtered_help_entries = entries
        self.lbl_kw_count.setText(tr("共 {n} 条").format(n=len(entries)))
        self.kw_table.blockSignals(True)
        self.kw_table.setRowCount(len(entries))
        for r, entry in enumerate(entries):
            it_kw = QTableWidgetItem(entry.keyword)
            it_kw.setFont(_mono_font(8.8))
            it_cat = QTableWidgetItem(CATEGORY_LABEL_BY_KEY.get(entry.category, entry.category))
            it_sum = QTableWidgetItem(entry.summary)
            self.kw_table.setItem(r, 0, it_kw)
            self.kw_table.setItem(r, 1, it_cat)
            self.kw_table.setItem(r, 2, it_sum)
        self.kw_table.blockSignals(False)
        if entries:
            self.kw_table.selectRow(0)
            self._on_help_row_selected(0)
        else:
            self._on_help_row_selected(-1)

    def _selected_help_entry(self) -> OrcaKeywordEntry | None:
        row = self.kw_table.currentRow()
        if 0 <= row < len(self._filtered_help_entries):
            return self._filtered_help_entries[row]
        return None

    def _on_help_row_selected(self, row: int) -> None:
        if not (0 <= row < len(self._filtered_help_entries)):
            self.lbl_kw_title.setText(tr("未找到匹配的关键词"))
            self.lbl_kw_badge.setText("")
            self.lbl_kw_detail.setText(tr("请尝试更换搜索词或切换至「全部分类」。"))
            self.lbl_kw_syntax.setText("")
            self.btn_kw_insert.setEnabled(False)
            self.btn_kw_copy.setEnabled(False)
            return
        entry = self._filtered_help_entries[row]
        self.lbl_kw_title.setText(entry.keyword)
        self.lbl_kw_badge.setText(
            tr("行内关键词") if entry.placement == "bang" else tr("输入块指令")
        )
        self.lbl_kw_detail.setText(entry.detail)
        syntax_preview = f"! ... {entry.insert_text}" if entry.placement == "bang" else entry.insert_text
        self.lbl_kw_syntax.setText(syntax_preview)
        self.btn_kw_insert.setEnabled(True)
        self.btn_kw_copy.setEnabled(True)

    def _copy_selected_help_keyword(self) -> None:
        entry = self._selected_help_entry()
        if entry is None:
            return
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(entry.insert_text)
            self._sync_badge.setText(tr("已复制关键词"))

    def _insert_selected_help_keyword(self) -> None:
        entry = self._selected_help_entry()
        if entry is None:
            return
        if entry.placement == "bang":
            toks = self.extra_kw_edit.text().split()
            if entry.insert_text not in toks:
                toks.append(entry.insert_text)
                self.extra_kw_edit.setText(" ".join(toks))
        else:
            if not self.chk_adv_res.isChecked():
                self.chk_adv_res.setChecked(True)
            cur_blk = self.extra_blocks_edit.toPlainText().strip()
            if entry.insert_text not in cur_blk:
                joined = f"{cur_blk}\n\n{entry.insert_text}".strip() if cur_blk else entry.insert_text
                self.extra_blocks_edit.setPlainText(joined)
        self._refresh_summary()
        self._sync_badge.setText(tr("已插入关键词"))

    def _update_chain_controls(self) -> None:
        self.btn_remove_job.setEnabled(len(self._jobs) > 1)
        self._inherit_geom_row.setVisible(self._active_job_idx > 0)

    def _load_job_into_controls(self, cfg: dict) -> None:
        """将指定任务配置字典回填到左侧 5 个标签页控件（不触发中间预览覆盖）。"""
        self._syncing_controls = True
        try:
            self._select_task_by_key(str(cfg.get("task") or "sp"))
            self.title_edit.setText(str(cfg.get("title") or ""))
            self.inherit_geom_check.setChecked(bool(cfg.get("inherit_geometry", True)))

            opt_mode = str(cfg.get("opt") or "none")
            self._opt_base_preset = opt_mode if opt_mode in OPT_PRESET_THRESHOLDS else "none"
            oi = self.opt_combo.findData(opt_mode)
            self.opt_combo.setCurrentIndex(max(0, oi))
            self._fill_opt_tolerances(OPT_PRESET_THRESHOLDS[self._opt_base_preset])
            oc = cfg.get("opt_custom") or {}
            ovr_keys = cfg.get("opt_custom_overrides")
            for k, w in self._opt_tol_widgets.items():
                if k in oc and (ovr_keys is None or k in ovr_keys):
                    w.setValue(float(oc[k]))
            active_ovr = self._sync_opt_tol_highlights()

            self.recalc_hess_spin.setValue(int(cfg.get("recalc_hess") or 0))
            mi_cfg = int(cfg.get("geom_maxiter") or 0)
            self.geom_maxiter_spin.setValue(mi_cfg if mi_cfg > 0 else self._default_geom_maxiter)
            self.geom_maxstep_spin.setValue(float(cfg.get("geom_maxstep") or 0.0))
            self.geom_trust_spin.setValue(float(cfg.get("geom_trust") or 0.0))
            self.geom_step_combo.setCurrentIndex(max(0, self.geom_step_combo.findData(cfg.get("geom_step") or "")))
            self.geom_update_combo.setCurrentIndex(max(0, self.geom_update_combo.findData(cfg.get("geom_update") or "")))
            self.geom_coordsys_combo.setCurrentIndex(max(0, self.geom_coordsys_combo.findData(cfg.get("geom_coordsys") or "")))
            ih_val = cfg.get("geom_inhess") or ""
            self.geom_inhess_combo.setCurrentIndex(max(0, self.geom_inhess_combo.findData(ih_val)))
            self.geom_inhess_name_edit.setText(str(cfg.get("geom_inhess_name") or ""))
            self._inhess_file_row.setVisible(ih_val == "Read")
            self.geom_numhess_check.setChecked(bool(cfg.get("geom_numhess", False)))
            self.opt_h_check.setChecked(bool(cfg.get("optimize_hydrogens", False)))
            self.freeze_h_check.setChecked(bool(cfg.get("freeze_hydrogens", False)))
            self.hybrid_hess_edit.setText(str(cfg.get("hybrid_hess_atoms") or ""))
            self.ts_mode_edit.setText(str(cfg.get("ts_mode") or ""))

            self.freq_temp_spin.setValue(float(cfg.get("freq_temp") or 298.15))
            self.freq_press_spin.setValue(float(cfg.get("freq_pressure") or 1.0))
            self.freq_scale_spin.setValue(float(cfg.get("freq_scale") or 1.0))
            self.freq_cutoff_spin.setValue(float(cfg.get("freq_cutoff") or 0.0))
            self.freq_qrrho_combo.setCurrentIndex(max(0, self.freq_qrrho_combo.findData(cfg.get("freq_qrrho") or "")))
            self.mass2016_check.setChecked(bool(cfg.get("mass2016", False)))

            has_task_adv = bool(
                cfg.get("title")
                or cfg.get("coord_mode") == "int"
                or cfg.get("symmetry")
                or (opt_mode not in ("", "none"))
                or bool(active_ovr)
                or int(cfg.get("recalc_hess") or 0) > 0
                or float(cfg.get("geom_maxstep") or 0.0) > 0
                or abs(float(cfg.get("geom_trust") or 0.0)) > 1e-9
                or cfg.get("geom_step") or cfg.get("geom_update")
                or cfg.get("geom_coordsys") or cfg.get("geom_inhess")
                or cfg.get("geom_numhess") or cfg.get("optimize_hydrogens") or cfg.get("freeze_hydrogens")
                or cfg.get("hybrid_hess_atoms") or cfg.get("ts_mode")
                or float(cfg.get("freq_cutoff") or 0.0) > 0
                or cfg.get("freq_qrrho") or cfg.get("mass2016")
                or int(cfg.get("tddft_iroot") or 0) > 0 or int(cfg.get("tddft_maxdim") or 0) > 0
                or cfg.get("tddft_triplets") or cfg.get("tddft_donto")
                or int(cfg.get("irc_maxiter") or 0) > 0 or cfg.get("irc_direction") or cfg.get("irc_inithess")
                or int(cfg.get("neb_nimages") or 0) > 0 or cfg.get("neb_preopt_ends")
            )
            has_method_adv = bool(
                cfg.get("ref_type") or cfg.get("relativistic") or cfg.get("finite_nucleus")
                or cfg.get("pno_level") or cfg.get("ri_approx") or cfg.get("autoaux")
                or (cfg.get("scf") not in (None, "", "none"))
                or cfg.get("grid") or int(cfg.get("scf_maxiter") or 0) > 0
                or cfg.get("scf_strategy") or cfg.get("scf_guess")
                or cfg.get("broken_sym") or cfg.get("stability_check")
            )
            has_solv_adv = bool(
                float(cfg.get("cpcm_epsilon") or 0.0) > 0
                or float(cfg.get("cpcm_refrac") or 0.0) > 0
                or cfg.get("cpcm_draco")
            )
            has_res_adv = bool(
                cfg.get("print_basis") or cfg.get("print_mos")
                or cfg.get("keep_dens") or cfg.get("output_aim")
                or cfg.get("pop_hirshfeld") or cfg.get("pop_chelpg") or cfg.get("pop_mayer") or cfg.get("pop_npa")
                or str(cfg.get("extra_blocks") or "").strip()
            )
            self.chk_adv_task.setChecked(has_task_adv)
            self._task_adv_panel.setVisible(has_task_adv)
            self.chk_adv_method.setChecked(has_method_adv)
            self._method_adv_panel.setVisible(has_method_adv)
            self.chk_adv_solv.setChecked(has_solv_adv)
            self._solv_adv_box.setVisible(has_solv_adv)
            self.chk_adv_res.setChecked(has_res_adv)
            self._res_adv_box.setVisible(has_res_adv)

            self.tddft_iroot_spin.setValue(int(cfg.get("tddft_iroot") or 0))
            self.tddft_maxdim_spin.setValue(int(cfg.get("tddft_maxdim") or 0))
            self.tddft_triplets_check.setChecked(bool(cfg.get("tddft_triplets", False)))
            self.tddft_donto_check.setChecked(bool(cfg.get("tddft_donto", False)))

            self.irc_maxiter_spin.setValue(int(cfg.get("irc_maxiter") or 0))
            self.irc_dir_combo.setCurrentIndex(max(0, self.irc_dir_combo.findData(cfg.get("irc_direction") or "")))
            self.irc_hess_combo.setCurrentIndex(max(0, self.irc_hess_combo.findData(cfg.get("irc_inithess") or "")))

            self.neb_end_edit.setText(str(cfg.get("neb_end_xyz") or ""))
            self.neb_nimages_spin.setValue(int(cfg.get("neb_nimages") or 0))
            self.neb_preopt_check.setChecked(bool(cfg.get("neb_preopt_ends", False)))

            self.ref_type_combo.setCurrentIndex(max(0, self.ref_type_combo.findData(cfg.get("ref_type") or "")))
            self.rel_combo.setCurrentIndex(max(0, self.rel_combo.findData(cfg.get("relativistic") or "")))
            self.finite_nuc_check.setChecked(bool(cfg.get("finite_nucleus", False)))
            self.pno_combo.setCurrentIndex(max(0, self.pno_combo.findData(cfg.get("pno_level") or "")))
            self.ri_combo.setCurrentIndex(max(0, self.ri_combo.findData(cfg.get("ri_approx") or "")))
            self.autoaux_check.setChecked(bool(cfg.get("autoaux", False)))

            self.cpcm_eps_spin.setValue(float(cfg.get("cpcm_epsilon") or 0.0))
            self.cpcm_refrac_spin.setValue(float(cfg.get("cpcm_refrac") or 0.0))
            self.cpcm_draco_check.setChecked(bool(cfg.get("cpcm_draco", False)))

            self.scf_maxiter_spin.setValue(int(cfg.get("scf_maxiter") or 0))
            self.scf_strategy_combo.setCurrentIndex(max(0, self.scf_strategy_combo.findData(cfg.get("scf_strategy") or "")))
            sg_val = cfg.get("scf_guess") or ""
            self.scf_guess_combo.setCurrentIndex(max(0, self.scf_guess_combo.findData(sg_val)))
            self.moinp_edit.setText(str(cfg.get("moinp_file") or ""))
            self._moinp_row.setVisible(sg_val == "MORead")
            self.broken_sym_edit.setText(str(cfg.get("broken_sym") or ""))
            self.stability_check.setChecked(bool(cfg.get("stability_check", False)))

            self.print_level_combo.setCurrentIndex(max(0, self.print_level_combo.findData(cfg.get("print_level") or "")))
            self.chk_print_basis.setChecked(bool(cfg.get("print_basis", False)))
            self.chk_print_mos.setChecked(bool(cfg.get("print_mos", False)))
            self.chk_keep_dens.setChecked(bool(cfg.get("keep_dens", False)))
            self.chk_output_aim.setChecked(bool(cfg.get("output_aim", False)))
            self.chk_pop_hirshfeld.setChecked(bool(cfg.get("pop_hirshfeld", False)))
            self.chk_pop_chelpg.setChecked(bool(cfg.get("pop_chelpg", False)))
            self.chk_pop_mayer.setChecked(bool(cfg.get("pop_mayer", False)))
            self.chk_pop_npa.setChecked(bool(cfg.get("pop_npa", False)))
            self._constraints = list(cfg.get("constraints") or [])
            self.constraints_label.setText(
                tr("已设 {n} 条约束").format(n=len(self._constraints))
                if self._constraints else tr("未设置")
            )
            self._scan = copy.deepcopy(cfg.get("scan"))
            if self._scan:
                kind = {"D": tr("二面角"), "A": tr("键角"), "B": tr("键长")}.get(
                    self._scan.get("kind", "D"), "D"
                )
                atoms = " ".join(str(a + 1) for a in self._scan.get("atoms", []))
                self.scan_label.setText(
                    tr("{kind} 原子 {atoms} · {s}→{e} × {n} 步").format(
                        kind=kind, atoms=atoms,
                        s=self._scan.get("start"), e=self._scan.get("end"),
                        n=self._scan.get("steps"),
                    )
                )
            else:
                self.scan_label.setText(tr("未定义"))

            self.nroots_spin.setValue(int(cfg.get("nroots") or 10))
            self.tda_check.setChecked(bool(cfg.get("tda", False)))

            self.charge_spin.setValue(int(cfg.get("charge") or 0))
            self.mult_spin.setValue(max(1, int(cfg.get("mult") or 1)))
            self._select_method_by_name(str(cfg.get("method") or "B3LYP"))
            di = self.dispersion_combo.findData(cfg.get("dispersion") or "")
            self.dispersion_combo.setCurrentIndex(max(0, di))

            basis = cfg.get("basis") or DEFAULT_BASIS
            if basis:
                self._select_basis_by_name(basis)
            self._refresh_version_constraints(allow_fallback=False)
            self.def2j_check.setChecked(bool(cfg.get("def2j", False)))
            self._aux_basis = str(cfg.get("aux_basis") or "")
            self.aux_label.setText(self._aux_basis or tr("未指定"))
            self._custom_basis = copy.deepcopy(cfg.get("custom_basis") or [])
            self.custom_label.setText(
                tr("已设 {n} 条").format(n=len(self._custom_basis))
                if self._custom_basis else tr("未设置")
            )

            sm = str(cfg.get("solvent_model") or "")
            self._seg_solv_model.set_current(sm, emit=False)
            smi = self.solvent_model_combo.findData(sm)
            self.solvent_model_combo.setCurrentIndex(max(0, smi))
            if cfg.get("solvent"):
                sv_txt = str(cfg["solvent"]).strip()
                si = self.solvent_combo.findText(sv_txt)
                if si >= 0:
                    self.solvent_combo.setCurrentIndex(si)
                else:
                    self.solvent_combo.setEditText(sv_txt)
            self._sync_quick_solvent_chips()
            self._refresh_solvent_card_meta()

            scfi = self.scf_combo.findData(cfg.get("scf") or "none")
            self.scf_combo.setCurrentIndex(max(0, scfi))
            sc = cfg.get("scf_custom") or {}
            if "etol" in sc:
                self.scf_etol.setValue(float(sc["etol"]))
            if "rtol" in sc:
                self.scf_rtol.setValue(float(sc["rtol"]))
            if "diis" in sc:
                self.scf_diis.setValue(float(sc["diis"]))
            if "maxiter" in sc:
                self.scf_maxdisk.setValue(int(sc["maxiter"]))
            if "extra" in sc:
                self.scf_extra.setValue(float(sc["extra"]))
            gi = self.grid_combo.findData(cfg.get("grid") or "")
            self.grid_combo.setCurrentIndex(max(0, gi))

            cm = "int" if cfg.get("coord_mode") == "int" else "xyz"
            self._seg_coord.set_current(cm, emit=False)
            self.rb_int.setChecked(cm == "int")
            self.rb_none.setChecked(cm != "int")
            symi = self.symmetry_combo.findData(cfg.get("symmetry") or "")
            self.symmetry_combo.setCurrentIndex(max(0, symi))

            self.nprocs_spin.setValue(max(1, int(cfg.get("nprocs") or self._default_nprocs)))
            if cfg.get("maxcore"):
                self.maxcore_spin.setValue(int(cfg["maxcore"]))
            self.extra_kw_edit.setText(str(cfg.get("extra_keywords") or ""))
            self.extra_blocks_edit.setPlainText(str(cfg.get("extra_blocks") or ""))

            # 同步可见性状态
            self._refresh_task_method_templates(cfg.get("task") or "optfreq")
            self._on_method_changed()
            self._on_task_changed()
            self._on_scf_changed()
            self._on_opt_changed()
        finally:
            self._syncing_controls = False
        self._update_chain_controls()
        self._update_mol_badge()
        self._update_mem_hint()
        self._validate_basis_covers()

    def _on_job_selected(self, idx: int) -> None:
        if self._syncing_controls or idx < 0 or idx >= len(self._jobs):
            return
        if idx == self._active_job_idx:
            return
        self._sync_active_job()
        self._active_job_idx = idx
        self._load_job_into_controls(self._jobs[idx])
        self._refresh_summary()

    def _add_chained_job(self) -> None:
        self._sync_active_job()
        prev = copy.deepcopy(self._jobs[-1])
        next_task = "sp" if prev.get("task") in _OPT_TASKS or prev.get("task") in ("freq", "numfreq") else "freq"
        prev["task"] = next_task
        prev["task_keyword"] = TASK_KEYWORDS.get(next_task, "")
        prev["title"] = f"Step {len(self._jobs) + 1}: {prev['task_keyword'] or 'SP'}"
        prev["inherit_geometry"] = True
        prev["recalc_hess"] = 0
        prev["opt"] = "none"
        prev["constraints"] = []
        prev["scan"] = None
        self._jobs.append(prev)
        self._active_job_idx = len(self._jobs) - 1
        self._rebuild_job_selector()
        self._load_job_into_controls(prev)
        self._force_refresh()

    def _remove_current_job(self) -> None:
        if len(self._jobs) <= 1:
            return
        self._jobs.pop(self._active_job_idx)
        self._active_job_idx = max(0, min(self._active_job_idx, len(self._jobs) - 1))
        self._jobs[0]["inherit_geometry"] = False
        self._rebuild_job_selector()
        self._load_job_into_controls(self._jobs[self._active_job_idx])
        self._force_refresh()

    def _on_chain_preset_changed(self, _idx: int) -> None:
        preset_jobs = self.chain_preset_combo.currentData()
        if not preset_jobs:
            return
        base = self._sync_active_job()
        new_jobs: list[dict] = []
        for i, spec in enumerate(preset_jobs):
            cfg = copy.deepcopy(base)
            cfg["task"] = spec.get("task", "sp")
            cfg["task_keyword"] = TASK_KEYWORDS.get(cfg["task"], "")
            cfg["method"] = spec.get("method", cfg.get("method", "B3LYP"))
            cfg["basis"] = "" if method_is_composite(cfg["method"]) else (spec.get("basis") or DEFAULT_BASIS)
            cfg["dispersion"] = spec.get("dispersion", "")
            cfg["title"] = spec.get("title", f"Step {i + 1}")
            cfg["nroots"] = int(spec.get("nroots", cfg.get("nroots", 10)))
            cfg["recalc_hess"] = int(spec.get("recalc_hess", 0))
            cfg["inherit_geometry"] = bool(spec.get("inherit_geometry", i > 0)) if i > 0 else False
            if i > 0:
                cfg["constraints"] = []
                cfg["scan"] = None
            new_jobs.append(cfg)
        self._jobs = new_jobs
        self._active_job_idx = 0
        self.chain_preset_combo.blockSignals(True)
        self.chain_preset_combo.setCurrentIndex(0)
        self.chain_preset_combo.blockSignals(False)
        self._rebuild_job_selector()
        self._load_job_into_controls(self._jobs[0])
        self._force_refresh()

    def _update_geom_preview(self, settings: dict) -> None:
        mode = "int" if settings.get("coord_mode") == "int" else "xyz"
        q = int(settings.get("charge") or 0)
        m = int(settings.get("mult") or 1)
        self._geom_header_lbl.setText(f"* {mode} {q} {m}   （共 {self.n_atoms} 个原子）")
        lines = build_geometry(settings, self.structure)
        if len(lines) <= 6:
            preview = "\n".join(lines)
        else:
            preview = "\n".join(lines[:4] + [f"  … 省略其余 {self.n_atoms - 3} 个原子 …", "*"])
        self._geom_preview.setText(preview)

    def _copy_preview(self) -> None:
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(self._final_text())
            self._sync_badge.setText("已复制 .inp")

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

    def _validate_charge_mult(self) -> bool:
        ok = parity_ok(
            self.structure["symbols"],
            self.charge_spin.value(),
            self.mult_spin.value(),
        )
        if ok:
            self.charge_spin.setStyleSheet("")
            self.mult_spin.setStyleSheet("")
            self.err_label.setText("")
        else:
            ne = n_electrons(self.structure["symbols"], self.charge_spin.value())
            self.charge_spin.setStyleSheet(_BAD_SPIN_QSS)
            self.mult_spin.setStyleSheet(_BAD_SPIN_QSS)
            self.err_label.setText(
                f"电荷与多重度奇偶不一致：当前电子数 = {ne}，"
                f"多重度应为 {'奇' if ne % 2 == 0 else '偶'}数"
            )
        self._set_submit_enabled(ok)
        return ok

    def _validate_basis_covers(self) -> bool:
        if self._basis_hidden or self._custom_basis:
            self.basis_combo.setStyleSheet("")
            return self._validate_charge_mult()
        basis = self.basis_combo.currentData()
        if not basis:
            return True
        ok, missing = basis_covers(basis, self.structure["symbols"])
        if not ok:
            self.basis_combo.setStyleSheet(_BAD_COMBO_QSS)
            self.err_label.setText(
                f"基组 {basis} 未覆盖元素 {', '.join(missing)}，请更换基组或配置混合/自定义基组"
            )
            self._set_submit_enabled(False)
        else:
            self.basis_combo.setStyleSheet("")
            self._validate_charge_mult()
        return ok

    # ------------------------------------------------------------ 收集设置

    def collect_settings(self) -> dict:
        task_key = self.task_combo.currentData()
        adv_task = self.chk_adv_task.isChecked()
        adv_method = self.chk_adv_method.isChecked()
        adv_solv = self.chk_adv_solv.isChecked()
        adv_res = self.chk_adv_res.isChecked()
        is_opt = task_key in _OPT_TASKS
        is_freq = task_key in _FREQ_TASKS
        is_ts = task_key in _TS_TASKS
        is_td = task_key in _TD_TASKS
        is_neb = task_key in _NEB_TASKS
        opt_adv = is_opt and adv_task
        freq_adv = is_freq and adv_task
        td_adv = is_td and adv_task
        irc_adv = (task_key == "irc") and adv_task
        neb_adv = is_neb and adv_task
        has_solv = bool(self.solvent_model_combo.currentData())
        return {
            "task": task_key,
            "task_keyword": TASK_KEYWORDS.get(task_key, ""),
            "nroots": self.nroots_spin.value(),
            "tda": self.tda_check.isChecked(),
            "tddft_iroot": self.tddft_iroot_spin.value() if td_adv else 0,
            "tddft_maxdim": self.tddft_maxdim_spin.value() if td_adv else 0,
            "tddft_triplets": self.tddft_triplets_check.isChecked() if td_adv else False,
            "tddft_donto": self.tddft_donto_check.isChecked() if td_adv else False,
            "scan": self._scan if task_key in ("scan", "scants") else None,
            "nprocs": int(self.nprocs_spin.value()),
            "maxcore": self.maxcore_spin.value(),
            "charge": self.charge_spin.value(),
            "mult": self.mult_spin.value(),
            "method": str(self.method_combo.currentData() or self.method_combo.currentText()),
            "dispersion": self.dispersion_combo.currentData(),
            "ref_type": self.ref_type_combo.currentData() if adv_method else "",
            "relativistic": self.rel_combo.currentData() if adv_method else "",
            "finite_nucleus": self.finite_nuc_check.isChecked() if adv_method else False,
            "pno_level": self.pno_combo.currentData() if adv_method else "",
            "basis": "" if self._basis_hidden else self.basis_combo.currentData(),
            "ri_approx": self.ri_combo.currentData() if adv_method else "",
            "autoaux": self.autoaux_check.isChecked() if adv_method else False,
            "aux_basis": self._aux_basis,
            "custom_basis": self._custom_basis,
            "title": self.title_edit.text(),
            "coord_mode": "int" if self.rb_int.isChecked() else "xyz",
            "symmetry": self.symmetry_combo.currentData(),
            "scf": self.scf_combo.currentData(),
            "scf_maxiter": self.scf_maxiter_spin.value() if adv_method else 0,
            "scf_strategy": self.scf_strategy_combo.currentData() if adv_method else "",
            "scf_guess": self.scf_guess_combo.currentData() if adv_method else "",
            "moinp_file": self.moinp_edit.text().strip() if adv_method else "",
            "broken_sym": self.broken_sym_edit.text().strip() if adv_method else "",
            "stability_check": self.stability_check.isChecked() if adv_method else False,
            "scf_custom": {
                "etol": self.scf_etol.value(),
                "rtol": self.scf_rtol.value(),
                "diis": self.scf_diis.value(),
                "maxiter": self.scf_maxdisk.value(),
                "extra": self.scf_extra.value(),
            },
            "opt": (self.opt_combo.currentData() or "none") if opt_adv else "none",
            "opt_custom": {
                "energy": self.opt_energy.value(),
                "maxgrad": self.opt_maxgrad.value(),
                "rmsgrad": self.opt_rmsgrad.value(),
                "maxstep": self.opt_maxstep.value(),
                "rmsstep": self.opt_rmsstep.value(),
            },
            "opt_custom_overrides": self._current_opt_overrides() if opt_adv else [],
            "geom_maxiter": (
                0 if int(self.geom_maxiter_spin.value()) == self._default_geom_maxiter
                else int(self.geom_maxiter_spin.value())
            ) if is_opt else 0,
            "_n_atoms": self.n_atoms,
            "geom_maxstep": self.geom_maxstep_spin.value() if opt_adv else 0.0,
            "geom_trust": self.geom_trust_spin.value() if opt_adv else 0.0,
            "geom_step": self.geom_step_combo.currentData() if opt_adv else "",
            "geom_update": self.geom_update_combo.currentData() if opt_adv else "",
            "geom_coordsys": self.geom_coordsys_combo.currentData() if opt_adv else "",
            "geom_inhess": self.geom_inhess_combo.currentData() if opt_adv else "",
            "geom_inhess_name": self.geom_inhess_name_edit.text().strip() if opt_adv else "",
            "geom_numhess": self.geom_numhess_check.isChecked() if opt_adv else False,
            "optimize_hydrogens": self.opt_h_check.isChecked() if opt_adv else False,
            "freeze_hydrogens": self.freeze_h_check.isChecked() if opt_adv else False,
            "hybrid_hess_atoms": self.hybrid_hess_edit.text().strip() if (opt_adv and is_ts) else "",
            "ts_mode": self.ts_mode_edit.text().strip() if (opt_adv and is_ts) else "",
            "recalc_hess": self.recalc_hess_spin.value() if opt_adv else 0,
            "freq_temp": self.freq_temp_spin.value() if is_freq else 298.15,
            "freq_pressure": self.freq_press_spin.value() if is_freq else 1.0,
            "freq_scale": self.freq_scale_spin.value() if is_freq else 1.0,
            "freq_cutoff": self.freq_cutoff_spin.value() if freq_adv else 0.0,
            "freq_qrrho": self.freq_qrrho_combo.currentData() if freq_adv else "",
            "mass2016": self.mass2016_check.isChecked() if freq_adv else False,
            "irc_maxiter": self.irc_maxiter_spin.value() if irc_adv else 0,
            "irc_direction": self.irc_dir_combo.currentData() if irc_adv else "",
            "irc_inithess": self.irc_hess_combo.currentData() if irc_adv else "",
            "neb_end_xyz": self.neb_end_edit.text().strip() if is_neb else "",
            "neb_nimages": self.neb_nimages_spin.value() if neb_adv else 0,
            "neb_preopt_ends": self.neb_preopt_check.isChecked() if neb_adv else False,
            "def2j": self.def2j_check.isChecked(),
            "grid": self.grid_combo.currentData() if adv_method else "",
            "solvent_model": self.solvent_model_combo.currentData(),
            "solvent": (
                self.solvent_combo.currentText().strip()
                if has_solv
                else ""
            ),
            "cpcm_epsilon": self.cpcm_eps_spin.value() if (has_solv and adv_solv) else 0.0,
            "cpcm_refrac": self.cpcm_refrac_spin.value() if (has_solv and adv_solv) else 0.0,
            "cpcm_draco": self.cpcm_draco_check.isChecked() if (has_solv and adv_solv) else False,
            "constraints": list(self._constraints) if is_opt else [],
            "print_level": str(self.print_level_combo.currentData() or ""),
            "print_basis": self.chk_print_basis.isChecked() if adv_res else False,
            "print_mos": self.chk_print_mos.isChecked() if adv_res else False,
            "keep_dens": self.chk_keep_dens.isChecked() if adv_res else False,
            "output_aim": self.chk_output_aim.isChecked() if adv_res else False,
            "pop_hirshfeld": self.chk_pop_hirshfeld.isChecked() if adv_res else False,
            "pop_chelpg": self.chk_pop_chelpg.isChecked() if adv_res else False,
            "pop_mayer": self.chk_pop_mayer.isChecked() if adv_res else False,
            "pop_npa": self.chk_pop_npa.isChecked() if adv_res else False,
            "extra_keywords": self.extra_kw_edit.text(),
            "extra_blocks": self.extra_blocks_edit.toPlainText(),
            "inherit_geometry": (
                bool(self.inherit_geom_check.isChecked())
                if self._active_job_idx > 0
                else False
            ),
        }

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
        self.constraints_label.setText(f"已自动同步 {len(self._constraints)} 条冻结约束")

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
        self.constraints_label.setText(f"已设 {len(self._constraints)} 条约束")
        self._refresh_summary()

    def _open_aux(self) -> None:
        dlg = AuxBasisDialog(self._aux_basis, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._aux_basis = dlg.selected
            self.aux_label.setText(self._aux_basis or "未指定")
            self._refresh_summary()

    def _open_custom_basis(self) -> None:
        dlg = CustomBasisDialog(
            self.structure, self._custom_basis, self,
            pick_atoms=self._pick_atoms, owner_dialogs=[self],
        )
        code = _run_pickable_dialog(dlg) if self._pick_atoms is not None else dlg.exec()
        if code == QDialog.DialogCode.Accepted:
            self._custom_basis = dlg.entries()
            self.custom_label.setText(
                f"已设 {len(self._custom_basis)} 条" if self._custom_basis else "未设置"
            )
            self._validate_basis_covers()
            self._refresh_summary()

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
                f"已设 {len(self._constraints)} 条约束" if self._constraints else "未设置"
            )
            self._refresh_summary()

    # ------------------------------------------------------------ 写出 .inp

    def _final_text(self) -> str:
        self._sync_active_job()
        if self._active_raw_template is not None and self._summary_user_edited:
            return render_raw_template(
                self.summary_edit.toPlainText(), self._jobs[0], self.structure
            )
        if len(self._jobs) <= 1:
            summary = self.summary_edit.toPlainText().rstrip("\n")
            if "# <<< TEMPLATE_GEOMETRY >>>" in summary:
                return render_raw_template(summary, self._jobs[0], self.structure)
            geom = build_geometry(self._jobs[0], self.structure)
            pre_s, post_s = split_post_geometry_blocks(summary)
            assembled = pre_s + "\n\n" + "\n".join(geom)
            if post_s:
                assembled += "\n\n" + post_s
            return assembled + "\n"
        if not self._summary_user_edited:
            return build_multi_job_input(self._jobs, self.structure)
        text = self.summary_edit.toPlainText()
        replaced = False

        def _repl(match: re.Match[str]) -> str:
            nonlocal replaced
            j_idx = int(match.group(1)) - 1
            cfg = self._jobs[j_idx] if 0 <= j_idx < len(self._jobs) else self._jobs[0]
            replaced = True
            return "\n".join(build_geometry(cfg, self.structure))

        expanded = _GEOM_PLACEHOLDER_RE.sub(_repl, text).rstrip("\n")
        if not replaced and "* xyz" not in expanded.lower() and "* int" not in expanded.lower():
            geom0 = "\n".join(build_geometry(self._jobs[0], self.structure))
            pos = expanded.find("$new_job")
            if pos >= 0:
                expanded = expanded[:pos].rstrip("\n") + "\n\n" + geom0 + "\n\n" + expanded[pos:]
            else:
                expanded = expanded + "\n\n" + geom0
        return expanded + "\n"

    def _validate_all_jobs(self) -> bool:
        self._sync_active_job()
        for idx, cfg in enumerate(self._jobs):
            q = int(cfg.get("charge") or 0)
            m = int(cfg.get("mult") or 1)
            if not parity_ok(self.structure["symbols"], q, m):
                if idx != self._active_job_idx:
                    self._active_job_idx = idx
                    self._rebuild_job_selector()
                    self._load_job_into_controls(cfg)
                self._validate_charge_mult()
                return False
            basis = cfg.get("basis") or ""
            if basis and not method_is_composite(str(cfg.get("method") or "")) and not cfg.get("custom_basis"):
                ok, _missing = basis_covers(basis, self.structure["symbols"])
                if not ok:
                    if idx != self._active_job_idx:
                        self._active_job_idx = idx
                        self._rebuild_job_selector()
                        self._load_job_into_controls(cfg)
                    self._validate_basis_covers()
                    return False
        return True

    def export_memory_state(self) -> dict:
        """导出当前输入构建器完整配置快照，供同一文件下次打开时原样恢复。"""
        self._sync_active_job()
        return {
            "n_atoms": self.n_atoms,
            "orca_version": self.current_orca_version(),
            "jobs": copy.deepcopy(self._jobs),
            "active_job_idx": self._active_job_idx,
            "summary_user_edited": bool(self._summary_user_edited),
            "raw_summary": (
                strip_geometry_from_inp(self.summary_edit.toPlainText())
                if self._summary_user_edited else ""
            ),
        }

    def _persist_job_memory(self, *, extra_paths: list[str] | None = None) -> dict:
        state = self.export_memory_state()
        targets: list[str] = []
        if self._memory_source_path:
            targets.append(self._memory_source_path)
        for p in (extra_paths or ()):
            if p:
                targets.append(p)
        for p in targets:
            save_file_job_memory(p, state, store_path=self._memory_store_path)
        return state

    def showEvent(self, event) -> None:
        self._close_finalized = False
        self._scheduler.add_listener(self._refresh_parallel_queue_table)
        super().showEvent(event)

    def _finalize_dialog_close(self, *, accepted: bool) -> None:
        if getattr(self, "_close_finalized", False):
            return
        self._close_finalized = True
        self._scheduler.remove_listener(self._refresh_parallel_queue_table)
        if not self._memory_cleared_by_reset and (accepted or self._user_modified_any):
            extra = [self.saved_path] if hasattr(self, "saved_path") else []
            self._persist_job_memory(extra_paths=extra)

    def done(self, result: int) -> None:
        self._finalize_dialog_close(accepted=(result == int(QDialog.DialogCode.Accepted)))
        super().done(result)

    def closeEvent(self, event) -> None:
        self._finalize_dialog_close(accepted=False)
        super().closeEvent(event)

    def _on_generate(self, *, run: bool = False) -> None:
        if not self._validate_all_jobs():
            return
        text = self._final_text()
        suggested = self.structure.get("suggested_input", "job.inp")
        path, _ = QFileDialog.getSaveFileName(
            self, tr("保存 ORCA 输入"), suggested, tr("ORCA 输入 (*.inp);;所有文件 (*)")
        )
        if not path:
            return
        if not path.lower().endswith(".inp"):
            path += ".inp"
        target = Path(path)
        if run and (target.with_suffix(".out").exists() or target.with_suffix(".gbw").exists()):
            QMessageBox.warning(
                self, tr("作业文件已存在"), tr("请选择另一个文件名，以保留已有计算结果。")
            )
            return
        import file_output
        res = file_output.export_inp(target, text, overwrite=True)
        if not res.ok:
            QMessageBox.warning(self, tr("写入失败"), res.message)
            return
        self.saved_path = path
        self._memory_cleared_by_reset = False
        self._persist_job_memory(extra_paths=[path])
        if run:
            try:
                self._run_requested(path)
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, tr("输入已保存，启动失败"), str(exc))
                return
        self.accept()


def build_dialog(parent, structure: dict, *, run_requested=None, pick_atoms=None,
                 initial_tab: str | None = None, memory_path: Path | None = None) -> QDialog:
    """对 UI 壳暴露的唯一入口：构建作业提交对话框（未 exec，由调用方决定）。"""
    return JobSubmitDialog(
        structure, parent=parent, run_requested=run_requested, pick_atoms=pick_atoms,
        initial_tab=initial_tab, memory_path=memory_path,
    )
