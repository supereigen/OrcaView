# -*- coding: utf-8 -*-
"""Spin-resolved orbital tables with channel-local labels and unique render indices."""
from __future__ import annotations

from dataclasses import dataclass
from itertools import zip_longest
import re
from typing import Sequence

from PySide6.QtCore import QPoint, Qt, QTimer, Signal, QPersistentModelIndex
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFileDialog, QFrame, QHBoxLayout, QHeaderView,
    QLabel, QLineEdit, QPushButton, QStackedWidget, QTableView, QTableWidgetItem,
    QToolTip, QVBoxLayout, QWidget,
)

from core import settings, ui_tokens as T
from core.i18n import tr, attach_retranslator
from core.cancellation import CancellationToken
from core.tasks import run_in_background
from .spin_matching import SpinMatch, aligned_rows, match_wavefunction, possible_somos

EH_TO_EV = 27.211386245988

_TXT = T.TEXT
_DIM = T.TEXT_MUTED
_MUTED = T.TEXT_3
_BORDER = T.LINE
_SURFACE = T.SURFACE
_SURFACE_2 = T.SURFACE_ALT
_ACCENT = T.ACCENT
_ACCENT_SOFT = T.ACCENT_SOFT
_HOMO_COL = T.ORANGE_ACCENT
_LUMO_COL = T.ACCENT_HOVER
_SOMO_COL = T.SUCCESS_HOVER


@dataclass
class OrbitalEntry:
    """统一轨道条目（兼容 .molden Orbital 与 .out ORBITAL ENERGIES）。"""

    index: int            # 全局索引（用于回调选中的唯一键）
    label_no: int         # 展示编号（1-based 轨道号或 ORCA 原始序号）
    energy_eh: float
    occupation: float
    spin: str = "Alpha"   # "Alpha" | "Beta"
    sym: str = ""
    cached: bool = False
    spin_resolved: bool = False

    @property
    def spin_key(self) -> str:
        s = (self.spin or "alpha").strip().lower()
        return "beta" if s.startswith(("b", "β", "down")) else "alpha"

    @property
    def energy_ev(self) -> float:
        return self.energy_eh * EH_TO_EV


def _channel_homo_lumo(items: Sequence[OrbitalEntry]) -> tuple[OrbitalEntry | None, OrbitalEntry | None, int | None, int | None]:
    """在单自旋通道（按能量升序）中找最高占据 HOMO 与最低空轨道 LUMO。"""
    ordered = sorted(items, key=lambda o: (o.energy_eh, o.label_no, o.index))
    # A non-Aufbau occupation may put an empty orbital below the last occupied one.
    h = next((i for i in reversed(range(len(ordered))) if ordered[i].occupation > 1e-6), None)
    l = next((i for i, e in enumerate(ordered) if abs(e.occupation) <= 1e-6), None)
    return ordered[h] if h is not None else None, ordered[l] if l is not None else None, h, l


def summarize_frontier(entries: Sequence[OrbitalEntry], match: SpinMatch | None = None) -> dict:
    """Classify spatial occupations separately from unrestricted spin orbitals."""
    channels = {spin: [e for e in entries if e.spin_key == spin] for spin in ("alpha", "beta")}
    unrestricted = bool(channels["beta"]) or any(e.spin_resolved for e in entries)
    somo = {e.index for e in entries if not unrestricted and abs(e.occupation - 1.) <= 1e-6}
    partial = {e.index for e in entries if e.index not in somo and
               min(abs(e.occupation), abs(e.occupation - (1. if unrestricted else 2.))) > 1e-6}
    if unrestricted and match is not None and not partial and all(channels.values()):
        delta = sum(e.occupation for e in channels["alpha"]) - sum(e.occupation for e in channels["beta"])
        majority = channels["alpha" if delta > 0 else "beta"]
        if 0 < len(match.unpaired) <= abs(round(delta)):
            somo.update(e.index for e in majority if e.index in match.unpaired and abs(e.occupation - 1.) <= 1.e-6)
    result = dict(unrestricted=unrestricted, somo_indices=somo, fractional_indices=partial,
                  candidate_indices=set(),
                  homo_indices=set(), lumo_indices=set(), spin_excess=None)
    if unrestricted and all(channels.values()):
        result["spin_excess"] = (sum(o.occupation for o in channels["alpha"])
                                 - sum(o.occupation for o in channels["beta"]))
    for spin, group in channels.items():
        h, l, _, _ = _channel_homo_lumo(group)
        # Avoid assigning a frontier pair to fractional populations.
        if any(o.index in partial for o in group):
            h = l = None
        gap = l.energy_eh - h.energy_eh if h and l and l.energy_eh >= h.energy_eh else None
        result[f"homo_{spin}"] = h
        result[f"lumo_{spin}"] = l
        result[f"gap_{spin}_eh"] = gap
        result[f"gap_{spin}_ev"] = gap * EH_TO_EV if gap is not None else None
        for o in group:
            if h and o.occupation > 1e-6 and abs(o.energy_eh - h.energy_eh) <= 1.e-8:
                result["homo_indices"].add(o.index)
            if l and abs(o.occupation) <= 1e-6 and abs(o.energy_eh - l.energy_eh) <= 1.e-8:
                result["lumo_indices"].add(o.index)
    return result


def _role(e: OrbitalEntry, summary: dict) -> str:
    for key, label in (("fractional_indices", "Frac."), ("somo_indices", "SOMO"),
                       ("candidate_indices", "SOMO?"),
                       ("homo_indices", "HOMO"), ("lumo_indices", "LUMO")):
        if e.index in summary.get(key, ()):
            return label
    return ""


def filter_frontier_entries(entries: Sequence[OrbitalEntry], *, window: int = 10,
                            summary: dict | None = None) -> list[OrbitalEntry]:
    """保留每个自旋通道 HOMO-window ~ LUMO+window 范围内的前线轨道。"""
    by_spin: dict[str, list[OrbitalEntry]] = {}
    for e in entries:
        by_spin.setdefault(e.spin_key, []).append(e)

    summary = summary if summary is not None else summarize_frontier(entries)
    kept_ids = (summary["somo_indices"] | summary["fractional_indices"]
                | summary["homo_indices"] | summary["lumo_indices"])
    kept_ids.update(summary.get("candidate_indices", ()))
    for ch_items in by_spin.values():
        ordered = sorted(ch_items, key=lambda o: (o.energy_eh, o.label_no, o.index))
        if len(ordered) <= 2 * window + 2:
            kept_ids.update(o.index for o in ordered)
            continue
        _, _, h_pos, l_pos = _channel_homo_lumo(ordered)
        anchor_lo = h_pos if h_pos is not None else (l_pos if l_pos is not None else 0)
        anchor_hi = l_pos if l_pos is not None else anchor_lo
        lo = max(0, min(anchor_lo, anchor_hi) - window)
        hi = min(len(ordered), max(anchor_lo, anchor_hi) + window + 1)
        kept_ids.update(o.index for o in ordered[lo:hi])
    return [e for e in entries if e.index in kept_ids]


def pair_open_shell_levels(
    alpha_entries: Sequence[OrbitalEntry],
    beta_entries: Sequence[OrbitalEntry],
    *,
    mode: str = "auto",
    tol_ev: float = .01,
    match: SpinMatch | None = None,
) -> list[tuple[OrbitalEntry | None, OrbitalEntry | None]]:
    """Pair whole spin ladders once, before taking the visible frontier window."""
    if mode != "index":
        return aligned_rows(alpha_entries, beta_entries, tol_ev=tol_ev,
                            match=match if mode == "auto" else None)
    from collections import defaultdict
    columns = []
    for group in (alpha_entries, beta_entries):
        labels = defaultdict(list)
        for e in group:
            labels[e.label_no].append(e)
        columns.append(labels)
    a, b = columns
    return [pair for n in sorted(a.keys() | b.keys(), reverse=True)
            for pair in zip_longest(a[n], b[n])]


_JUMP_NUM_RE = re.compile(
    r"^(?:(?P<sp_pre>alpha|beta|[ab])[-_]?)?(?P<num>\d{1,9})(?:[-_]?(?P<sp_post>alpha|beta|[ab]))?$"
)
_JUMP_SYM_RE = re.compile(
    r"^(?:(?P<sp_pre>alpha|beta|[ab])[-_]?)?"
    r"(?P<base>homo|lumo|somo|[hls])"
    r"(?:[-_]?(?P<sp_mid>alpha|beta|[ab]))?"
    r"(?P<off>[+-]\d{1,6})?"
    r"(?:(?P<sp_post>alpha|beta|[ab]))?$"
)


def _norm_spin_token(tok: str | None) -> str | None:
    if not tok:
        return None
    t = tok.lower()
    if t in ("a", "alpha"):
        return "alpha"
    if t in ("b", "beta"):
        return "beta"
    return None


