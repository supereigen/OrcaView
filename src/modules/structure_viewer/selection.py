"""Hit testing, selection, and drawing selection overlays."""
from __future__ import annotations

import numpy as np
from vispy.scene import visuals
from vendor.orcaview.lighting import apply_halo
from core.i18n import get_language, tr
from core.logs import swallowed
from core.elements import lookup
from modules.structure_viewer.geometry import atom_radius, icosphere


HILITE = (0.06, 0.62, 1.0, 0.90)

HALO_COLOR = (0.06, 0.62, 1.0)

HALO_CORE = (0.72, 0.94, 1.0)

FROZEN_CAGE_COLOR = (0.14, 0.44, 0.88, 0.88)

def _has_mod(mods, name: str) -> bool:
    want = name.lower()
    aliases = ("control", "ctrl") if want in ("control", "ctrl") else (want,)
    for m in (mods or ()):
        s = (getattr(m, "name", None) or str(m)).lower()
        if any(a in s for a in aliases):
            return True
    return False


class SelectionMixin:
    def _click_select(self, pos, mods=()):
        if not len(self.coords):
            return
        ext_pick = getattr(self, "_ext_pick", None)
        if ext_pick is not None:
            hit = self._pick_atom(pos)
            if hit is None:
                return
            picked = list(ext_pick["picked"])
            mode = ext_pick.get("mode", "multi")
            need = ext_pick.get("count")
            if hit in picked:
                picked.remove(hit)
            elif mode == "ordered" and need is not None and len(picked) >= need:
                picked = [hit]
            else:
                picked.append(hit)
            self._apply_external_pick(picked)
            return
        import time
        hit = self._pick_atom(pos)
        self._last_click_pre_sel = (time.monotonic(), hit, list(self.selected))
        if hit is None:
            if not _has_mod(mods, "control"):
                self._clear_selection()
            return
        if hit in self.selected:
            self.selected.remove(hit)
        elif _has_mod(mods, "control"):
            self.selected.append(hit)
        else:
            self.selected.append(hit)
            if len(self.selected) > 2:
                self.selected = self.selected[-2:]
        self._draw_selection()

    def _pick_atom(self, mpos, *, include_hidden: bool = False, only_hidden: bool = False, exact=False):
        """按屏幕视半径 + 深度优先（前景优先）拾取原子。

        默认（左键点选）跳过已隐藏原子实现穿透；右键菜单传 only_hidden=True 可精准拾取已隐藏原子以单独取消隐藏。
        """
        if not len(self.coords):
            return None
        if only_hidden and not self._hidden:
            return None
        tr_map = self.view.scene.transform
        proj = tr_map.map(self.coords)
        w = proj[:, 3:4]
        valid_w = w[:, 0] > 1e-6
        safe_w = np.where(valid_w[:, None], w, 1.0)
        px = proj[:, :2] / safe_w
        depth = proj[:, 2] / safe_w[:, 0]
        d = np.hypot(px[:, 0] - mpos[0], px[:, 1] - mpos[1])
        d[~valid_w] = 1e9

        # 估算当前 1 Å 对应的屏幕像素数，使放大后点在球面任意位置都能命中
        cam_scale = max(float(getattr(self.view.camera, "scale_factor", 10.0) or 10.0), 1e-4)
        vw = float(min(self.view.size)) if hasattr(self.view, "size") and min(self.view.size) > 0 else float(min(self.size))
        px_per_ang = vw / cam_scale
        atom_scale = float(self.appearance.get("atom_scale", 1.0))
        radii_px = np.array([atom_radius(s) * atom_scale * px_per_ang for s in self.symbols],
                            dtype=np.float64)
        plan = getattr(self,"_display_plan",None)
        if plan is not None:
            radii_px=plan.radii*px_per_ang
        if only_hidden:
            mask = np.ones(len(d), dtype=bool)
            for hi in self._hidden:
                if 0 <= hi < len(d):
                    mask[hi] = False
            d[mask] = 1e9
        elif not include_hidden:
            for hi in (plan.hidden if plan is not None else self._hidden):
                if 0 <= hi < len(d):
                    d[hi] = 1e9

        # 两级灵敏拾取：
        # 1) 直接命中可见球面（d <= max(r_px*1.12, 6px)）→ 前景深度优先（depth 最小）
        # 2) 未直击球面但落在宽容热区（d <= max(r_px*1.35, 18px)）→ 最近中心优先（避免远球被旁侧前景抢走）
        direct_r = np.maximum(radii_px * 1.12, 6.0)
        direct = np.where(d <= direct_r)[0]
        if len(direct) == 1:
            return int(direct[0])
        if len(direct) > 1:
            # Invariant #5: 多球重叠按视线与球面最近前景交点深度判定
            r_hit = np.maximum(radii_px[direct], 1.0)
            ratio2 = np.minimum(1.0, (d[direct] / r_hit) ** 2)
            dz_ndc = np.sqrt(np.maximum(0.0, 1.0 - ratio2)) * (r_hit / max(vw, 1.0)) * 0.02
            front_z = depth[direct] - dz_ndc
            best_z = float(front_z.min())
            near_front = direct[front_z <= best_z + 0.0010]
            return int(near_front[int(np.argmin(d[near_front]))])

        if exact:
            return None
        halo_r = np.maximum(radii_px * 1.35, 18.0)
        halo = np.where(d <= halo_r)[0]
        if len(halo) == 0:
            return None
        return int(halo[int(np.argmin(d[halo]))])

    # ------------------------------------------------------------ 右键菜单

    def _build_context_menu(self, *, hidden_hit: int | None = None, pos=None):
        """查看模式右键菜单：支持右键命中已隐藏原子单独/按片段取消隐藏、编辑入口、选择与结果查看。"""
        from PySide6 import QtWidgets
        menu = QtWidgets.QMenu(self.native)

        if hidden_hit is not None and 0 <= hidden_hit < len(self.symbols) and hidden_hit in self._hidden:
            hsym = self.symbols[hidden_hit]
            menu.addAction(
                tr("取消隐藏原子 {sym}{idx}").format(sym=hsym, idx=hidden_hit + 1),
                lambda _=False, idx=hidden_hit: self.unhide_atoms([idx]),
            )
            hgroup = self._connected_hidden_atoms(hidden_hit)
            if len(hgroup) > 1:
                menu.addAction(
                    tr("取消隐藏该隐藏片段（{n} 原子）").format(n=len(hgroup)),
                    lambda _=False, grp=hgroup: self.unhide_atoms(grp),
                )
            menu.addSeparator()

        if self.selected:
            info = self.selection_info()
            if info:
                act = menu.addAction(info)
                act.setEnabled(False)
        menu.addAction(tr("编辑结构…"), self._open_in_editor)
        if self.job_submit_requested is not None:
            menu.addAction(tr("生成输入文件 / 作业提交…"), self.job_submit_requested)
        menu.addSeparator()

        sel_act_sub = menu.addMenu(tr("选择"))
        has_atoms = len(self.symbols) > 0
        act_all = sel_act_sub.addAction(tr("全选\tCtrl+A"), self.select_all)
        act_all.setEnabled(has_atoms)
        act_inv = sel_act_sub.addAction(tr("反选"), self.invert_selection)
        act_inv.setEnabled(has_atoms)
        act_mol = sel_act_sub.addAction(tr("选中所属完整分子"), self.select_connected_molecules)
        act_mol.setEnabled(bool(self.selected))
        if has_atoms:
            from collections import Counter
            counts = Counter(s for i, s in enumerate(self.symbols) if i not in self._hidden)
            if counts:
                sel_act_sub.addSeparator()
                for sym, cnt in sorted(counts.items(), key=lambda kv: (kv[0] != "C", kv[0] != "H", kv[0])):
                    sel_act_sub.addAction(tr("全部 {sym}（{cnt}）", sym=sym, cnt=cnt), lambda _=False, s=sym: self.select_by_element(s))
        sel_act_sub.addSeparator()
        for label, mode in (("点选（右键拖动框选）", "rotate"), ("方框选择", "box"), ("套索选择", "lasso")):
            act = sel_act_sub.addAction(tr(label), lambda _=False, m=mode: self.set_selection_tool(m))
            act.setCheckable(True)
            act.setChecked(self._tool_mode == mode)

        act_hide = menu.addAction(
            tr("隐藏所选原子（{n}）\tCtrl+H", n=len(self.selected)) if self.selected else tr("隐藏所选原子\tCtrl+H"),
            self.hide_selected)
        act_hide.setEnabled(bool(self.selected))
        if self._hidden:
            menu.addAction(tr("显示全部原子（已隐藏 {n}）\tCtrl+Shift+H", n=len(self._hidden)), self.unhide_all)

        # 结果查看（MO / NMR / 优化 / 频率 / 光谱 / 性质…）由 app 壳注入，全量列出、无数据灰态
        if self.results_menu_requested is not None:
            menu.addSeparator()
            self.results_menu_requested(menu.addMenu(tr("结果查看")))
        if self.has_orbitals:
            menu.addAction(tr("隐藏分子轨道"), self.clear_orbital_surfaces)

        menu.addSeparator()
        lbl_sub = menu.addMenu(tr("原子标签"))
        cur_lbl = self.label_mode
        for mode_key, text in (("off", "关闭"), ("index", "仅编号"), ("symbol_index", "元素+编号")):
            act = lbl_sub.addAction(tr(text), lambda _=False, m=mode_key: self.set_label_mode(m))
            act.setCheckable(True)
            act.setChecked(cur_lbl == mode_key)
        menu.addAction(tr("重置视角\tR"), self._fit_camera)
        if getattr(self,"display_requested",None):
            self.display_requested(menu,pos)
        elif self.appearance_requested is not None:
            menu.addAction(tr("显示设置…"), self.appearance_requested)
        if self.export_requested is not None:
            sub = menu.addMenu(tr("导出图像"))
            sub.addAction(tr("位图（PNG / JPG / TIFF / BMP）…"), self.export_requested)
            vector_available = (not self._surface_kind and not self.has_orbitals
                                and self._dipole_arrow is None
                                and not self.appearance["publication"]
                                and self._attr_colors is None)
            sub.setToolTipsVisible(True)
            for text,request in ((tr("SVG 矢量图…"),self.export_svg_requested),
                                 (tr("PDF 矢量图…"),self.export_pdf_requested)):
                if request is not None:
                    action=sub.addAction(text,request)
                    action.setEnabled(vector_available)
                    if not vector_available:
                        action.setToolTip(tr("当前图层或光照需要使用位图导出。"))
        return menu

    def _context_menu(self, pos):
        from PySide6 import QtCore
        hidden_hit = self._pick_atom(pos, only_hidden=True) if self._hidden else None
        menu = self._build_context_menu(hidden_hit=hidden_hit,pos=pos)
        gpos = self.native.mapToGlobal(QtCore.QPoint(int(pos[0]), int(pos[1])))
        try:
            menu.exec(gpos)
        finally:
            from shiboken6 import isValid
            if isValid(menu):
                menu.deleteLater()

    def _open_in_editor(self):
        """把当前结构交给 app 壳进编辑模式（单窗口合并：不另开窗口）；无壳则回退临时 .xyz + 外部编辑器进程。"""
        if not len(self.coords):
            return
        if self.edit_requested is not None:
            # D-06 单窗口合并：主窗口直接拿当前显示结构进编辑模式，不需要临时文件
            self.edit_requested(None)
            return
        import subprocess
        import sys
        import tempfile
        from pathlib import Path
        tmp = Path(tempfile.gettempdir()) / "orcaview_from_viewer.xyz"
        lines = [f"{len(self.symbols)}", "from ORCA View viewer"]
        for s, c in zip(self.symbols, self.coords):
            lines.append(f"{s}  {c[0]:.6f}  {c[1]:.6f}  {c[2]:.6f}")
        tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        # 独立运行 viewer 时的回退：以新进程启动完整 ORCA View 打开该结构（src-layout：parents[2] 即 src/）
        if getattr(sys, "frozen", False):
            subprocess.Popen([sys.executable, str(tmp)])
        else:
            src_root = Path(__file__).resolve().parents[2]
            subprocess.Popen([sys.executable, str(src_root / "app" / "launcher.py"), str(tmp)])

    # ------------------------------------------------------------ 点选显示

    def set_selection_tool(self, mode):
        self._tool_mode = mode
        self.native.setFocus()
        if self.selection_changed:
            self.selection_changed()

    def _draw_atom_halo(self, indices, color, core):
        tpl_v, tpl_f = icosphere(3)
        nv = len(tpl_v)
        scale = float(self.appearance.get("atom_scale", 1.0))
        radii = np.array([atom_radius(self.symbols[i]) * scale * 1.62 for i in indices],
                         dtype=np.float64)[:, None, None]
        centers = self.coords[indices][:, None, :]
        verts = (tpl_v[None, :, :] * radii + centers).reshape(-1, 3)
        faces = (tpl_f[None, :, :] + (np.arange(len(indices)) * nv)[:, None, None]).reshape(-1, 3)
        mark = visuals.Mesh(vertices=verts, faces=faces,
                            color=(*color, 1.0), shading=None)
        halo = apply_halo(mark, color=color, core=core, alpha=0.80)
        halo._skip_auto_normals = True
        halo.set_normals_fast(
            np.tile(tpl_v[tpl_f].astype(np.float32).reshape(-1, 3), (len(indices), 1)))
        tpl_fv32 = np.ascontiguousarray(tpl_v[tpl_f].reshape(-1, 3), dtype=np.float32)
        self._mark_follow_entries.append((
            "halo",
            mark,
            (
                list(indices),
                tpl_fv32,
                np.ascontiguousarray(radii, dtype=np.float32),
            ),
        ))
        self.view.add(mark)
        self._marks.append(mark)

    def set_frozen_atoms(self, indices) -> None:
        """同步已冻结原子下标集合并在画布绘制持久冰蓝锁环（不依赖原子群面板保持打开）。"""
        self._frozen_atoms = {int(i) for i in (indices or ()) if int(i) >= 0}
        self._draw_selection()

    def _draw_frozen_cage(self, indices) -> None:
        if not indices or not len(self.coords):
            return
        scale = float(self.appearance.get("atom_scale", 1.0))
        n_seg = 24
        angles = np.linspace(0.0, 2.0 * np.pi, n_seg, endpoint=False)
        ca, sa = np.cos(angles), np.sin(angles)
        next_i = (np.arange(n_seg) + 1) % n_seg
        r_xy = np.stack([ca, sa, np.zeros_like(ca)], axis=1)
        r_xz = np.stack([ca, np.zeros_like(ca), sa], axis=1)
        unit_segs = np.vstack([
            np.stack([r_xy, r_xy[next_i]], axis=1).reshape(-1, 3),
            np.stack([r_xz, r_xz[next_i]], axis=1).reshape(-1, 3),
        ])
        radii = np.array(
            [atom_radius(self.symbols[i]) * scale * 1.28 for i in indices],
            dtype=np.float64,
        )[:, None, None]
        centers = self.coords[indices][:, None, :]
        pts = (unit_segs[None, :, :] * radii + centers).reshape(-1, 3).astype(np.float32)
        try:
            line = visuals.Line(
                pos=pts,
                color=FROZEN_CAGE_COLOR,
                width=1.8,
                connect="segments",
                antialias=True,
            )
            line.set_gl_state("translucent", depth_test=True, depth_mask=False)
            line.order = 6
            self._mark_follow_entries.append((
                "cage",
                line,
                (
                    list(indices),
                    np.ascontiguousarray(unit_segs, dtype=np.float32),
                    np.ascontiguousarray(radii, dtype=np.float32),
                ),
            ))
            self.view.add(line)
            self._marks.append(line)
        except Exception:  # noqa: BLE001
            swallowed("structure_viewer._draw_frozen_cage")

    def _draw_selection(self):
        self._clear_overlays()
        masked = self.display_hidden() if hasattr(self, "display_hidden") else self._hidden
        sel = [i for i in self.selected if 0 <= i < len(self.symbols) and i not in masked]
        group = sorted(i for i in self.group_highlights - masked - set(sel)
                       if 0 <= i < len(self.symbols))
        if group:
            self._draw_atom_halo(group, (0.94, 0.43, 0.12), (1.0, 0.82, 0.62))
        frozen = sorted(
            i for i in self._frozen_atoms - masked
            if 0 <= i < len(self.symbols)
        )
        if frozen:
            self._draw_frozen_cage(frozen)
        if sel:
            self._draw_atom_halo(sel, HALO_COLOR, HALO_CORE)
        # 测距线
        if len(sel) == 2:
            a, b = self.coords[sel[0]], self.coords[sel[1]]
            line = visuals.Line(pos=np.vstack([a, b]), color=HILITE,
                                width=3, connect="segments",
                                antialias=True)
            self.view.add(line)
            self._line = line
            self._line_follow_pair = (sel[0], sel[1])
        self.update()
        if self.selection_changed is not None:
            self.selection_changed()

    def _follow_selection_overlays(self) -> None:
        """在振动动画等 set_coords 高频位移时实时直写选中蓝色光圈、冻结笼与双原子测距线坐标。"""
        entries = getattr(self, "_mark_follow_entries", ())
        pair = getattr(self, "_line_follow_pair", None)
        if not entries and (self._line is None or pair is None):
            return
        n_coords = len(self.coords)
        for kind, m, spec in entries:
            if kind == "halo":
                idxs, tpl_fv32, rad32 = spec
                if not idxs or max(idxs) >= n_coords:
                    continue
                fast = getattr(m, "_vertices", None)
                if fast is None:
                    continue
                if getattr(m, "_data_changed", False):
                    m._update_data()
                centers = self.coords[idxs].astype(np.float32)[:, None, :]
                new_verts = np.ascontiguousarray(
                    (tpl_fv32[None, :, :] * rad32 + centers).reshape(-1, 3),
                    dtype=np.float32,
                )
                fast.set_data(new_verts, convert=False)
                if hasattr(m, "update"):
                    m.update()
            elif kind == "cage":
                idxs, unit_segs32, rad32 = spec
                if not idxs or max(idxs) >= n_coords:
                    continue
                centers = self.coords[idxs].astype(np.float32)[:, None, :]
                pts = np.ascontiguousarray(
                    (unit_segs32[None, :, :] * rad32 + centers).reshape(-1, 3),
                    dtype=np.float32,
                )
                m.set_data(pos=pts)
        if self._line is not None and pair is not None and max(pair) < n_coords:
            self._line.set_data(pos=np.vstack([self.coords[pair[0]], self.coords[pair[1]]]))

    def _clear_selection(self):
        if self.selected:
            self.selected = []
            self._draw_selection()

    def _clear_overlays(self):
        for m in self._marks:
            m.parent = None
        self._marks = []
        self._mark_follow_entries = []
        if self._line is not None:
            self._line.parent = None
            self._line = None
        self._line_follow_pair = None

    # ------------------------------------------------------------ 工具

    def selection_info(self) -> str:
        """给状态栏/侧栏的测量文本。"""
        sel = self.selected
        if len(sel) == 1:
            i = sel[0]
            el = lookup(self.symbols[i])
            pos = self.coords[i]
            name = self.symbols[i] if get_language() == "en_US" else f"{el['name']}({self.symbols[i]})"
            return (tr("原子 #{i}  {name}  ", i=i+1, name=name) +
                    f"({pos[0]:.3f}, {pos[1]:.3f}, {pos[2]:.3f}) Å")
        if len(sel) == 2:
            i, j = sel
            d = float(np.linalg.norm(self.coords[i] - self.coords[j]))
            return (tr("键长") + f"  {self.symbols[i]}{i + 1} – {self.symbols[j]}{j + 1}"
                    f"  =  {d:.4f} Å")
        return ""
