# -*- coding: utf-8 -*-
"""orbital_viewer.cache —— 轨道网格持久化磁盘缓存 + 异步无压缩落盘队列 + 前线轨道预计算顺序。

特性：
1. 集中式缓存目录 `%LOCALAPPDATA%/OrcaView/cache/`：
   - `.mesh.npz` 仅持久化紧凑索引化 `vert_normals (V, 3)`（较旧版面展开缩小 ~65%），向后兼容旧版 `pos_n / neg_n`；
   - 原始三维体数据改用无压缩 `np.savez`（上限 64 MB），消除单核 zlib 数百毫秒阻塞；
   - 单守护线程 + 有界队列（`maxsize=4`）后台异步落盘，首帧提取直接上屏不等待磁盘 I/O。
2. 缓存键绑定源文件大小、修改时间、物理步长与网格维度，源文件更新后自动失效不读脏缓存。
3. `frontier_indices(molden, n_neighbors=8)` 计算默认自动预缓存的前线轨道序列。
"""
from __future__ import annotations

import hashlib
import os
import queue
import threading
import time
from pathlib import Path

import numpy as np

from core.settings import cache_dir, source_cache_key
from vendor.orcaview.grid import Grid
from vendor.orcaview.lighting import _vertex_normals_from_mesh
from modules.orbital_viewer.molden import frontier_window_indices
from modules.orbital_viewer.surface import Surface

_MAX_VOLUME_CACHE_BYTES = 64 * 1024 * 1024


def frontier_window(molden, below: int = 3, above: int = 3) -> list[int]:
    """返回 HOMO-below .. LUMO+above 的轨道下标（按距能隙由近及远排序）。"""
    return frontier_window_indices(molden, below=below, above=above)


def frontier_prefetch_targets(molden, *, below: int = 3, above: int = 3,
                              max_count: int = 8) -> list[int]:
    """初次打开仅预渲染 HOMO-3..LUMO+3 最多 8 条前线轨道（其余轨道点击时按需计算）。"""
    n_orb = len(molden.orbitals)
    if n_orb == 0:
        return []
    cap = max(1, int(max_count))
    if not molden.is_unrestricted:
        return frontier_window_indices(molden, below=below, above=above)[:cap]

    def _spin_order(sp: str) -> list[int]:
        idxs = [i for i, o in enumerate(molden.orbitals) if o.spin.lower() == sp]
        if not idxs:
            return []
        occ = [i for i in idxs if molden.orbitals[i].occupation > 1e-6]
        virt = [i for i in idxs if molden.orbitals[i].occupation <= 1e-6]
        h_pos = idxs.index(occ[-1]) if occ else None
        l_pos = idxs.index(virt[0]) if virt else None
        seq: list[int] = []
        if h_pos is not None:
            seq.append(idxs[h_pos])
        if l_pos is not None:
            seq.append(idxs[l_pos])
        for step in range(1, max(below, above) + 1):
            if step <= below and h_pos is not None and h_pos - step >= 0:
                seq.append(idxs[h_pos - step])
            if step <= above and l_pos is not None and l_pos + step < len(idxs):
                seq.append(idxs[l_pos + step])
        return seq

    a_seq = _spin_order("alpha")
    b_seq = _spin_order("beta")
    out: list[int] = []
    seen: set[int] = set()
    for i in range(max(len(a_seq), len(b_seq))):
        for seq in (a_seq, b_seq):
            if i < len(seq) and seq[i] not in seen:
                seen.add(seq[i])
                out.append(seq[i])
                if len(out) >= cap:
                    return out
    return out


def frontier_indices(molden, n_neighbors: int = 8) -> list[int]:
    """返回 [HOMO, LUMO] + 最邻近的 n_neighbors 条轨道下标（按距能隙由近及远排序）。"""
    n_orb = len(molden.orbitals)
    if n_orb == 0:
        return []
    homo = molden.homo_index()
    lumo = molden.lumo_index()

    order: list[int] = []

    def _add(idx: int | None):
        if idx is not None and 0 <= idx < n_orb and idx not in order:
            order.append(idx)

    _add(homo)
    _add(lumo)

    target_total = min(n_orb, len(order) + max(0, int(n_neighbors)))
    anchor_lo = homo if homo is not None else 0
    anchor_hi = lumo if lumo is not None else min(n_orb - 1, anchor_lo + 1)

    step = 1
    while len(order) < target_total and step <= n_orb:
        _add(anchor_lo - step)
        if len(order) >= target_total:
            break
        _add(anchor_hi + step)
        step += 1
    return order


