# -*- coding: utf-8 -*-
"""app.splash —— 极速启动加载卡片与免责声明窗口（零重型依赖，仅依赖 PySide6）。

- StartupSplash：在导入 numpy / vispy / parsing 之前即刻弹出，只展示实时启动进度，
  主窗口就绪后自动关闭；
- DisclaimerDialog：主窗口显示后弹出的免责声明窗口，必须由用户手动关闭，
  可勾选“下次启动时不显示”。
"""
from __future__ import annotations

import math
import os
import sys
import time

from PySide6.QtCore import QPointF, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QProgressBar,
    QPushButton, QVBoxLayout, QWidget,
)

from core import ui_tokens as T

REPO_URL = "https://github.com/supereigen/OrcaView"
REPO_DISPLAY = "github.com/supereigen/OrcaView"
ISSUES_URL = "https://github.com/supereigen/OrcaView/issues"
EMAIL_HAN = "hanmy26@mails.tsinghua.edu.cn"
EMAIL_GUAN = "ce.hzguan24@gzu.edu.cn"

DEVELOPERS = (
    {
        "name": "Mengyang Han",
        "handle": "@WilliamWhite080808",
        "github": "https://github.com/WilliamWhite080808",
        "affiliation": "Tsinghua University",
        "email": EMAIL_HAN,
    },
    {
        "name": "Haozong Guan",
        "handle": "@supereigen",
        "github": "https://github.com/supereigen",
        "affiliation": "Guizhou University",
        "email": EMAIL_GUAN,
    },
)

DISCLAIMER_TEXT = (
    "本项目系独立开源项目，与 FACCTs GmbH、Max-Planck-Institut für Kohlenforschung 及 ORCA 开发团队"
    "无任何隶属、合作或背书关系。本项目不包含、不捆绑、不分发 ORCA 程序或其任何数据文件；"
    "用户须自行合法获取 ORCA 并遵守其许可协议，且在发表或应用前独立核验科研数据准确性。\n"
    "若有任何想法、建议或使用反馈，欢迎通过 GitHub Issues 或上方邮箱交流；"
    "若发现软件有任何版权、商标或其他合规争议，亦请联系指正，我们将第一时间核实处理。"
)
DISCLAIMER_TEXT_EN = (
    "OrcaView is an independent open-source project and is not affiliated with, endorsed by, "
    "or sponsored by FACCTs GmbH, the Max-Planck-Institut für Kohlenforschung, or the official "
    "ORCA development team (authors' institutional affiliations are listed for identification "
    "purposes only). This project does not include, bundle, or distribute any ORCA binaries or "
    "proprietary files. Users must obtain ORCA from official channels, comply with its EULA, "
    "and independently verify all scientific results prior to publication.\n"
    "If you have any ideas, suggestions, or feedback, feel free to share them via GitHub Issues "
    "or the email addresses above; if you notice any copyright, trademark, or compliance concerns, "
    "please also reach out and we will promptly address them."
)

