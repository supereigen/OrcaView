# -*- coding: utf-8 -*-
"""display.help_dialog —— 使用说明与功能介绍弹窗。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QPushButton, QTabWidget, QTextBrowser,
    QVBoxLayout,
)

from core import i18n
from core.i18n import tr

_GUIDE_TABS_ZH: tuple[tuple[str, str], ...] = (
    ("快速上手", """
<h3>OrcaView 快速上手</h3>
<p>OrcaView 是一款以文件为中心的量子化学可视化与分析软件，全面支持 ORCA 3 / 4 / 5 / 6 各版本输出与输入文件。</p>
<h4>支持直接拖入或 Ctrl+O 打开的文件</h4>
<ul>
  <li><b>ORCA 输出文件（.out / .log）</b>：自动识别单点（SP）、几何优化（Opt）、过渡态（TS）、内禀反应路径（IRC）、柔性扫描（Scan）、NEB、振动频率（Freq）、光谱（IR/Raman/UV-Vis/ECD/VCD/NMR/XPS/XAS/荧光）、电荷、热力学与分子动力学（AIMD）。</li>
  <li><b>轨道与波函数文件（.molden / .molden.input / .gbw）</b>：拖入 <code>.molden</code> 直接在主三维画布原位渲染分子轨道；拖入 <code>.gbw</code> 自动调用 <code>orca_2mkl</code> 转换并渲染（若尚未配置 ORCA 目录，将自动弹窗引导选择）。</li>
  <li><b>结构与输入文件（.xyz / .inp / .trj）</b>：直接显示三维构型或多帧轨迹，并支持一键进入分子编辑器修改。</li>
  <li><b>格点文件（.cube）</b>：直接渲染电子密度、静电势等三维等值面（兼容各向异性晶胞）。</li>
  <li><b>多文件组合热力学</b>：同时拖入或先后打开同一分子的「低级别 Opt+Freq」与「高级别 SP」输出文件，自动配对并展示组合热力学结果。</li>
</ul>
"""),
    ("三维视图与快捷键", """
<h3>三维视图交互与快捷键</h3>
<ul>
  <li><b>左键拖动</b>：绕分子重心 X/Y 轴自由旋转（四元数无万向锁翻转，左下角 XYZ 坐标轴实时联动）。</li>
  <li><b>Shift + 左键拖动 / 中键拖动</b>：平移分子/视图（随时可用）。</li>
  <li><b>滚轮</b>：以鼠标光标为中心平滑缩放视图（可在「设置 → 交互与快捷键」调整方向与灵敏度）。</li>
  <li><b>Ctrl + 左键单击 / 左右拖动</b>：单击多选或取消选择原子；按住 <code>Ctrl</code> 左右拖动在屏幕平面内旋转分子（已禁用上下拖动缩放）。</li>
  <li><b>双击原子 / 空白</b>：普通模式下双击原子选中所属完整孤立分子（<code>Ctrl+双击</code> 追加/取消），双击空白取消选择。</li>
  <li><b>Alt + Shift + 左键拖动（分子编辑模式）</b>：正对某个原子时单独平移该原子；未正对原子则无效果（支持 <code>Ctrl+Z</code> 撤销）。</li>
  <li><b>Ctrl + Alt + 左键拖动（分子编辑模式）</b>：光标落在某个孤立分子（片段）区域内时单独旋转该孤立分子；空白区域无效果（支持 <code>Ctrl+Z</code> 撤销）。</li>
  <li><b>右键拖动 / 单击</b>：右键拖动拉出蓝色选框批量选原子，右键单击打开快捷菜单；亦可在「原子群」切换「框选」「套索」模式。</li>
  <li><b>Ctrl+W</b> 关闭当前标签页，<b>Ctrl+Tab</b> 循环切换至下一个标签页。</li>
  <li>分子编辑时，<b>Ctrl+A</b> 全选可见原子，<b>Ctrl+X</b> 剪切所选原子，<b>Ctrl+C</b> 复制，<b>Ctrl+V</b> 粘贴。剪切和复制支持跨标签页粘贴。</li>
  <li><b>Ctrl+H / Ctrl+Shift+H</b>：隐藏选中原子（95% 透明穿透，便于观察内部结构）/ 显示全部原子。</li>
  <li><b>Ctrl+O / Ctrl+N / Ctrl+S</b>：打开文件 / 新建空白分子画布 / 保存当前结构。</li>
  <li><b>右侧结果标签页拖拽</b>：可拖动标签调整顺序、拖出为独立浮动窗口，或拖回标签栏任意位置停靠。</li>
</ul>
"""),
    ("分子编辑器", """
