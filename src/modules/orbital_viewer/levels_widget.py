# -*- coding: utf-8 -*-
"""modules.orbital_viewer.levels_widget —— 分子轨道能级列表与开壳层 α/β 双列对齐组件。

特性：
- 闭壳层（RHF/RKS）：简洁单列能级表（能量高在上、低在下）；
- 开壳层（UHF/UKS）：自动切换为 α（左）| β（右）双列视图，默认按能量容差横向对齐
  （直观呈现 SOMO 与自旋劈裂），支持一键切换为「按序号对齐（锚定 α/β HOMO 分界）」；
- 顶部 HOMO / LUMO / Gap 摘要卡（支持 eV / Eh 单位实时切换）、前线 ±10 / 全部筛选、
  一键跳转 HOMO / LUMO 及缓存状态 ● 标记。
"""
from __future__ import annotations

from dataclasses import dataclass
from itertools import zip_longest
import re
from typing import Sequence

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFileDialog, QFrame, QHBoxLayout, QHeaderView,
    QLabel, QLineEdit, QPushButton, QStackedWidget, QTableWidget, QTableWidgetItem,
    QToolTip, QVBoxLayout, QWidget,
)

from core import ui_tokens as T
from core.i18n import tr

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
_SOMO_COL = T.WARNING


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

    @property
    def spin_key(self) -> str:
        s = (self.spin or "alpha").strip().lower()
        return "beta" if s.startswith("b") else "alpha"

    @property
    def energy_ev(self) -> float:
        return self.energy_eh * EH_TO_EV


def _channel_homo_lumo(items: Sequence[OrbitalEntry]) -> tuple[OrbitalEntry | None, OrbitalEntry | None, int | None, int | None]:
    """在单自旋通道（按能量升序）中找最高占据 HOMO 与最低空轨道 LUMO。"""
    ordered = sorted(items, key=lambda o: (o.energy_eh, o.label_no, o.index))
    homo: OrbitalEntry | None = None
    lumo: OrbitalEntry | None = None
    homo_pos: int | None = None
    lumo_pos: int | None = None
    for pos, o in enumerate(ordered):
        if o.occupation > 1e-6:
            homo = o
            homo_pos = pos
    if homo_pos is not None:
        for pos in range(homo_pos + 1, len(ordered)):
            if ordered[pos].occupation <= 1e-6:
                lumo = ordered[pos]
                lumo_pos = pos
                break
    else:
        for pos, o in enumerate(ordered):
            if o.occupation <= 1e-6:
                lumo = o
                lumo_pos = pos
                break
    return homo, lumo, homo_pos, lumo_pos


def summarize_frontier(entries: Sequence[OrbitalEntry]) -> dict:
    """汇总闭壳层/开壳层 HOMO、LUMO、SOMO 与能隙信息。"""
    alphas = [e for e in entries if e.spin_key == "alpha"]
    betas = [e for e in entries if e.spin_key == "beta"]
    unrestricted = bool(alphas and betas)

    ha, la, _, _ = _channel_homo_lumo(alphas or entries)
    hb, lb, _, _ = _channel_homo_lumo(betas) if unrestricted else (None, None, None, None)

    gap_a_eh = (la.energy_eh - ha.energy_eh) if (ha is not None and la is not None) else None
    gap_b_eh = (lb.energy_eh - hb.energy_eh) if (hb is not None and lb is not None) else None

    somo_indices: set[int] = set()
    if unrestricted:
        occ_a = sorted([e for e in alphas if e.occupation > 1e-6], key=lambda o: (o.energy_eh, o.index))
        occ_b = sorted([e for e in betas if e.occupation > 1e-6], key=lambda o: (o.energy_eh, o.index))
        n_unpaired = len(occ_a) - len(occ_b)
        if n_unpaired > 0:
            for o in occ_a[-n_unpaired:]:
                somo_indices.add(o.index)
        elif n_unpaired < 0:
            for o in occ_b[n_unpaired:]:
                somo_indices.add(o.index)

    return {
        "unrestricted": unrestricted,
        "homo_alpha": ha,
        "lumo_alpha": la,
        "gap_alpha_eh": gap_a_eh,
        "gap_alpha_ev": gap_a_eh * EH_TO_EV if gap_a_eh is not None else None,
        "homo_beta": hb,
        "lumo_beta": lb,
        "gap_beta_eh": gap_b_eh,
        "gap_beta_ev": gap_b_eh * EH_TO_EV if gap_b_eh is not None else None,
        "somo_indices": somo_indices,
    }


