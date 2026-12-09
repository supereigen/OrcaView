# -*- coding: utf-8 -*-
"""modules.structure_editor.builder —— GaussView 风格左侧中部悬浮纯图标建模盘。

设计原则：
- 极简紧凑（146 px 宽），悬浮于三维画布左侧垂直居中，不挤压视口，支持按住顶栏自由拖动；
- 顶部保留 GaussView 经典 2D 活跃元素片段预览 + 环/片段库入口；
- 下方 3×4 纯矢量图标网格，零按钮下文字、零底部说明条、单行简洁 Tooltip；
- 测量/编辑卡片（MeasurePanel）紧贴工具盘右侧按需浮出并随拖动联动。
"""
from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QAbstractButton, QApplication, QFrame, QGridLayout, QHBoxLayout, QLabel, QToolButton,
    QVBoxLayout, QWidget,
)

from core import ui_tokens as T
from display.ui_kit import IconButton, draw_line_icon, make_font

from .viewer import _chemistry


def _fragment_template(ref: str):
    """片段模板：内置条目按 SMILES 取预烘焙模板，自定义片段按键从用户片段库读取。"""
    from . import ring_library
    if ref.startswith("custom:"):
        from .fragment_library import FragmentLibrary
        try:
            return FragmentLibrary().structure(ref)
        except ValueError:
            return None
    return ring_library.get_ready_structure(ref)


@lru_cache(maxsize=96)
def _ring_preview_icon(smiles: str) -> QIcon:
    """将活跃环/片段的离线 2D SVG 渲染为清晰缩略图标（缓存复用）；自定义片段用三维投影缩略图。"""
    from PySide6.QtSvg import QSvgRenderer
    from . import ring_library
    from .icons import make_icon

    if smiles.startswith("custom:"):
        tpl = _fragment_template(smiles)
        if tpl is not None:
            from .fragment_picker import render_fragment_icon
            return render_fragment_icon(tpl, None, QSize(48, 34))
        return make_icon("fragment_ring", 20)
    try:
        svg = ring_library.depiction_svg(smiles, 48, 34)
        renderer = QSvgRenderer(svg)
        if renderer.isValid():
            pix = QPixmap(96, 68)
            pix.setDevicePixelRatio(2.0)
            pix.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pix)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            renderer.render(painter, QRectF(1, 1, 46, 32))
            painter.end()
            return QIcon(pix)
    except Exception:  # noqa: BLE001
        pass
    return make_icon("fragment_ring", 20)