<h3>内嵌分子编辑器</h3>
<p>点击左侧「分子编辑」进入编辑，再次点击即可退出并收起面板。查看和编辑时都可以框选或套索选择原子，再由「原子群」管理成员。</p>
<ul>
  <li>点击工具面板的空白区域不会在画布放置原子。删除重原子时会同时移除仅与它相连的末端氢。</li>
  <li>在「点群与对称性」中可查看目标点群的预计位移。若结构只近似满足目标，请先点「对称化」，再点「约束」。取代基与对称性冲突时会保留原结构。</li>
  <li>点重原子可用所选构型替换该原子，点末端氢沿键延伸。点空白处放置新结构。拖动工具栏右下角调整大小，双击恢复。</li>
  <li><b>元素（E）与片段（F）</b>可直接从快捷栏选择。点方框加号固定新元素，最多 20 个。拖动片段库标题可移动窗口。再次单击已选片段或双击卡片即可确认。</li>
  <li>加氢图标在指定原子上增加一个氢和一条键。按 <code>H</code> 自动补齐选区或整分子的缺氢。图标角标菜单也可选择补氢、优化氢或删除氢。</li>
  <li>选中 2、3 或 4 个原子后按 <code>Enter</code>，可预览键长、键角或二面角的变化。点「应用」保留，关闭面板或按 <code>Esc</code> 取消预览。</li>
  <li><b>融合 / 并环合并与快捷冻结</b>：支持空间重叠自动焊合、4 原子抗折叠并环与 2 原子螺环融合；右键可一键冻结原子，自动同步至力场优化与 ORCA 输入约束。</li>
  <li><b>力场优化（G）与三维万向节（W）</b>：支持后台 UFF 优化。短按 W 切换到万向节，再按返回原工具；拖动轴箭头平移，拖动圆环旋转。</li>
  <li><b>撤销 / 重做</b>：支持 <code>Ctrl+Z</code> / <code>Ctrl+Y</code> 完整历史栈。</li>
</ul>
"""),
    ("轨道与表面", """
<h3>分子轨道（MOs）与分子表面</h3>
<ul>
  <li><b>原位分子轨道</b>：直接在主 3D 画布渲染经典光照等值面，支持下拉选择经典轨道风格并与分子骨架自由组合。</li>
  <li><b>前线按需预计算</b>：初次打开仅预计算 HOMO-3 至 LUMO+3 共 8 条前线轨道，点击其他轨道或输入轨道号直达时按需渲染并持久化缓存。</li>
  <li><b>图层互斥与叠加显示</b>：切换轨道、电荷、振动、NMR、电磁等分析页时默认自动清理上一图层；勾选「叠加显示」可保留图层对照显示。</li>
  <li>从左栏或右键「结果查看」打开<b>分子表面</b>。选好波函数、电荷或 Cube 后点「计算静电势」。单击下方色带可更换配色，双箭头可翻转。设定的色标范围只影响显示。</li>
  <li><b>统一高清导出</b>：点击「导出图像」可统一选择 PNG / TIFF / JPEG / BMP 格式、出版分辨率、2× 超采样与透明背景。</li>
</ul>
"""),
    ("光谱与分析", """
<h3>光谱绘图、振动与对称性分析</h3>
<ul>
  <li><b>全谱种支持</b>：IR（吸光度 / 透过率 %T）、Raman、UV-Vis、ECD、VCD、1D/2D NMR、荧光、磷光、XPS、XAS。</li>
  <li>双击结果栏的小谱图或点「查看光谱」进入完整窗口。红外谱从振动页进入。</li>
  <li><b>ESD</b> 从输出文件读取速率和离散峰。将配套的 .spectrum 或 .spectrum.rootN 放在同一目录，或在光谱窗口手选文件。连续谱使用原始采样值，可切换总谱、FC、HT 和横轴单位。切换单位仅换算横坐标。速率不能还原谱形。</li>
  <li>磷光需核对基态结构、GSHessian、TSHessian、IRoot、SOC 和不含零点能校正的 DELE。只有三个不同子能级与同一个跃迁对应时才给出等权平均速率。</li>
  <li><b>出版级绘图样式</b>：可定制坐标轴范围、轴反转、线宽、配色、刻度、网格线与峰标注，支持真矢量 PDF / SVG 及 PNG / TIFF / BMP / JPG / CSV / TXT 导出。</li>
  <li><b>振动分析</b>中拖动偏移条会停止播放。点「设定偏移」保留，设为零移除。独立振动以平衡结构为中心，叠加偏移以已设定结构为中心。保存与转到输入文件只使用已设定的偏移。</li>
  <li><b>电荷与对称性</b>：支持 NBO / Hirshfeld / Mulliken / Löwdin / MBIS 电荷原子与化学键同步着色、缩放自适应数值标注及点群对称化。</li>