def filter_frontier_entries(entries: Sequence[OrbitalEntry], *, window: int = 10) -> list[OrbitalEntry]:
    """保留每个自旋通道 HOMO-window ~ LUMO+window 范围内的前线轨道。"""
    by_spin: dict[str, list[OrbitalEntry]] = {}
    for e in entries:
        by_spin.setdefault(e.spin_key, []).append(e)

    kept_ids: set[int] = set()
    for ch_items in by_spin.values():
        ordered = sorted(ch_items, key=lambda o: (o.energy_eh, o.label_no, o.index))
        if len(ordered) <= 2 * window + 2:
            kept_ids.update(o.index for o in ordered)
            continue
        _, _, h_pos, l_pos = _channel_homo_lumo(ordered)
        anchor_lo = h_pos if h_pos is not None else (l_pos if l_pos is not None else 0)
        anchor_hi = l_pos if l_pos is not None else anchor_lo
        lo = max(0, anchor_lo - window)
        hi = min(len(ordered), anchor_hi + window + 1)
        kept_ids.update(o.index for o in ordered[lo:hi])
    return [e for e in entries if e.index in kept_ids]


def pair_open_shell_levels(
    alpha_entries: Sequence[OrbitalEntry],
    beta_entries: Sequence[OrbitalEntry],
    *,
    mode: str = "compact",
    tol_ev: float = 0.25,
) -> list[tuple[OrbitalEntry | None, OrbitalEntry | None]]:
    """开壳层 α/β 双列排列算法（能量高在上、低在下）。

    - ``mode="compact"``（默认）：α 与 β 各自按能量由高到低紧凑顺序排列，不插入空行占位；
    - ``mode="energy"``：仅对能量差 ≤ tol_ev 的异自旋轨道横向配对；
    - ``mode="index"``：以各自 HOMO 所在相对位置为 0 锚点横向对齐。
    """
    alphas = sorted(alpha_entries, key=lambda o: (o.energy_eh, o.label_no, o.index))
    betas = sorted(beta_entries, key=lambda o: (o.energy_eh, o.label_no, o.index))

    if mode == "compact":
        a_desc = list(reversed(alphas))
        b_desc = list(reversed(betas))
        return list(zip_longest(a_desc, b_desc, fillvalue=None))

    if mode == "index":
        _, _, ha_pos, la_pos = _channel_homo_lumo(alphas)
        _, _, hb_pos, lb_pos = _channel_homo_lumo(betas)
        a_anchor = ha_pos if ha_pos is not None else (la_pos or 0)
        b_anchor = hb_pos if hb_pos is not None else (lb_pos or 0)
        a_map = {pos - a_anchor: o for pos, o in enumerate(alphas)}
        b_map = {pos - b_anchor: o for pos, o in enumerate(betas)}
        rel_keys = sorted(set(a_map) | set(b_map), reverse=True)
        return [(a_map.get(k), b_map.get(k)) for k in rel_keys]

    # mode == "energy"
    tol_eh = max(1e-6, float(tol_ev) / EH_TO_EV)
    combined = sorted(
        list(alphas) + list(betas),
        key=lambda o: (-o.energy_eh, 0 if o.spin_key == "alpha" else 1, -o.label_no),
    )
    rows: list[list[OrbitalEntry | None]] = []
    for orb in combined:
        slot = 0 if orb.spin_key == "alpha" else 1
        other_slot = 1 - slot
        best_idx = -1
        best_diff = tol_eh + 1.0
        for r_idx, row in enumerate(rows):
            if row[slot] is None and row[other_slot] is not None:
                diff = abs(orb.energy_eh - row[other_slot].energy_eh)
                if diff <= tol_eh and diff < best_diff:
                    best_diff = diff
                    best_idx = r_idx
        if best_idx >= 0:
            rows[best_idx][slot] = orb
        else:
            new_row: list[OrbitalEntry | None] = [None, None]
            new_row[slot] = orb
            rows.append(new_row)

    def _row_key(r: list[OrbitalEntry | None]) -> float:
        vals = [x.energy_eh for x in r if x is not None]
        return -(sum(vals) / len(vals))

    rows.sort(key=_row_key)
    return [(r[0], r[1]) for r in rows]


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
        for e in entries:
            if e.label_no == num and (want_spin is None or e.spin_key == want_spin):
                return e
        return None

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

    channel = sorted(
        [e for e in entries if (not unres or e.spin_key == target_spin)],
        key=lambda x: (x.label_no, x.index),
    )
    pos = next((i for i, e in enumerate(channel) if e.index == anchor.index), -1)
    if pos < 0:
        return None
    target_pos = pos + offset
    if 0 <= target_pos < len(channel):
        return channel[target_pos]
    return None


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
    ha, la = s.get("homo_alpha"), s.get("lumo_alpha")
    hb, lb = s.get("homo_beta"), s.get("lumo_beta")
    somos = set(s.get("somo_indices") or ())

    def _role(e: OrbitalEntry) -> str:
        if e.index in somos:
            return "SOMO"
        if (ha is not None and e.index == ha.index) or (hb is not None and e.index == hb.index):
            return "HOMO"
        if (la is not None and e.index == la.index) or (lb is not None and e.index == lb.index):
            return "LUMO"
        return ""

    ordered = sorted(
        entries,
        key=lambda e: (0 if e.spin_key == "alpha" else 1, e.label_no, e.index),
    )
    lines = [sep.join(["轨道编号", "自旋", "占据数", "能量 (Eh)", "能量 (eV)", "对称性", "前线标记"])]
    for e in ordered:
        sp = ("Alpha" if e.spin_key == "alpha" else "Beta") if unres else "RHF"
        sym = str(e.sym or "").replace(sep, " ")
        lines.append(
            sep.join([
                str(e.label_no),
                sp,
                f"{e.occupation:g}",
                f"{e.energy_eh:.8f}",
                f"{e.energy_ev:.4f}",
                sym,
                _role(e),
            ])
        )
    return "\n".join(lines) + "\n"


