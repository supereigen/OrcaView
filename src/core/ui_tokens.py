# -*- coding: utf-8 -*-
"""core.ui_tokens —— ORCA View 界面设计令牌（唯一来源，纯常量，无 Qt 依赖）。

规范见 docs/UI_DESIGN.md §1。app/theme.py、display/、modules/ 一律从这里取值。
"""
from __future__ import annotations

# ---------------------------------------------------------------- 颜色
CHROME = "#F4F5F7"          # 顶栏、活动栏、状态栏底色
SURFACE = "#FFFFFF"         # 面板、卡片、画布
SURFACE_ALT = "#F8FAFC"     # 表格斑马纹、次级信息卡底
SURFACE_SUNKEN = "#F7F8FA"  # 输入框底、分段控件轨道
HOVER = "#EEF1F5"           # 通用悬停底
PRESSED = "#E4E8EE"         # 按下底
LINE = "#E6E8EC"            # 1 px 发丝分隔线
BORDER_SUBTLE = "#EEF1F5"   # 表格发丝网格线 / 柔和分隔线
LINE_STRONG = "#D5D9E0"     # 控件描边
TEXT = "#111827"            # 主文字
TEXT_2 = "#4B5563"          # 次要文字、表单标签
TEXT_MUTED = "#64748B"      # 静谧辅助说明、表头副标签
TEXT_3 = "#9CA3AF"          # 占位、禁用、说明
ACCENT = "#2563EB"          # 品牌 / 主操作 / 选中
ACCENT_HOVER = "#1D4ED8"
ACCENT_PRESSED = "#1E40AF"
ACCENT_SOFT = "#EBF1FF"     # 选中底、激活工具底
ACCENT_BORDER = "#BFDBFE"   # 信息横幅描边
ACCENT_TEXT_DARK = "#1E3A8A"  # 浅蓝卡内深蓝强调文字
ACCENT_RING = "#93B4FA"     # 焦点环 / 激活描边
SUCCESS = "#059669"
SUCCESS_HOVER = "#047857"
SUCCESS_PRESSED = "#065F46"
SUCCESS_SOFT = "#ECFDF5"
SUCCESS_BORDER = "#A7F3D0"
WARNING = "#D97706"
WARNING_SOFT = "#FFFBEB"
WARNING_BORDER = "#FDE68A"
WARNING_TEXT = "#92400E"
WARNING_HOVER = "#FEF3C7"
ORANGE_ACCENT = "#C2410C"
DANGER = "#DC2626"
DANGER_SOFT = "#FEF2F2"
DANGER_BORDER = "#FECACA"
DANGER_HOVER = "#FEE2E2"
DANGER_TEXT = "#B91C1C"
CHART_INK = "#1F2328"
# Element letters on light panels. Sulfur and chlorine need darker ink than the 3D sphere colors.
ELEMENT_INK = {"C": TEXT, "H": TEXT, "S": "#BE8900", "Cl": "#138636"}
CHART_TOL_OK = "#4B947E"
CHART_TOL_NO = "#C85A5A"
LOG_ENERGY = "#0369A1"
LOG_VALUE = "#0284C7"
LOG_PROPERTY = "#0F766E"
LOG_SECTION = "#7C3AED"
LOG_METHOD = "#6D28D9"
TOOLTIP_BG = "#FFFFFF"
TOOLTIP_TEXT = "#0F172A"
TOOLTIP_BORDER = "#CBD5E1"
VIEW_BG = "#FFFFFF"         # 3D 画布底色

# ---------------------------------------------------------------- 字号（pt）
FONT_BODY_DEFAULT = 10.5
FONT_CAPTION = 9.5
FONT_BODY = 10.5
FONT_LABEL = 10.5
FONT_TITLE = 12.0
FONT_DISPLAY = 16.5
FONT_SECTION = 9.5
SECTION_LETTER_SPACING = 0.6  # px


def apply_ui_font_size(body_pt: float) -> float:
    """按用户选择的正文字号（pt）联动更新全局字号令牌，返回限幅后的正文字号。"""
    global FONT_CAPTION, FONT_BODY, FONT_LABEL, FONT_TITLE, FONT_DISPLAY, FONT_SECTION
    try:
        val = float(body_pt)
    except (TypeError, ValueError):
        val = FONT_BODY_DEFAULT
    val = round(max(8.5, min(16.0, val)), 1)
    delta = val - FONT_BODY_DEFAULT
    FONT_BODY = val
    FONT_LABEL = val
    FONT_CAPTION = round(max(8.0, 9.5 + delta), 1)
    FONT_SECTION = round(max(8.0, 9.5 + delta), 1)
    FONT_TITLE = round(max(9.5, 12.0 + delta), 1)
    FONT_DISPLAY = round(max(13.0, 16.5 + delta * 1.2), 1)
    return val

