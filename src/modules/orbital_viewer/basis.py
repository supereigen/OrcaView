"""Analytic MO evaluation. All backends consume the validated core Gaussian basis."""
from __future__ import annotations

from core.gaussian_basis import angular, evaluation_coords, inspect_basis
from core.cancellation import checkpoint, capture_checkpoint

import math

import numpy as np

from .preview_grid import PreviewGrid
from vendor.orcaview.grid import GRID_QUALITY, Grid, make_grid
from modules.orbital_viewer.molden import (BOHR_TO_ANG, Molden, MoldenError,
                                           Shell)

def conventional_scale(l: int) -> float:
    return math.sqrt(math.prod(range(1, 2*l+2, 2))) / (2.0 * math.sqrt(math.pi))


def _terms(powers, matrix, scale=1.):
    return [[(*p, float(k)*scale) for p, k in zip(powers, row) if k] for row in matrix]


def spherical_components(l: int):
    """Angular polynomials in standard Molden order (prior to file conventions)."""
    return _terms(*angular(l, True, "standard"), conventional_scale(l))


def _primitive_rcut(alpha: float, amp: float, l: int, tol: float = 1e-7) -> float:
    """按解析尾界 B_p · r^l · exp(-alpha r^2) <= tol 估计原函数安全截断半径（Bohr）。"""
    if alpha <= 0.0 or not math.isfinite(alpha) or amp <= 0.0 or not math.isfinite(amp):
        return 0.0
    if l <= 0:
        if amp < tol * 0.1:
            return 0.0
        cutoff = max(8.0, min(30.0, math.log(amp / tol + 1.0) + 4.0))
        return math.sqrt(cutoff / alpha)
    # r^l * exp(-alpha r^2) 在 r_peak = sqrt(l / (2 alpha)) 处取极大值
    r_peak = math.sqrt(l / (2.0 * alpha))
    peak_val = amp * (r_peak ** l) * math.exp(-0.5 * l)
    if peak_val < tol * 0.1:
        return 0.0
    t = 0.5 * l + max(6.0, min(28.0, math.log(peak_val / tol + 1.0) + 4.0))
    r = math.sqrt(t / alpha)
    # 2 步不动点修正覆盖 r^l 因子
    target = math.log(amp / tol + 1.0)
    for _ in range(2):
        rhs = max(0.5 * l + 4.0, target + l * math.log(max(r, 1.0)))
        r = math.sqrt(min(36.0, rhs) / alpha)
    return r


def _build_1d_powers(arr: np.ndarray, max_l: int) -> list[np.ndarray]:
    """预计算一维坐标幂次 [1, x, x^2, x^3]（按需到 max_l），消除循环内重复幂运算。"""
    pows: list[np.ndarray] = [np.ones_like(arr)]
    if max_l >= 1:
        pows.append(arr)
    if max_l >= 2:
        pows.append(arr * arr)
    if max_l >= 3:
        pows.append(pows[2] * arr)
    if max_l >= 4:
        pows.append(pows[2] * pows[2])
    return pows


def _eval_comp_poly(terms: list[tuple[int, int, int, float]],
                    px: list[np.ndarray], py: list[np.ndarray], pz: list[np.ndarray],
                    dtype) -> np.ndarray:
    poly = None
    for (a, b, c, k) in terms:
        term = dtype(k)
        if a:
            term = term * px[a]
        if b:
            term = term * py[b]
        if c:
            term = term * pz[c]
        poly = term if poly is None else (poly + term)
    return poly


