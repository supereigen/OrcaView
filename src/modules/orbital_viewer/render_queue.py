"""Shared latest-request controller for both orbital views."""
from __future__ import annotations

import numpy as np

from core.i18n import tr
from core.tasks import run_in_background
from .basis import MOEvaluator, make_grid
from .cache import frontier_prefetch_targets
from .molden import Molden
from .surface import Surface, apply_analytical_normals, extract_both


def _normals_match(surfs, idx, analytic):
    return all(s.is_empty or ((getattr(s, "_analytic_orb_idx", None) == idx) == analytic)
               for s in surfs)


def _prepare_surfaces_background(
    surfs: list[Surface],
    eval_snap: MOEvaluator | None,
    orb_idx: int,
    molden_snap: Molden | None,
    *,
    analytic: bool = True,
    fast_preview: bool = False,
) -> list[Surface]:
    """在后台线程一步到位完成解析 GTO 顶点法线 ∇ψ 与 Tachyon 轨道 AO 遮挡预计算（Qt 主线程 0 计算）。"""
    non_empty = [s for s in (surfs or ()) if not s.is_empty]
    if not non_empty:
        return surfs
    for s in non_empty:
        try:
            setattr(s, "_fast_preview", bool(fast_preview))
        except Exception:  # noqa: BLE001
            pass
    if fast_preview:
        return surfs

    if eval_snap is not None and orb_idx >= 0:
        apply_analytical_normals(non_empty, eval_snap, orb_idx, enabled=analytic)

    if molden_snap is not None and len(molden_snap.coords) > 0:
        try:
            from core.elements import lookup
            from vendor.orcaview.lighting import compute_orbital_ao
            coords = molden_snap.coords
            atom_r = np.array([float(lookup(sym)["rcov"]) * 0.48 for sym in molden_snap.symbols], dtype=np.float32)
            raw_ao = compute_orbital_ao(non_empty, coords, atom_r, strength=0.75)
            for s, a in zip(non_empty, raw_ao):
                occ = np.clip((1.0 - a) / np.float32(0.75), 0.0, 1.0).astype(np.float32)
                setattr(s, "_occ_cache", occ)
                setattr(s, "_occ_cache_n", len(coords))
        except Exception:  # noqa: BLE001
            pass
    return surfs