def resolve_orbital_jump(
    expr: str,
    entries: Sequence[OrbitalEntry],
    summary: dict,
    *,
    default_spin: str = "alpha",
) -> OrbitalEntry | None:
    """解析 Multiwfn 风格轨道跳转表达式并返回目标 OrbitalEntry。

    支持示例：
    - 编号：``51``、``#51``、``267a``、``267b``、``267α``、``b267``
    - 前线缩写：``h`` / ``homo``、``l`` / ``lumo``、``s`` / ``somo``（仅开壳单占据存在时生效）
    - 自旋通道：``ha``、``hb``、``la``、``lb``、``ah``、``bh``、``homoa``、``lumob``
    - 相对偏移：``h-1``、``h-3``、``h+1``、``l+1``、``ha-2``、``hb+1``、``h-1b``、``s-1``
    """
    if not entries:
        return None
    raw = str(expr or "").strip()
    if not raw or len(raw) > 64:
        return None
    cleaned = raw.lstrip("#").strip().lower().replace("α", "a").replace("β", "b")
    # 仅折叠 +/- 运算符两侧空白（如 "h - 1" -> "h-1"），禁止把 "1 2" 拼成 "12"
    cleaned = re.sub(r"\s*([+-])\s*", r"\1", cleaned)
    if not cleaned or any(ch.isspace() for ch in cleaned):
        return None

    unres = bool(summary.get("unrestricted"))
    def_spin = "beta" if (unres and default_spin == "beta") else "alpha"

    # 1. 纯编号（可选自旋前缀/后缀）
    m_num = _JUMP_NUM_RE.match(cleaned)
    if m_num:
        sp1 = _norm_spin_token(m_num.group("sp_pre"))
        sp2 = _norm_spin_token(m_num.group("sp_post"))
        if sp1 and sp2 and sp1 != sp2:
            return None
        explicit_spin = sp1 or sp2
        if not unres and explicit_spin == "beta":
            return None
        want_spin = explicit_spin or (def_spin if unres else None)
        num = int(m_num.group("num"))
        matches = [e for e in entries if e.label_no == num and (want_spin is None or e.spin_key == want_spin)]
        return matches[0] if len(matches) == 1 else None

    # 2. 前线符号 + 可选自旋 + 可选相对偏移（±N）
    m_sym = _JUMP_SYM_RE.match(cleaned)
    if not m_sym:
        return None
    spins = [
        s for s in (
            _norm_spin_token(m_sym.group("sp_pre")),
            _norm_spin_token(m_sym.group("sp_mid")),
            _norm_spin_token(m_sym.group("sp_post")),
        )
        if s is not None
    ]
    if len(spins) > 1:
        return None
    explicit_spin = spins[0] if spins else None
    if not unres and explicit_spin == "beta":
        return None
    target_spin = explicit_spin or def_spin
    base = m_sym.group("base")
    offset = int(m_sym.group("off")) if m_sym.group("off") else 0

    anchor: OrbitalEntry | None = None
    if base in ("h", "homo"):
        anchor = summary.get(f"homo_{target_spin}")
    elif base in ("l", "lumo"):
        anchor = summary.get(f"lumo_{target_spin}")
    elif base in ("s", "somo"):
        # 严格仅在存在单占据轨道（SOMO）且匹配指定自旋通道时解析，避免在闭壳层或无 β-SOMO 时误跳 HOMO
        somo_ids = set(summary.get("somo_indices") or ())
        somos = [
            e for e in entries
            if e.index in somo_ids and (explicit_spin is None or e.spin_key == explicit_spin)
        ]
        if somos:
            anchor = max(somos, key=lambda x: (x.energy_eh, x.label_no))
            target_spin = anchor.spin_key

    if anchor is None:
        return None
    if offset == 0:
        return anchor

    matches = [e for e in entries if e.spin_key == target_spin and e.label_no == anchor.label_no + offset]
    return matches[0] if len(matches) == 1 else None


_PILL_BTN_QSS = (
    "QPushButton { background: #F1F5F9; color: #1E293B; border: 1px solid #CBD5E1;"
    " border-radius: 5px; padding: 2px 6px; font-size: 10.5px; font-weight: 600; }"
    f"QPushButton:hover {{ background: {_ACCENT_SOFT}; color: {_ACCENT}; border-color: #93C5FD; }}"
    "QPushButton:pressed { background: #DBEAFE; color: #1D4ED8; border-color: #60A5FA; }"
    f"QPushButton:checked {{ background: {_ACCENT_SOFT}; color: {_ACCENT}; border-color: #93C5FD; }}"
    "QPushButton:disabled { background: #F8FAFC; color: #94A3B8; border-color: #E2E8F0; }"
)


def format_orbital_energies_table(
    entries: Sequence[OrbitalEntry],
    summary: dict | None = None,
    *,
    sep: str = ",",
) -> str:
    """将全部轨道能级条目格式化为 CSV / TSV 文本（按自旋通道与轨道编号升序）。"""
    s = summary if summary is not None else summarize_frontier(entries)
    unres = bool(s.get("unrestricted"))
    ordered = sorted(
        entries,
        key=lambda e: (0 if e.spin_key == "alpha" else 1, e.label_no, e.index),
    )
    lines = [sep.join(map(tr, ["轨道编号", "自旋", "占据数", "能量 (Eh)", "能量 (eV)", "对称性", "前线标记"]))]
    for e in ordered:
        sp = ("Alpha" if e.spin_key == "alpha" else "Beta") if unres else "Spatial"
        sym = str(e.sym or "").replace(sep, " ")
        lines.append(
            sep.join([
                str(e.label_no),
                sp,
                f"{e.occupation:g}",
                f"{e.energy_eh:.8f}",
                f"{e.energy_ev:.4f}",
                sym,
                _role(e, s),
            ])
        )
    return "\n".join(lines) + "\n"


from PySide6.QtCore import QAbstractTableModel, QModelIndex


class _LevelModel(QAbstractTableModel):
    """Create formatted cells only for visible rows, with a bounded per-view cache."""

    def __init__(self, columns, parent):
        super().__init__(parent)
        self.columns, self.count = columns, 0
        self.labels = []

    def replace(self, count, factory):
        from functools import lru_cache
        self.beginResetModel()
        self.count = count
        self.cell = lru_cache(512)(factory)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else self.count

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else self.columns

    def data(self, index, role=Qt.DisplayRole):
        if index.isValid() and role in (Qt.DisplayRole, Qt.TextAlignmentRole, Qt.FontRole,
                                        Qt.UserRole, Qt.ToolTipRole, Qt.BackgroundRole, Qt.ForegroundRole):
            return self.cell(index.row(), index.column()).data(role)
        return None

    def flags(self, index):
        return self.cell(index.row(), index.column()).flags() if index.isValid() else Qt.NoItemFlags

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal and 0 <= section < len(self.labels):
            return self.labels[section]
        return super().headerData(section, orientation, role)


class _LevelTable(QTableView):
    def __init__(self, columns, parent, changed):
        super().__init__(parent)
        self.levels = _LevelModel(columns, self)
        self.setModel(self.levels)
        self.verticalHeader().setDefaultSectionSize(26)
        self._press = None
        self._commit_cell = changed
        self.selectionModel().currentChanged.connect(
            lambda i, prev: changed(i.row(), i.column(), prev.row(), prev.column()))

    def mousePressEvent(self, event):
        self._press = None
        if event.button() == Qt.LeftButton:
            pos = event.position().toPoint()
            idx = self.indexAt(pos)
            target = idx.data(Qt.UserRole)
            if isinstance(target, int) and idx.flags() & Qt.ItemIsEnabled:
                self._press = QPersistentModelIndex(idx), target, pos, self.verticalScrollBar().value()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        self.mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.LeftButton:
            if self._press and (event.position().toPoint()-self._press[2]).manhattanLength()>3:
                self._press = None
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        pending, self._press = self._press, None
        if event.button()!=Qt.LeftButton:
            return super().mouseReleaseEvent(event)
        event.accept()
        if not pending:
            return
        idx, target, origin, top = pending
        pos=event.position().toPoint()
        if (not idx.isValid() or idx.data(Qt.UserRole)!=target or
                (pos-origin).manhattanLength()>3 or not self.viewport().rect().contains(pos)
                or self.verticalScrollBar().value()!=top):
            return
        self._commit_cell(idx.row(),idx.column(),-1,-1)

    def rowCount(self):
        return self.levels.count

    def setHorizontalHeaderLabels(self, labels):
        self.levels.labels = labels
        self.levels.headerDataChanged.emit(Qt.Horizontal, 0, len(labels)-1)

    def item(self, row, col):
        if self.levels.hasIndex(row, col):
            return self.levels.cell(row, col)

    def setCurrentCell(self, row, col):
        self.setCurrentIndex(self.levels.index(row, col))