class _SplitPreviewCard(QAbstractButton):
    """顶部双区交互 2D 预览卡（单击主体 = 立即进入放置模式；双击、右键或点击右下角 ▾ = 弹出选择器）。"""

    primaryClicked = Signal()
    pickerRequested = Signal()

    def __init__(self, parent: QWidget | None = None, *, size: tuple[int, int] = (61, 46)):
        super().__init__(parent)
        self._active = False
        self._hovered = False
        self._hover_chevron = False
        self._pressed_in_chevron = False
        self.setFixedSize(size[0], size[1])
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)
        self._primary_timer = QTimer(self)
        self._primary_timer.setSingleShot(True)
        self._primary_timer.timeout.connect(self._emit_primary)
        self.clicked.connect(self._on_clicked)

    def _chevron_rect(self) -> QRectF:
        w, h = float(self.width()), float(self.height())
        return QRectF(w - 19.0, h - 16.0, 18.0, 15.0)

    def _in_chevron(self, pos: QPointF) -> bool:
        return self._chevron_rect().contains(pos)

    def set_active(self, active: bool) -> None:
        active = bool(active)
        if self._active != active:
            self._active = active
            self.update()

    # 兼容外部使用 setChecked / isChecked 检查激活状态
    def setChecked(self, checked: bool) -> None:
        self.set_active(checked)

    def isChecked(self) -> bool:
        return self._active

    def open_picker(self) -> None:
        self.pickerRequested.emit()

    def _on_clicked(self) -> None:
        if self._pressed_in_chevron:
            self._pressed_in_chevron = False
            self.pickerRequested.emit()
        else:
            # 延迟到系统双击间隔之后再触发主动作：若期间发生双击则只弹出选择器，避免先放置片段
            self._primary_timer.start(max(120, QApplication.doubleClickInterval()))

    def _emit_primary(self) -> None:
        self.primaryClicked.emit()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            event.accept()
            self.pickerRequested.emit()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed_in_chevron = self._in_chevron(event.position())
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        # 双击与右键一致：直接弹出元素 / 片段选择器（不调用基类，避免再次触发单击放置）
        if event.button() == Qt.MouseButton.LeftButton:
            event.accept()
            self._primary_timer.stop()
            self._pressed_in_chevron = False
            self.pickerRequested.emit()
            return
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event) -> None:
        in_ch = self._in_chevron(event.position())
        if in_ch != self._hover_chevron:
            self._hover_chevron = in_ch
            self.update()
        super().mouseMoveEvent(event)

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self._hover_chevron = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        rect = QRectF(self.rect()).adjusted(0.8, 0.8, -0.8, -0.8)
        if self._active:
            p.setPen(QPen(QColor(T.ACCENT_RING), 1.5))
            p.setBrush(QColor(T.ACCENT_SOFT))
        elif self._hovered:
            p.setPen(QPen(QColor(T.LINE_STRONG), 1.0))
            p.setBrush(QColor("#F1F5F9"))
        else:
            p.setPen(QPen(QColor(T.LINE), 1.0))
            p.setBrush(QColor(T.SURFACE_SUNKEN))
        p.drawRoundedRect(rect, T.RADIUS_TILE, T.RADIUS_TILE)

        icon = self.icon()
        if not icon.isNull():
            icon.paint(p, QRect(4, 3, self.width() - 12, self.height() - 6), Qt.AlignmentFlag.AlignCenter)

        # 右下角常驻下拉角标 ▾（浅色底片 + 深色三角，悬停时加深）
        ch = self._chevron_rect()
        chip = ch.adjusted(1.0, 1.0, -1.5, -1.5)
        p.setPen(Qt.PenStyle.NoPen)
        if self._hover_chevron:
            p.setBrush(QColor("#C7D7FE" if self._active else "#CBD5E1"))
        else:
            p.setBrush(QColor("#DCE7FE" if self._active else "#E2E8F0"))
        p.drawRoundedRect(chip, 4.0, 4.0)

        cx = chip.center().x()
        cy = chip.center().y() + 0.6
        tri = QPolygonF([
            QPointF(cx - 4.2, cy - 2.2),
            QPointF(cx + 4.2, cy - 2.2),
            QPointF(cx, cy + 2.8),
        ])
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(T.ACCENT if (self._active or self._hover_chevron) else T.TEXT_2))
        p.drawPolygon(tri)
        p.end()


_FragmentPreviewBtn = _SplitPreviewCard


class _ToolIconBtn(QToolButton):
    """38×38 圆角纯图标建模按钮（无文字标签，清晰悬停与激活态）。"""

    def __init__(
        self,
        icon: QIcon,
        tooltip: str,
        parent: QWidget | None = None,
        *,
        checkable: bool = False,
        size: tuple[int, int] = (38, 38),
    ):
        super().__init__(parent)
        self.setObjectName("builderIconBtn")
        self.setIcon(icon)
        self.setIconSize(QSize(21, 21))
        self.setFixedSize(size[0], size[1])
        self.setCheckable(checkable)
        self.setToolTip(tooltip)
        self.setAccessibleName(tooltip.split(" (", 1)[0])
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setStyleSheet(
            f"QToolButton#builderIconBtn {{"
            f"  background: {T.SURFACE}; border: 1px solid {T.LINE};"
            f"  border-radius: {T.RADIUS_TILE}px; padding: 0px;"
            f"}}"
            f"QToolButton#builderIconBtn:hover:enabled {{"
            f"  background: #F1F5F9; border-color: {T.LINE_STRONG};"
            f"}}"
            f"QToolButton#builderIconBtn:pressed:enabled {{"
            f"  background: {T.ACCENT_SOFT}; border-color: {T.ACCENT_RING};"
            f"}}"
            f"QToolButton#builderIconBtn:checked {{"
            f"  background: {T.ACCENT_SOFT}; border: 1.5px solid {T.ACCENT_RING};"
            f"}}"
            f"QToolButton#builderIconBtn:disabled {{"
            f"  background: {T.SURFACE_SUNKEN}; border-color: transparent;"
            f"}}"
        )


