"""Shared latest-request controller for both orbital views."""
from __future__ import annotations

from core.cancellation import cancellation_scope

import numpy as np

from core import settings
from collections import OrderedDict
from threading import RLock
import weakref
from .cache import volume_budget

_volumes = OrderedDict()
_volume_lock = RLock()


def _trim_volumes(owner,idx):
    with _volume_lock:
        key=(id(owner),idx)
        _volumes[key]=weakref.ref(owner)
        _volumes.move_to_end(key)
        used=0
        limit=volume_budget()
        for ident,ref in reversed(list(_volumes.items())):
            obj=ref()
            if obj is None or getattr(obj,"_closed",False):
                _volumes.pop(ident,None)
                continue
            with obj._cache_lock:
                value=obj._cache.get(ident[1])
                if value is None:
                    _volumes.pop(ident,None)
                    continue
                if used+value.nbytes<=limit:
                    used+=value.nbytes
                else:
                    obj._cache.pop(ident[1],None)
                    if getattr(obj,"_values",None) is value:
                        obj._values=None
                    _volumes.pop(ident,None)

from core.i18n import tr
from .preview_grid import adapt_preview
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
    disk_snap=owner._disk_cache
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
        disk_surfs = disk_snap.get_surfaces(orb_idx, grid_snap, iso_snap)
        if disk_surfs is not None and _normals_match(disk_surfs, orb_idx, analytic_snap):
            if owner._closed or gen != owner._prefetch_gen:
                return
            owner._put_surf_cache(orb_idx, iso_snap, disk_surfs, generation=gen)
            done += 1
            owner._prog_bridge.prefetched.emit(orb_idx, done, total)
            continue
        vals = owner._get_ram_cache(orb_idx)
        if vals is None:
            vals = disk_snap.get(orb_idx, grid_snap)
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
            disk_snap.put_surfaces(orb_idx, grid_snap, iso_snap, surfs)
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
            disk_snap.put_surfaces(orb_idx, grid_snap, iso_snap, surfs)
            disk_snap.put(orb_idx, grid_snap, vals)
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
    def _iso_key(iso: float) -> float:
        return float(iso)

    def _put_ram_cache(self, idx: int, vals: np.ndarray):
        """Two local volumes at most, with eviction across all live documents."""
        with self._cache_lock:
            self._cache[idx] = vals
            self._cache.move_to_end(idx)
            while len(self._cache)>2:
                self._cache.popitem(last=False)
        _trim_volumes(self,idx)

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
        if (self._closed or self.molden is None or self.evaluator is None
                or getattr(self,"_basis_blocked",False) or getattr(self,"_uco_active",False)):
            return
        if self._render_busy or getattr(self,"_inactive_document",False):
            return
        targets = frontier_prefetch_targets(self.molden, below=3, above=3, max_count=8)
        if self._current in targets:
            targets.remove(self._current)
        if self.grid.size*4 > min(volume_budget()//3,64<<20):
            return
        if not targets:
            return
        self._prefetch_gen += 1
        gen = self._prefetch_gen
        grid_snap = self.grid
        iso_snap = self._iso
        eval_snap = self.evaluator
        def prefetch():
            with cancellation_scope(lambda: self._closed or gen != self._prefetch_gen):
                _prefetch_frontier_worker(self, gen, targets, grid_snap, iso_snap, eval_snap)

        run_in_background(prefetch,speculative=True)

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

    def _end_progress(self, *, success=False):
        if hasattr(self, "progressFinished"):
            self.progressFinished.emit(success)
        elif getattr(self, "_progress_overlay", None) is not None:
            if success and self._progress_overlay._task == self._eval_seq:
                self._progress_overlay.finish_progress()
            else:
                self._progress_overlay.hide_progress()

    def _show_orbital(self, idx):
        if self._closed or idx != self._current:
            return
        if self._displayed_idx >= 0 and self._displayed_idx != idx:
            self._displayed_idx = -1
            self._present_surfaces([], False)
        self._refresh_surface()

    def _refresh_surface(self, *, interactive=False):
        if (self._closed or self._current < 0 or getattr(self, "_basis_blocked", False)
                or not getattr(self, "_orbitals_shown", True)):
            return
        request=(self._current,id(self.grid),self._iso,getattr(self,"_analytic_normals",True),interactive,id(self.evaluator))
        if getattr(self,"_inflight_key",None)==request and self._pending_render is None and getattr(self,"_inflight_seq",None)==self._eval_seq:
            return
        if hasattr(self._disk_cache,"valid") and not self._disk_cache.valid():
            self._invalidate_render()
            self._displayed_idx=-1
            self._present_surfaces([],False)
            self._end_progress()
            self.lbl_status.setText(tr("波函数文件已更改，请重新载入。"))
            self.lbl_status.show()
            return
        self._prefetch_gen=getattr(self,"_prefetch_gen",0)+1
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
        self.lbl_status.hide()
        if interactive:
            self._end_progress()
        if not self._render_busy:
            self._start_render()

    def _start_render(self):
        seq, idx, grid, iso, analytic, preview = self._pending_render
        self._pending_render = None
        self._render_busy = True
        self._inflight_seq=seq
        self._inflight_key=(idx,id(grid),iso,analytic,preview,id(self.evaluator))
        if not preview:
            self._prog_bridge.updated.emit(seq, -1, tr("正在准备轨道网格…"))
        evaluator, molecule, disk = self.evaluator, self.molden, self._disk_cache
        bridge = self._prog_bridge
        ram = self._get_ram_cache(idx, touch=True)

        epoch = self._preview_epoch
        adaptive = (grid.size >= 1_200_000 and not preview and ram is None
                    and settings.get("adaptive_preview", False) is True)

        def current():
            same_request = seq == self._eval_seq and iso == self._iso
            same_drag = preview and epoch == self._preview_epoch
            return (not self._closed and (same_request or same_drag) and idx == self._current
                    and grid is self.grid and self.evaluator is evaluator
                    and getattr(self, "_orbitals_shown", True))

        levels = getattr(self, "levels_widget", None)
        name = levels.orbital_tag(idx).split("_")[0] if levels is not None else "MO"

        def progress(pct, stage):
            if current() and not preview:
                bridge.updated.emit(seq, pct, stage)

        def evaluation(pct, _stage):
            progress(18 + int(min(100, max(0, pct)) * .54), tr("正在计算轨道 {n}…", n=name))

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
                progress(5, tr("正在准备轨道 {n}…", n=name))
                if grid.size >= 1_200_000 and not preview:
                    coarse = make_grid(molecule.coords, padding=3.0,
                                       step=max(0.26, grid.step * 2.2), max_points=1_200_000)
                    if adaptive:
                        coarse = adapt_preview(coarse, molecule.coords)
                    cv = evaluator.values_on_grid(idx, coarse)
                    if not current():
                        return None
                    surfaces = extract_both(cv, coarse, iso)
                    _prepare_surfaces_background(surfaces, evaluator, idx, molecule, fast_preview=True)
                    if current():
                        bridge.previewReady.emit(seq, idx, surfaces)
                if not current():
                    return None
                evaluation(0, "")
                vals = evaluator.values_on_grid(idx, grid, progress=evaluation)
                if current() and grid is self.grid:
                    disk.put_async(idx, grid, vals)
            if not current():
                return vals, None
            progress(76, tr("正在提取等值面…"))
            meshes = extract_both(vals, grid, iso)
            if not current():
                return vals, None
            progress(88, tr("正在计算表面法线与光照…"))
            _prepare_surfaces_background(meshes, evaluator, idx, molecule,
                                         analytic=analytic, fast_preview=preview)
            progress(96, tr("正在绘制等值面…"))
            if not preview and current():
                disk.put_surfaces_async(idx, grid, iso, meshes)
            return vals, meshes

        def done(result, err):
            self._render_busy = False
            self._inflight_key=None
            if self._closed:
                return
            if hasattr(disk,"valid") and not disk.valid():
                result=None
                err=tr("波函数文件已更改，请重新载入。")
            if result and result[0] is not None and grid is self.grid and evaluator is self.evaluator:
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
                values, meshes = result
                self._values = self._get_ram_cache(idx) if values is not None else None
                if not preview:
                    self._put_surf_cache(idx, iso, meshes)
                    self._mark_orbital_cached(idx)
                self._displayed_idx = idx
                self._present_surfaces(meshes, preview)
                self.lbl_status.hide()
            self._end_progress(success=bool(result) and not err and not preview)
            if result and not err and not preview and hasattr(self,"isVisible") and self.isVisible():
                from PySide6.QtCore import QTimer
                # A pending click supersedes speculative work, including delayed timers.
                generation=self._prefetch_gen
                QTimer.singleShot(500,self,lambda:self._start_frontier_prefetch()
                                  if generation==self._prefetch_gen else None)

        def render():
            with cancellation_scope(lambda: not current()):
                return work()

        run_in_background(render, on_done=done)