</ul>
"""),
    ("计算与批处理", """
<h3>作业提交、实时监控、调度与批处理</h3>
<ul>
  <li><b>ORCA 环境配置</b>：在顶栏「设置 → ORCA 与计算」中可一键自动探测或指定 ORCA 安装目录并检查 <code>orca</code> / <code>orca_2mkl</code> / <code>orca_plot</code> 状态。</li>
  <li><b>输入文件构建</b>：配置计算任务、泛函/基组、辅助基组、溶剂模型与约束，实时校验电荷/多重度并生成 <code>.inp</code>。</li>
  <li><b>实时监控与调度</b>：后台运行 ORCA（无黑框），同步刷新日志与收敛曲线；支持多任务队列调度、进程管理与批处理。</li>
</ul>
"""),
)

_GUIDE_TABS_EN: tuple[tuple[str, str], ...] = (
    ("Quick Start", """
<h3>OrcaView Quick Start</h3>
<p>OrcaView is a file-centric quantum chemistry visualization and analysis application supporting ORCA 3 / 4 / 5 / 6 input and output files.</p>
<ul>
  <li><b>ORCA Output (.out / .log)</b>: Automatically detects SP, Opt, TS, IRC, Scan, NEB, Freq, Spectra (IR/Raman/UV-Vis/ECD/VCD/NMR/XPS/XAS), Charges, Thermochemistry, and AIMD.</li>
  <li><b>Orbitals & Wavefunctions (.molden / .molden.input / .gbw)</b>: Renders molecular orbitals directly in the main 3D viewport; <code>.gbw</code> converts via <code>orca_2mkl</code>.</li>
  <li><b>Structures & Grids (.xyz / .inp / .trj / .cube)</b>: Instant 3D visualization, trajectory playback, and built-in molecular editing.</li>
</ul>
"""),
    ("3D Controls & Shortcuts", """
<h3>3D Viewport Controls & Shortcuts</h3>
<ul>
  <li><b>Left Drag</b>: Orbit freely around the molecular center of mass (quaternion trackball, zero gimbal lock).</li>
  <li><b>Shift + Left Drag / Middle Drag</b>: Pan the view.</li>
  <li><b>Scroll Wheel</b>: Zoom centered on the mouse cursor (invert/speed configurable in Settings → Interaction).</li>
  <li><b>Ctrl + Left Click / Drag</b>: <b>Selection only</b> — click to toggle multi-select, drag to add atoms via box selection (no zoom or roll).</li>
  <li><b>Alt + Shift + Left Drag (Build Mode)</b>: When pointing directly at an atom, translates that single atom only; no effect on empty space (<code>Ctrl+Z</code> undo supported).</li>
  <li><b>Ctrl + Alt + Left Drag (Build Mode)</b>: When inside an isolated molecule's region, rotates that isolated molecule only; no effect on empty space.</li>
  <li><b>Right Drag / Click</b>: Box-select atoms / open context menu.</li>
  <li><b>Ctrl+W</b> closes the current tab. <b>Ctrl+Tab</b> cycles through document tabs.</li>
  <li>In the molecule editor, use <b>Ctrl+A</b> to select visible atoms, <b>Ctrl+X</b> to cut, <b>Ctrl+C</b> to copy and <b>Ctrl+V</b> to paste across tabs.</li>
  <li><b>Ctrl+H / Ctrl+Shift+H</b>: Hide selected atoms / show all atoms.</li>
  <li><b>Inspector Tabs</b>: Drag tabs to reorder, drag out to pop into a standalone window, or drag back to re-dock anywhere on the tab bar.</li>
</ul>
"""),
    ("Molecular Editor", """
<h3>Built-in Molecular Editor</h3>
<ul>
  <li>Use <b>E</b> to choose an element and <b>F</b> for fragments. Click a heavy atom to replace it or a terminal hydrogen to extend the bond. Pin up to 20 elements with the plus icon. Drag the fragment library by its title. Click a selected card again to confirm.</li>
  <li>The hydrogen tool adds one H to the chosen atom. Press <b>H</b> to complete missing hydrogens. For bond lengths, angles and dihedrals, select the atoms and press <b>Enter</b>. Choose Apply to keep the preview or Esc to cancel it.</li>
  <li><b>Undo / Redo</b>: Full history stack via <code>Ctrl+Z</code> / <code>Ctrl+Y</code>.</li>
</ul>
"""),
    ("Spectra", """