class BuilderPalette(QFrame):
    """左侧中部悬浮可拖动建模工具盘（不挤压 3D 画布，兼容 builder_dock 常用接口）。"""

    visibilityChanged = Signal(bool)
    moved = Signal()

    _LEFT_MARGIN = 12

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("builderPalette")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedWidth(146)
        self.setStyleSheet(
            "QFrame#builderPalette { background: #FFFFFF; border-radius: 12px;"
            " border: 1px solid #E5E7EB; border-bottom: 2px solid #D9DFE8; }"
        )
        self._host: QWidget | None = None
        self._drag_origin: QPoint | None = None
        self._user_pos: QPoint | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # 26px 极简拖动手柄栏
        self._handle = QFrame(self)
        self._handle.setObjectName("builderHandle")
        self._handle.setFixedHeight(28)
        self._handle.setCursor(Qt.CursorShape.OpenHandCursor)
        self._handle.setStyleSheet(
            f"QFrame#builderHandle {{ background: transparent; border: none;"
            f" border-bottom: 1px solid {T.LINE}; }}"
        )
        hrow = QHBoxLayout(self._handle)
        hrow.setContentsMargins(10, 0, 5, 0)
        hrow.setSpacing(4)

        lbl = QLabel("建模", self._handle)
        lbl.setFont(make_font(8.5, 600))
        lbl.setStyleSheet(f"color: {T.TEXT_2}; background: transparent; border: none;")
        lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        hrow.addWidget(lbl, 1)

        self.close_button = IconButton(
            draw_line_icon("close", 12, T.TEXT_3), "隐藏建模盘", self._handle, size=20
        )
        self.close_button.clicked.connect(self.hide)
        hrow.addWidget(self.close_button)
        outer.addWidget(self._handle)

        self.body = QVBoxLayout()
        self.body.setContentsMargins(9, 8, 9, 9)
        self.body.setSpacing(7)
        outer.addLayout(self.body)

        self._handle.installEventFilter(self)

    def widget(self) -> QWidget:
        return self

    def isFloating(self) -> bool:
        return True

    def attach_to(self, host: QWidget) -> None:
        if self._host is not None and self._host is not host:
            try:
                self._host.removeEventFilter(self)
            except RuntimeError:
                pass
        self._host = host
        self.setParent(host)
        host.installEventFilter(self)
        self.reposition()

    def detach(self, fallback_parent: QWidget | None = None) -> None:
        if self._host is not None:
            try:
                self._host.removeEventFilter(self)
            except RuntimeError:
                pass
            self._host = None
        self.hide()
        self.setParent(fallback_parent)

    def reposition(self) -> None:
        host = self._host or self.parentWidget()
        if host is None:
            return
        self.adjustSize()
        if self._user_pos is not None:
            x = max(6, min(self._user_pos.x(), max(6, host.width() - self.width() - 6)))
            y = max(6, min(self._user_pos.y(), max(6, host.height() - self.height() - 6)))
        else:
            x = self._LEFT_MARGIN
            y = max(12, (host.height() - self.height()) // 2)
        self.move(x, y)
        if not self.isHidden():
            self.raise_()
        self.moved.emit()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.reposition()
        self.raise_()
        self.visibilityChanged.emit(True)

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self.visibilityChanged.emit(False)

    def eventFilter(self, obj, event) -> bool:
        et = event.type()
        if obj is self._host and et in (QEvent.Type.Resize, QEvent.Type.Show):
            self.reposition()
        elif obj is self._handle:
            if et == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                self._drag_origin = event.globalPosition().toPoint() - self.pos()
                self._handle.setCursor(Qt.CursorShape.ClosedHandCursor)
                return True
            if et == QEvent.Type.MouseMove and self._drag_origin is not None:
                host = self._host or self.parentWidget()
                pos = event.globalPosition().toPoint() - self._drag_origin
                if host is not None:
                    pos = QPoint(
                        max(6, min(pos.x(), max(6, host.width() - self.width() - 6))),
                        max(6, min(pos.y(), max(6, host.height() - self.height() - 6))),
                    )
                self._user_pos = pos
                self.move(pos)
                self.moved.emit()
                return True
            if et == QEvent.Type.MouseButtonRelease and self._drag_origin is not None:
                self._drag_origin = None
                self._handle.setCursor(Qt.CursorShape.OpenHandCursor)
                return True
        return super().eventFilter(obj, event)


class BuilderMixin:
    """悬浮建模工具盘的装配、实时状态同步与交互调度。"""

    _ATOM_TOOLS = {
        "element": ("改元素", 1),
        "chirality": ("手性反转", 1),
        "delete_bond": ("删除键", 2),
        "delete_atom": ("删除原子", 1),
    }

    def builder_dock(self) -> BuilderPalette:
        """返回悬浮建模工具盘（缓存复用）。"""
        if getattr(self, "_builder_dock", None) is not None:
            return self._builder_dock
        palette = self._build_palette()
        self._builder_dock = palette
        return palette

    def builder_panel(self) -> BuilderPalette:
        return self.builder_dock()

    def install_editor_docks(self, window):
        self._win = window
        palette = self.builder_dock()
        host = getattr(self.canvas, "native", None) or window
        palette.attach_to(host)
        palette.show()

    def show_atom_groups(self):
        if getattr(self, "open_atom_groups", None):
            self.open_atom_groups()
            return
        from display.workspace_docks import FloatingToolCard
        from .atom_groups import AtomGroupPanel
        if getattr(self, "_group_dock", None) is None:
            panel = AtomGroupPanel(self, selection_mode_setter=self._set_tool_mode)
            card = FloatingToolCard("原子群", width=740, anchor="bottom", external=True)
            card.setWidget(panel)
            if hasattr(panel, "attach_header"):
                panel.attach_header(card)
            card.visibilityChanged.connect(panel.set_dock_visible)
            self._group_dock = card
        host = getattr(self.canvas, "native", None) or self._win
        self._group_dock.attach_to(host)
        self._group_dock.show()

    def _build_palette(self) -> BuilderPalette:
        from .icons import make_icon

        palette = BuilderPalette()
        self._builder_btns: dict[str, object] = {}

        # 1. 顶部双区预览卡（元素卡 + 环/片段卡：点击主体立即放置，点击 ▾ 或右键直接切换库）
        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(6)

        self._preview_btn = _SplitPreviewCard(palette, size=(61, 46))
        self._preview_btn.setToolTip("当前元素与配位片段 (E)")
        self._preview_btn.primaryClicked.connect(self._builder_pick_element)
        self._preview_btn.pickerRequested.connect(self._builder_choose_element_and_place)
        top_row.addWidget(self._preview_btn)

        self._ring_btn = _SplitPreviewCard(palette, size=(61, 46))
        self._ring_btn.setToolTip("当前片段 (F)")
        self._ring_btn.primaryClicked.connect(self._builder_ring_clicked)
        self._ring_btn.pickerRequested.connect(self._open_ring_library)
        top_row.addWidget(self._ring_btn)
        palette.body.addLayout(top_row)

        div = QFrame(palette)
        div.setFixedHeight(1)
        div.setStyleSheet("background: #F1F5F9; border: none;")
        palette.body.addWidget(div)

        # 2. 语义分组 3×4 纯图标工具网格：
        #    行1 拓扑增删（补氢/删原子/手性）
        #    行2 几何测量三件套同排（键长/键角/二面角）
        #    行3 优化与导入（力场优化/仅优化氢/2D 结构式导入）
        #    行4 姿态与历史（万向节/撤销/重做）
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(5)

        specs = (
            ("add_h", make_icon("add_h", 20), "一键补氢（有选区仅补选区） (H)", False, self._run_add_hydrogens),
            ("delete_item", make_icon("delete_item", 20), "删除原子 / 引导空键 (X)", True, self._builder_delete_clicked),
            ("chirality", make_icon("chirality", 20), "手性反转 (I)", True, lambda: self._start_atom_tool("chirality")),
            ("bond_len", make_icon("bond_len", 20), "键长与键级 (B)", True, lambda: self._builder_measure("bond")),
            ("bond_angle", make_icon("bond_angle", 20), "键角", True, lambda: self._builder_measure("angle")),
            ("dihedral", make_icon("dihedral", 20), "二面角", True, lambda: self._builder_measure("dihedral")),
            ("optimize", make_icon("optimize", 20), "力场优化 (G)", False, self._optimize),
            ("clean_h", make_icon("clean_h", 20), "仅优化氢原子位置", False, self._clean_hydrogens),
            ("import_smiles", make_icon("import_2d", 20), "从 2D 结构式导入", False, self._structure2d_import_dialog),
            ("gimbal", make_icon("gimbal", 20), "三维万向节 (W)", True, self.toggle_gimbal),
            ("undo", draw_line_icon("undo", 18, T.TEXT_2), "撤销 (Ctrl+Z)", False, self._undo),
            ("redo", draw_line_icon("redo", 18, T.TEXT_2), "重做 (Ctrl+Y)", False, self._redo),
        )
        for idx, (key, icon, tip, checkable, handler) in enumerate(specs):
            btn = _ToolIconBtn(icon, tip, palette, checkable=checkable)
            btn.clicked.connect(lambda _=False, f=handler: f())
            grid.addWidget(btn, idx // 3, idx % 3)
            self._builder_btns[key] = btn

        palette.body.addLayout(grid)

        div2 = QFrame(palette)
        div2.setFixedHeight(1)
        div2.setStyleSheet("background: #F1F5F9; border: none;")
        palette.body.addWidget(div2)

        # 3. 精简选区模式底行（点选 / 框选 / 套索，替代冗余顶部浮条）
        sel_row = QHBoxLayout()
        sel_row.setContentsMargins(0, 0, 0, 0)
        sel_row.setSpacing(5)
        self._sel_mode_btns: dict[str, _ToolIconBtn] = {}
        for mode, icon_name, tip in (
            ("rotate", "cursor", "点选 / 旋转"),
            ("box", "box_select", "框选原子"),
            ("lasso", "lasso", "自由形状套索选择"),
        ):
            sbtn = _ToolIconBtn(
                draw_line_icon(icon_name, 16, T.TEXT_2), tip, palette, checkable=True, size=(38, 28)
            )
            sbtn.setIconSize(QSize(16, 16))
            sbtn.clicked.connect(lambda _=False, m=mode: self._set_tool_mode(m))
            sel_row.addWidget(sbtn)
            self._sel_mode_btns[mode] = sbtn
        palette.body.addLayout(sel_row)
        palette.sync_selection_mode = self._sync_palette_selection_mode  # type: ignore[attr-defined]

        div3 = QFrame(palette)
        div3.setFixedHeight(1)
        div3.setStyleSheet(f"background: {T.LINE}; border: none;")
        palette.body.addWidget(div3)

        # 4. 选区常用操作常驻区（未满足选中原子数时呈灰色禁用态，消除仅右键可见的隐藏感）
        from PySide6.QtWidgets import QPushButton
        from core.i18n import tr

        sel_act_grid = QGridLayout()
        sel_act_grid.setContentsMargins(0, 0, 0, 0)
        sel_act_grid.setSpacing(4)
        self._sel_action_btns: dict[str, QPushButton] = {}
        act_btn_style = (
            f"QPushButton {{ background: {T.SURFACE_ALT}; color: {T.TEXT_2};"
            f" border: 1px solid {T.LINE_STRONG}; border-radius: 5px;"
            " font-size: 8pt; font-weight: 500; padding: 0 2px; }"
            f"QPushButton:hover:enabled {{ background: {T.ACCENT_SOFT}; color: {T.ACCENT_HOVER};"
            f" border-color: {T.ACCENT}; }}"
            f"QPushButton:disabled {{ background: {T.SURFACE_SUNKEN}; color: {T.TEXT_3};"
            f" border-color: {T.LINE}; }}"
        )
        sel_actions = (
            ("center_el", tr("中心放原子"), tr("选中 ≥2 个原子后，在选区几何中心放置当前活跃元素"), self._place_element_at_selection_center),
            ("center_frag", tr("中心放片段"), tr("选中 ≥2 个原子后，在选区几何中心放置当前活跃片段"), self._place_ring_at_selection_center),
            ("fuse_sel", tr("并环合并"), tr("选中 ≥2 个原子后，执行并环或重叠片段焊合"), self._fuse_or_merge),
            ("freeze_sel", tr("冻结/解冻"), tr("选中原子后，切换所选原子的坐标冻结状态"), self._toggle_freeze_selected),
        )
        for a_idx, (akey, albl, atip, ahandler) in enumerate(sel_actions):
            abtn = QPushButton(albl, palette)
            abtn.setFixedSize(61, 23)
            abtn.setCursor(Qt.CursorShape.PointingHandCursor)
            abtn.setToolTip(atip)
            abtn.setStyleSheet(act_btn_style)
            abtn.setEnabled(False)
            abtn.clicked.connect(lambda _=False, f=ahandler: f())
            sel_act_grid.addWidget(abtn, a_idx // 2, a_idx % 2)
            self._sel_action_btns[akey] = abtn
        palette.body.addLayout(sel_act_grid)

        palette.moved.connect(self._sync_measure_position)

        # 隐藏兼容占位（防外部代码访问 _builder_hint）
        self._builder_hint = QLabel(palette)
        self._builder_hint.hide()
        self._builder = palette
        self._refresh_builder()
        return palette

    def _sync_palette_selection_mode(self, mode: str, _count: int = 0) -> None:
        sbtns = getattr(self, "_sel_mode_btns", None)
        if not sbtns:
            return
        for key, btn in sbtns.items():
            btn.setChecked(key == mode)

    def _sync_measure_position(self) -> None:
        mp = getattr(self, "_measure_panel", None)
        palette = getattr(self, "_builder_dock", None)
        if mp is not None and palette is not None and mp.isVisible():
            mp.position_beside(palette)

    # ------------------------------------------------------------ 模式与动作调度

    def _builder_pick_element(self):
        # 点击主体立即进入当前活跃元素的放置模式；切换元素请点右下角 ▾ 或右键（消除隐藏二次点击）
        self._enter_place_mode("element")

    def _builder_choose_element_and_place(self):
        def _picked(sym):
            self._active_element = sym
            self._enter_place_mode("element")
        self._element_dialog(on_pick=_picked)

    def _builder_ring_clicked(self):
        # 保留用户上次选择的活跃环/片段，不再强制重置回“苯”；点击主体立即进入放置模式
        if not getattr(self, "_active_ring", None) or not getattr(self, "_active_ring_smi", None):
            self._active_ring = "苯"
            self._active_ring_smi = "c1ccccc1"
            self._active_ring_site = None
        if len(self._selected) == 1 and self._place_mode != "ring":
            anchor = self._selected[0]
            self._place_ring_at(anchor_idx=anchor)
            self._enter_place_mode("ring")
            return
        self._enter_place_mode("ring")

    def _open_ring_library(self):
        self._fragment_dialog()

    def _ring_site_caption(self) -> str:
        """当前片段连接位点的简短说明（如「 · 连接位点 O2」）；未指定或模板未就绪时返回空串。"""
        site = getattr(self, "_active_ring_site", None)
        smi = getattr(self, "_active_ring_smi", None)
        if site is None or not smi:
            return ""
        try:
            from .fragment_picker import site_caption
            tpl = _fragment_template(smi)
            if tpl is None:
                return ""
            return f" · 连接位点 {site_caption(tpl, site)}"
        except Exception:  # noqa: BLE001
            return ""

    def _fragment_anchor(self):
        if len(self._selected) == 1 and not (self._place_mode or self._atom_tool or self.measure_mode):
            return self._selected[0]
        return None

    def _select_fragment_template(self, name, smiles, anchor, site=None):
        self._fragment_loading = None
        self._active_ring = name
        self._active_ring_smi = smiles
        self._active_ring_site = list(site) if isinstance(site, (tuple, list)) else site
        self._enter_place_mode("ring")
        if self.struct.n_atoms == 0 or anchor is not None:
            self._place_ring_at(anchor_idx=anchor)

    def _builder_delete_clicked(self):
        if self._atom_tool == "delete_atom":
            self._cancel_atom_tool()
            self._status("已退出连续删除模式")
            return
        picks = list(self._selected) if not self._atom_tool and not self.measure_mode else []
        self._set_tool_mode("rotate")
        self._atom_tool = "delete_atom"
        self._selected = []
        if picks:
            self._apply_atom_tool(picks)
        else:
            self._draw_selection()
            self._status("连续删除原子：请点选原子，按 Esc 退出。")
        self._refresh_builder()

    def _enter_place_mode(self, mode: str):
        self.canvas.native.setFocus()
        self._tool_mode = "rotate"
        if self._atom_tool:
            self._cancel_atom_tool()
        if self.gimbal_active():
            self._deactivate_gimbal()
        if getattr(self, "_measure_panel", None) is not None and self.measure_mode is not None:
            self._measure_panel.set_mode(None)
        self._place_mode = mode
        if mode == "element":
            el = getattr(self, "_active_element", "C")
            self._status(f"元素放置 [{el}]：点空白加 {el} · 点原子延伸 · Alt+点替换 · Esc 退出")
        elif mode == "ring":
            rn = getattr(self, "_active_ring", "苯")
            self._status(f"片段放置 [{rn}{self._ring_site_caption()}]：点空白处放置或点原子接入 · Esc 退出")
        self._refresh_builder()

    def _cancel_place_mode(self):
        self._place_mode = None
        self._fragment_loading = None
        self._refresh_builder()

    def _builder_measure(self, mode: str, *, force_open: bool = False):
        self._place_mode = None
        if self.gimbal_active():
            self._deactivate_gimbal()
        if mode == "order":
            mode = "bond"
        palette = self.builder_dock()
        mp = self.measure_panel()
        host = palette.parentWidget() or getattr(self.canvas, "native", None)
        if host is not None and mp.parentWidget() is not host:
            mp.setParent(host)
        if self.measure_mode == mode and not force_open:
            mp.set_mode(None)
        else:
            if palette.isHidden():
                palette.show()
            mp.set_mode(mode, force_open=force_open)
            mp.position_beside(palette)
        self.canvas.native.setFocus()

    def _start_atom_tool(self, tool):
        self._place_mode = None
        if getattr(self, "_measure_panel", None) is not None and self.measure_mode is not None:
            self._measure_panel.set_mode(None)
        if self._atom_tool == tool:
            self._cancel_atom_tool()
            return
        title, count = self._ATOM_TOOLS[tool]
        self._set_tool_mode("rotate")
        self._atom_tool = tool
        if len(self._selected) == count:
            self._apply_atom_tool(list(self._selected))
        else:
            self._selected.clear()
            self._draw_selection()
            self._status(f"{title}：请点选 {count} 个原子 · Esc 取消")
        self._refresh_builder()

    def _cancel_atom_tool(self):
        self._atom_tool = None
        self._selected.clear()
        self._draw_selection()
        self._refresh_builder()

    def _apply_atom_tool(self, picks):
        tool = self._atom_tool
        if tool == "delete_atom":
            self._mutate("连续删除已启用", lambda: self._remove_atoms(picks), recenter=False)
            return
        if tool == "delete_bond" and self.struct.bond_order(*picks) <= 0:
            self._selected = picks[:1]
            self._draw_selection()
            self._status("这两个原子没有成键。请选择与第一个原子相连的原子")
            return
        self._atom_tool = None
        self._draw_selection()
        if tool == "element":
            self._element_dialog(picks[0])
        elif tool == "delete_bond":
            self._mutate("删除键", lambda: self.struct.remove_bond(*picks))
        elif tool == "chirality":
            result = self.struct.copy()
            try:
                _chemistry().invert_local_chirality(result, picks[0])
            except ValueError as exc:
                self._status(str(exc))
                return
            self._mutate("手性反转", lambda: setattr(self, "struct", result))

    def _refresh_builder(self):
        if getattr(self, "selection_tools_changed", None):
            self.selection_tools_changed()
        btns = getattr(self, "_builder_btns", None)
        if not btns:
            return

        from .chemistry import ELEMENT_FRAGMENTS
        from .fragment_icons import fragment_icon

        pmode = getattr(self, "_place_mode", None)
        m_mode = getattr(self, "measure_mode", None)
        el = getattr(self, "_active_element", "C")
        frag_key = getattr(self, "_active_fragment", "tetrahedral")
        frag_icon = fragment_icon(el, frag_key)
        frag_lbl = ELEMENT_FRAGMENTS[frag_key].label if frag_key in ELEMENT_FRAGMENTS else frag_key

        if hasattr(self, "_preview_btn"):
            self._preview_btn.setIcon(frag_icon)
            self._preview_btn.set_active(pmode == "element" or self._atom_tool == "element")
            self._preview_btn.setToolTip(f"当前元素与配位片段：{el} · {frag_lbl} (E)")

        if hasattr(self, "_ring_btn"):
            rn = getattr(self, "_active_ring", "苯")
            smi = getattr(self, "_active_ring_smi", "c1ccccc1")
            self._ring_btn.setIcon(_ring_preview_icon(smi))
            self._ring_btn.setChecked(pmode == "ring")
            self._ring_btn.setToolTip(f"当前片段：{rn}{self._ring_site_caption()} (F)")

        for key, mode in (("bond_len", "bond"), ("bond_angle", "angle"), ("dihedral", "dihedral")):
            btns[key].setChecked(m_mode == mode)

        for key, tool in (("chirality", "chirality"), ("delete_item", "delete_atom")):
            btns[key].setChecked(self._atom_tool == tool)
            if key == "delete_item":
                btns[key].setEnabled(
                    self.struct.n_atoms >= 1
                    or bool(getattr(self.struct, "open_valences", None))
                    or self._atom_tool == tool
                )
            else:
                btns[key].setEnabled(self.struct.n_atoms >= self._ATOM_TOOLS[tool][1])

        btns["gimbal"].setChecked(self.gimbal_active())
        btns["gimbal"].setEnabled(self.struct.n_atoms > 0)
        btns["optimize"].setEnabled(self.struct.n_atoms > 0)
        if "clean_h" in btns:
            btns["clean_h"].setEnabled(any(a.symbol == "H" for a in self.struct.atoms))
        btns["add_h"].setEnabled(self.struct.n_atoms > 0)
        if "undo" in btns:
            btns["undo"].setEnabled(bool(getattr(self, "_history", None)) or getattr(self, "_live_snapshot", None) is not None)
        if "redo" in btns:
            btns["redo"].setEnabled(bool(getattr(self, "_future", None)))
        sel_ab = getattr(self, "_sel_action_btns", None)
        if sel_ab:
            n_sel = len(getattr(self, "_selected", ()))
            for k_multi in ("center_el", "center_frag", "fuse_sel"):
                if k_multi in sel_ab:
                    sel_ab[k_multi].setEnabled(n_sel >= 2)
            if "freeze_sel" in sel_ab:
                sel_ab["freeze_sel"].setEnabled(n_sel >= 1)
        self._sync_measure_position()

    def _set_tool_mode(self, mode: str):
        self.canvas.native.setFocus()
        self._tool_mode = mode
        self._place_mode = None
        if self._atom_tool:
            self._cancel_atom_tool()
        if self.gimbal_active():
            self._deactivate_gimbal()
        if getattr(self, "_measure_panel", None) is not None and self.measure_mode is not None:
            self._measure_panel.set_mode(None)
        names = {
            "rotate": "点选 / 旋转模式（右键拖动可框选）",
            "box": "方框选中模式（左键或右键拖动划框）",
            "lasso": "套索选中模式（左键自由划圈）",
        }
        self._status(names.get(mode, mode))
        self._refresh_builder()

    def _toggle_builder(self):
        palette = getattr(self, "_builder_dock", None)
        if palette is not None:
            if palette.isHidden():
                palette.show()
                palette.raise_()
            else:
                palette.hide()
                mp = getattr(self, "_measure_panel", None)
                if mp is not None and mp.isVisible():
                    mp.set_mode(None)