FONT_FAMILIES = [
    "Noto Sans CJK SC",       # Linux/Windows 优先使用完整系统字库，缺失时回退随包分发子集
    "Source Han Sans SC", "Source Han Sans CN", "WenQuanYi Micro Hei", "WenQuanYi Zen Hei",
    "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI Variable Text",
    "Segoe UI", "PingFang SC", "DejaVu Sans", "Arial",
]
MONO_FAMILIES = [
    "DejaVu Sans Mono",       # 随包分发（assets/fonts），等宽英文/数字对齐
    "Noto Sans Mono CJK SC",  # Linux 等宽中文回退（避免日志/表格/代码框中文缺字或混排错乱）
    "Cascadia Mono", "Consolas", "Menlo",
    "Noto Sans CJK SC", "Source Han Sans SC", "WenQuanYi Micro Hei", "Microsoft YaHei UI",
]

# ---------------------------------------------------------------- 间距 / 圆角 / 尺寸（px）
SPACE_1, SPACE_2, SPACE_3, SPACE_4, SPACE_5, SPACE_6 = 4, 8, 12, 16, 20, 24
PANEL_PAD_H = 16
PANEL_PAD_V = 12
SECTION_GAP = 20
ITEM_GAP = 8

RADIUS_CONTROL = 6
RADIUS_TILE = 8
RADIUS_POPOVER = 10
RADIUS_PILL = 999

CONTROL_H = 30
CONTROL_H_COMPACT = 26
ICON_BUTTON = 28
ICON_SIZE = 20

HEADER_H = 44           # 统一顶栏
STATUS_H = 28           # 状态栏
RAIL_W = 52             # 活动栏
RAIL_BUTTON = 40
PANEL_HEADER_H = 48     # 抽屉 / 检查器标题栏
DRAWER_W = 300
DRAWER_MIN_W = 272
DRAWER_MAX_W = 420
INSPECTOR_W = 340
HUD_H = 36

FORM_LABEL_W = 84
TOOL_TILE_W = 84
TOOL_TILE_H = 60

# ---------------------------------------------------------------- 阴影 / 动效
SHADOW_BLUR = 28
SHADOW_OFFSET_Y = 6
SHADOW_RGBA = (16, 24, 40, 36)   # alpha ≈ 0.14
ANIM_MS = 160

# ---------------------------------------------------------------- 元素分类配色（浅底, 深色）
ELEMENT_CATEGORY_COLORS = {
    "alkali": ("#FFE9E6", "#C2362B"),
    "alkaline_earth": ("#FFF1DD", "#B45309"),
    "transition": ("#ECEEFF", "#4338CA"),
    "post_transition": ("#E3F4F1", "#0F766E"),
    "metalloid": ("#EEF3E2", "#4D7C0F"),
    "nonmetal": ("#E6F6EC", "#15803D"),
    "halogen": ("#DFF4FA", "#0E7490"),
    "noble_gas": ("#F3E9FF", "#7E22CE"),
    "lanthanide": ("#FCE8F3", "#BE185D"),
    "actinide": ("#FBECE6", "#9A3412"),
    "unknown": ("#F2F4F7", "#475467"),
}

# Scientific display palettes. Values are stored independently from UI themes.
DISPLAY_PALETTES = {
    "soft": ("#4882BD","#E18452","#47A38C","#9374B7","#CA697E","#97A63D","#50A4BC","#CA9041"),
    "distinct": ("#0072B2","#E69F00","#009E73","#CC79A7","#56B4E9","#D55E00","#F0E442","#474747"),
    "layers": ("#173E78","#275FA9","#3888BD","#4BADC0","#7DC9BA","#AACB8E","#E1B554","#E18A37"),
    "single": ("#4385B8",),
}
DISPLAY_DIVERGING = ("#CF3232","#FFFDFC","#1559BC")
DISPLAY_SEQUENTIAL = ("#EEFAF6","#75C9BE","#367DA8","#24335C")
DISPLAY_MISSING = "#AAB0B9"
DISPLAY_DIVERGING_SAFE = ("#C56516", "#FAFBFD", "#2755A2")
DISPLAY_DEFAULT_BOND = "#929AA5"
DISPLAY_SWATCHES = (
    "#175DBB","#119FBC","#079475","#84B547","#F0C83B","#EE7D31","#EB3C46",
    "#BD4189","#7E59C3","#312C6F","#243649","#626F7C","#BAC4D0","#FAFAFA",
)
DISPLAY_SEQUENTIAL_SAFE = ("#FFF8DE", "#E9B974", "#9C646E", "#3A284F")