def _eval_comp_poly_and_grad(
    terms: list[tuple[int, int, int, float]],
    px: list[np.ndarray],
    py: list[np.ndarray],
    pz: list[np.ndarray],
    dtype,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """同时求值实球谐直角坐标多项式 A(x,y,z) 及其对 (x,y,z) 的精确一阶偏导数。"""
    n = len(px[0])
    poly = np.zeros(n, dtype=dtype)
    gx = np.zeros(n, dtype=dtype)
    gy = np.zeros(n, dtype=dtype)
    gz = np.zeros(n, dtype=dtype)
    for (a, b, c, k) in terms:
        kf = dtype(k)
        xa = px[a]
        yb = py[b]
        zc = pz[c]
        poly += kf * xa * yb * zc
        if a > 0:
            gx += dtype(a * k) * px[a - 1] * yb * zc
        if b > 0:
            gy += dtype(b * k) * xa * py[b - 1] * zc
        if c > 0:
            gz += dtype(c * k) * xa * yb * pz[c - 1]
    return poly, gx, gy, gz


class MOEvaluator:
    """把一个 Molden 的基组预先摊平，之后可以快速算任意轨道在网格/点集上的值。"""

    def __init__(self, molden: Molden):
        self.molden = molden
        self.nbf = molden.nbf
        self._coords = evaluation_coords(molden) / BOHR_TO_ANG
        self._basis = None
        self._prepared_entries = None

    @property
    def _entries(self):
        if self._prepared_entries is None:
            basis = inspect_basis(self.molden, self._coords).require()
            entries, offset = [], 0
            for sh, powers, matrix in basis.shells:
                entries.append((sh, _terms(powers, matrix), offset, 1.))
                offset += len(matrix)
            if offset != self.nbf:
                raise MoldenError("Invalid AO count")
            self._basis = basis
            self._prepared_entries = entries
        return self._prepared_entries

    def _prepare_shell_tasks(self, coef_mat: np.ndarray, grid: Grid, tol: float = 1e-7):
        """为 1 条或多条轨道预筛有效壳层与原函数包围盒（coef_mat: shape (nbf, n_mo)）。"""
        origin_f = (grid.origin / BOHR_TO_ANG).astype(np.float64)
        step_b = grid.step / BOHR_TO_ANG
        nx, ny, nz = grid.shape
        tasks = []
        knots = ([grid.axis(i) / BOHR_TO_ANG for i in range(3)]
                 if isinstance(grid, PreviewGrid) else None)

        for shell, comps, bf0, inv_k in self._entries:
            n_comp = len(comps)
            c_block = coef_mat[bf0:bf0 + n_comp]  # (n_comp, n_mo)
            comp_max = np.max(np.abs(c_block), axis=1)
            cmax = float(np.max(comp_max))
            if cmax < 1e-9:
                continue
            center = self._coords[shell.atom]
            # 绑定角向多项式系数和上界，防止强归一化原函数被错筛
            ang_bound = 0.0
            for ci, terms in enumerate(comps):
                cm = float(comp_max[ci])
                if cm > 0.0:
                    ang_bound += cm * sum(abs(k) for (_, _, _, k) in terms)
            if ang_bound <= 0.0:
                continue

            prims = []
            max_rcut = 0.0
            for alpha, d in zip(shell.exponents, shell.coeffs):
                a_f = float(alpha)
                d_f = float(d)
                if d_f == 0.0 or a_f <= 0.0:
                    continue
                c_l = d_f * inv_k
                rcut = _primitive_rcut(a_f, abs(c_l) * ang_bound, shell.l, tol=tol)
                if rcut <= 0.0:
                    continue
                if rcut > max_rcut:
                    max_rcut = rcut
                if knots is not None:
                    (px0, px1), (py0, py1), (pz0, pz1) = [
                        (max(0, int(axis.searchsorted(x - rcut)) - 1),
                         min(len(axis), int(axis.searchsorted(x + rcut)) + 1))
                        for axis, x in zip(knots, center)]
                else:
                    py0 = max(0, int(math.floor((center[1] - rcut - origin_f[1]) / step_b)))
                    py1 = min(ny, int(math.ceil((center[1] + rcut - origin_f[1]) / step_b)) + 1)
                    pz0 = max(0, int(math.floor((center[2] - rcut - origin_f[2]) / step_b)))
                    pz1 = min(nz, int(math.ceil((center[2] + rcut - origin_f[2]) / step_b)) + 1)
                    px0 = max(0, int(math.floor((center[0] - rcut - origin_f[0]) / step_b)))
                    px1 = min(nx, int(math.ceil((center[0] + rcut - origin_f[0]) / step_b)) + 1)
                if px0 < px1 and py0 < py1 and pz0 < pz1:
                    prims.append((np.float32(a_f), np.float32(c_l), px0, px1, py0, py1, pz0, pz1))

            if not prims:
                continue
            gx0 = min(p[2] for p in prims)
            gx1 = max(p[3] for p in prims)
            gy0 = min(p[4] for p in prims)
            gy1 = max(p[5] for p in prims)
            gz0 = min(p[6] for p in prims)
            gz1 = max(p[7] for p in prims)
            active_comps = [
                (ci, comps[ci], c_block[ci].astype(np.float32, copy=False))
                for ci in range(n_comp)
                if comp_max[ci] >= 1e-9
            ]
            if not active_comps:
                continue
            tasks.append((shell.l, center, gx0, gx1, gy0, gy1, gz0, gz1, prims, active_comps))
        return tasks

    def values_on_grid(self, orbital_index: int, grid: Grid, *,
                       n_threads: int | None = None,
                       progress=None) -> np.ndarray:
        """返回 shape=grid.shape 的轨道值（原子单位，Bohr^-3/2）。

        性能设计：
        - 按壳层先累加全部原函数径向收缩场 R(x,y,z)，再与 MO 加权角向多项式 A(x,y,z) 相乘一次，
          避免在原函数内层循环重复构建角向多项式（2–3× 核提速）；
        - 中心坐标在 float64 下做差后再转 float32，兼顾大坐标精度与低带宽；
        - 沿 X 轴互不相交切片多线程并行，零每线程整网拷贝。
        """
        import os
        from concurrent.futures import ThreadPoolExecutor

        orb = self.molden.orbitals[orbital_index]
        coef = np.asarray(orb.coeffs, dtype=np.float64).reshape(-1, 1)
        axes_f64 = [grid.axis(i) / BOHR_TO_ANG for i in range(3)]
        nx, ny, nz = grid.shape

        shell_tasks = self._prepare_shell_tasks(coef, grid)
        if not shell_tasks:
            if progress:
                progress(100, "轨道求值完成")
            return np.zeros(grid.shape, dtype=np.float32)

        from .gpu import evaluate
        device_grid = evaluate(axes_f64, shell_tasks, grid.shape, 1)
        if device_grid is not None:
            if progress:
                progress(100, "分子轨道格点计算完成")
            return device_grid[0]

        # 优先走原生 C++20 可分离 GTO 网格求值引擎（提速 10–25×，支持大分子秒级切换）
        try:
            from vendor.orcaview.iso_native import eval_mo_grid_native
            native_vals = eval_mo_grid_native(
                axes_f64, shell_tasks, grid.shape,
                n_threads=int(n_threads or 0),
            )
            checkpoint()
            if native_vals is not None:
                if progress:
                    progress(100, "分子轨道格点计算完成")
                return native_vals
        except Exception:  # noqa: BLE001
            pass

        checkpoint()
        values = np.zeros(grid.shape, dtype=np.float32)

        check = capture_checkpoint()

        def _eval_slab(slab: tuple[int, int]) -> None:
            sx0, sx1 = slab
            out_view = values[sx0:sx1]
            for l_val, center, gx0, gx1, gy0, gy1, gz0, gz1, prims, active_comps in shell_tasks:
                check()
                if gx1 <= sx0 or gx0 >= sx1:
                    continue
                ix0 = max(sx0, gx0)
                ix1 = min(sx1, gx1)
                if ix0 >= ix1:
                    continue

                # 在 float64 中减去核坐标再转 float32，保留小间距精度
                dx = (axes_f64[0][ix0:ix1] - center[0]).astype(np.float32)
                dy = (axes_f64[1][gy0:gy1] - center[1]).astype(np.float32)
                dz = (axes_f64[2][gz0:gz1] - center[2]).astype(np.float32)
                dx2 = dx * dx
                dy2 = dy * dy
                dz2 = dz * dz

                # 1. 先按壳层合并全部原函数径向指数收缩场 R（每原函数仅触及自身更紧子盒）
                radial = np.zeros((ix1 - ix0, gy1 - gy0, gz1 - gz0), dtype=np.float32)
                for alpha_f, c_l_f, px0, px1, py0, py1, pz0, pz1 in prims:
                    lx0 = max(ix0, px0)
                    lx1 = min(ix1, px1)
                    if lx0 >= lx1:
                        continue
                    rx0, rx1 = lx0 - ix0, lx1 - ix0
                    ry0, ry1 = py0 - gy0, py1 - gy0
                    rz0, rz1 = pz0 - gz0, pz1 - gz0
                    ex = np.exp(-alpha_f * dx2[rx0:rx1])[:, None, None]
                    ey = np.exp(-alpha_f * dy2[ry0:ry1])[None, :, None]
                    ez = np.exp(-alpha_f * dz2[rz0:rz1])[None, None, :]
                    radial[rx0:rx1, ry0:ry1, rz0:rz1] += (c_l_f * (ex * ey)) * ez

                # 2. 对整壳层仅构建一次 MO 加权角向多项式，再乘 radial 累加
                if l_val == 0:
                    cc0 = float(active_comps[0][2][0])
                    k0 = active_comps[0][1][0][3]
                    out_view[ix0 - sx0:ix1 - sx0, gy0:gy1, gz0:gz1] += np.float32(cc0 * k0) * radial
                else:
                    px = _build_1d_powers(dx[:, None, None], l_val)
                    py = _build_1d_powers(dy[None, :, None], l_val)
                    pz = _build_1d_powers(dz[None, None, :], l_val)
                    ang_sum = None
                    for _ci, terms, c_row in active_comps:
                        cc = np.float32(c_row[0])
                        poly = _eval_comp_poly(terms, px, py, pz, np.float32)
                        contrib = cc * poly
                        ang_sum = contrib if ang_sum is None else (ang_sum + contrib)
                    if ang_sum is not None:
                        out_view[ix0 - sx0:ix1 - sx0, gy0:gy1, gz0:gz1] += radial * ang_sum

        max_w = min(8, os.cpu_count() or 4)
        workers = n_threads if (n_threads is not None and n_threads >= 1) else max_w
        workers = max(1, min(workers, max_w, nx))
        if workers == 1 or grid.size < 40_000:
            if progress:
                progress(30, "正在计算分子轨道格点…")
            _eval_slab((0, nx))
            if progress:
                progress(100, "分子轨道格点计算完成")
            return values

        n_slabs = min(nx, workers * 2)
        edges = [int(round(i * nx / n_slabs)) for i in range(n_slabs + 1)]
        slabs = [(edges[i], edges[i + 1]) for i in range(n_slabs) if edges[i] < edges[i + 1]]
        if progress:
            progress(15, f"正在计算分子轨道格点（{workers} 线程）…")
        with ThreadPoolExecutor(max_workers=workers) as pool:
            done_cnt = 0
            for _ in pool.map(_eval_slab, slabs):
                done_cnt += 1
                if progress:
                    progress(15 + int(80 * done_cnt / len(slabs)),
                             f"分子轨道格点计算进度：{done_cnt}/{len(slabs)}")
        if progress:
            progress(100, "分子轨道格点计算完成")
        return values

    def values_on_grid_batch(self, orbital_indices: list[int], grid: Grid, *,
                             n_threads: int | None = None) -> dict[int, np.ndarray]:
        """批量同时求值多条轨道：共享一次 AO 径向/角向构建 + BLAS SGEMM 矩阵乘（前线预取提速 4–8×）。"""
        import os
        from concurrent.futures import ThreadPoolExecutor

        idxs = [int(i) for i in orbital_indices]
        if not idxs:
            return {}
        if len(idxs) == 1:
            return {idxs[0]: self.values_on_grid(idxs[0], grid, n_threads=n_threads)}

        n_mo = len(idxs)
        coef_mat = np.column_stack([
            np.asarray(self.molden.orbitals[i].coeffs, dtype=np.float64) for i in idxs
        ])  # (nbf, n_mo)
        axes_f64 = [grid.axis(i) / BOHR_TO_ANG for i in range(3)]
        nx, ny, nz = grid.shape

        shell_tasks = self._prepare_shell_tasks(coef_mat, grid)
        if not shell_tasks:
            return {idx: np.zeros(grid.shape, dtype=np.float32) for idx in idxs}

        from .gpu import evaluate
        device_grid = evaluate(axes_f64, shell_tasks, grid.shape, n_mo)
        if device_grid is not None:
            return {idx: device_grid[m] for m, idx in enumerate(idxs)}

        # 优先走原生 C++20 单遍多轨道 GTO 引擎（每个 16×16 瓦片仅计算 1 次高斯径向收缩并同时累加 n_mo 条轨道）
        try:
            from vendor.orcaview.iso_native import eval_mo_grid_batch_native, available as _iso_native_ok
            native_batch = eval_mo_grid_batch_native(
                axes_f64, shell_tasks, grid.shape, n_mo,
                n_threads=int(n_threads or 0),
            )
            if native_batch is not None:
                return {idx: native_batch[m] for m, idx in enumerate(idxs)}
            if _iso_native_ok():
                return {idx: self.values_on_grid(idx, grid, n_threads=n_threads) for idx in idxs}
        except Exception:  # noqa: BLE001
            pass

        checkpoint()
        out_batch = np.zeros((n_mo, nx, ny, nz), dtype=np.float32)

        check = capture_checkpoint()

        def _eval_slab_batch(slab: tuple[int, int]) -> None:
            sx0, sx1 = slab
            out_view = out_batch[:, sx0:sx1, :, :]
            for l_val, center, gx0, gx1, gy0, gy1, gz0, gz1, prims, active_comps in shell_tasks:
                check()
                if gx1 <= sx0 or gx0 >= sx1:
                    continue
                ix0 = max(sx0, gx0)
                ix1 = min(sx1, gx1)
                if ix0 >= ix1:
                    continue

                dx = (axes_f64[0][ix0:ix1] - center[0]).astype(np.float32)
                dy = (axes_f64[1][gy0:gy1] - center[1]).astype(np.float32)
                dz = (axes_f64[2][gz0:gz1] - center[2]).astype(np.float32)
                dx2, dy2, dz2 = dx * dx, dy * dy, dz * dz

                shape_loc = (ix1 - ix0, gy1 - gy0, gz1 - gz0)
                radial = np.zeros(shape_loc, dtype=np.float32)
                for alpha_f, c_l_f, px0, px1, py0, py1, pz0, pz1 in prims:
                    lx0 = max(ix0, px0)
                    lx1 = min(ix1, px1)
                    if lx0 >= lx1:
                        continue
                    rx0, rx1 = lx0 - ix0, lx1 - ix0
                    ry0, ry1 = py0 - gy0, py1 - gy0
                    rz0, rz1 = pz0 - gz0, pz1 - gz0
                    ex = np.exp(-alpha_f * dx2[rx0:rx1])[:, None, None]
                    ey = np.exp(-alpha_f * dy2[ry0:ry1])[None, :, None]
                    ez = np.exp(-alpha_f * dz2[rz0:rz1])[None, None, :]
                    radial[rx0:rx1, ry0:ry1, rz0:rz1] += (c_l_f * (ex * ey)) * ez

                if l_val == 0:
                    k0 = np.float32(active_comps[0][1][0][3])
                    c_vec = active_comps[0][2] * k0  # (n_mo,)
                    out_view[:, ix0 - sx0:ix1 - sx0, gy0:gy1, gz0:gz1] += c_vec[:, None, None, None] * radial[None, :, :, :]
                else:
                    px = _build_1d_powers(dx[:, None, None], l_val)
                    py = _build_1d_powers(dy[None, :, None], l_val)
                    pz = _build_1d_powers(dz[None, None, :], l_val)
                    n_c = len(active_comps)
                    ao_flat = np.empty((n_c, radial.size), dtype=np.float32)
                    c_sub = np.empty((n_mo, n_c), dtype=np.float32)
                    for k_i, (_ci, terms, c_row) in enumerate(active_comps):
                        poly = _eval_comp_poly(terms, px, py, pz, np.float32)
                        ao_flat[k_i] = (poly * radial).ravel()
                        c_sub[:, k_i] = c_row
                    # SGEMM: (n_mo, n_c) @ (n_c, n_pts) -> (n_mo, n_pts)
                    res = (c_sub @ ao_flat).reshape((n_mo,) + shape_loc)
                    out_view[:, ix0 - sx0:ix1 - sx0, gy0:gy1, gz0:gz1] += res

        max_w = min(8, os.cpu_count() or 4)
        workers = n_threads if (n_threads is not None and n_threads >= 1) else max_w
        workers = max(1, min(workers, max_w, nx))
        if workers == 1 or grid.size < 40_000:
            _eval_slab_batch((0, nx))
        else:
            n_slabs = min(nx, workers * 2)
            edges = [int(round(i * nx / n_slabs)) for i in range(n_slabs + 1)]
            slabs = [(edges[i], edges[i + 1]) for i in range(n_slabs) if edges[i] < edges[i + 1]]
            with ThreadPoolExecutor(max_workers=workers) as pool:
                list(pool.map(_eval_slab_batch, slabs))

        return {idx: out_batch[m] for m, idx in enumerate(idxs)}

    # ------------------------------------------------------------ 任意点求值

    def values_at_points(self, orbital_index: int, points: np.ndarray) -> np.ndarray:
        """points (N,3) Å → 轨道值 (N,)（原子单位；按 8,192 点分块低内存 + 壳层径向先收缩）。"""
        pts = np.asarray(points, dtype=np.float64).reshape(-1, 3) / BOHR_TO_ANG
        n_pts = len(pts)
        if n_pts == 0:
            return np.zeros(0, dtype=np.float64)
        orb = self.molden.orbitals[orbital_index]
        coef = orb.coeffs
        out = np.zeros(n_pts, dtype=np.float64)
        tile = 8192

        active = []
        for shell, comps, bf0, inv_k in self._entries:
            cvec = coef[bf0:bf0 + len(comps)]
            if not np.any(cvec):
                continue
            prims = [(float(a), float(d) * inv_k) for a, d in zip(shell.exponents, shell.coeffs) if d != 0.0 and a > 0.0]
            if not prims:
                continue
            comp_list = [(float(cvec[ci]), terms) for ci, terms in enumerate(comps) if cvec[ci] != 0.0]
            active.append((shell.l, self._coords[shell.atom], prims, comp_list))

        for s0 in range(0, n_pts, tile):
            checkpoint()
            s1 = min(n_pts, s0 + tile)
            p_tile = pts[s0:s1]
            acc = np.zeros(s1 - s0, dtype=np.float64)
            for l_val, center, prims, comp_list in active:
                dx = p_tile[:, 0] - center[0]
                dy = p_tile[:, 1] - center[1]
                dz = p_tile[:, 2] - center[2]
                r2 = dx * dx + dy * dy + dz * dz
                radial = np.zeros(s1 - s0, dtype=np.float64)
                for alpha, c_l in prims:
                    radial += c_l * np.exp(-alpha * r2)
                if l_val == 0:
                    cc0, terms0 = comp_list[0]
                    acc += (cc0 * terms0[0][3]) * radial
                else:
                    px = _build_1d_powers(dx, l_val)
                    py = _build_1d_powers(dy, l_val)
                    pz = _build_1d_powers(dz, l_val)
                    ang_sum = np.zeros(s1 - s0, dtype=np.float64)
                    for cc, terms in comp_list:
                        ang_sum += cc * _eval_comp_poly(terms, px, py, pz, np.float64)
                    acc += radial * ang_sum
            out[s0:s1] = acc
        return out

    def gradients_at_points(self, orbital_index: int, points: np.ndarray) -> np.ndarray:
        """points (N,3) Å → 精确解析波函数梯度 ∇_Å ψ(r) (N,3)（单位：a.u. / Å，< 2 ms 数学级光滑法线）。"""
        pts = np.asarray(points, dtype=np.float64).reshape(-1, 3) / BOHR_TO_ANG
        n_pts = len(pts)
        if n_pts == 0:
            return np.zeros((0, 3), dtype=np.float64)
        orb = self.molden.orbitals[orbital_index]
        coef = orb.coeffs
        out = np.zeros((n_pts, 3), dtype=np.float64)
        tile = 4096

        active = []
        for shell, comps, bf0, inv_k in self._entries:
            cvec = coef[bf0:bf0 + len(comps)]
            if not np.any(cvec):
                continue
            ang_bound = 0.0
            comp_list = []
            for ci, terms in enumerate(comps):
                cc = float(cvec[ci])
                if abs(cc) >= 1e-11:
                    comp_list.append((cc, terms))
                    ang_bound += abs(cc) * sum(abs(k) for (_, _, _, k) in terms)
            if not comp_list or ang_bound <= 0.0:
                continue
            prims = []
            max_rcut = 0.0
            for a, d in zip(shell.exponents, shell.coeffs):
                a_f = float(a)
                d_f = float(d)
                if d_f == 0.0 or a_f <= 0.0:
                    continue
                c_l = d_f * inv_k
                rc = _primitive_rcut(a_f, abs(c_l) * ang_bound * max(1.0, 2.0 * a_f), shell.l + 1, tol=1e-8)
                if rc <= 0.0:
                    continue
                if rc > max_rcut:
                    max_rcut = rc
                prims.append((a_f, c_l))
            if not prims:
                continue
            active.append((shell.l, self._coords[shell.atom], max_rcut * max_rcut, prims, comp_list))

        if not active:
            return np.zeros((n_pts, 3), dtype=np.float64)

        try:
            from vendor.orcaview.iso_native import eval_mo_grad_points_native
            native_grad = eval_mo_grad_points_native(pts, active)
            if native_grad is not None:
                return native_grad / BOHR_TO_ANG
        except Exception:  # noqa: BLE001
            pass

        for s0 in range(0, n_pts, tile):
            checkpoint()
            s1 = min(n_pts, s0 + tile)
            p_tile = pts[s0:s1]
            m_tile = s1 - s0
            gx_acc = np.zeros(m_tile, dtype=np.float64)
            gy_acc = np.zeros(m_tile, dtype=np.float64)
            gz_acc = np.zeros(m_tile, dtype=np.float64)
            for l_val, center, rcut2, prims, comp_list in active:
                dx_all = p_tile[:, 0] - center[0]
                dy_all = p_tile[:, 1] - center[1]
                dz_all = p_tile[:, 2] - center[2]
                r2_all = dx_all * dx_all + dy_all * dy_all + dz_all * dz_all
                if rcut2 > 0.0:
                    mask = r2_all <= rcut2
                    if not np.any(mask):
                        continue
                    use_sub = not bool(np.all(mask))
                else:
                    mask = None
                    use_sub = False

                if use_sub:
                    idx_sub = np.flatnonzero(mask)
                    dx = dx_all[idx_sub]
                    dy = dy_all[idx_sub]
                    dz = dz_all[idx_sub]
                    r2 = r2_all[idx_sub]
                else:
                    idx_sub = None
                    dx, dy, dz, r2 = dx_all, dy_all, dz_all, r2_all

                k_len = len(r2)
                radial = np.zeros(k_len, dtype=np.float64)
                radial_dr2 = np.zeros(k_len, dtype=np.float64)
                for alpha, c_l in prims:
                    ev = c_l * np.exp(-alpha * r2)
                    radial += ev
                    radial_dr2 -= alpha * ev

                if l_val == 0:
                    cc0, terms0 = comp_list[0]
                    scale = (2.0 * cc0 * terms0[0][3]) * radial_dr2
                    sx = scale * dx
                    sy = scale * dy
                    sz = scale * dz
                else:
                    px = _build_1d_powers(dx, l_val)
                    py = _build_1d_powers(dy, l_val)
                    pz = _build_1d_powers(dz, l_val)
                    ang_val = np.zeros(k_len, dtype=np.float64)
                    ang_gx = np.zeros(k_len, dtype=np.float64)
                    ang_gy = np.zeros(k_len, dtype=np.float64)
                    ang_gz = np.zeros(k_len, dtype=np.float64)
                    for cc, terms in comp_list:
                        pv, pgx, pgy, pgz = _eval_comp_poly_and_grad(terms, px, py, pz, np.float64)
                        ang_val += cc * pv
                        ang_gx += cc * pgx
                        ang_gy += cc * pgy
                        ang_gz += cc * pgz
                    two_dr = 2.0 * radial_dr2 * ang_val
                    sx = radial * ang_gx + two_dr * dx
                    sy = radial * ang_gy + two_dr * dy
                    sz = radial * ang_gz + two_dr * dz

                if idx_sub is not None:
                    gx_acc[idx_sub] += sx
                    gy_acc[idx_sub] += sy
                    gz_acc[idx_sub] += sz
                else:
                    gx_acc += sx
                    gy_acc += sy
                    gz_acc += sz

            out[s0:s1, 0] = gx_acc
            out[s0:s1, 1] = gy_acc
            out[s0:s1, 2] = gz_acc
        return out / BOHR_TO_ANG

    # ------------------------------------------------------------ 归一化自检

    def grid_integral(self, orbital_index: int, grid: Grid) -> float:
        """原子单位下的网格积分 ∫|ψ|²dV（float64 累加，粗检基组归一化）。"""
        if isinstance(grid, PreviewGrid):
            raise ValueError("Preview grids cannot be used for integration")
        vals = self.values_on_grid(orbital_index, grid)
        step_b = grid.step / BOHR_TO_ANG
        v64 = vals.astype(np.float64, copy=False)
        return float(np.sum(v64 * v64)) * (step_b ** 3)