# 供安装向导（Setup）与协议页展示的完整法律级免责声明与开源许可条款
LEGAL_AGREEMENT_TEXT = (
    "OrcaView 开源软件许可与法律免责协议\n"
    "============================================================\n\n"
    "一、软件性质与免费开源声明\n"
    "1. OrcaView（下称“本软件”）是由量子化学爱好者 Mengyang Han（@WilliamWhite080808，"
    "Tsinghua University）与 Haozong Guan（@supereigen，Guizhou University）共同发起并维护的"
    "完全免费、非商业性质的开源桌面软件项目（源码仓库：https://github.com/supereigen/OrcaView）。\n"
    "2. 本软件依据 MIT 开源许可证（MIT License）向公众开放源代码与二进制发行包，允许个人、高校、"
    "科研机构及企业在遵守 MIT 许可证及第三方组件许可条款的前提下自由下载、安装、使用、学习与二次开发，"
    "不收取任何许可费或订阅费。作者所在院校名称仅作开发者个人身份识别用途，不代表相关院校或单位的官方立场或背书。\n\n"
    "二、与 ORCA 官方无任何隶属或合作关系之声明\n"
    "1. 本软件系完全独立的第三方开源可视化与辅助分析工具，与 FACCTs GmbH、德国马克斯·普朗克煤炭研究所"
    "（Max-Planck-Institut für Kohlenforschung, MPI-KOFO）以及 ORCA 官方开发团队不存在任何形式的隶属、"
    "代理、授权、赞助、联合研发、商业合作或官方背书关系。\n"
    "2. 本软件中提及的“ORCA”及相关文件格式名称仅用于描述本软件所兼容解析的量子化学输入/输出文本格式，"
    "其商标、著作权及其他知识产权均归其各自合法权利人所有。\n"
    "3. 本软件不包含、不捆绑、不内置、亦不以任何形式分发 ORCA 主程序（orca / orca_2mkl / orca_plot 等）、"
    "动态链接库、基组专有数据或任何受专有许可限制的 ORCA 官方文件。如需调用 ORCA 进行计算或波函数转换，"
    "用户须自行通过 ORCA 官方渠道合法注册、下载并严格遵守 ORCA 最终用户许可协议（EULA）。\n\n"
    "三、科研数据准确性与责任限制（“按现状”提供）\n"
    "1. 本软件及所有可视化渲染、分子建模、光谱拟合、轨道/静电势等值面与热力学分析结果均按“现状”（AS IS）提供，"
    "不附带任何明示或默示的担保，包括但不限于适销性、特定用途适用性及完全无缺陷的保证。\n"
    "2. 量子化学计算与科研论文发表对数值精度要求极高，用户在使用本软件处理或呈现任何科研数据、图表、"
    "分子坐标及热力学量前，须自行对照原始输出文件及权威计算程序进行独立复核与验证。\n"
    "3. 在适用法律允许的最大范围内，无论基于合同、侵权（含过失）或其他法律理论，开发者及项目贡献者均不对"
    "因使用或无法使用本软件而导致的任何直接、间接、附带、特殊或后果性损失（包括但不限于数据丢失、计算中断、"
    "设备故障或学术/商业损失）承担赔偿责任。\n\n"
    "四、知识产权、隐私与侵权处理机制\n"
    "1. 本软件为纯本地离线运行的桌面工具，不会主动收集、上传或向任何第三方传输用户的分子结构、计算结果或个人隐私数据。\n"
    "2. 本软件集成了若干遵循各自开源协议的第三方开源库（完整清单与许可原文见安装目录内 THIRD_PARTY_NOTICES.md 与 licenses/ 目录）。\n"
    "3. 如任何个人、组织或权利人认为本软件的名称、图标、代码、文档或任何内容涉嫌侵犯其著作权、商标权、"
    "专利权或其他合法权益，或存在合规争议，请及时通过下方联系邮箱或 GitHub Issues 与我们联系并附相关权属说明，"
    "我们将在核实后的第一时间予以删除、替换或整改处理。\n\n"
    "联系开发者：\n"
    "  Mengyang Han (@WilliamWhite080808)  —  hanmy26@mails.tsinghua.edu.cn\n"
    "  Haozong Guan (@supereigen)          —  ce.hzguan24@gzu.edu.cn\n"
    "  GitHub Issues                       —  https://github.com/supereigen/OrcaView/issues\n"
)


def _root_file_candidates(filename: str) -> list[str]:
    candidates: list[str] = []
    if getattr(sys, "frozen", False):
        if hasattr(sys, "_MEIPASS"):
            candidates.append(os.path.join(sys._MEIPASS, filename))
        candidates.append(os.path.join(os.path.dirname(sys.executable), filename))
    src_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    candidates.append(os.path.join(os.path.dirname(src_root), filename))  # 仓库根（src 布局）
    candidates.append(os.path.join(src_root, filename))
    return candidates


def _read_version_fast() -> str:
    """不依赖重型包直接读取 VERSION，确保启动弹窗零额外开销。"""
    for path in _root_file_candidates("VERSION"):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                v = fh.read().strip()
                if v:
                    return v
        except OSError:
            continue
    return "1.0.0"


def _read_license_name_fast() -> str:
    """从项目根目录 LICENSE 自动对齐开源协议显示名（默认 MIT License）。"""
    for path in _root_file_candidates("LICENSE"):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                head = fh.read(256).strip()
            if not head:
                continue
            first = head.splitlines()[0].strip()
            up = first.upper()
            if "MIT" in up:
                return "MIT License"
            if "APACHE" in up:
                return "Apache-2.0 License"
            if "BSD" in up:
                return "BSD License"
            return first
        except OSError:
            continue
    return "MIT License"