class OrbitalDiskCache:
    """单份 `.molden` 对应的轨道网格持久化磁盘缓存（带单守护线程有界异步写盘队列）。"""

    def __init__(self, molden_path: str | Path):
        self.source = Path(molden_path)
        self._dir = Path(cache_dir(source_cache_key(self.source), f"{self.source.stem}_mo"))
        self._sig = self._source_signature()
        self._write_queue: queue.Queue[tuple] = queue.Queue(maxsize=4)
        self._worker_lock = threading.Lock()
        self._worker_thread: threading.Thread | None = None
        self._cancelled_gen = 0

    def _ensure_worker(self) -> None:
        with self._worker_lock:
            if self._worker_thread is not None and self._worker_thread.is_alive():
                return
            th = threading.Thread(
                target=self._async_writer_loop,
                name="OrbitalDiskCacheWriter",
                daemon=True,
            )
            self._worker_thread = th
            th.start()

    def _async_writer_loop(self) -> None:
        while True:
            try:
                item = self._write_queue.get(timeout=3.0)
            except queue.Empty:
                with self._worker_lock:
                    if self._write_queue.empty():
                        self._worker_thread = None
                        return
                continue
            try:
                gen = item[0]
                if gen != self._cancelled_gen:
                    continue
                kind = item[1]
                if kind == "surfaces":
                    _, _, orb_idx, grid, iso, surfaces = item
                    self.put_surfaces(orb_idx, grid, iso, surfaces)
                elif kind == "volume":
                    _, _, orb_idx, grid, values = item
                    self.put(orb_idx, grid, values)
            except Exception:  # noqa: BLE001
                pass
            finally:
                self._write_queue.task_done()

    def cancel_pending(self) -> None:
        """清空尚未落盘的挂起缓存写任务（面板关闭时立即释放待写体数据引用）。"""
        self._cancelled_gen += 1
        while True:
            try:
                self._write_queue.get_nowait()
                self._write_queue.task_done()
            except queue.Empty:
                break

    def _source_signature(self) -> str:
        try:
            st = self.source.stat()
            raw = f"2|{self.source.name}|{st.st_size}|{st.st_mtime_ns}|{st.st_ino}"
        except OSError:
            raw = self.source.name
        return hashlib.sha1(raw.encode("utf-8", errors="replace")).hexdigest()[:10]

    def _path_for(self, orbital_index: int, grid: Grid) -> Path:
        step_tag = f"{grid.step:.4f}".replace(".", "p")
        sh = f"{grid.shape[0]}x{grid.shape[1]}x{grid.shape[2]}"
        return self._dir / f"mo_{orbital_index:04d}_{self._sig}_{step_tag}_{sh}.npz"

    def _mesh_path_for(self, orbital_index: int, grid: Grid, iso: float) -> Path:
        step_tag = f"{grid.step:.4f}".replace(".", "p")
        sh = f"{grid.shape[0]}x{grid.shape[1]}x{grid.shape[2]}"
        iso_tag = f"{float(iso):.4f}".replace(".", "p")
        return self._dir / f"mo_{orbital_index:04d}_{self._sig}_{step_tag}_{sh}_iso{iso_tag}.mesh.npz"

    def has(self, orbital_index: int, grid: Grid) -> bool:
        try:
            return self._path_for(orbital_index, grid).is_file()
        except OSError:
            return False

    def has_surfaces(self, orbital_index: int, grid: Grid, iso: float) -> bool:
        try:
            return self._mesh_path_for(orbital_index, grid, iso).is_file()
        except OSError:
            return False

    def get_surfaces(self, orbital_index: int, grid: Grid, iso: float) -> list[Surface] | None:
        """读取预提取的等值面三角网格（优先紧凑 vert_normals，兼容旧版 pos_n，恢复解析法线标记）。"""
        p = self._mesh_path_for(orbital_index, grid, iso)
        if not p.is_file():
            return None
        try:
            with np.load(p) as data:
                files = set(data.files)
                norm_kind = ""
                if "norm_kind" in files:
                    raw_nk = data["norm_kind"]
                    norm_kind = str(raw_nk.item() if getattr(raw_nk, "ndim", 0) == 0 else raw_nk[0])
                surfs: list[Surface] = []
                for tag, sgn in (("pos", +1), ("neg", -1)):
                    v = np.asarray(data[f"{tag}_v"], dtype=np.float32)
                    f = np.asarray(data[f"{tag}_f"], dtype=np.uint32)
                    vn = None
                    if f"{tag}_vn" in files:
                        cand = np.asarray(data[f"{tag}_vn"], dtype=np.float32)
                        if len(cand) == len(v) and len(v) > 0:
                            vn = cand
                    elif f"{tag}_n" in files:
                        legacy_fn = np.asarray(data[f"{tag}_n"], dtype=np.float32)
                        if len(legacy_fn) == len(f) * 3 and len(v) > 0:
                            vn = _vertex_normals_from_mesh(v, f, legacy_fn)
                    s = Surface(
                        vertices=v,
                        faces=f,
                        sign=sgn,
                        normals=None,
                        vert_normals=vn,
                    )
                    if vn is not None and norm_kind == "analytic":
                        try:
                            setattr(s, "_analytic_vert_normals", vn)
                            setattr(s, "_analytic_orb_idx", int(orbital_index))
                        except Exception:  # noqa: BLE001
                            pass
                    if f"{tag}_occ" in files:
                        occ = np.asarray(data[f"{tag}_occ"], dtype=np.float32)
                        if len(occ) == len(v) and len(v) > 0:
                            try:
                                setattr(s, "_occ_cache", occ)
                                if "occ_n_atoms" in files:
                                    setattr(s, "_occ_cache_n", int(data["occ_n_atoms"][0]))
                            except Exception:  # noqa: BLE001
                                pass
                    surfs.append(s)
                return surfs
        except Exception:  # noqa: BLE001
            return None

    @staticmethod
    def _atomic_replace(tmp: Path, dst: Path) -> None:
        for attempt in range(5):
            try:
                os.replace(tmp, dst)
                return
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.015 * (attempt + 1))

    def put_surfaces(self, orbital_index: int, grid: Grid, iso: float,
                     surfaces: list[Surface]) -> bool:
        """持久化保存预提取的正负相位等值面三角网格与紧凑顶点法线 vert_normals。"""
        p = self._mesh_path_for(orbital_index, grid, iso)
        tmp = p.with_name(f"{p.name}.{os.getpid()}.{threading.get_ident()}.tmp.npz")
        try:
            self._dir.mkdir(parents=True, exist_ok=True)
            pos = next((s for s in surfaces if s.sign > 0), None)
            neg = next((s for s in surfaces if s.sign < 0), None)
            z3 = np.zeros((0, 3), dtype=np.float32)
            zf = np.zeros((0, 3), dtype=np.uint32)
            z1 = np.zeros(0, dtype=np.float32)

            def _extract_vn(s: Surface | None) -> np.ndarray:
                if s is None or s.is_empty:
                    return z3
                if s.vert_normals is not None and len(s.vert_normals) == len(s.vertices):
                    return np.asarray(s.vert_normals, dtype=np.float32)
                if s.normals is not None and len(s.normals) == len(s.faces) * 3:
                    return _vertex_normals_from_mesh(s.vertices, s.faces, s.normals)
                return z3

            is_analytic = any(
                s is not None
                and getattr(s, "_analytic_vert_normals", None) is not None
                and getattr(s, "_analytic_orb_idx", None) == int(orbital_index)
                for s in (pos, neg)
            )
            pos_occ = getattr(pos, "_occ_cache", None) if pos is not None else None
            neg_occ = getattr(neg, "_occ_cache", None) if neg is not None else None
            occ_n = next(
                (int(getattr(s, "_occ_cache_n", -1)) for s in (pos, neg)
                 if s is not None and getattr(s, "_occ_cache_n", -1) >= 0),
                -1,
            )

            payload = {
                "pos_v": np.asarray(pos.vertices, dtype=np.float32) if pos is not None and not pos.is_empty else z3,
                "pos_f": np.asarray(pos.faces, dtype=np.uint32) if pos is not None and not pos.is_empty else zf,
                "pos_vn": _extract_vn(pos),
                "neg_v": np.asarray(neg.vertices, dtype=np.float32) if neg is not None and not neg.is_empty else z3,
                "neg_f": np.asarray(neg.faces, dtype=np.uint32) if neg is not None and not neg.is_empty else zf,
                "neg_vn": _extract_vn(neg),
                "norm_kind": np.array(["analytic" if is_analytic else "grid"]),
            }
            if pos_occ is not None or neg_occ is not None:
                payload["pos_occ"] = np.asarray(pos_occ, dtype=np.float32) if pos_occ is not None else z1
                payload["neg_occ"] = np.asarray(neg_occ, dtype=np.float32) if neg_occ is not None else z1
                if occ_n >= 0:
                    payload["occ_n_atoms"] = np.array([occ_n], dtype=np.int32)

            np.savez(tmp, **payload)
            self._atomic_replace(tmp, p)
            return True
        except OSError:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            return False

    def put_surfaces_async(self, orbital_index: int, grid: Grid, iso: float,
                           surfaces: list[Surface]) -> None:
        """异步入队保存 `.mesh.npz`（优先落盘：若队列已满则淘汰一条旧挂起任务）。"""
        item = (self._cancelled_gen, "surfaces", int(orbital_index), grid, float(iso), list(surfaces))
        try:
            self._write_queue.put_nowait(item)
        except queue.Full:
            try:
                self._write_queue.get_nowait()
                self._write_queue.task_done()
            except queue.Empty:
                pass
            try:
                self._write_queue.put_nowait(item)
            except queue.Full:
                return
        self._ensure_worker()

    def get(self, orbital_index: int, grid: Grid) -> np.ndarray | None:
        p = self._path_for(orbital_index, grid)
        if not p.is_file():
            return None
        try:
            with np.load(p) as data:
                arr = data["values"]
                origin = data["origin"]
                if (arr.shape == grid.shape
                        and np.allclose(origin, grid.origin, atol=1e-4)):
                    return np.asarray(arr, dtype=np.float32)
        except Exception:  # noqa: BLE001
            return None
        return None

    def put(self, orbital_index: int, grid: Grid, values: np.ndarray) -> bool:
        """无压缩极速保存原始三维体数据（超 64 MB 的超大细网格不落盘原始体，仅缓存紧凑 .mesh.npz）。"""
        arr = np.asarray(values, dtype=np.float32)
        if arr.nbytes > _MAX_VOLUME_CACHE_BYTES:
            return False
        p = self._path_for(orbital_index, grid)
        tmp = p.with_name(f"{p.name}.{os.getpid()}.{threading.get_ident()}.tmp.npz")
        try:
            self._dir.mkdir(parents=True, exist_ok=True)
            np.savez(
                tmp,
                values=arr,
                origin=np.asarray(grid.origin, dtype=np.float64),
                step=np.array([grid.step], dtype=np.float64),
            )
            self._atomic_replace(tmp, p)
            return True
        except OSError:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            return False

    def put_async(self, orbital_index: int, grid: Grid, values: np.ndarray) -> None:
        """异步无阻塞入队保存原始三维体数据；若队列已满或超 64 MB 则自动跳过以防内存积压。"""
        arr = np.asarray(values, dtype=np.float32)
        if arr.nbytes > _MAX_VOLUME_CACHE_BYTES:
            return
        item = (self._cancelled_gen, "volume", int(orbital_index), grid, arr)
        try:
            self._write_queue.put_nowait(item)
        except queue.Full:
            return
        self._ensure_worker()