class OrbitalLevelListWidget(QWidget):
    """通用分子轨道能级列表组件（自动适配闭壳单列与开壳 α/β 双列）。"""

    orbitalModeChanged = Signal(bool)
    orbitalSelected = Signal(int)  # emits entry.index

    def __init__(self, parent=None, *, interactive: bool = True, compact: bool = False):
        super().__init__(parent)
        self._interactive = bool(interactive)
        self._compact = bool(compact)
        self._entries: list[OrbitalEntry] = []
        self._entry_by_index: dict[int, OrbitalEntry] = {}
        self._summary: dict = {}
        self._unit: str = "eV"          # "eV" | "Eh"
        self._frontier_only: bool = False
        self._align_mode = "auto"
        self._wavefunction = None
        self._match_token = None
        self._spin_match = None
        self._auto_rows = []
        self._uco = False
        self._thresholds = (.9,.7)
        pair = settings.get("somo_thresholds", [90,70])
        if (isinstance(pair, (list,tuple)) and len(pair)==2 and all(type(v)==int for v in pair)
                and 0<pair[1]<pair[0]<=100):
            self._thresholds = (pair[0]/100,pair[1]/100)
        self._selected_index: int | None = None
        self._syncing: bool = False

        # 用于快速定位/更新单个轨道项的索引表
        self._single_row_by_idx: dict[int, int] = {}
        self._dual_cell_by_idx: dict[int, tuple[int, int]] = {}

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(5)

        # 1. 结构化科研能隙指标卡（取代原始脚本式文本堆砌；悬停查看完整 Eh/eV 明细）
        self.gap_card = QFrame(self)
        self.gap_card.setObjectName("orbitalGapCard")
        self.gap_card.setFixedHeight(42)
        self.gap_card.setStyleSheet(
            f"QFrame#orbitalGapCard {{ background: {_SURFACE}; border: 1px solid {_BORDER};"
            " border-radius: 7px; }"
            "QFrame#orbitalGapCard QLabel { background: transparent; border: none; }"
        )
        glay = QHBoxLayout(self.gap_card)
        glay.setContentsMargins(8, 3, 8, 3)
        glay.setSpacing(6)

        def _make_metric(cap_text: str, val_color: str):
            box = QWidget(self.gap_card)
            bl = QVBoxLayout(box)
            bl.setContentsMargins(2, 0, 2, 0)
            bl.setSpacing(0)
            cap = QLabel(cap_text, box)
            cap.setAlignment(Qt.AlignCenter)
            cap.setStyleSheet(f"font-size: 8.5pt; color: {_DIM}; font-weight: 500;")
            val = QLabel("—", box)
            val.setAlignment(Qt.AlignCenter)
            val.setStyleSheet(f"font-size: 11.5px; color: {val_color}; font-weight: 700;")
            bl.addWidget(cap)
            bl.addWidget(val)
            return box, cap, val

        def _make_vsep():
            sep = QFrame(self.gap_card)
            sep.setFixedWidth(1)
            sep.setFixedHeight(24)
            sep.setStyleSheet(f"background: {_BORDER}; border: none;")
            return sep

        self._m_left_box, self._m_left_cap, self._m_left_val = _make_metric("HOMO / LUMO", _TXT)
        self._m_sep1 = _make_vsep()
        self._m_mid_box, self._m_mid_cap, self._m_mid_val = _make_metric(tr("能隙 ΔE"), _ACCENT)
        self._m_sep2 = _make_vsep()
        self._m_right_box, self._m_right_cap, self._m_right_val = _make_metric("SOMO", T.SUCCESS_HOVER)

        glay.addWidget(self._m_left_box, 1)
        glay.addWidget(self._m_sep1)
        glay.addWidget(self._m_mid_box, 1)
        glay.addWidget(self._m_sep2)
        glay.addWidget(self._m_right_box, 1)
        self._m_sep2.hide()
        self._m_right_box.hide()
        lay.addWidget(self.gap_card)

        # 兼容旧 API 文本引用（隐藏，避免重复渲染脚本式横幅）
        self.lbl_gap = QLabel("", self)
        self.lbl_gap.hide()

        # 2. 双通道前线轨道、编号直达及按可用宽度换行的展开按钮
        ctrl_row = QHBoxLayout()
        ctrl_row.setContentsMargins(0, 0, 0, 0)
        ctrl_row.setSpacing(3)

        self.btn_homo = QPushButton("HOMO")
        self.btn_homo.setFixedHeight(25)
        self.btn_homo.setCursor(Qt.PointingHandCursor)
        self.btn_homo.setStyleSheet(_PILL_BTN_QSS)
        self.btn_homo.clicked.connect(lambda: self.jump_to("homo", "alpha"))
        ctrl_row.addWidget(self.btn_homo)

        self.btn_lumo = QPushButton("LUMO")
        self.btn_lumo.setFixedHeight(25)
        self.btn_lumo.setCursor(Qt.PointingHandCursor)
        self.btn_lumo.setStyleSheet(_PILL_BTN_QSS)
        self.btn_lumo.clicked.connect(lambda: self.jump_to("lumo", "alpha"))
        ctrl_row.addWidget(self.btn_lumo)

        self.btn_beta_homo = QPushButton("βH")
        self.btn_beta_lumo = QPushButton("βL")
        for button, kind, tip in (
                (self.btn_beta_homo, "homo", tr("跳转至 β-HOMO")),
                (self.btn_beta_lumo, "lumo", tr("跳转至 β-LUMO"))):
            button.setFixedHeight(25)
            button.setToolTip(tip)
            button.setCursor(Qt.PointingHandCursor)
            button.setStyleSheet(_PILL_BTN_QSS)
            button.clicked.connect(lambda _checked=False, k=kind: self.jump_to(k, "beta"))
            button.hide()
            ctrl_row.addWidget(button)

        self._jump_qss_ok = (
            f"QLineEdit {{ background: {_SURFACE}; color: {_TXT}; border: 1px solid #CBD5E1;"
            " border-radius: 5px; padding: 1px 4px; font-size: 10.5px; font-weight: 600; }"
            f"QLineEdit:hover {{ border-color: #94A3B8; }}"
            f"QLineEdit:focus {{ border: 1.5px solid {_ACCENT}; background: {_SURFACE}; }}"
        )
        self._jump_qss_err = (
            f"QLineEdit {{ background: #FEF2F2; color: #B91C1C; border: 1px solid #EF4444;"
            " border-radius: 5px; padding: 1px 4px; font-size: 10.5px; font-weight: 600; }"
        )
        self.edit_jump = QLineEdit(self)
        self.edit_jump.setPlaceholderText("h / l / #")
        self.edit_jump.setAlignment(Qt.AlignCenter)
        self.edit_jump.setFixedHeight(25)
        self.edit_jump.setMinimumWidth(54)
        self.edit_jump.setMaximumWidth(95)
        self.edit_jump.setStyleSheet(self._jump_qss_ok)
        self.edit_jump.setToolTip(
            tr("轨道编号或相对前线轨道的记号，如 51、h、l、h-1、l+2、ha、hb-1、267b")
        )
        self.edit_jump.returnPressed.connect(self._on_jump_number)
        self.edit_jump.textChanged.connect(self._clear_jump_error)
        ctrl_row.addWidget(self.edit_jump)

        self.combo_jump_spin = QComboBox(self)
        self.combo_jump_spin.setFixedHeight(25)
        self.combo_jump_spin.setMinimumWidth(62)
        self.combo_jump_spin.setStyleSheet(
            "QComboBox { padding: 1px 14px 1px 6px; font-size: 11px; font-weight: 600; }"
            "QComboBox::drop-down { width: 14px; border: none; }"
        )
        self.combo_jump_spin.addItem("α", "alpha")
        self.combo_jump_spin.addItem("β", "beta")
        self.combo_jump_spin.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.combo_jump_spin.hide()
        ctrl_row.addWidget(self.combo_jump_spin)

        self.btn_jump = QPushButton(tr("跳转"))
        self.btn_jump.setFixedHeight(25)
        self.btn_jump.setCursor(Qt.PointingHandCursor)
        self.btn_jump.setStyleSheet(_PILL_BTN_QSS)
        self.btn_jump.clicked.connect(self._on_jump_number)
        ctrl_row.addWidget(self.btn_jump)

        ctrl_row.addStretch(1)

        self.btn_scope = QPushButton(tr("展开所有轨道"))
        self.btn_scope.setFixedHeight(25)
        self.btn_scope.setCheckable(True)
        self.btn_scope.setCursor(Qt.PointingHandCursor)
        self.btn_scope.setToolTip(tr("轨道列表范围：全部轨道或 HOMO-3 ~ LUMO+3 前线轨道"))
        self.btn_scope.setStyleSheet(_PILL_BTN_QSS)
        self.btn_scope.toggled.connect(self._on_scope_toggled)
        self._nav = ctrl_row
        self._scope_row = QHBoxLayout()
        self._scope_row.addStretch(1)
        ctrl_row.addWidget(self.btn_scope)
        lay.addLayout(ctrl_row)
        lay.addLayout(self._scope_row)

        # 兼容旧 API 引用（单位切换已集成至下方表格标题行）
        self.btn_unit = QPushButton("eV", self)
        self.btn_unit.clicked.connect(self._toggle_unit)
        self.btn_unit.hide()

        # 3. 主能级表卡片（列头与下方数据列逐像素对齐 + 内嵌单位下拉 + 右侧导出轨道能量按钮）
        table_card = QFrame(self)
        table_card.setObjectName("orbitalTableCard")
        table_card.setStyleSheet(
            f"QFrame#orbitalTableCard {{ background: {_SURFACE}; border: 1px solid {_BORDER};"
            " border-radius: 8px; }"
        )
        tc_lay = QVBoxLayout(table_card)
        tc_lay.setContentsMargins(0, 0, 0, 0)
        tc_lay.setSpacing(0)

        hdr_bar = QFrame(table_card)
        hdr_bar.setObjectName("orbitalTableHeader")
        hdr_bar.setFixedHeight(28)
        hdr_bar.setStyleSheet(
            f"QFrame#orbitalTableHeader {{ background: {_SURFACE_2}; border: none;"
            f" border-bottom: 1px solid {_BORDER};"
            " border-top-left-radius: 7px; border-top-right-radius: 7px; }"
            "QFrame#orbitalTableHeader QLabel { background: transparent; border: none; }"
        )
        hlay = QHBoxLayout(hdr_bar)
        self._hdr_layout = hlay
        hlay.setContentsMargins(0, 0, 6, 0)
        hlay.setSpacing(0)

        self._hdr_left = QLabel(tr("轨道"), hdr_bar)
        self._hdr_left.setMinimumWidth(50)
        self._hdr_left.setAlignment(Qt.AlignCenter)
        self._hdr_left.setStyleSheet(f"font-size: 10.5px; font-weight: 700; color: {_DIM};")
        hlay.addWidget(self._hdr_left, 0)

        self._hdr_occ = QLabel(tr("占据"), hdr_bar)
        self._hdr_occ.setMinimumWidth(55)
        self._hdr_occ.setAlignment(Qt.AlignCenter)
        self._hdr_occ.setStyleSheet(f"font-size: 10.5px; font-weight: 700; color: {_DIM};")
        hlay.addWidget(self._hdr_occ, 0)

        self._hdr_sep = QFrame(hdr_bar)
        self._hdr_sep.setFixedSize(1, 14)
        self._hdr_sep.setStyleSheet(f"background: {_BORDER}; border: none;")
        self._hdr_sep.hide()
        hlay.addWidget(self._hdr_sep, 0)

        self._hdr_right = QLabel(tr("能量"), hdr_bar)
        self._hdr_right.setStyleSheet(f"font-size: 10.5px; font-weight: 700; color: {_DIM}; padding-left: 6px; padding-right: 4px;")
        hlay.addWidget(self._hdr_right, 0)

        self.combo_unit = QComboBox(hdr_bar)
        self.combo_unit.setFixedHeight(21)
        self.combo_unit.setMinimumWidth(82)
        self.combo_unit.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.combo_unit.setCursor(Qt.PointingHandCursor)
        self.combo_unit.setToolTip(tr("切换能级表能量单位（支持 eV、Eh 或双单位同显）"))
        self.combo_unit.setStyleSheet(
            f"QComboBox {{ background: {_SURFACE}; color: {_ACCENT}; border: 1px solid #CBD5E1;"
            " border-radius: 4px; padding: 0px 14px 0px 5px; font-size: 8.5pt; font-weight: 600; }"
            "QComboBox::drop-down { width: 14px; border: none; }"
            f"QComboBox:hover {{ border-color: {_ACCENT}; }}"
        )
        self.combo_unit.addItem("eV", "eV")
        self.combo_unit.addItem("Eh", "Eh")
        self.combo_unit.addItem("eV / Eh", "both")
        self.combo_unit.currentIndexChanged.connect(self._on_unit_combo_changed)
        self.combo_align = QComboBox(hdr_bar)
        self.combo_align.setStyleSheet(self.combo_unit.styleSheet())
        self.combo_align.setFixedHeight(21)
        self.combo_align.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.combo_align.addItem(tr("自动对齐"), "auto")
        self.combo_align.addItem(tr("按编号对齐"), "index")
        self.combo_align.addItem(tr("按能量对齐"), "energy")
        self.combo_align.setToolTip(tr("自动对齐优先核对同占据轨道的空间重叠。只有能量时按近似能量排版。"))
        self.combo_align.currentIndexChanged.connect(
            lambda _i: self.set_align_mode(self.combo_align.currentData()))
        self.combo_align.hide()
        hlay.insertWidget(0, self.combo_align)
        self.orbital_mode = QComboBox(hdr_bar)
        self.orbital_mode.addItems([tr("原始轨道"), tr("对应轨道 (UCO)")])
        self.orbital_mode.setToolTip(tr("对应轨道仅变换占据空间，数值为配对重叠。"))
        self.orbital_mode.setFixedHeight(23)
        self.orbital_mode.setMinimumContentsLength(5)
        self.orbital_mode.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.orbital_mode.setStyleSheet(self.combo_unit.styleSheet())
        self.orbital_mode.hide()
        self.orbital_mode.currentIndexChanged.connect(lambda i:self.orbitalModeChanged.emit(i==1))
        hlay.insertWidget(0,self.orbital_mode,1)
        hlay.addWidget(self.combo_unit, 0)

        self._hdr_spacer = QWidget(hdr_bar)
        self._hdr_spacer.setStyleSheet("background: transparent; border: none;")
        hlay.addWidget(self._hdr_spacer, 1)

        self.btn_export_energies = QPushButton(tr("导出"), hdr_bar)
        self.btn_export_energies.setFixedHeight(21)
        self.btn_export_energies.setCursor(Qt.PointingHandCursor)
        self.btn_export_energies.setToolTip(tr("导出全部轨道能量数据（CSV / TXT，含 Eh 与 eV）"))
        self.btn_export_energies.setStyleSheet(
            "QPushButton { background: #F1F5F9; color: #334155; border: 1px solid #CBD5E1;"
            " border-radius: 4px; padding: 0px 7px; font-size: 8.5pt; font-weight: 600; }"
            f"QPushButton:hover {{ background: {_ACCENT_SOFT}; color: {_ACCENT}; border-color: #93C5FD; }}"
            "QPushButton:disabled { background: #F8FAFC; color: #94A3B8; border-color: #E2E8F0; }"
        )
        self.btn_export_energies.clicked.connect(lambda: self.export_energies())
        hlay.addWidget(self.btn_export_energies, 0)
        tc_lay.addWidget(hdr_bar)

        self.stack = QStackedWidget(table_card)
        # The in-panel view must shrink with its parent under high DPI.
        # A clipped viewport can scroll to a row the user cannot see.
        self.stack.setMinimumHeight(64 if compact else 260)
        mono = QFont()
        mono.setFamilies(["Cascadia Mono", "Consolas", "Microsoft YaHei UI"])
        mono.setPointSize(9 if not compact else 8.5)

        self.table_single = _LevelTable(4, self.stack, self._on_single_cell_changed)
        self.list_single = self.table_single  # 兼容旧属性引用
        self.table_single.setFont(mono)
        self.table_single.horizontalHeader().setVisible(False)
        self.table_single.verticalHeader().setVisible(False)
        self.table_single.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table_single.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table_single.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table_single.setShowGrid(False)
        self.table_single.setStyleSheet(
            f"QTableView {{ background: {_SURFACE}; border: none;"
            " font-family: 'Cascadia Mono', 'Consolas', 'Microsoft YaHei UI'; font-size: 9pt;"
            f" border-bottom-left-radius: 7px; border-bottom-right-radius: 7px; color: {_TXT}; }}"
            "QTableView::item { padding: 3px 4px; border-bottom: 1px solid #F1F5F9; }"
            f"QTableView::item:selected {{ background: {_ACCENT_SOFT}; color: {_TXT}; }}"
        )
        shdr = self.table_single.horizontalHeader()
        shdr.setSectionResizeMode(0, QHeaderView.Fixed)
        shdr.setSectionResizeMode(1, QHeaderView.Fixed)
        shdr.setSectionResizeMode(2, QHeaderView.Stretch)
        shdr.setSectionResizeMode(3, QHeaderView.Fixed)
        self.table_single.setColumnWidth(0, 46)
        self.table_single.setColumnWidth(1, 55)
        self.table_single.setColumnWidth(3, 72)
        self.stack.addWidget(self.table_single)

        self.table_dual = _LevelTable(2, self.stack, self._on_dual_cell_changed)
        self.table_dual.setFont(mono)
        self.table_dual.setHorizontalHeaderLabels(["α (eV)", "β (eV)"])
        self.table_dual.horizontalHeader().setVisible(True)
        self.table_dual.verticalHeader().setVisible(False)
        self.table_dual.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table_dual.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table_dual.setSelectionBehavior(QAbstractItemView.SelectItems)
        self.table_dual.setShowGrid(False)
        self.table_dual.setStyleSheet(
            f"QTableView {{ background: {_SURFACE}; border: none;"
            " font-family: 'Cascadia Mono', 'Consolas', 'Microsoft YaHei UI'; font-size: 9pt;"
            f" border-bottom-left-radius: 7px; border-bottom-right-radius: 7px; color: {_TXT}; }}"
            "QTableView::item { padding: 3px 6px; border-bottom: 1px solid #F1F5F9; }"
            f"QTableView::item:selected {{ background: #DBEAFE; color: {_TXT}; }}"
        )
        hdr = self.table_dual.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.Stretch)
        self.stack.addWidget(self.table_dual)

        tc_lay.addWidget(self.stack, 1)
        lay.addWidget(table_card, 1)
        attach_retranslator(self)

    # ------------------------------------------------------------ 公共 API

    @property
    def is_unrestricted(self) -> bool:
        return bool(self._summary.get("unrestricted"))

    @property
    def unit(self) -> str:
        return self._unit

    @property
    def align_mode(self) -> str:
        return self._align_mode

    def set_entries(
        self,
        entries: Sequence[OrbitalEntry],
        *,
        default_frontier_threshold: int = 8,
        default_expanded: bool = False,
        wavefunction=None,
    ) -> None:
        self._entries = list(entries)
        if len({e.index for e in entries}) != len(entries):
            raise ValueError("Non-unique orbital index")
        self._entry_by_index = {e.index: e for e in self._entries}
        if self._selected_index not in self._entry_by_index:
            self._selected_index = None
        if wavefunction is not self._wavefunction:
            self.stop_matching()
            self._wavefunction = wavefunction
            if wavefunction is not None and wavefunction.is_unrestricted:
                self._start_matching(wavefunction)
        self._update_pairs()
        # 存在波函数文件时默认聚焦前线 8 条（HOMO-3..LUMO+3）节省算力；纯能级视图默认展开所有轨道
        has_more = len(self._entries) > default_frontier_threshold
        self._frontier_only = has_more and (not default_expanded)
        expanded = not self._frontier_only
        self.btn_scope.blockSignals(True)
        self.btn_scope.setVisible(has_more)
        self.btn_scope.setChecked(expanded)
        self.btn_scope.setText(tr("收起至前线") if expanded else tr("展开所有轨道"))
        self.btn_scope.blockSignals(False)

        unres = self.is_unrestricted
        self.btn_beta_homo.setVisible(unres)
        self.btn_beta_lumo.setVisible(unres)
        self.btn_beta_lumo.setEnabled(self._summary["lumo_beta"] is not None)
        self.btn_homo.setEnabled(self._summary["homo_alpha"] is not None)
        self.btn_lumo.setEnabled(self._summary["lumo_alpha"] is not None)
        self.btn_beta_homo.setEnabled(self._summary["homo_beta"] is not None)
        self.combo_jump_spin.setVisible(unres)
        self.btn_homo.setText("αH" if unres else "HOMO")
        self.btn_homo.setToolTip(tr("跳转至 α-HOMO") if unres else tr("跳转至 HOMO"))
        self.btn_lumo.setText("αL" if unres else "LUMO")
        self.btn_lumo.setToolTip(tr("跳转至 α-LUMO") if unres else tr("跳转至 LUMO"))
        self.combo_align.setVisible(unres)
        self._hdr_left.setVisible(not unres)
        self._hdr_right.setVisible(not unres)
        if unres:
            self._hdr_occ.hide()
            self._hdr_sep.hide()
            self._hdr_spacer.hide()
            self._hdr_layout.setStretchFactor(self.combo_align, 1)
            self.btn_export_energies.setStyleSheet(
                "QPushButton { background: #F1F5F9; color: #334155; border: 1px solid #CBD5E1;"
                " border-radius: 4px; padding: 0px 6px; margin-left: 4px; font-size: 8.5pt; font-weight: 600; }"
                f"QPushButton:hover {{ background: {_ACCENT_SOFT}; color: {_ACCENT}; border-color: #93C5FD; }}"
                "QPushButton:disabled { background: #F8FAFC; color: #94A3B8; border-color: #E2E8F0; }"
            )
        else:
            self._hdr_left.setMinimumWidth(46)
            self._hdr_left.setAlignment(Qt.AlignCenter)
            self._hdr_left.setStyleSheet(f"font-size: 10.5px; font-weight: 700; color: {_DIM};")
            self._hdr_left.setText(tr("轨道"))
            self._hdr_occ.show()
            self._hdr_sep.hide()
            self._hdr_right.setText(tr("能量"))
            self._hdr_right.setStyleSheet(
                f"font-size: 10.5px; font-weight: 700; color: {_DIM}; padding-left: 6px; padding-right: 4px;"
            )
            self._hdr_layout.setStretchFactor(self._hdr_left, 0)
            self._hdr_layout.setStretchFactor(self._hdr_right, 0)
            self._hdr_spacer.show()
            self._hdr_layout.setStretchFactor(self._hdr_spacer, 1)
            self.btn_export_energies.setStyleSheet(
                "QPushButton { background: #F1F5F9; color: #334155; border: 1px solid #CBD5E1;"
                " border-radius: 4px; padding: 0px 7px; font-size: 10px; font-weight: 600; }"
                f"QPushButton:hover {{ background: {_ACCENT_SOFT}; color: {_ACCENT}; border-color: #93C5FD; }}"
                "QPushButton:disabled { background: #F8FAFC; color: #94A3B8; border-color: #E2E8F0; }"
            )
        self.stack.setCurrentWidget(self.table_dual if unres else self.table_single)

        has_entries = bool(self._entries)
        self.btn_export_energies.setEnabled(has_entries)
        if has_entries:
            ha = self._summary.get("homo_alpha")
            self.edit_jump.blockSignals(True)
            self.edit_jump.setText(f"#{ha.label_no}" if ha is not None else "")
            self.edit_jump.blockSignals(False)
            self._clear_jump_error()
            self.edit_jump.setEnabled(True)
            self.btn_jump.setEnabled(True)
        else:
            self.edit_jump.clear()
            self.edit_jump.setEnabled(False)
            self.btn_jump.setEnabled(False)

        for btn in (self.btn_homo,self.btn_lumo,self.btn_beta_homo,self.btn_beta_lumo):
            btn.setVisible(not self._uco and (unres or btn in (self.btn_homo,self.btn_lumo)))
        self.combo_unit.setVisible(not self._uco)
        self.combo_align.setVisible(unres and not self._uco)
        self.btn_export_energies.setVisible(not self._uco)
        self._update_gap_card()
        self._fit_navigation()
        self._rebuild_view()

    def _fit_navigation(self):
        controls = [self.btn_homo, self.btn_lumo, self.btn_beta_homo, self.btn_beta_lumo,
                    self.edit_jump,
                    self.combo_jump_spin, self.btn_jump, self.btn_scope]
        required = sum((b.minimumWidth() if b is self.edit_jump else max(b.minimumWidth(), b.sizeHint().width())) + 4
                       for b in controls if not b.isHidden())
        target = self._scope_row if required > self.width() else self._nav
        if target.indexOf(self.btn_scope) < 0:
            target.addWidget(self.btn_scope)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_nav"):
            self._fit_navigation()

    def on_language_changed(self):
        if self._entries:
            self.btn_scope.setText(tr("展开所有轨道") if self._frontier_only else tr("收起至前线"))
            self._update_gap_card()
            self._fit_navigation()
            self._rebuild_view()

    def export_energies(self, out_path: str | None = None) -> bool:
        """导出全部轨道能量数据（CSV / TSV），经由唯一写出层 file_output.export_table 落盘。"""
        if not self._entries or self._uco:
            return False
        guard = None
        path = out_path
        if not path:
            from display.save_guard import pick_output
            path, guard = pick_output(
                self,
                tr("导出轨道能量"),
                "orbital_energies.csv",
                tr("CSV 表格 (*.csv);;制表符文本 (*.txt)"),
            )
            if not path:
                return False
        is_tsv = str(path).lower().endswith(".txt")
        lines = format_orbital_energies_table(self._entries, self._summary, sep="\t").splitlines()
        headers = lines[0].split("\t")
        rows = [ln.split("\t") for ln in lines[1:] if ln]
        import file_output
        res = file_output.export_table(
            path,
            headers,
            rows,
            fmt="txt" if is_tsv else "csv",
            delimiter="\t" if is_tsv else ",",
            excel_bom=not is_tsv,
            overwrite=True, target=guard,
        )
        if res.ok and self.btn_export_energies.isVisible():
            import os
            pos = self.btn_export_energies.mapToGlobal(QPoint(0, self.btn_export_energies.height() + 4))
            QToolTip.showText(
                pos,
                tr("已导出 {n} 条轨道能量至 {file}", n=len(self._entries), file=os.path.basename(res.path)),
                self.btn_export_energies,
            )
        return bool(res.ok)

    def set_unit(self, unit: str) -> None:
        raw = str(unit).strip().lower()
        u = "both" if raw in ("both", "ev/eh", "ev / eh") else ("Eh" if raw == "eh" else "eV")
        if u == self._unit:
            return
        self._unit = u
        self.btn_unit.setText("eV / Eh" if u == "both" else u)
        idx_u = self.combo_unit.findData(u)
        if idx_u >= 0:
            self.combo_unit.blockSignals(True)
            self.combo_unit.setCurrentIndex(idx_u)
            self.combo_unit.blockSignals(False)
        self._update_gap_card()
        self._rebuild_view()

    def _on_unit_combo_changed(self, _idx: int) -> None:
        u = str(self.combo_unit.currentData() or "eV")
        self.set_unit(u)

    def stop_matching(self):
        if self._match_token is not None:
            self._match_token.cancel()
            self._match_token = None
        self._wavefunction = None
        self._spin_match = None
        self.orbital_mode.hide()

    def _start_matching(self, wavefunction):
        token = self._match_token = CancellationToken()
        self.destroyed.connect(token.cancel)

        def ready(result, error):
            if self._match_token is not token or token.cancelled():
                return
            self._match_token = None
            if error is None and result is not None:
                # Do not scroll back to the selected orbital if the user was
                # inspecting a different part of the spectrum during the solve.
                table = self.table_dual
                top = table.rowAt(0)
                selected = table.currentIndex()
                keep_top = (top >= 0 and selected.isValid()
                            and not table.visualRect(selected).intersects(table.viewport().rect()))
                anchor = None
                if keep_top:
                    for col in (0, 1):
                        item = table.item(top, col)
                        if item is not None and item.data(Qt.UserRole) is not None:
                            anchor = item.data(Qt.UserRole)
                            break
                self._spin_match = result
                self.orbital_mode.setVisible(bool(result.uco) and self._interactive)
                self._update_pairs()
                self._rebuild_view()
                if anchor in self._dual_cell_by_idx:
                    table.scrollTo(table.model().index(*self._dual_cell_by_idx[anchor]), QAbstractItemView.PositionAtTop)
            self._update_gap_card()

        run_in_background(match_wavefunction, (wavefunction,), on_done=ready, token=token)

    def set_thresholds(self, confirm, candidate, *, persist=True):
        if not 0 < candidate < confirm <= 100:
            raise ValueError(tr("候选阈值必须低于确认阈值。"))
        self._thresholds = (confirm/100.,candidate/100.)
        if persist:
            settings.set("somo_thresholds", [int(confirm),int(candidate)])
        if not self._uco and self._entries:
            self._update_pairs()
            self._update_gap_card()
            self._rebuild_view()

    def _update_pairs(self):
        self._summary = s = summarize_frontier(self._entries, self._spin_match)
        self._auto_rows = []
        if self._uco:
            s.update(unrestricted=True, somo_indices=set(), homo_indices=set(), lumo_indices=set(),
                     homo_alpha=None, homo_beta=None, lumo_alpha=None, lumo_beta=None)
            self._auto_rows = self._pair_rows("index")
            return
        if s["unrestricted"]:
            if self._spin_match and not s["fractional_indices"] and s["spin_excess"]:
                confirmed, maybe = self._spin_match.assignments(*self._thresholds)
                eligible = {e.index for e in self._entries if abs(e.occupation-1.)<=1.e-6}
                confirmed &= eligible
                maybe &= eligible
                if len(confirmed)>round(abs(s["spin_excess"])):
                    maybe.update(confirmed)
                    confirmed=set()
                s["somo_indices"]=confirmed
                s["candidate_indices"]=maybe
            self._auto_rows = self._pair_rows("auto")
            if self._spin_match is None and not s["fractional_indices"]:
                s["candidate_indices"] = possible_somos(self._auto_rows, s["spin_excess"])

    def _pair_rows(self, mode):
        return pair_open_shell_levels(
            [e for e in self._entries if e.spin_key == "alpha"],
            [e for e in self._entries if e.spin_key == "beta"],
            mode=mode, match=self._spin_match)

    def set_align_mode(self, mode: str) -> None:
        mode = mode if mode in ("energy", "index") else "auto"
        if self._align_mode == mode:
            return
        self._align_mode = mode
        self.combo_align.setCurrentIndex(self.combo_align.findData(mode))
        if self.is_unrestricted:
            self._update_gap_card()
            self._rebuild_view()

    def set_frontier_only(self, enabled: bool) -> None:
        self._frontier_only = bool(enabled)
        expanded = not self._frontier_only
        self.btn_scope.blockSignals(True)
        self.btn_scope.setChecked(expanded)
        self.btn_scope.setText(tr("收起至前线") if expanded else tr("展开所有轨道"))
        self.btn_scope.blockSignals(False)
        self._rebuild_view()

    def mark_cached(self, orb_index: int) -> None:
        e = self._entry_by_index.get(orb_index)
        if e is None or e.cached:
            return
        e.cached = True
        table = self.table_dual if self.is_unrestricted else self.table_single
        model = table.levels
        if model.count:
            model.cell.cache_clear()
            table.viewport().update()

    def current_orbital_index(self) -> int | None:
        return self._selected_index

    def select_orbital(self, orb_index: int, *, emit: bool = True, center: bool = True) -> bool:
        if orb_index not in self._entry_by_index:
            return False
        # 若目标不在当前前线筛选内，自动展开全部以便定位
        if self._frontier_only:
            in_view = (
                (orb_index in self._dual_cell_by_idx)
                if self.is_unrestricted
                else (orb_index in self._single_row_by_idx)
            )
            if not in_view:
                self.set_frontier_only(False)

        table = self.table_dual if self.is_unrestricted else self.table_single
        prior = table.verticalScrollBar().value()
        self._selected_index = orb_index
        self._syncing = True
        try:
            if self.is_unrestricted:
                pos = self._dual_cell_by_idx.get(orb_index)
                if pos is None:
                    return False
                self.table_dual.setCurrentCell(pos[0], pos[1])
                it = self.table_dual.item(pos[0], pos[1])
                if center and it is not None:
                    self.table_dual.scrollTo(self.table_dual.currentIndex(), QAbstractItemView.PositionAtCenter)
            else:
                row = self._single_row_by_idx.get(orb_index)
                if row is None:
                    return False
                self.table_single.selectRow(row)
                self.table_single.setCurrentCell(row, 0)
                it = self.table_single.item(row, 0)
                if center and it is not None:
                    self.table_single.scrollTo(self.table_single.currentIndex(), QAbstractItemView.PositionAtCenter)
        finally:
            self._syncing = False
        if not center:
            table.verticalScrollBar().setValue(prior)
        e_sel = self._entry_by_index.get(orb_index)
        if e_sel is not None:
            self.edit_jump.blockSignals(True)
            self.edit_jump.setText(f"#{e_sel.label_no}")
            self.edit_jump.blockSignals(False)
            self._clear_jump_error()
            if self.is_unrestricted:
                sp_idx = 1 if e_sel.spin_key == "beta" else 0
                self.combo_jump_spin.blockSignals(True)
                self.combo_jump_spin.setCurrentIndex(sp_idx)
                self.combo_jump_spin.blockSignals(False)
        if emit and self._interactive:
            self.orbitalSelected.emit(orb_index)
        return True

    def jump_to(self, kind: str = "homo", spin: str = "alpha") -> bool:
        key = f"{kind}_{'beta' if spin == 'beta' else 'alpha'}"
        target = self._summary.get(key)
        if target is None:
            return False
        return self.select_orbital(target.index, emit=True)

    def jump_to_number(self, label_no: int, spin: str | None = None) -> bool:
        """按用户输入的轨道编号直接定位并选中（超出前线 8 条时自动展开全部）。"""
        want_spin = spin if spin in ("alpha", "beta") else (
            str(self.combo_jump_spin.currentData() or "alpha") if self.is_unrestricted else None
        )
        matches = [e for e in self._entries if e.label_no == int(label_no)
                   and (want_spin is None or e.spin_key == want_spin)]
        return len(matches) == 1 and self.select_orbital(matches[0].index, emit=True)

    def orbital_tag(self, index: int) -> str:
        entry = self._entry_by_index.get(index)
        if entry is None:
            return "MO"
        suffix = entry.spin_key[0] if self.is_unrestricted else ""
        if self._uco:
            return f"UCO{entry.label_no}{suffix}"
        role = _role(entry, self._summary)
        if role == "SOMO?":
            role = ""
        return f"MO{entry.label_no}{suffix}" + ("_" + role.rstrip(".") if role else "")

    def jump_to_expr(self, expr: str) -> bool:
        """按 Multiwfn 风格表达式（编号 / h / l / ha / hb-1 / l+2 / 267b 等）直达轨道。"""
        def_spin = str(self.combo_jump_spin.currentData() or "alpha") if self.is_unrestricted else "alpha"
        target = resolve_orbital_jump(expr, self._entries, self._summary, default_spin=def_spin)
        if target is None:
            return False
        ok = self.select_orbital(target.index, emit=True)
        if ok:
            self.edit_jump.blockSignals(True)
            self.edit_jump.setText(f"#{target.label_no}")
            self.edit_jump.blockSignals(False)
            self._clear_jump_error()
        return ok

    # ------------------------------------------------------------ 内部绘制与交互

    def _clear_jump_error(self) -> None:
        self.edit_jump.setStyleSheet(self._jump_qss_ok)

    def _on_jump_number(self) -> None:
        raw = self.edit_jump.text().strip()
        if not raw:
            return
        if not self.jump_to_expr(raw):
            self.edit_jump.setStyleSheet(self._jump_qss_err)
            if self.edit_jump.isVisible():
                pos = self.edit_jump.mapToGlobal(QPoint(0, self.edit_jump.height() + 2))
                QToolTip.showText(
                    pos,
                    tr("未找到匹配轨道：{raw}（示例：51、h、l、h-1、l+2、ha、hb-1）", raw=raw),
                    self.edit_jump,
                )
            QTimer.singleShot(1400, self, self._clear_jump_error)

    def _toggle_unit(self) -> None:
        self.set_unit("Eh" if self._unit == "eV" else "eV")

    def _on_scope_toggled(self, expanded: bool) -> None:
        self._frontier_only = not bool(expanded)
        self.btn_scope.setText(tr("收起至前线") if expanded else tr("展开所有轨道"))
        self._rebuild_view()

    def _fmt_e(self, eh: float) -> str:
        if self._unit == "Eh":
            return f"{eh:.3f}"
        if self._unit == "both":
            return f"{eh * EH_TO_EV:.2f}/{eh:.2f}"
        return f"{eh * EH_TO_EV:.2f}"

    def _fmt_e_with_unit(self, eh: float) -> str:
        if self._unit == "Eh":
            return f"{eh:.4f} Eh"
        if self._unit == "both":
            return f"{eh * EH_TO_EV:.2f} eV ({eh:.3f} Eh)"
        return f"{eh * EH_TO_EV:.2f} eV"

    def _fmt_gap(self, gap_eh: float | None, gap_ev: float | None) -> str:
        if gap_eh is None or gap_ev is None:
            return "—"
        if self._unit == "Eh":
            return f"{gap_eh:.4f} Eh"
        if self._unit == "both":
            return f"{gap_ev:.2f} eV / {gap_eh:.3f} Eh"
        return f"{gap_ev:.2f} eV"

    def _update_gap_card(self) -> None:
        if not self._entries:
            self._m_left_cap.setText(tr("分子轨道"))
            self._m_left_val.setText(tr("暂无能级"))
            self._m_sep1.hide()
            self._m_mid_box.hide()
            self._m_sep2.hide()
            self._m_right_box.hide()
            self.gap_card.setToolTip("")
            self.lbl_gap.setText(tr("暂无分子轨道能级"))
            return
        s = self._summary
        if self._uco:
            self._m_left_cap.setText("UCO")
            self._m_left_val.setText(tr("占据空间"))
            self._m_mid_cap.setText(tr("配对重叠"))
            self._m_mid_val.setText("⟨α|β⟩")
            self._m_sep2.hide()
            self._m_right_box.hide()
            self.gap_card.setToolTip(tr("对应轨道仅变换占据空间，数值为配对重叠。"))
            self.lbl_gap.setText("UCO")
            return
        unres = s["unrestricted"]
        self._m_mid_box.show()
        self._m_sep1.show()
        self._m_sep2.hide()
        self._m_right_box.hide()
        tip = []
        if unres:
            for spin, channel, cap, value in (
                    ("α", "alpha", self._m_left_cap, self._m_left_val),
                    ("β", "beta", self._m_mid_cap, self._m_mid_val)):
                cap.setText(spin + "  " + tr("能隙 ΔE"))
                value.setText(self._fmt_gap(s[f"gap_{channel}_eh"], s[f"gap_{channel}_ev"]))
                value.setStyleSheet(f"font-size: 11.5px; color: {_TXT}; font-weight: 700;")
            if self._match_token is not None:
                tip.append(tr("正在后台核对 α、β 轨道的空间重叠。"))
            if self._align_mode == "index":
                tip.append(tr("同号仅表示各自通道内的顺序。"))
            elif self._align_mode == "auto" and self._spin_match is not None:
                tip.append(tr("按空间重叠对齐同占据轨道，未匹配处留空。"))
            else:
                tip.append(tr("按相近能量排版，同行不代表空间配对。"))
            ids = s["somo_indices"] | s["candidate_indices"]
            if ids:
                mark = "SOMO" if s["somo_indices"] else "SOMO?"
                if not s["somo_indices"] and self._spin_match and self._spin_match.weights:
                    mark = tr("分散投影")
                names = [("α" if e.spin_key=="alpha" else "β")+str(e.label_no)
                         + ("?" if e.index in s["candidate_indices"] else "")
                         for e in sorted((self._entry_by_index[i] for i in ids),
                                         key=lambda e:e.label_no,reverse=True)]
                tip.append(mark + " " + ", ".join(names))
                self._m_sep2.show()
                self._m_right_box.show()
                self._m_right_cap.setText(mark)
                self._m_right_val.setText(", ".join(names[:3]) + (f" +{len(names)-3}" if len(names)>3 else ""))
                self._m_right_val.setStyleSheet(
                    f"font-size: 11.5px; color: {_SOMO_COL if mark == 'SOMO' else _DIM}; font-weight: 700;")
                if s["candidate_indices"] and self._spin_match is None:
                    tip.append(tr("SOMO? 为能量表中的候选，需波函数核实。"))
            if self._spin_match and self._spin_match.weights:
                tip.append(tr("未配对子空间维数 {n}",n=self._spin_match.dimension))
                tip.append(tr("未配对子空间的投影权重（非概率）"))
                for idx,weight in sorted(self._spin_match.weights.items(), key=lambda v:-v[1])[:6]:
                    e = self._entry_by_index.get(idx)
                    if e and weight>.0001:
                        tip.append(f"{'α' if e.spin_key=='alpha' else 'β'}{e.label_no}  {weight:.2%}")
                if self._spin_match.ambiguous or any(.01<w<.9 for w in self._spin_match.weights.values()):
                    tip.append(tr("轨道混合或简并时，单条轨道的归属可能不唯一。"))
            excess = s["spin_excess"]
            if excess is not None:
                tip.append(f"|Nα − Nβ| = {abs(excess):g}")
            self.lbl_gap.setText(f"α ΔE {self._m_left_val.text()} · β ΔE {self._m_mid_val.text()}")
            if ids:
                self.lbl_gap.setText(self.lbl_gap.text() + " · " + mark + " " + ", ".join(names))
        else:
            ha, la = s["homo_alpha"], s["lumo_alpha"]
            hl_txt = " / ".join(f"#{e.label_no}" if e else "—" for e in (ha, la))
            self._m_left_cap.setText("HOMO / LUMO")
            self._m_left_val.setText(hl_txt)
            self._m_mid_cap.setText(tr("能隙 ΔE"))
            self._m_mid_val.setText(self._fmt_gap(s["gap_alpha_eh"], s["gap_alpha_ev"]))
            self.lbl_gap.setText(f"HOMO/LUMO {hl_txt} · ΔE {self._m_mid_val.text()}")
            if s["somo_indices"]:
                names = [f"#{e.label_no}" for e in self._entries if e.index in s["somo_indices"]]
                tip.append("SOMO " + ", ".join(names))
                self.lbl_gap.setText(self.lbl_gap.text() + " · " + tip[-1])
                self._m_sep2.show()
                self._m_right_box.show()
                self._m_right_cap.setText("SOMO")
                self._m_right_val.setStyleSheet(
                    f"font-size: 11.5px; color: {_SOMO_COL}; font-weight: 700;")
                self._m_right_val.setText(", ".join(names[:3]) + (f" +{len(names)-3}" if len(names)>3 else ""))
        if s["fractional_indices"]:
            tip.append(tr("存在分数占据，对应通道不标注前线能隙。"))
        for spin, channel in (("α", "alpha"), ("β", "beta")):
            for kind in ("homo", "lumo"):
                e = s[kind + "_" + channel]
                if e is not None:
                    prefix = spin + " " if unres else ""
                    tip.append(f"{prefix}{kind.upper()} #{e.label_no}: {e.energy_ev:.4f} eV ({e.energy_eh:.6f} Eh)")
        tip.append(tr("橙色标记 HOMO，蓝色标记 LUMO，绿色标记明确单占据的空间轨道。等值面两色表示波函数相位。"))
        self.gap_card.setToolTip("\n".join(tip))
        self.lbl_gap.setToolTip(self.gap_card.toolTip())
        for label in (self._m_left_val, self._m_mid_val, self._m_right_val):
            label.setWordWrap(True)

    def _entry_badge_and_color(self, e: OrbitalEntry) -> tuple[str, QColor | None, bool]:
        mark = _role(e, self._summary)
        color = {"HOMO": _HOMO_COL, "LUMO": _LUMO_COL, "SOMO": _SOMO_COL, "SOMO?": _DIM}.get(
            mark, _MUTED if e.occupation <= 1e-6 else _TXT)
        return mark, QColor(color), bool(mark)

    def _spin_evidence(self, idx):
        evidence = []
        if idx in self._summary["homo_indices"]:
            evidence.append(tr("该轨道同时是本自旋通道的 HOMO。"))
        evidence.append(tr("未配对子空间权重 {weight:.1%}", weight=(self._spin_match.weights or self._spin_match.unpaired)[idx]))
        pair = self._spin_match.virtual.get(idx)
        if pair and pair[0] in self._entry_by_index:
            e = self._entry_by_index[pair[0]]
            label = ("α" if e.spin_key == "alpha" else "β") + str(e.label_no)
            evidence.append(tr("对应的 {name} 未占据，空间重叠绝对值为 {value:.4f}。", name=label, value=pair[1]))
        return evidence

    def _entry_tooltip(self, e: OrbitalEntry) -> str:
        sp = "α (Spin Up)" if e.spin_key == "alpha" else "β (Spin Down)"
        if self._uco:
            return self.orbital_tag(e.index)+" · "+tr("对应轨道仅变换占据空间，数值为配对重叠。")
        if not self.is_unrestricted:
            sp = tr("空间轨道")
        sym_txt = f"{e.sym} · " if e.sym else ""
        mark, _, _ = self._entry_badge_and_color(e)
        role_txt = f" [{mark.strip()}]" if mark.strip() else ""
        cache_line = tr("\n状态：● 该轨道网格已缓存") if e.cached else tr("\n状态：未缓存（点击后生成网格，已缓存轨道标记为 ●）")
        if not self._interactive:
            cache_line = ""
        if self.is_unrestricted:
            if mark == "SOMO?" and self._spin_match is None:
                cache_line += "\n" + tr("SOMO? 为能量表中的候选，需波函数核实。")
            if self._spin_match is not None and e.index in (self._spin_match.weights or self._spin_match.unpaired):
                cache_line += "\n" + "\n".join(self._spin_evidence(e.index))
            elif self._spin_match is not None and e.index in self._spin_match.partners:
                idx, strength = self._spin_match.partners[e.index]
                partner = self._entry_by_index[idx]
                name = ("α" if partner.spin_key == "alpha" else "β") + str(partner.label_no)
                cache_line += "\n" + tr("与 {name} 的空间重叠绝对值为 {value:.4f}", name=name, value=strength)
            if self._align_mode == "index":
                cache_line += "\n" + tr("同号仅表示各自通道内的顺序。")
            elif self._align_mode == "energy" or self._spin_match is None:
                cache_line += "\n" + tr("按相近能量排版，同行不代表空间配对。")
        return (
            tr(
                "{sym}轨道 #{no}{role}（{sp}）\n能量：{ev:.4f} eV  /  {eh:.7f} Eh\n占据数：{occ:g}{cache}",
                sym=sym_txt, no=e.label_no, role=role_txt, sp=sp,
                ev=e.energy_ev, eh=e.energy_eh, occ=e.occupation, cache=cache_line,
            )
        )

    def _rebuild_view(self) -> None:
        prior = self.table_dual.verticalScrollBar().value() if self.is_unrestricted else self.table_single.verticalScrollBar().value()
        visible = filter_frontier_entries(self._entries, window=3, summary=self._summary) if self._frontier_only else list(self._entries)
        self._single_row_by_idx.clear()
        self._dual_cell_by_idx.clear()
        self._syncing = True
        try:
            pt_sz = 8.2 if self._unit == "both" else 9.0
            base_font = QFont()
            base_font.setFamilies(["Cascadia Mono", "Consolas", "Microsoft YaHei UI"])
            base_font.setPointSizeF(pt_sz)
            base_font.setBold(False)
            bold_font = QFont(base_font)
            bold_font.setBold(True)

            if self.is_unrestricted:
                paired = self._auto_rows if self._uco or self._align_mode == "auto" else self._pair_rows(self._align_mode)
                if self._frontier_only:
                    kept = {o.index for o in visible}
                    paired = [row for row in paired if any(o and o.index in kept for o in row)]
                    visible = [o for row in paired for o in row if o]
                self.table_dual.setUpdatesEnabled(False)
                self.table_dual.setFont(base_font)
                fm = QFontMetrics(bold_font)
                self.table_dual.setMinimumWidth(0)
                unit_lbl = "eV / Eh" if self._unit == "both" else self._unit
                self.table_dual.setHorizontalHeaderLabels(["α · UCO","β · UCO"] if self._uco else
                                                           [f"α ({unit_lbl})", f"β ({unit_lbl})"])
                num_w = max(2, len(str(max((e.label_no for e in visible), default=1))))
                edges = (min(visible, key=lambda e:e.energy_eh, default=None),
                         max(visible, key=lambda e:e.energy_eh, default=None))
                longest = max((fm.horizontalAdvance(self._fmt_e(e.energy_eh)) for e in edges if e), default=0)
                col_width = fm.horizontalAdvance("9" * num_w + "↑  H ●") + longest
                for e in visible:
                    if e.index in self._summary["somo_indices"] or e.index in self._summary["candidate_indices"]:
                        col_width = max(col_width, fm.horizontalAdvance(
                            f"{e.label_no:>{num_w}d}↑ {self._fmt_e(e.energy_eh)} {_role(e, self._summary)} ●"))
                self.table_dual.horizontalHeader().setMinimumSectionSize(col_width + 16)
                def dual(r, c):
                    orb = paired[r][c]
                    if orb is None:
                        it = QTableWidgetItem("")
                        it.setFlags(Qt.NoItemFlags)
                        return it
                    arrow = ("↑" if c == 0 else "↓") if orb.occupation > 1e-6 else "·"
                    mark, col, bold = self._entry_badge_and_color(orb)
                    tag = {"HOMO": " H", "LUMO": " L", "Frac.": " ~",
                           "SOMO": " SOMO", "SOMO?": " SOMO?"}.get(mark, "")
                    if mark == "SOMO" and orb.index in self._summary["homo_indices"]:
                        tag = " H/SOMO"
                    dot = " ●" if orb.cached else ""
                    e_str = orb.sym if self._uco else self._fmt_e(orb.energy_eh)
                    txt = f"{orb.label_no:>{num_w}d}{arrow} {e_str}{tag}{dot}"
                    it = QTableWidgetItem(txt)
                    it.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
                    it.setFont(bold_font if bold else base_font)
                    it.setData(Qt.UserRole, orb.index)
                    it.setToolTip(self._entry_tooltip(orb))
                    if col is not None:
                        it.setForeground(QBrush(col))
                    if mark == "SOMO":
                        it.setBackground(QBrush(QColor(T.SUCCESS_SOFT)))
                    elif mark == "HOMO":
                        it.setBackground(QBrush(QColor(255, 247, 237)))
                    elif mark.strip() == "LUMO":
                        it.setBackground(QBrush(QColor(239, 246, 255)))
                    return it
                self._dual_cell_by_idx.update((orb.index, (r,c)) for r,pair in enumerate(paired)
                                              for c,orb in enumerate(pair) if orb is not None)
                self.table_dual.levels.replace(len(paired), dual)
                self.table_dual.setUpdatesEnabled(True)
            else:
                ordered = sorted(visible, key=lambda o: (-o.label_no, -o.index))
                self.table_single.setUpdatesEnabled(False)
                self.table_single.setFont(base_font)
                def single(row, c_idx):
                    orb = ordered[row]
                    occ = "↑↓" if orb.occupation >= 1.5 else ("↑" if orb.occupation > 1e-6 else "")
                    mark, col, bold = self._entry_badge_and_color(orb)
                    role = mark.strip()
                    if role == "Frac.":
                        occ = f"{orb.occupation:.3g}"
                    badge_txt = f"{role} ●" if (role and orb.cached) else (role or ("●" if orb.cached else ""))
                    if self._unit == "both":
                        e_part = f"{orb.energy_ev:7.2f} eV / {orb.energy_eh:6.3f} Eh"
                    elif self._unit == "Eh":
                        e_part = f"{orb.energy_eh:8.4f} Eh"
                    else:
                        e_part = f"{orb.energy_ev:7.2f} eV"
                    row_bg = (
                        QBrush(QColor(T.SUCCESS_SOFT)) if role == "SOMO" else
                        QBrush(QColor(255, 247, 237)) if role == "HOMO"
                        else (QBrush(QColor(239, 246, 255)) if role == "LUMO" else None)
                    )
                    tip = self._entry_tooltip(orb)
                    cells = (
                        (str(orb.label_no), Qt.AlignCenter),
                        (occ, Qt.AlignCenter),
                        (e_part, Qt.AlignLeft | Qt.AlignVCenter),
                        (badge_txt, Qt.AlignRight | Qt.AlignVCenter),
                    )
                    ctext, calign = cells[c_idx]
                    it = QTableWidgetItem(ctext)
                    it.setTextAlignment(calign)
                    it.setFont(bold_font if bold else base_font)
                    it.setData(Qt.UserRole, orb.index)
                    it.setToolTip(tip)
                    if col is not None:
                        it.setForeground(QBrush(col))
                    if row_bg is not None:
                        it.setBackground(row_bg)
                    return it
                self._single_row_by_idx.update((o.index, i) for i,o in enumerate(ordered))
                self.table_single.levels.replace(len(ordered), single)
                self.table_single.setUpdatesEnabled(True)
        finally:
            self._syncing = False

        # 保持之前选中的轨道高亮不丢失
        if self._selected_index in (self._dual_cell_by_idx if self.is_unrestricted else self._single_row_by_idx):
            self.select_orbital(self._selected_index, emit=False, center=False)
        (self.table_dual if self.is_unrestricted else self.table_single).verticalScrollBar().setValue(prior)

    def _on_single_cell_changed(self, row: int, _col: int, _pr: int, _pc: int) -> None:
        if self._syncing or row < 0:
            return
        it = self.table_single.item(row, 0)
        if it is None:
            return
        idx = it.data(Qt.UserRole)
        if isinstance(idx, int):
            self.select_orbital(idx, emit=False, center=False)
            if self._interactive:
                self.orbitalSelected.emit(idx)

    def _on_dual_cell_changed(self, row: int, col: int, _pr: int, _pc: int) -> None:
        if self._syncing or row < 0 or col < 0:
            return
        it = self.table_dual.item(row, col)
        if it is None:
            return
        idx = it.data(Qt.UserRole)
        if isinstance(idx, int):
            self.select_orbital(idx, emit=False, center=False)
            if self._interactive:
                self.orbitalSelected.emit(idx)
