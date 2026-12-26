"""Screen-space picking and region queries."""
from __future__ import annotations



class PickingMixin:
    def _pick_atom_direct(self, pos) -> int | None:
        """严格正对原子拾取（复用当前帧投影缓存，仅当光标直接命中可见原子球面或极近中心时返回原子序号）。"""
        if self._mesh_atoms is not None and len(self._coords):
            hit = self._pick(pos, exact=True)
            if hit is not None:
                return hit
            snap = self._get_projection_snapshot()
            if snap is None:
                return None
            projected = snap["projected"]
            vis_mask = snap["vis_mask"]
            radii_px = self.np.maximum(snap["radii_px"], 6.0)
            d = self.np.hypot(projected[:, 0] - pos[0], projected[:, 1] - pos[1])
            d[~vis_mask] = self.np.inf
            hits = self.np.flatnonzero(d <= radii_px)
            if len(hits):
                return int(hits[int(self.np.argmin(projected[hits, 2]))])
            return None

        screen_pts = self._screen_positions()
        if not screen_pts:
            return None
        best = min(screen_pts, key=lambda t: (t[1] - pos[0]) ** 2 + (t[2] - pos[1]) ** 2)
        dist = float(self.np.hypot(best[1] - pos[0], best[2] - pos[1]))
        return int(best[0]) if dist <= 10.0 else None

    @staticmethod
    def _dist_point_to_segment(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
        vx, vy = bx - ax, by - ay
        wx, wy = px - ax, py - ay
        denom = vx * vx + vy * vy
        if denom <= 1e-12:
            return float(((px - ax) ** 2 + (py - ay) ** 2) ** 0.5)
        t = max(0.0, min(1.0, (wx * vx + wy * vy) / denom))
        cx, cy = ax + t * vx, ay + t * vy
        return float(((px - cx) ** 2 + (py - cy) ** 2) ** 0.5)

    @staticmethod
    def _convex_hull_2d(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
        pts = sorted(set((float(x), float(y)) for x, y in points))
        if len(pts) <= 2:
            return pts

        def cross(o, a, b):
            return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

        lower: list[tuple[float, float]] = []
        for p in pts:
            while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0.0:
                lower.pop()
            lower.append(p)
        upper: list[tuple[float, float]] = []
        for p in reversed(pts):
            while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0.0:
                upper.pop()
            upper.append(p)
        return lower[:-1] + upper[:-1]

    @classmethod
    def _point_in_region(cls, px: float, py: float, pts: list[tuple[float, float]], pad: float = 16.0) -> bool:
        if not pts:
            return False
        if len(pts) == 1:
            return ((px - pts[0][0]) ** 2 + (py - pts[0][1]) ** 2) ** 0.5 <= pad
        if len(pts) == 2:
            return cls._dist_point_to_segment(px, py, pts[0][0], pts[0][1], pts[1][0], pts[1][1]) <= pad
        hull = cls._convex_hull_2d(pts)
        if len(hull) <= 2:
            if len(hull) == 1:
                return ((px - hull[0][0]) ** 2 + (py - hull[0][1]) ** 2) ** 0.5 <= pad
            return cls._dist_point_to_segment(px, py, hull[0][0], hull[0][1], hull[1][0], hull[1][1]) <= pad
        # 1) 凸包内部判定（逆时针凸包所有叉积 >= 0）
        inside = True
        n = len(hull)
        for k in range(n):
            a = hull[k]
            b = hull[(k + 1) % n]
            if (b[0] - a[0]) * (py - a[1]) - (b[1] - a[1]) * (px - a[0]) < -1e-6:
                inside = False
                break
        if inside:
            return True
        # 2) 边界外扩宽容带
        for k in range(n):
            a = hull[k]
            b = hull[(k + 1) % n]
            if cls._dist_point_to_segment(px, py, a[0], a[1], b[0], b[1]) <= pad:
                return True
        return False

    def _connected_components_visible(self, visible_ids: set[int]) -> list[list[int]]:
        """将可见原子按成键拓扑拆分为若干孤立分子（连通分量）。"""
        adj: dict[int, list[int]] = {i: [] for i in visible_ids}
        for b in self._display_bonds:
            if b.i in visible_ids and b.j in visible_ids:
                adj[b.i].append(b.j)
                adj[b.j].append(b.i)
        visited: set[int] = set()
        comps: list[list[int]] = []
        for start in sorted(visible_ids):
            if start in visited:
                continue
            comp: list[int] = []
            stack = [start]
            while stack:
                u = stack.pop()
                if u in visited:
                    continue
                visited.add(u)
                comp.append(u)
                for nb in adj.get(u, ()):
                    if nb not in visited:
                        stack.append(nb)
            comps.append(sorted(comp))
        return comps

    def _cached_visible_components(self, vis_ids: set[int]) -> tuple[list[list[int]], dict[int, list[int]]]:
        """按 (拓扑版本, 键数, 隐藏集) 缓存可见连通分量，消除鼠标悬停时的重复 O(N+B) DFS。"""
        hidden_sig = frozenset(self.display_hidden() if hasattr(self,"display_hidden") else self._hidden)
        topo_ver = getattr(self, "_topo_version", 0)
        bonds_sig = (len(self._display_bonds), id(self._display_bonds))
        key = (topo_ver, bonds_sig, hidden_sig, len(vis_ids))
        if getattr(self, "_comp_cache_key", None) == key:
            cached = getattr(self, "_comp_cache_data", None)
            if cached is not None:
                return cached
        comps = self._connected_components_visible(vis_ids)
        atom_to_comp: dict[int, list[int]] = {}
        for comp in comps:
            for idx in comp:
                atom_to_comp[idx] = comp
        res = (comps, atom_to_comp)
        self._comp_cache_key = key
        self._comp_cache_data = res
        return res

    def _visible_px_map(self) -> dict[int, tuple[float, float]]:
        snap = self._get_projection_snapshot()
        if snap is not None:
            return snap["px_map"]
        screen_pts = self._screen_positions()
        if not screen_pts:
            return {}
        return {i: (sx, sy) for i, sx, sy in screen_pts}

    def _direct_isolated_molecule_at(
        self,
        pos,
        *,
        px_map: dict[int, tuple[float, float]] | None = None,
        atom_to_comp: dict[int, list[int]] | None = None,
    ) -> list[int]:
        """仅当光标直接命中某个原子或化学键时返回其所属孤立分子序号，空白处返回 []。"""
        if px_map is None:
            px_map = self._visible_px_map()
        if not px_map:
            return []
        if atom_to_comp is None:
            _, atom_to_comp = self._cached_visible_components(set(px_map))

        direct = self._pick_atom_direct(pos)
        if direct is not None and direct in atom_to_comp:
            return list(atom_to_comp[direct])

        best_bond_d = 10.0
        best_bond_comp: list[int] | None = None
        px0, py0 = float(pos[0]), float(pos[1])
        for b in self._display_bonds:
            pa = px_map.get(b.i)
            pb = px_map.get(b.j)
            if pa is not None and pb is not None:
                ax, ay = pa
                bx, by = pb
                if (px0 < min(ax, bx) - 10.5 or px0 > max(ax, bx) + 10.5
                        or py0 < min(ay, by) - 10.5 or py0 > max(ay, by) + 10.5):
                    continue
                d_seg = self._dist_point_to_segment(px0, py0, ax, ay, bx, by)
                if d_seg <= best_bond_d:
                    best_bond_d = d_seg
                    best_bond_comp = atom_to_comp.get(b.i)
        if best_bond_comp is not None:
            return list(best_bond_comp)
        return []

    def _resolve_shortcut_fragment_target(self, pos) -> list[int]:
        """解析 Ctrl/Shift+左键的片段目标：多孤立分子时优先命中光标直接指向的片段，其次回退到已选原子所属片段。"""
        hidden=self.display_hidden() if hasattr(self,"display_hidden") else self._hidden
        vis_ids = {i for i in range(len(self._coords)) if i not in hidden}
        if not vis_ids:
            return []
        comps, _ = self._cached_visible_components(vis_ids)
        if len(comps) < 2:
            return []
        direct = self._direct_isolated_molecule_at(pos)
        vis_sel = [i for i in self._selected if i in vis_ids]
        sel_comp = [i for i in self.struct.connected_atoms(vis_sel) if i in vis_ids] if vis_sel else []
        if direct and (not sel_comp or set(direct).isdisjoint(sel_comp)):
            target = direct
        elif sel_comp:
            target = sel_comp
        else:
            return []
        if len(target) >= len(vis_ids):
            return []
        return target

    def _isolated_molecule_at(self, pos) -> list[int]:
        """判断光标是否落在某个孤立分子（片段）区域内；命中返回该孤立分子的全部原子序号，否则返回 []。"""
        px_map = self._visible_px_map()
        if not px_map:
            return []
        vis_ids = set(px_map)
        comps, atom_to_comp = self._cached_visible_components(vis_ids)

        direct_hit = self._direct_isolated_molecule_at(pos, px_map=px_map, atom_to_comp=atom_to_comp)
        if direct_hit:
            return direct_hit

        # 3) 命中某孤立分子的屏幕区域（凸包内部及边界 16px 宽容区），空白处返回 []
        matches: list[tuple[float, list[int]]] = []
        for comp in comps:
            pts = [px_map[i] for i in comp]
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            if not (min(xs) - 18.0 <= pos[0] <= max(xs) + 18.0
                    and min(ys) - 18.0 <= pos[1] <= max(ys) + 18.0):
                continue
            if self._point_in_region(pos[0], pos[1], pts, pad=16.0):
                nearest_d = min(float(self.np.hypot(p[0] - pos[0], p[1] - pos[1])) for p in pts)
                matches.append((nearest_d, comp))
        if not matches:
            return []
        matches.sort(key=lambda item: item[0])
        return list(matches[0][1])