<h3>Spectra and ESD</h3>
<ul>
  <li>Double-click a preview or choose <b>View spectrum</b> to open the full plot. Open IR from Vibrations.</li>
  <li>The output can contain rates and discrete peaks. To see a sampled absorption or emission curve, keep the .spectrum or .spectrum.rootN file beside the output or choose it in the spectrum window. Rates alone do not determine a line shape.</li>
  <li>Choose Total, FC or HT when available. Changing the horizontal unit preserves sampled intensities. Use Full range to include the long wavelength tail.</li>
  <li>For phosphorescence, check the ground-state coordinates, both Hessians, IRoot, SOC and the adiabatic DELE without a zero-point correction. An equal-weight rate requires three distinct matching sublevels.</li>
</ul>
"""),
    ("Orbitals & Export", """
<h3>Molecular Orbitals, Surfaces & Export</h3>
<ul>
  <li><b>Orbitals</b>: Precomputes frontier HOMO-3..LUMO+3 on open; jump directly to any MO number on demand; combine orbital styles and molecular skeletons freely.</li>
  <li>Open <b>Surfaces</b> on the left or in the results menu. Choose a source and calculate the electrostatic potential. Click the colour strip to pick a palette or use the arrows to reverse it.</li>
  <li>Drag a vibrational offset to pause and preview it. Only applied offsets are saved or transferred to the input editor. Use independent playback to oscillate about equilibrium, or include offsets to move the centre of the vibration.</li>
  <li><b>Layer Pinning</b>: Switching analysis tabs auto-clears the previous 3D overlay unless <i>Pin Overlay</i> is checked.</li>
  <li><b>Unified Image Export</b>: Click <b>Export Image</b> to select PNG / TIFF / JPEG / BMP, publication resolution, 2× SSAA, and transparent background in one dialog.</li>
</ul>
"""),
)

_GUIDE_TABS = _GUIDE_TABS_ZH


class HelpGuideDialog(QDialog):
    """OrcaView 功能介绍与使用说明窗口（支持中英双语）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        en = (i18n.get_language() == "en_US")
        self.setWindowTitle("OrcaView — " + tr("使用说明与功能介绍"))
        self.resize(760, 540)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(10)

        head = QLabel("OrcaView — " + ("User Guide & Shortcuts" if en else "功能介绍与操作指南"))
        head.setStyleSheet("font-size: 13pt; font-weight: 700; color: #0F172A;")
        lay.addWidget(head)

        tabs = QTabWidget()
        tabs.setStyleSheet(
            "QTabWidget::pane { border: 1px solid #E2E8F0; border-radius: 6px; background: #FFFFFF; }"
            "QTabBar::tab { padding: 6px 12px; font-size: 9.5pt; }"
            "QTabBar::tab:selected { font-weight: 700; color: #1D4ED8; }"
        )
        css = (
            "body { font-family: 'Noto Sans CJK SC', 'Source Han Sans SC', 'WenQuanYi Micro Hei', "
            "'Microsoft YaHei UI', 'Segoe UI', sans-serif; "
            "font-size: 9.5pt; color: #1E293B; line-height: 1.6; }"
            "h3 { color: #0F172A; margin-top: 4px; }"
            "h4 { color: #1D4ED8; margin-top: 10px; margin-bottom: 4px; }"
            "li { margin-bottom: 5px; }"
            "code { background: #F1F5F9; padding: 1px 4px; border-radius: 3px; "
            "font-family: 'DejaVu Sans Mono', 'Noto Sans Mono CJK SC', Consolas, 'Noto Sans CJK SC', monospace; "
            "color: #0F172A; }"
        )
        for title, body in (_GUIDE_TABS_EN if en else _GUIDE_TABS_ZH):
            view = QTextBrowser()
            view.setOpenExternalLinks(False)
            view.setStyleSheet("QTextBrowser { border: none; padding: 10px; background: #FFFFFF; }")
            view.setHtml(f"<html><head><style>{css}</style></head><body>{body}</body></html>")
            tabs.addTab(view, title)
        lay.addWidget(tabs, 1)

        foot = QHBoxLayout()
        tip = QLabel(
            "Tip: Hover over any toolbar icon to inspect its shortcut and description."
            if en else "提示：将鼠标悬停在左侧工具栏任意图标上可查看该功能说明与快捷键。"
        )
        tip.setStyleSheet("font-size: 8.5pt; color: #64748B;")
        foot.addWidget(tip, 1)
        btn_close = QPushButton(tr("关闭"))
        btn_close.setFixedWidth(84)
        btn_close.clicked.connect(self.accept)
        foot.addWidget(btn_close)
        lay.addLayout(foot)


def open_help_guide(parent=None) -> HelpGuideDialog:
    dlg = HelpGuideDialog(parent=parent)
    dlg.setAttribute(Qt.WA_DeleteOnClose, True)
    dlg.show()
    return dlg