class OrbitalLevelListWidget(QWidget):
    """通用分子轨道能级列表组件（自动适配闭壳单列与开壳 α/β 双列）。"""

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
        self._align_mode: str = "compact"  # "compact" | "energy" | "index"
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
        self._m_mid_box, self._m_mid_cap, self._m_mid_val = _make_metric("能隙 ΔE", _ACCENT)
        self._m_sep2 = _make_vsep()
        self._m_right_box, self._m_right_cap, self._m_right_val = _make_metric("β 能隙", "#0F766E")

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

        # 2. 单行紧凑导航工具栏：HOMO / LUMO / βH + 轨道号直达 + 展开全部（零换行堆叠）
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
        self.btn_beta_homo.setFixedHeight(25)
        self.btn_beta_homo.setToolTip("跳转至 β-HOMO")
        self.btn_beta_homo.setCursor(Qt.PointingHandCursor)
        self.btn_beta_homo.setStyleSheet(_PILL_BTN_QSS)
        self.btn_beta_homo.clicked.connect(lambda: self.jump_to("homo", "beta"))
        self.btn_beta_homo.hide()
        ctrl_row.addWidget(self.btn_beta_homo)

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
        self.edit_jump.setFixedWidth(58)
        self.edit_jump.setStyleSheet(self._jump_qss_ok)
        self.edit_jump.setToolTip(
            "轨道编号或相对前线轨道的记号，如 51、h、l、h-1、l+2、ha、hb-1、267b"
        )
        self.edit_jump.returnPressed.connect(self._on_jump_number)
        self.edit_jump.textChanged.connect(self._clear_jump_error)
        ctrl_row.addWidget(self.edit_jump)

        self.combo_jump_spin = QComboBox(self)
        self.combo_jump_spin.setFixedHeight(25)
        self.combo_jump_spin.setFixedWidth(42)
        self.combo_jump_spin.setStyleSheet(
            "QComboBox { padding: 1px 14px 1px 6px; font-size: 11px; font-weight: 600; }"
            "QComboBox::drop-down { width: 14px; border: none; }"
        )
        self.combo_jump_spin.addItem("α", "alpha")
        self.combo_jump_spin.addItem("β", "beta")
        self.combo_jump_spin.hide()
        ctrl_row.addWidget(self.combo_jump_spin)

        self.btn_jump = QPushButton("跳转")
        self.btn_jump.setFixedHeight(25)
        self.btn_jump.setCursor(Qt.PointingHandCursor)
        self.btn_jump.setStyleSheet(_PILL_BTN_QSS)
        self.btn_jump.clicked.connect(self._on_jump_number)
        ctrl_row.addWidget(self.btn_jump)

        ctrl_row.addStretch(1)

        self.btn_scope = QPushButton("展开所有轨道")
        self.btn_scope.setFixedHeight(25)
        self.btn_scope.setCheckable(True)
        self.btn_scope.setCursor(Qt.PointingHandCursor)
        self.btn_scope.setToolTip("轨道列表范围：全部轨道或 HOMO-3 ~ LUMO+3 前线轨道")
        self.btn_scope.setStyleSheet(_PILL_BTN_QSS)
        self.btn_scope.toggled.connect(self._on_scope_toggled)
        ctrl_row.addWidget(self.btn_scope)
        lay.addLayout(ctrl_row)

        # 兼容旧 API 引用（单位切换已集成至下方表格标题行）
        self.btn_unit = QPushButton("eV", self)
        self.btn_unit.clicked.connect(self._toggle_unit)
        self.btn_unit.hide()
        self._align_row = QWidget(self)
        self._align_row.hide()
        self.btn_align_toggle = QPushButton(self._align_row)
        self.btn_align_energy = QPushButton(self._align_row)
        self.btn_align_energy.setCheckable(True)
        self.btn_align_energy.setChecked(True)
        self.btn_align_index = QPushButton(self._align_row)
        self.btn_align_index.setCheckable(True)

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

        self._hdr_left = QLabel("轨道", hdr_bar)
        self._hdr_left.setFixedWidth(46)
        self._hdr_left.setAlignment(Qt.AlignCenter)
        self._hdr_left.setStyleSheet(f"font-size: 10.5px; font-weight: 700; color: {_DIM};")
        hlay.addWidget(self._hdr_left, 0)

        self._hdr_occ = QLabel("占据", hdr_bar)
        self._hdr_occ.setFixedWidth(36)
        self._hdr_occ.setAlignment(Qt.AlignCenter)
        self._hdr_occ.setStyleSheet(f"font-size: 10.5px; font-weight: 700; color: {_DIM};")
        hlay.addWidget(self._hdr_occ, 0)

        self._hdr_sep = QFrame(hdr_bar)
        self._hdr_sep.setFixedSize(1, 14)
        self._hdr_sep.setStyleSheet(f"background: {_BORDER}; border: none;")
        self._hdr_sep.hide()
        hlay.addWidget(self._hdr_sep, 0)

        self._hdr_right = QLabel("能量", hdr_bar)
        self._hdr_right.setStyleSheet(f"font-size: 10.5px; font-weight: 700; color: {_DIM}; padding-left: 6px; padding-right: 4px;")
        hlay.addWidget(self._hdr_right, 0)

        self.combo_unit = QComboBox(hdr_bar)
        self.combo_unit.setFixedHeight(21)
        self.combo_unit.setFixedWidth(76)
        self.combo_unit.setCursor(Qt.PointingHandCursor)
        self.combo_unit.setToolTip("切换能级表能量单位（支持 eV、Eh 或双单位同显）")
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
        hlay.addWidget(self.combo_unit, 0)

        self._hdr_spacer = QWidget(hdr_bar)
        self._hdr_spacer.setStyleSheet("background: transparent; border: none;")
        hlay.addWidget(self._hdr_spacer, 1)

        self.btn_export_energies = QPushButton("导出", hdr_bar)
        self.btn_export_energies.setFixedHeight(21)
        self.btn_export_energies.setCursor(Qt.PointingHandCursor)
        self.btn_export_energies.setToolTip("导出全部轨道能量数据（CSV / TXT，含 Eh 与 eV）")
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
        self.stack.setMinimumHeight(210 if compact else 260)
        mono = QFont()
        mono.setFamilies(["Cascadia Mono", "Consolas", "Microsoft YaHei UI"])
        mono.setPointSize(9 if not compact else 8.5)

        self.table_single = QTableWidget(0, 4, self.stack)
        self.list_single = self.table_single  # 兼容旧属性引用
        self.table_single.setFont(mono)
        self.table_single.horizontalHeader().setVisible(False)
        self.table_single.verticalHeader().setVisible(False)
        self.table_single.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table_single.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table_single.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table_single.setShowGrid(False)
        self.table_single.setStyleSheet(
            f"QTableWidget {{ background: {_SURFACE}; border: none;"
            " font-family: 'Cascadia Mono', 'Consolas', 'Microsoft YaHei UI'; font-size: 9pt;"
            f" border-bottom-left-radius: 7px; border-bottom-right-radius: 7px; color: {_TXT}; }}"
            "QTableWidget::item { padding: 3px 4px; border-bottom: 1px solid #F1F5F9; }"
            f"QTableWidget::item:selected {{ background: {_ACCENT_SOFT}; color: {_TXT}; }}"
        )
        shdr = self.table_single.horizontalHeader()
        shdr.setSectionResizeMode(0, QHeaderView.Fixed)
        shdr.setSectionResizeMode(1, QHeaderView.Fixed)
        shdr.setSectionResizeMode(2, QHeaderView.Stretch)
        shdr.setSectionResizeMode(3, QHeaderView.Fixed)
        self.table_single.setColumnWidth(0, 46)
        self.table_single.setColumnWidth(1, 36)
        self.table_single.setColumnWidth(3, 54)
        self.table_single.currentCellChanged.connect(self._on_single_cell_changed)
        self.stack.addWidget(self.table_single)

        self.table_dual = QTableWidget(0, 2, self.stack)
        self.table_dual.setFont(mono)
        self.table_dual.setHorizontalHeaderLabels(["α (eV)", "β (eV)"])
        self.table_dual.horizontalHeader().setVisible(False)
        self.table_dual.verticalHeader().setVisible(False)
        self.table_dual.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table_dual.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table_dual.setSelectionBehavior(QAbstractItemView.SelectItems)
        self.table_dual.setShowGrid(False)
        self.table_dual.setStyleSheet(
            f"QTableWidget {{ background: {_SURFACE}; border: none;"
            " font-family: 'Cascadia Mono', 'Consolas', 'Microsoft YaHei UI'; font-size: 9pt;"
            f" border-bottom-left-radius: 7px; border-bottom-right-radius: 7px; color: {_TXT}; }}"
            "QTableWidget::item { padding: 3px 6px; border-bottom: 1px solid #F1F5F9; }"
            f"QTableWidget::item:selected {{ background: #DBEAFE; color: {_TXT}; }}"
        )
        hdr = self.table_dual.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.Stretch)
        self.table_dual.currentCellChanged.connect(self._on_dual_cell_changed)
        self.stack.addWidget(self.table_dual)

        tc_lay.addWidget(self.stack, 1)
        lay.addWidget(table_card, 1)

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
    ) -> None:
        self._entries = list(entries)
        self._entry_by_index = {e.index: e for e in self._entries}
        self._summary = summarize_frontier(self._entries)
        # 存在波函数文件时默认聚焦前线 8 条（HOMO-3..LUMO+3）节省算力；纯能级视图默认展开所有轨道
        has_more = len(self._entries) > default_frontier_threshold
        self._frontier_only = has_more and (not default_expanded)
        expanded = not self._frontier_only
        self.btn_scope.blockSignals(True)
        self.btn_scope.setVisible(has_more)
        self.btn_scope.setChecked(expanded)
        self.btn_scope.setText("收起至前线" if expanded else "展开所有轨道")
        self.btn_scope.blockSignals(False)

        unres = self.is_unrestricted
        self.btn_beta_homo.setVisible(unres)
        self.combo_jump_spin.setVisible(unres)
        self.btn_homo.setText("αH" if unres else "HOMO")
        self.btn_homo.setToolTip("跳转至 α-HOMO" if unres else "跳转至 HOMO")
        self.btn_lumo.setText("αL" if unres else "LUMO")
        self.btn_lumo.setToolTip("跳转至 α-LUMO" if unres else "跳转至 LUMO")
        if unres:
            self._hdr_left.setMinimumWidth(0)
            self._hdr_left.setMaximumWidth(16777215)
            self._hdr_left.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            self._hdr_left.setStyleSheet(f"font-size: 10.5px; font-weight: 700; color: {_DIM}; padding-left: 8px;")
            self._hdr_left.setText("α 轨道")
            self._hdr_occ.hide()
            self._hdr_sep.show()
            self._hdr_right.setText("β 轨道")
            self._hdr_right.setStyleSheet(f"font-size: 10.5px; font-weight: 700; color: {_DIM}; padding-left: 6px;")
            self._hdr_layout.setStretchFactor(self._hdr_left, 1)
            self._hdr_layout.setStretchFactor(self._hdr_right, 1)
            self._hdr_spacer.hide()
            self._hdr_layout.setStretchFactor(self._hdr_spacer, 0)
            self.btn_export_energies.setStyleSheet(
                "QPushButton { background: #F1F5F9; color: #334155; border: 1px solid #CBD5E1;"
                " border-radius: 4px; padding: 0px 6px; margin-left: 4px; font-size: 8.5pt; font-weight: 600; }"
                f"QPushButton:hover {{ background: {_ACCENT_SOFT}; color: {_ACCENT}; border-color: #93C5FD; }}"
                "QPushButton:disabled { background: #F8FAFC; color: #94A3B8; border-color: #E2E8F0; }"
            )
        else:
            self._hdr_left.setFixedWidth(46)
            self._hdr_left.setAlignment(Qt.AlignCenter)
            self._hdr_left.setStyleSheet(f"font-size: 10.5px; font-weight: 700; color: {_DIM};")
            self._hdr_left.setText("轨道")
            self._hdr_occ.show()
            self._hdr_sep.hide()
            self._hdr_right.setText("能量")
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

        self._update_gap_card()
        self._rebuild_view()

    def export_energies(self, out_path: str | None = None) -> bool:
        """导出全部轨道能量数据（CSV / TSV），经由唯一写出层 file_output.export_table 落盘。"""
        if not self._entries:
            return False
        path = out_path
        if not path:
            path, _ = QFileDialog.getSaveFileName(
                self,
                "导出轨道能量",
                "orbital_energies.csv",
                "CSV 表格 (*.csv);;制表符文本 (*.txt)",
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
            overwrite=True,
        )
        if res.ok and self.btn_export_energies.isVisible():
            import os
            pos = self.btn_export_energies.mapToGlobal(QPoint(0, self.btn_export_energies.height() + 4))
            QToolTip.showText(
                pos,
                f"已导出 {len(self._entries)} 条轨道能量至 {os.path.basename(res.path)}",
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

    def set_align_mode(self, mode: str) -> None:
        m = mode if mode in ("compact", "index", "energy") else "compact"
        self._align_mode = m
        self.btn_align_energy.setChecked(m == "energy")
        self.btn_align_index.setChecked(m == "index")
        if self.is_unrestricted:
            self._rebuild_view()

    def set_frontier_only(self, enabled: bool) -> None:
        self._frontier_only = bool(enabled)
        expanded = not self._frontier_only
        self.btn_scope.blockSignals(True)
        self.btn_scope.setChecked(expanded)
        self.btn_scope.setText("收起至前线" if expanded else "展开所有轨道")
        self.btn_scope.blockSignals(False)
        self._rebuild_view()

    def mark_cached(self, orb_index: int) -> None:
        e = self._entry_by_index.get(orb_index)
        if e is None or e.cached:
            return
        e.cached = True
        if self.is_unrestricted:
            pos = self._dual_cell_by_idx.get(orb_index)
            if pos is not None:
                it = self.table_dual.item(pos[0], pos[1])
                if it is not None and "●" not in it.text():
                    it.setText(f"{it.text()} ●")
                    it.setToolTip(self._entry_tooltip(e))
        else:
            row = self._single_row_by_idx.get(orb_index)
            if row is not None:
                it = self.table_single.item(row, 3)
                if it is not None and "●" not in it.text():
                    txt = it.text().strip()
                    it.setText(f"{txt} ●" if txt else "●")
                tip = self._entry_tooltip(e)
                for col_i in range(4):
                    cell = self.table_single.item(row, col_i)
                    if cell is not None:
                        cell.setToolTip(tip)

    def current_orbital_index(self) -> int | None:
        return self._selected_index

    def select_orbital(self, orb_index: int, *, emit: bool = True) -> bool:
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

        self._selected_index = orb_index
        self._syncing = True
        try:
            if self.is_unrestricted:
                pos = self._dual_cell_by_idx.get(orb_index)
                if pos is None:
                    return False
                self.table_dual.setCurrentCell(pos[0], pos[1])
                it = self.table_dual.item(pos[0], pos[1])
                if it is not None:
                    self.table_dual.scrollToItem(it, QAbstractItemView.PositionAtCenter)
            else:
                row = self._single_row_by_idx.get(orb_index)
                if row is None:
                    return False
                self.table_single.selectRow(row)
                self.table_single.setCurrentCell(row, 0)
                it = self.table_single.item(row, 0)
                if it is not None:
                    self.table_single.scrollToItem(it, QAbstractItemView.PositionAtCenter)
        finally:
            self._syncing = False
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
        fallback = None
        for e in self._entries:
            if e.label_no == int(label_no):
                if want_spin is None or e.spin_key == want_spin:
                    return self.select_orbital(e.index, emit=True)
                if fallback is None:
                    fallback = e
        if fallback is not None:
            return self.select_orbital(fallback.index, emit=True)
        return False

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
                    f"未找到匹配轨道：{raw}（示例：51、h、l、h-1、l+2、ha、hb-1）",
                    self.edit_jump,
                )
            QTimer.singleShot(1400, self._clear_jump_error)

    def _toggle_unit(self) -> None:
        self.set_unit("Eh" if self._unit == "eV" else "eV")

    def _on_scope_toggled(self, expanded: bool) -> None:
        self._frontier_only = not bool(expanded)
        self.btn_scope.setText("收起至前线" if expanded else "展开所有轨道")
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
            self._m_left_cap.setText("分子轨道")
            self._m_left_val.setText("暂无能级")
            self._m_sep1.hide()
            self._m_mid_box.hide()
            self._m_sep2.hide()
            self._m_right_box.hide()
            self.gap_card.setToolTip("")
            self.lbl_gap.setText("暂无分子轨道能级")
            return
        s = self._summary
        if s.get("unrestricted"):
            ha, la = s.get("homo_alpha"), s.get("lumo_alpha")
            hb, lb = s.get("homo_beta"), s.get("lumo_beta")
            has_somo = bool(s.get("somo_indices"))
            ga_txt = self._fmt_gap(s.get("gap_alpha_eh"), s.get("gap_alpha_ev"))
            gb_txt = self._fmt_gap(s.get("gap_beta_eh"), s.get("gap_beta_ev"))
            if has_somo and ha is not None:
                self._m_left_cap.setText("SOMO")
                self._m_left_val.setText(f"#{ha.label_no}")
                self._m_left_val.setStyleSheet(f"font-size: 11.5px; color: {_SOMO_COL}; font-weight: 700;")
                self._m_mid_cap.setText("α 能隙")
                self._m_mid_val.setText(ga_txt)
                self._m_mid_val.setStyleSheet(f"font-size: 11.5px; color: {_ACCENT}; font-weight: 700;")
                self._m_right_cap.setText("β 能隙")
                self._m_right_val.setText(gb_txt)
                self._m_right_val.setStyleSheet("font-size: 11.5px; color: #0F766E; font-weight: 700;")
                self._m_sep1.show()
                self._m_mid_box.show()
                self._m_sep2.show()
                self._m_right_box.show()
                self.lbl_gap.setText(f"SOMO #{ha.label_no} · α ΔE {ga_txt} · β ΔE {gb_txt}")
            else:
                self._m_left_cap.setText("α 能隙 (ΔE)")
                self._m_left_val.setText(ga_txt)
                self._m_left_val.setStyleSheet(f"font-size: 11.5px; color: {_ACCENT}; font-weight: 700;")
                self._m_mid_cap.setText("β 能隙 (ΔE)")
                self._m_mid_val.setText(gb_txt)
                self._m_mid_val.setStyleSheet("font-size: 11.5px; color: #0F766E; font-weight: 700;")
                self._m_sep1.show()
                self._m_mid_box.show()
                self._m_sep2.hide()
                self._m_right_box.hide()
                self.lbl_gap.setText(f"α ΔE {ga_txt} · β ΔE {gb_txt}")
            tip_lines = []
            if ha is not None:
                tag = "SOMO" if ha.index in s["somo_indices"] else "HOMO"
                tip_lines.append(f"α {tag} #{ha.label_no}: {ha.energy_ev:.4f} eV ({ha.energy_eh:.6f} Eh)")
            if la is not None:
                tip_lines.append(f"α LUMO #{la.label_no}: {la.energy_ev:.4f} eV ({la.energy_eh:.6f} Eh)")
            if hb is not None:
                tip_lines.append(f"β HOMO #{hb.label_no}: {hb.energy_ev:.4f} eV ({hb.energy_eh:.6f} Eh)")
            if lb is not None:
                tip_lines.append(f"β LUMO #{lb.label_no}: {lb.energy_ev:.4f} eV ({lb.energy_eh:.6f} Eh)")
            tip = "\n".join(tip_lines)
            self.gap_card.setToolTip(tip)
            self.lbl_gap.setToolTip(tip)
        else:
            ha, la = s.get("homo_alpha"), s.get("lumo_alpha")
            hl_txt = f"#{ha.label_no} / #{la.label_no}" if (ha is not None and la is not None) else (
                f"#{ha.label_no}" if ha is not None else "—"
            )
            ga_txt = self._fmt_gap(s.get("gap_alpha_eh"), s.get("gap_alpha_ev"))
            self._m_left_cap.setText("HOMO / LUMO")
            self._m_left_val.setText(hl_txt)
            self._m_left_val.setStyleSheet(f"font-size: 11.5px; color: {_TXT}; font-weight: 700;")
            self._m_mid_cap.setText("能隙 ΔE")
            self._m_mid_val.setText(ga_txt)
            self._m_mid_val.setStyleSheet(f"font-size: 11.5px; color: {_ACCENT}; font-weight: 700;")
            self._m_sep1.show()
            self._m_mid_box.show()
            self._m_sep2.hide()
            self._m_right_box.hide()
            self.lbl_gap.setText(f"HOMO/LUMO {hl_txt} · ΔE {ga_txt}")
            tip_lines = []
            if ha is not None:
                tip_lines.append(f"HOMO #{ha.label_no}: {ha.energy_ev:.4f} eV ({ha.energy_eh:.6f} Eh)")
            if la is not None:
                tip_lines.append(f"LUMO #{la.label_no}: {la.energy_ev:.4f} eV ({la.energy_eh:.6f} Eh)")
            if s.get("gap_alpha_ev") is not None:
                tip_lines.append(f"能隙 ΔE: {s['gap_alpha_ev']:.4f} eV ({s['gap_alpha_eh']:.6f} Eh)")
            tip = "\n".join(tip_lines)
            self.gap_card.setToolTip(tip)
            self.lbl_gap.setToolTip(tip)

    def _entry_badge_and_color(self, e: OrbitalEntry) -> tuple[str, QColor | None, bool]:
        s = self._summary
        ha, la = s.get("homo_alpha"), s.get("lumo_alpha")
        hb, lb = s.get("homo_beta"), s.get("lumo_beta")
        if e.index in s.get("somo_indices", ()):
            return " SOMO", QColor(_SOMO_COL), True
        if (ha is not None and e.index == ha.index) or (hb is not None and e.index == hb.index):
            return " HOMO", QColor(_HOMO_COL), True
        if (la is not None and e.index == la.index) or (lb is not None and e.index == lb.index):
            return " LUMO", QColor(_LUMO_COL), True
        if e.occupation <= 1e-6:
            return "", QColor(_MUTED), False
        return "", QColor(_TXT), False

    def _entry_tooltip(self, e: OrbitalEntry) -> str:
        sp = "α (Spin Up)" if e.spin_key == "alpha" else "β (Spin Down)"
        sym_txt = f"{e.sym} · " if e.sym else ""
        mark, _, _ = self._entry_badge_and_color(e)
        role_txt = f" [{mark.strip()}]" if mark.strip() else ""
        cache_line = tr("\n状态：● 该轨道网格已缓存") if e.cached else tr("\n状态：未缓存（点击后生成网格，已缓存轨道标记为 ●）")
        return (
            tr(
                "{sym}轨道 #{no}{role}（{sp}）\n能量：{ev:.4f} eV  /  {eh:.7f} Eh\n占据数：{occ:g}{cache}",
                sym=sym_txt, no=e.label_no, role=role_txt, sp=sp,
                ev=e.energy_ev, eh=e.energy_eh, occ=e.occupation, cache=cache_line,
            )
        )

    def _rebuild_view(self) -> None:
        visible = filter_frontier_entries(self._entries, window=3) if self._frontier_only else list(self._entries)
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
                alphas = [e for e in visible if e.spin_key == "alpha"]
                betas = [e for e in visible if e.spin_key == "beta"]
                paired = pair_open_shell_levels(alphas, betas, mode=self._align_mode)
                self.table_dual.setUpdatesEnabled(False)
                self.table_dual.clearContents()
                self.table_dual.setRowCount(len(paired))
                self.table_dual.setFont(base_font)
                unit_lbl = "eV / Eh" if self._unit == "both" else self._unit
                self.table_dual.setHorizontalHeaderLabels([f"α ({unit_lbl})", f"β ({unit_lbl})"])
                num_w = max(2, len(str(max((e.label_no for e in visible), default=1))))
                for r, (oa, ob) in enumerate(paired):
                    self.table_dual.setRowHeight(r, 26)
                    for c, orb in enumerate((oa, ob)):
                        if orb is None:
                            it = QTableWidgetItem("")
                            it.setFlags(Qt.NoItemFlags)
                            it.setFont(base_font)
                            self.table_dual.setItem(r, c, it)
                            continue
                        arrow = ("↑" if c == 0 else "↓") if orb.occupation > 1e-6 else "·"
                        mark, col, bold = self._entry_badge_and_color(orb)
                        tag = {"SOMO": " S", "HOMO": " H", "LUMO": " L"}.get(mark.strip(), "")
                        dot = " ●" if orb.cached else ""
                        e_str = self._fmt_e(orb.energy_eh)
                        txt = f"{orb.label_no:>{num_w}d}{arrow} {e_str:>7s}{tag}{dot}"
                        it = QTableWidgetItem(txt)
                        it.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
                        it.setFont(bold_font if bold else base_font)
                        it.setData(Qt.UserRole, orb.index)
                        it.setToolTip(self._entry_tooltip(orb))
                        if col is not None:
                            it.setForeground(QBrush(col))
                        if mark.strip() in ("HOMO", "SOMO"):
                            it.setBackground(QBrush(QColor(255, 247, 237)))
                        elif mark.strip() == "LUMO":
                            it.setBackground(QBrush(QColor(239, 246, 255)))
                        self.table_dual.setItem(r, c, it)
                        self._dual_cell_by_idx[orb.index] = (r, c)
                self.table_dual.setUpdatesEnabled(True)
            else:
                ordered = sorted(visible, key=lambda o: (-o.energy_eh, -o.label_no, -o.index))
                self.table_single.setUpdatesEnabled(False)
                self.table_single.clearContents()
                self.table_single.setRowCount(len(ordered))
                self.table_single.setFont(base_font)
                for row, orb in enumerate(ordered):
                    self.table_single.setRowHeight(row, 26)
                    occ = "↑↓" if orb.occupation >= 1.5 else ("↑" if orb.occupation > 1e-6 else "")
                    mark, col, bold = self._entry_badge_and_color(orb)
                    role = mark.strip()
                    badge_txt = f"{role} ●" if (role and orb.cached) else (role or ("●" if orb.cached else ""))
                    if self._unit == "both":
                        e_part = f"{orb.energy_ev:7.2f} eV / {orb.energy_eh:6.3f} Eh"
                    elif self._unit == "Eh":
                        e_part = f"{orb.energy_eh:8.4f} Eh"
                    else:
                        e_part = f"{orb.energy_ev:7.2f} eV"
                    row_bg = (
                        QBrush(QColor(255, 247, 237)) if role in ("HOMO", "SOMO")
                        else (QBrush(QColor(239, 246, 255)) if role == "LUMO" else None)
                    )
                    tip = self._entry_tooltip(orb)
                    cells = (
                        (str(orb.label_no), Qt.AlignCenter),
                        (occ, Qt.AlignCenter),
                        (e_part, Qt.AlignLeft | Qt.AlignVCenter),
                        (badge_txt, Qt.AlignRight | Qt.AlignVCenter),
                    )
                    for c_idx, (ctext, calign) in enumerate(cells):
                        it = QTableWidgetItem(ctext)
                        it.setTextAlignment(calign)
                        it.setFont(bold_font if bold else base_font)
                        it.setData(Qt.UserRole, orb.index)
                        it.setToolTip(tip)
                        if col is not None:
                            it.setForeground(QBrush(col))
                        if row_bg is not None:
                            it.setBackground(row_bg)
                        self.table_single.setItem(row, c_idx, it)
                    self._single_row_by_idx[orb.index] = row
                self.table_single.setUpdatesEnabled(True)
        finally:
            self._syncing = False

        # 保持之前选中的轨道高亮不丢失
        if self._selected_index is not None:
            self.select_orbital(self._selected_index, emit=False)

    def _on_single_cell_changed(self, row: int, _col: int, _pr: int, _pc: int) -> None:
        if self._syncing or row < 0:
            return
        it = self.table_single.item(row, 0)
        if it is None:
            return
        idx = it.data(Qt.UserRole)
        if isinstance(idx, int):
            self._selected_index = idx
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
            self._selected_index = idx
            if self._interactive:
                self.orbitalSelected.emit(idx)