def _prefetch_frontier_worker(
    owner,
    gen: int,
    targets: list[int],
    grid_snap,
    iso_snap: float,
    eval_snap: MOEvaluator,
) -> None:
    """后台预计算前线轨道：命中缓存立即跳过，未命中轨道按批调用 values_on_grid_batch 单遍多轨道求值。"""
    import os
    import time as _t

    total = len(targets)
    bg_threads = max(1, min(4, (os.cpu_count() or 4) // 2))
    molden_snap = getattr(owner, "molden", None)
    analytic_snap = bool(getattr(owner, "_analytic_normals", True))
    done = 0
    to_compute: list[int] = []

    for orb_idx in targets:
        if owner._closed or gen != owner._prefetch_gen:
            return
        if owner._get_surf_cache(orb_idx, iso_snap) is not None:
            done += 1
            owner._prog_bridge.prefetched.emit(orb_idx, done, total)
            continue
        disk_surfs = owner._disk_cache.get_surfaces(orb_idx, grid_snap, iso_snap)
        if disk_surfs is not None and _normals_match(disk_surfs, orb_idx, analytic_snap):
            if owner._closed or gen != owner._prefetch_gen:
                return
            owner._put_surf_cache(orb_idx, iso_snap, disk_surfs, generation=gen)
            done += 1
            owner._prog_bridge.prefetched.emit(orb_idx, done, total)
            continue
        vals = owner._get_ram_cache(orb_idx)
        if vals is None:
            vals = owner._disk_cache.get(orb_idx, grid_snap)
        if vals is not None:
            surfs = extract_both(vals, grid_snap, iso_snap)
            del vals
            if owner._closed or gen != owner._prefetch_gen:
                return
            _prepare_surfaces_background(
                surfs, eval_snap, orb_idx, molden_snap, analytic=analytic_snap,
            )
            if owner._closed or gen != owner._prefetch_gen:
                return
            owner._disk_cache.put_surfaces(orb_idx, grid_snap, iso_snap, surfs)
            owner._put_surf_cache(orb_idx, iso_snap, surfs, generation=gen)
            done += 1
            owner._prog_bridge.prefetched.emit(orb_idx, done, total)
            continue
        to_compute.append(orb_idx)

    if not to_compute:
        return

    # 限制每批体数据内存 ≤128 MB，默认每批 4 条轨道共用一次 C++20 单遍径向收缩
    grid_bytes = max(1, int(grid_snap.size) * 4)
    batch_size = max(1, min(4, (128 * 1024 * 1024) // grid_bytes))

    for start in range(0, len(to_compute), batch_size):
        if owner._closed or gen != owner._prefetch_gen:
            return
        chunk = to_compute[start:start + batch_size]
        if len(chunk) == 1:
            orb_idx = chunk[0]
            batch_map = {orb_idx: eval_snap.values_on_grid(orb_idx, grid_snap, n_threads=bg_threads)}
        else:
            batch_map = eval_snap.values_on_grid_batch(chunk, grid_snap, n_threads=bg_threads)
        if owner._closed or gen != owner._prefetch_gen:
            return
        for orb_idx in chunk:
            if owner._closed or gen != owner._prefetch_gen:
                return
            vals = batch_map.pop(orb_idx, None)
            if vals is None:
                continue
            surfs = extract_both(vals, grid_snap, iso_snap)
            _prepare_surfaces_background(
                surfs, eval_snap, orb_idx, molden_snap, analytic=analytic_snap,
            )
            if owner._closed or gen != owner._prefetch_gen:
                del vals
                return
            owner._disk_cache.put_surfaces(orb_idx, grid_snap, iso_snap, surfs)
            owner._disk_cache.put(orb_idx, grid_snap, vals)
            del vals
            owner._put_surf_cache(orb_idx, iso_snap, surfs, generation=gen)
            done += 1
            owner._prog_bridge.prefetched.emit(orb_idx, done, total)
        _t.sleep(0.01)



class OrbitalRenderQueue:
    """One worker and one replaceable request per view. Only the GUI commits results."""

    _render_busy = False
    _pending_render = None
    _displayed_idx = -1
    _preview_epoch = 0
    _surface_limit = 96 * 1024 * 1024

    @staticmethod
    def _iso_key(iso: float) -> int:
        return int(round(float(iso) * 10000.0))

    def _put_ram_cache(self, idx: int, vals: np.ndarray):
        """仅常驻 ≤2 条（且总计 ≤48 MB）原始体数据网格，避免大分子撑爆内存。"""
        with self._cache_lock:
            self._cache[idx] = vals
            self._cache.move_to_end(idx)
            max_bytes = 48 * 1024 * 1024
            while len(self._cache) > 2 or (
                sum(a.nbytes for a in self._cache.values()) > max_bytes
            ):
                self._cache.popitem(last=False)

    def _put_surf_cache(self, idx: int, iso: float, surfs: list[Surface], *, generation=None) -> None:
        key = (idx, self._iso_key(iso))
        with self._cache_lock:
            if generation is not None and (generation != self._prefetch_gen or self._closed):
                return
            self._surf_cache[key] = surfs
            self._surf_cache.move_to_end(key)
            def mesh_bytes(meshes):
                return sum(value.nbytes for mesh in meshes for value in vars(mesh).values()
                           if isinstance(value, np.ndarray))

            used = sum(mesh_bytes(entry) for entry in self._surf_cache.values())
            while len(self._surf_cache) > 16 or used > self._surface_limit:
                _, evicted = self._surf_cache.popitem(last=False)
                used -= mesh_bytes(evicted)

    def _get_surf_cache(self, idx: int, iso: float) -> list[Surface] | None:
        key = (idx, self._iso_key(iso))
        with self._cache_lock:
            surfs = self._surf_cache.get(key)
            if surfs is not None:
                self._surf_cache.move_to_end(key)
            return surfs

    def _get_ram_cache(self, idx: int, *, touch: bool = False) -> np.ndarray | None:
        with self._cache_lock:
            vals = self._cache.get(idx)
            if touch and vals is not None:
                self._cache.move_to_end(idx)
            return vals

    def _start_frontier_prefetch(self):
        """初次打开仅预计算 HOMO-3 至 LUMO+3 共 8 条前线轨道，其余轨道点击时按需渲染。"""
        if self._closed or self.molden is None or self.evaluator is None:
            return
        targets = frontier_prefetch_targets(self.molden, below=3, above=3, max_count=8)
        if self._render_busy and self._current in targets:
            targets.remove(self._current)
        if not targets:
            return
        self._prefetch_gen += 1
        gen = self._prefetch_gen
        grid_snap = self.grid
        iso_snap = self._iso
        eval_snap = self.evaluator
        run_in_background(
            lambda: _prefetch_frontier_worker(self, gen, targets, grid_snap, iso_snap, eval_snap)
        )

    def _invalidate_render(self, *, preview=False):
        if not preview:
            self._preview_epoch += 1
        self._eval_seq += 1
        self._pending_render = None
        self._values = None
        self._iso_timer.stop()

    def _progress_for_request(self, seq, pct, stage):
        if not self._closed and seq == self._eval_seq and self._render_busy:
            self._on_progress(pct, stage)

    def _end_progress(self):
        if hasattr(self, "progressFinished"):
            self.progressFinished.emit()
        elif getattr(self, "_progress_overlay", None) is not None:
            self._progress_overlay.hide_progress()

    def _show_orbital(self, idx):
        if self._closed or idx != self._current:
            return
        if self._displayed_idx >= 0 and self._displayed_idx != idx:
            self._displayed_idx = -1
            self._present_surfaces([], False)
        self._refresh_surface()

    def _refresh_surface(self, *, interactive=False):
        if self._closed or self._current < 0 or not getattr(self, "_orbitals_shown", True):
            return
        # Invalidate even on an immediate RAM hit. A -> B(cached) -> A must not
        # resurrect the first request, including its coarse preview and progress.
        self._invalidate_render(preview=interactive)
        idx, iso = self._current, self._iso
        analytic = getattr(self, "_analytic_normals", True)
        cached = self._get_surf_cache(idx, iso)
        if cached is not None and _normals_match(cached, idx, analytic):
            self._preview_epoch += 1
            self._values = self._get_ram_cache(idx, touch=True)
            self._displayed_idx = idx
            self._present_surfaces(cached, False)
            self._end_progress()
            self.lbl_status.hide()
            return
        self._pending_render = (self._eval_seq, idx, self.grid, iso, analytic, interactive)
        if not interactive:
            self.lbl_status.setText(tr("正在计算轨道 {n}…", n=idx + 1))
            self.lbl_status.show()
        if not self._render_busy:
            self._start_render()

    def _start_render(self):
        seq, idx, grid, iso, analytic, preview = self._pending_render
        self._pending_render = None
        self._render_busy = True
        evaluator, molecule, disk = self.evaluator, self.molden, self._disk_cache
        bridge = self._prog_bridge
        ram = self._get_ram_cache(idx, touch=True)

        epoch = self._preview_epoch

        def current():
            same_request = seq == self._eval_seq and iso == self._iso
            same_drag = preview and epoch == self._preview_epoch
            return (not self._closed and (same_request or same_drag) and idx == self._current
                    and grid is self.grid
                    and getattr(self, "_orbitals_shown", True))

        def progress(pct, stage):
            if current() and not preview:
                bridge.updated.emit(seq, min(92, pct), stage)

        def work():
            if not current():
                return None
            if not preview:
                meshes = disk.get_surfaces(idx, grid, iso)
                if meshes is not None and _normals_match(meshes, idx, analytic):
                    return ram, meshes
            vals = ram if ram is not None else disk.get(idx, grid)
            if not current():
                return None
            if vals is None:
                progress(5, tr("正在计算轨道 {n}…", n=idx + 1))
                if grid.size >= 1_200_000 and not preview:
                    coarse = make_grid(molecule.coords, padding=3.0,
                                       step=max(0.26, grid.step * 2.2), max_points=1_200_000)
                    cv = evaluator.values_on_grid(idx, coarse)
                    if not current():
                        return None
                    surfaces = extract_both(cv, coarse, iso)
                    _prepare_surfaces_background(surfaces, evaluator, idx, molecule, fast_preview=True)
                    if current():
                        bridge.previewReady.emit(seq, idx, surfaces)
                if not current():
                    return None
                vals = evaluator.values_on_grid(idx, grid, progress=progress)
                if not self._closed and grid is self.grid:
                    disk.put_async(idx, grid, vals)
            if not current():
                return vals, None
            meshes = extract_both(vals, grid, iso)
            if not current():
                return vals, None
            _prepare_surfaces_background(meshes, evaluator, idx, molecule,
                                         analytic=analytic, fast_preview=preview)
            if not preview and current():
                disk.put_surfaces_async(idx, grid, iso, meshes)
            return vals, meshes

        def done(result, err):
            self._render_busy = False
            if self._closed:
                return
            if result and result[0] is not None and grid is self.grid:
                self._put_ram_cache(idx, result[0])
            if self._pending_render is not None:
                if preview and current() and result and result[1] is not None:
                    self._displayed_idx = idx
                    self._present_surfaces(result[1], True)
                self._start_render()
                return
            if not current():
                return
            if err or not result:
                self.lbl_status.setText(tr("轨道计算失败：{error}", error=err))
                self.lbl_status.show()
            else:
                self._values, meshes = result
                if not preview:
                    self._put_surf_cache(idx, iso, meshes)
                    self._mark_orbital_cached(idx)
                self._displayed_idx = idx
                self._present_surfaces(meshes, preview)
                self.lbl_status.hide()
            self._end_progress()

        run_in_background(work, on_done=done)