def _draw_logo_pixmap(size: int = 44) -> QPixmap:
    """加载新版透明圆角虎鲸+ESP 水分子徽标（找不到资产时回退矢量绘制）。"""
    for fname in ("orca_view.png", "orca_view.ico"):
        for cand in _root_file_candidates(os.path.join("assets", fname)):
            if os.path.isfile(cand):
                raw = QPixmap(cand)
                if not raw.isNull():
                    scaled = raw.scaled(
                        size * 2, size * 2,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                    scaled.setDevicePixelRatio(2.0)
                    return scaled
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    cx = cy = size * 0.5
    r_out = size * 0.44
    pts = [
        QPointF(cx + r_out * math.cos(math.radians(60 * k - 90)),
                cy + r_out * math.sin(math.radians(60 * k - 90)))
        for k in range(6)
    ]
    p.setPen(QPen(QColor(T.ACCENT), max(2.0, size * 0.065), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(QColor(T.ACCENT_SOFT))
    p.drawPolygon(QPolygonF(pts))

    r_in = r_out * 0.52
    p.setPen(QPen(QColor(T.ACCENT_HOVER), max(1.6, size * 0.05)))
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(QPointF(cx, cy), r_in, r_in)

    p.setPen(Qt.NoPen)
    p.setBrush(QColor(T.ACCENT))
    dot_r = max(1.8, size * 0.065)
    for pt in pts:
        p.drawEllipse(pt, dot_r, dot_r)
    p.end()
    return pm


class StartupSplash(QWidget):
    """启动瞬间弹出的初始化进度卡片；主窗口就绪后自动关闭。"""

    dismissed = Signal()

    def __init__(self, version: str | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self._shown_at = time.perf_counter()
        self._dismissed = False
        ver = version or _read_version_fast()
        ver_tag = ver if ver.startswith("v") else f"v{ver}"

        self.setWindowFlags(Qt.SplashScreen | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setFixedSize(460, 168)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 10, 10, 10)

        card = QFrame(self)
        card.setObjectName("splashCard")
        card.setStyleSheet(
            f"QFrame#splashCard {{ background: {T.SURFACE}; border: 1px solid {T.LINE_STRONG}; border-radius: 12px; }}"
        )
        v = QVBoxLayout(card)
        v.setContentsMargins(24, 20, 22, 18)
        v.setSpacing(12)

        top = QHBoxLayout()
        top.setSpacing(12)
        icon_lbl = QLabel(card)
        icon_lbl.setPixmap(_draw_logo_pixmap(42))
        icon_lbl.setStyleSheet("border: none; background: transparent;")
        top.addWidget(icon_lbl, 0, Qt.AlignVCenter)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        lbl_title = QLabel("OrcaView", card)
        lbl_title.setStyleSheet(
            f"font-size: 18px; font-weight: 700; color: {T.TEXT}; border: none; background: transparent;"
        )
        lbl_ver = QLabel(ver_tag, card)
        lbl_ver.setStyleSheet(
            f"font-size: 11px; font-weight: 600; color: {T.TEXT_2}; background: {T.CHROME}; border: none;"
            " border-radius: 5px; padding: 2px 7px;"
        )
        title_row.addWidget(lbl_title)
        title_row.addWidget(lbl_ver)
        title_row.addStretch(1)
        title_col.addLayout(title_row)

        lbl_sub = QLabel("量子化学可视化与分析平台", card)
        lbl_sub.setStyleSheet(
            f"font-size: 11px; color: {T.TEXT_MUTED}; border: none; background: transparent;"
        )
        title_col.addWidget(lbl_sub)
        top.addLayout(title_col, 1)

        v.addLayout(top)

        self._lbl_stage = QLabel("正在启动 OrcaView，初始化界面…", card)
        self._lbl_stage.setStyleSheet(
            f"font-size: 11px; color: {T.TEXT_2}; border: none; background: transparent;"
        )
        v.addWidget(self._lbl_stage)

        self._bar = QProgressBar(card)
        self._bar.setRange(0, 100)
        self._bar.setValue(15)
        self._bar.setTextVisible(False)
        self._bar.setFixedHeight(6)
        self._bar.setStyleSheet(
            f"QProgressBar {{ border: none; border-radius: 3px; background: {T.LINE}; }}"
            f"QProgressBar::chunk {{ background: {T.ACCENT}; border-radius: 3px; }}"
        )
        v.addWidget(self._bar)

        outer.addWidget(card)

        scr = QApplication.primaryScreen()
        if scr is not None:
            g = scr.availableGeometry()
            self.move(g.center().x() - self.width() // 2, g.center().y() - self.height() // 2)

    def _dismiss(self) -> None:
        self._dismissed = True
        self.dismissed.emit()
        self.close()

    def set_status(self, percent: int, text: str) -> None:
        if self._dismissed:
            return
        if text:
            self._lbl_stage.setText(text)
        self._bar.setValue(max(0, min(100, int(percent))))
        self.repaint()
        app = QApplication.instance()
        if app is not None:
            app.processEvents()

    def elapsed_ms(self) -> float:
        return (time.perf_counter() - self._shown_at) * 1000.0


StartupDisclaimerSplash = StartupSplash   # 旧名称兼容


class DisclaimerDialog(QDialog):
    """统一的“关于 / 启动免责声明”窗口（上下两层极简结构：纯白项目署名区 + 浅灰圆角免责声明卡片）。"""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        english: bool = False,
        show_checkbox: bool = True,
        window_title: str | None = None,
        notices_path: str | None = None,
    ):
        from core.i18n import tr as _tr_global

        def tr(zh: str, en_str: str) -> str:
            return en_str if english else _tr_global(zh)

        super().__init__(parent)
        self.setObjectName("aboutDisclaimerDialog")
        default_title = (
            tr("免责声明 — OrcaView", "Disclaimer — OrcaView")
            if show_checkbox
            else tr("关于 OrcaView", "About OrcaView")
        )
        self.setWindowTitle(window_title or default_title)
        self.setWindowFlags(Qt.Dialog | Qt.WindowTitleHint | Qt.WindowCloseButtonHint)
        self.setModal(False)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.setFixedWidth(600)
        self.setStyleSheet(
            f"QDialog#aboutDisclaimerDialog {{ background: {T.SURFACE}; }}"
            f"QFrame#disclaimerBox {{ background: {T.SURFACE_ALT}; border: 1px solid {T.LINE};"
            " border-radius: 10px; }"
        )

        ver = _read_version_fast()
        ver_tag = ver if ver.startswith("v") else f"v{ver}"
        lic_name = _read_license_name_fast()
        a_style = f"color: {T.ACCENT}; text-decoration: none;"
        sep_dot = f"&nbsp;&nbsp;<span style='color:{T.TEXT_3};'>·</span>&nbsp;&nbsp;"

        def _rich_label(html: str, parent: QWidget, *, color: str = T.TEXT) -> QLabel:
            lbl = QLabel(html, parent)
            lbl.setOpenExternalLinks(True)
            lbl.setTextInteractionFlags(Qt.LinksAccessibleByMouse | Qt.TextSelectableByMouse)
            lbl.setFocusPolicy(Qt.NoFocus)
            lbl.setStyleSheet(
                f"font-size: 12px; color: {color}; background: transparent; border: none;"
            )
            return lbl

        def _key_label(text: str) -> QLabel:
            lbl = QLabel(text, self)
            lbl.setStyleSheet(
                f"font-size: 12px; color: {T.TEXT_MUTED}; background: transparent; border: none;"
            )
            return lbl

        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 18)
        lay.setSpacing(16)

        # ---------------- 上层：纯白极简署名与项目信息区（无多余边框） ----------------
        upper = QHBoxLayout()
        upper.setContentsMargins(0, 0, 0, 0)
        upper.setSpacing(15)

        logo = QLabel(self)
        logo.setPixmap(_draw_logo_pixmap(44))
        logo.setStyleSheet("background: transparent; border: none;")
        upper.addWidget(logo, 0, Qt.AlignTop)

        info_col = QVBoxLayout()
        info_col.setContentsMargins(0, 0, 0, 0)
        info_col.setSpacing(0)

        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(10)
        self.lbl_title = QLabel("OrcaView", self)
        self.lbl_title.setStyleSheet(
            f"font-size: 19px; font-weight: 700; color: {T.TEXT}; background: transparent; border: none;"
        )
        self.lbl_version = QLabel(ver_tag, self)
        self.lbl_version.setAlignment(Qt.AlignCenter)
        self.lbl_version.setStyleSheet(
            f"font-size: 11.5px; font-weight: 600; color: {T.TEXT_2}; background: {T.CHROME};"
            f" border: 1px solid {T.LINE}; border-radius: 6px; padding: 2px 9px;"
        )
        title_row.addWidget(self.lbl_title, 0, Qt.AlignVCenter)
        title_row.addWidget(self.lbl_version, 0, Qt.AlignVCenter)
        title_row.addStretch(1)
        info_col.addLayout(title_row)
        info_col.addSpacing(5)

        lic_key = tr("开源协议", "License")
        repo_key = tr("源码仓库", "Repository")
        lic_html = (
            f"<span style='color:{T.TEXT_MUTED};'>{lic_key}</span>&nbsp;&nbsp;{lic_name}"
            f"{sep_dot}"
            f"<span style='color:{T.TEXT_MUTED};'>{repo_key}</span>&nbsp;&nbsp;"
            f"<a href='{REPO_URL}' style='{a_style}'>{REPO_DISPLAY}</a>"
        )
        self.lbl_license_repo = _rich_label(lic_html, self)
        info_col.addWidget(self.lbl_license_repo)

        # 软件元信息与下方作者/联系方式之间留出清晰呼吸间距
        info_col.addSpacing(16)

        meta = QGridLayout()
        meta.setContentsMargins(0, 0, 0, 0)
        meta.setHorizontalSpacing(14)
        meta.setVerticalSpacing(10)

        meta.addWidget(_key_label(tr("开发者", "Developers")), 0, 0, Qt.AlignLeft | Qt.AlignTop)
        dev_stack = QVBoxLayout()
        dev_stack.setContentsMargins(0, 0, 0, 0)
        dev_stack.setSpacing(6)
        self.dev_labels: list[QLabel] = []
        for dev in DEVELOPERS:
            row_html = (
                f"{dev['name']}&nbsp; "
                f"<a href='{dev['github']}' style='{a_style}'>{dev['handle']}</a>"
                f"&nbsp;&nbsp;<span style='color:{T.TEXT_MUTED};'>({dev['affiliation']})</span>"
            )
            dlbl = _rich_label(row_html, self)
            dev_stack.addWidget(dlbl)
            self.dev_labels.append(dlbl)
        meta.addLayout(dev_stack, 0, 1)

        meta.addWidget(_key_label(tr("联系邮箱", "Contact")), 1, 0, Qt.AlignLeft | Qt.AlignTop)
        # 两位开发者邮箱上下分行错开显示，阅读清晰不拥挤
        mail_html = (
            f"<div style='line-height:165%;'>"
            f"<a href='mailto:{DEVELOPERS[0]['email']}' style='{a_style}'>{DEVELOPERS[0]['email']}</a><br>"
            f"<span style='color:transparent;'>&nbsp;&nbsp;&nbsp;</span>"
            f"<a href='mailto:{DEVELOPERS[1]['email']}' style='{a_style}'>{DEVELOPERS[1]['email']}</a>"
            f"</div>"
        )
        self.lbl_contact = _rich_label(mail_html, self)
        meta.addWidget(self.lbl_contact, 1, 1)
        meta.setColumnStretch(1, 1)

        self.dev_link_labels: list[QLabel] = [*self.dev_labels, self.lbl_contact]
        info_col.addLayout(meta)
        upper.addLayout(info_col, 1)
        lay.addLayout(upper)

        # ---------------- 下层：免责声明卡片区（浅灰底色 + 细边框圆角卡片，双段留白） ----------------
        box = QFrame(self)
        box.setObjectName("disclaimerBox")
        bv = QVBoxLayout(box)
        bv.setContentsMargins(16, 14, 16, 14)
        bv.setSpacing(9)

        disc_p1 = tr(
            "<p style='line-height:165%; margin:0;'>"
            "本项目系独立开源项目，与 FACCTs GmbH、Max-Planck-Institut für Kohlenforschung 及 ORCA 开发团队"
            "无任何隶属、合作或背书关系。本项目不包含、不捆绑、不分发 ORCA 程序或其任何数据文件；"
            "用户须自行合法获取 ORCA 并遵守其许可协议，且在发表或应用前独立核验科研数据准确性。"
            "</p>",
            "<p style='line-height:158%; margin:0;'>"
            "OrcaView is an independent open-source project and is not affiliated with, endorsed by, "
            "or sponsored by FACCTs GmbH, the Max-Planck-Institut für Kohlenforschung, or the official "
            "ORCA development team (authors' institutional affiliations are listed for identification "
            "purposes only). This project does not include, bundle, or distribute any ORCA binaries or "
            "proprietary files. Users must obtain ORCA from official channels, comply with its EULA, "
            "and independently verify all scientific results prior to publication."
            "</p>",
        )
        disc_p2 = tr(
            "<p style='line-height:165%; margin:0;'>"
            f"若有任何想法、建议或使用反馈，欢迎通过 <a href='{ISSUES_URL}' style='{a_style}'>GitHub Issues</a> "
            "或上方邮箱交流；若发现软件有任何版权、商标或其他合规争议，亦请联系指正，我们将第一时间核实处理。"
            "</p>",
            "<p style='line-height:158%; margin:0;'>"
            "If you have any ideas, suggestions, or feedback, feel free to share them via "
            f"<a href='{ISSUES_URL}' style='{a_style}'>GitHub Issues</a> or the email addresses above; "
            "if you notice any copyright, trademark, or compliance concerns, please also reach out and we "
            "will promptly address them."
            "</p>",
        )
        self.lbl_disclaimer = _rich_label(disc_p1, box, color=T.TEXT_2)
        self.lbl_disclaimer.setWordWrap(True)
        bv.addWidget(self.lbl_disclaimer)

        self.lbl_feedback = _rich_label(disc_p2, box, color=T.TEXT_2)
        self.lbl_feedback.setWordWrap(True)
        bv.addWidget(self.lbl_feedback)
        lay.addWidget(box)

        # ---------------- 底栏：不再提示勾选框 / 第三方许可声明 + 确认按钮 ----------------
        bottom = QHBoxLayout()
        bottom.setContentsMargins(0, 2, 0, 0)
        bottom.setSpacing(14)
        self.chk_hide = QCheckBox(
            tr("下次启动时不显示", "Do not show at next startup"),
            self,
        )
        self.chk_hide.setFocusPolicy(Qt.NoFocus)
        self.chk_hide.setStyleSheet(f"font-size: 12px; color: {T.TEXT_2}; background: transparent;")
        self.chk_hide.setVisible(show_checkbox)
        self._show_checkbox = bool(show_checkbox)
        bottom.addWidget(self.chk_hide)

        resolved_notices = notices_path or next(
            (p for p in _root_file_candidates("THIRD_PARTY_NOTICES.md") if os.path.isfile(p)),
            None,
        )
        self.lbl_notices: QLabel | None = None
        if resolved_notices:
            n_url = QUrl.fromLocalFile(resolved_notices).toString()
            n_txt = tr("第三方组件声明与许可证", "Third-party notices & licenses")
            self.lbl_notices = QLabel(
                f"<a href='{n_url}' style='color:{T.TEXT_MUTED}; text-decoration:none;'>{n_txt}</a>",
                self,
            )
            self.lbl_notices.setOpenExternalLinks(True)
            self.lbl_notices.setFocusPolicy(Qt.NoFocus)
            self.lbl_notices.setStyleSheet("font-size: 11.5px; background: transparent; border: none;")
            bottom.addWidget(self.lbl_notices)

        bottom.addStretch(1)
        ok_label = (
            tr("我已知晓", "OK")
            if show_checkbox
            else tr("关闭", "Close")
        )
        self.btn_ok = QPushButton(ok_label, self)
        self.btn_ok.setDefault(True)
        self.btn_ok.setCursor(Qt.PointingHandCursor)
        self.btn_ok.setFixedHeight(30)
        self.btn_ok.setMinimumWidth(96)
        self.btn_ok.setStyleSheet(
            f"QPushButton {{ background: {T.ACCENT}; color: {T.SURFACE}; border: 1px solid {T.ACCENT};"
            f" border-radius: {T.RADIUS_CONTROL}px; padding: 0 18px; font-size: 12px; font-weight: 600; }}"
            f"QPushButton:hover {{ background: {T.ACCENT_HOVER}; border-color: {T.ACCENT_HOVER}; }}"
        )
        self.btn_ok.clicked.connect(self.close)
        bottom.addWidget(self.btn_ok)
        lay.addLayout(bottom)

    def developers_text(self) -> str:
        """拼接开发者与联系邮箱行文本，便于测试校验署名、机构与邮箱。"""
        return " | ".join([*(lbl.text() for lbl in self.dev_labels), self.lbl_contact.text()])

    def hide_next_time(self) -> bool:
        return bool(self._show_checkbox and self.chk_hide.isChecked())
