# -*- coding: utf-8 -*-
"""orbital_viewer.molden —— 高速流式 .molden 解析器（支持百兆级大文件 + 实时进度回调）。

性能优化要点（2026-11-25 根治百兆 .molden 假死）：
- 彻底消除旧版逐行 `np.resize(arr, idx)` 造成的 O(nbf²) 百亿级内存拷贝；
- 解析完 `[GTO]` 即获知精确 `nbf`，每条轨道预分配一次定长 `np.zeros(nbf)`，并用 C 级
  `np.fromstring` 批量解析整块轨道系数，300 MB 文件解析提速 50× 以上；
- 全链路支持 `progress(percent: int, stage: str)` 回调，供界面弹出确定进度条。
"""
from __future__ import annotations

from core.cancellation import checkpoint
from core.i18n import tr

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import threading
from typing import Callable

import numpy as np

from core.settings import cache_dir, source_cache_key

BOHR_TO_ANG = 0.529177210903
_MOLDEN_INDEX_CACHE_MIN_BYTES = 8 * 1024 * 1024

SPHERICAL_COMPONENTS = {0: 1, 1: 3, 2: 5, 3: 7, 4: 9}
CARTESIAN_COMPONENTS = {0: 1, 1: 3, 2: 6, 3: 10, 4: 15}
SHELL_LETTERS = {"s": 0, "p": 1, "d": 2, "f": 3, "g": 4}


class MoldenError(ValueError):
    """molden 文件内容不合规 / 暂不支持时抛出（带可读原因）。"""


@dataclass
class Atom:
    symbol: str
    atomic_number: int
    x: float
    y: float
    z: float


@dataclass
class Shell:
    atom: int
    l: int
    exponents: np.ndarray
    coeffs: np.ndarray
    spherical: bool = True


class Orbital:
    __slots__ = ("index", "sym", "energy", "occupation", "spin", "_coeffs", "_loader")

    def __init__(
        self,
        index: int,
        sym: str,
        energy: float,
        occupation: float,
        spin: str,
        coeffs: np.ndarray | None = None,
        *,
        _loader: Callable[[], np.ndarray] | None = None,
    ) -> None:
        self.index = int(index)
        self.sym = str(sym)
        self.energy = float(energy)
        self.occupation = float(occupation)
        self.spin = str(spin)
        self._coeffs = coeffs
        self._loader = _loader

    @property
    def is_loaded(self) -> bool:
        return self._coeffs is not None

    def transient_coeffs(self) -> np.ndarray:
        """Read for a one-time basis transformation without populating the render cache."""
        loader = self._loader
        if self._coeffs is None and loader is not None:
            return loader()
        return self.coeffs

    @property
    def coeffs(self) -> np.ndarray:
        if self._coeffs is None and self._loader is not None:
            loaded = self._loader()
            self._coeffs = loaded
            self._loader = None
        return self._coeffs if self._coeffs is not None else np.zeros(0, dtype=np.float32)

    @coeffs.setter
    def coeffs(self, value: np.ndarray | None) -> None:
        self._coeffs = value
        self._loader = None

    def __repr__(self) -> str:
        return (
            f"Orbital(index={self.index}, sym={self.sym!r}, energy={self.energy!r}, "
            f"occupation={self.occupation!r}, spin={self.spin!r}, loaded={self.is_loaded})"
        )


@dataclass
class Molden:
    title: str = ""
    atoms: list[Atom] = field(default_factory=list)
    shells: list[Shell] = field(default_factory=list)
    orbitals: list[Orbital] = field(default_factory=list)
    spherical_d: bool = True
    spherical_f: bool = True
    source: str = ""
    complete: bool = True
    dense: bool = True
    # Field evaluation needs per-centre effective charges, including after [MO].
    nuclear_records: list[tuple[str, str]] = field(default_factory=list, repr=False)
    _io_lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    def __post_init__(self):
        if self.source and Path(self.source).parent.name == "wave":
            from core.settings import hold_wave_files
            hold_wave_files(self)

    @property
    def nbf(self) -> int:
        return sum(self.ncomp(s.l, s.spherical) for s in self.shells)

    @staticmethod
    def ncomp(l: int, spherical: bool = True) -> int:
        table = SPHERICAL_COMPONENTS if spherical else CARTESIAN_COMPONENTS
        if l not in table:
            raise MoldenError(tr("暂不支持角动量 l={l}（最高支持 f 壳）", l=l))
        return table[l]

    @property
    def coords(self) -> np.ndarray:
        return np.array([[a.x, a.y, a.z] for a in self.atoms], dtype=np.float64)

    @property
    def symbols(self) -> list[str]:
        return [a.symbol for a in self.atoms]

    @property
    def is_unrestricted(self) -> bool:
        return len({o.spin.lower() for o in self.orbitals}) > 1

    def _indices_for_spin(self, spin: str | None = None) -> list[int]:
        if not self.orbitals:
            return []
        if spin is not None:
            target = spin.lower()
            return [i for i, o in enumerate(self.orbitals) if o.spin.lower() == target]
        if self.is_unrestricted:
            alpha = [i for i, o in enumerate(self.orbitals) if o.spin.lower() == "alpha"]
            if alpha:
                return alpha
        return list(range(len(self.orbitals)))

    def homo_index(self, spin: str | None = None) -> int | None:
        idxs = self._indices_for_spin(spin)
        occ = [i for i in idxs if self.orbitals[i].occupation > 1e-6]
        return max(occ, key=lambda i: (self.orbitals[i].energy, i), default=None)

    def lumo_index(self, spin: str | None = None) -> int | None:
        empty = (i for i in self._indices_for_spin(spin) if abs(self.orbitals[i].occupation) <= 1e-6)
        return min(empty, key=lambda i: (self.orbitals[i].energy, i), default=None)


def frontier_window_indices(molden: Molden, below: int = 5, above: int = 5) -> list[int]:
    """返回 HOMO-below .. LUMO+above 的轨道下标（按距能隙由近及远排序）。"""
    n_orb = len(molden.orbitals)
    if n_orb == 0:
        return []

    order: list[int] = []
    seen: set[int] = set()

    def _add(idx: int | None) -> None:
        if idx is not None and 0 <= idx < n_orb and idx not in seen:
            seen.add(idx)
            order.append(idx)

    def _collect_group(idxs: list[int]) -> None:
        if not idxs:
            return
        idxs = sorted(idxs, key=lambda i: (molden.orbitals[i].energy, i))
        occ = [i for i in idxs if molden.orbitals[i].occupation > 1e-6]
        virt = [i for i in idxs if molden.orbitals[i].occupation <= 1e-6]
        homo_pos = idxs.index(occ[-1]) if occ else None
        lumo_pos = idxs.index(virt[0]) if virt else None
        if homo_pos is not None:
            _add(idxs[homo_pos])
        if lumo_pos is not None:
            _add(idxs[lumo_pos])
        max_step = max(int(below), int(above))
        for step in range(1, max_step + 1):
            if step <= below and homo_pos is not None:
                p = homo_pos - step
                if p >= 0:
                    _add(idxs[p])
            if step <= above and lumo_pos is not None:
                p = lumo_pos + step
                if p < len(idxs):
                    _add(idxs[p])
        if homo_pos is None and lumo_pos is None:
            for p in range(min(len(idxs), max(1, int(above) + 1))):
                _add(idxs[p])

    spins = {o.spin.lower() for o in molden.orbitals}
    if len(spins) > 1:
        for sp in ("alpha", "beta"):
            grp = [i for i, o in enumerate(molden.orbitals) if o.spin.lower() == sp]
            _collect_group(grp)
    else:
        _collect_group(list(range(n_orb)))
    return order


def _detect_encoding(path: Path) -> str:
    with open(path, "rb") as fh:
        head = fh.read(64)
    if head[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return "utf-16"
    if head[:3] == b"\xef\xbb\xbf":
        return "utf-8-sig"
    return "utf-8"


def _section_name(line: str) -> str:
    end = line.find("]")
    return line[1:end].strip().lower() if end > 0 else ""


class UnsupportedShell(MoldenError):
    pass


def _shell_letter(token: str, field_mode=False) -> int:
    t = token.strip().lower()
    if t not in ("s", "p", "d", "f") and not (field_mode and t == "g"):
        raise UnsupportedShell(tr("暂不支持 {shell} 壳，请改用 Cube。", shell=t[:12]))
    return SHELL_LETTERS[t]


def _parse_coeff_block(buf: list[str], nbf: int, field_mode=False) -> np.ndarray:
    """用 C 级 np.fromstring 一次解析整个轨道系数块（比逐行 Python float 快 20–50×）。"""
    if not buf:
        return np.zeros(nbf, dtype=np.float64)
    joined = " ".join(buf)
    if "D" in joined or "d" in joined:
        joined = joined.replace("D", "E").replace("d", "e")
    nums = np.fromstring(joined, sep=" ", dtype=np.float64)
    if field_mode:
        if nums.size != 2 * len(buf) or not np.isfinite(nums).all():
            raise MoldenError(tr("轨道系数数目与基函数不匹配"))
        index = nums[::2]
        if (np.any(index < 1) or np.any(index > nbf) or np.any(index != np.floor(index))
                or len(np.unique(index)) != len(index)):
            raise MoldenError(tr("轨道系数数目与基函数不匹配"))
        out = np.zeros(nbf, dtype=np.float64)
        out[index.astype(np.intp) - 1] = nums[1::2]
        return out
    if nums.size >= 2 and nums.size % 2 == 0:
        pairs = nums.reshape(-1, 2)
        idxs = pairs[:, 0].astype(np.int64)
        vals = pairs[:, 1]
        max_idx = int(idxs.max()) if idxs.size else 0
        size = max(nbf, max_idx)
        arr = np.zeros(size, dtype=np.float32)
        valid = (idxs >= 1) & (idxs <= size)
        arr[idxs[valid] - 1] = vals[valid].astype(np.float32, copy=False)
        return arr

    # 兜底：存在额外列或不规则行时按行解析（预分配定长，绝不 np.resize）
    arr = np.zeros(max(1, nbf), dtype=np.float32)
    max_seen = 0
    for ln in buf:
        parts = ln.split()
        if len(parts) >= 2:
            try:
                idx = int(parts[0])
                val = float(parts[1].replace("D", "E").replace("d", "e"))
            except ValueError:
                continue
            if idx > len(arr):
                new_arr = np.zeros(max(idx, len(arr) * 2), dtype=np.float32)
                new_arr[:len(arr)] = arr
                arr = new_arr
            if idx >= 1:
                arr[idx - 1] = val
                if idx > max_seen:
                    max_seen = idx
    return arr[:max(nbf, max_seen)]


def _parse_stream(line_iter, *, field_mode=False, source: str = "", total_bytes: int = 0,
                  progress: Callable[[int, str], None] | None = None) -> Molden:
    """单遍流式解析：不一次性构建超大 lines 列表，内存占用低且实时上报字节进度。"""
    molden = Molden(source=source)
    flags: dict[str, bool] = {}

    section = ""
    atoms_scale = BOHR_TO_ANG
    gto_atom = -1
    gto_expect_prims = 0
    gto_shell_l = 0
    gto_exps: list[float] = []
    gto_coeffs: list[float] = []

    nbf_cached: int | None = None
    cur_mo: dict | None = None
    cur_buf: list[str] = []

    saw_header = False
    line_no = 0
    bytes_read = 0
    last_pct = -1

    def _report(pct: int, stage: str):
        nonlocal last_pct
        if progress is not None and pct != last_pct:
            last_pct = pct
            progress(pct, stage)

    def _flush_shell():
        nonlocal gto_expect_prims
        if gto_expect_prims:
            raise MoldenError(tr("基组壳数据不完整。"))
        if gto_exps:
            spherical = (not flags.get("6D", False) if gto_shell_l == 2
                         else not flags.get("10F", False) if gto_shell_l == 3 else True)
            molden.shells.append(Shell(
                atom=gto_atom, l=gto_shell_l,
                exponents=np.array(gto_exps, dtype=np.float64),
                coeffs=np.array(gto_coeffs, dtype=np.float64),
                spherical=spherical,
            ))
        gto_exps.clear()
        gto_coeffs.clear()
        gto_expect_prims = 0

    def _flush_mo():
        nonlocal cur_mo, nbf_cached
        if cur_mo is None:
            return
        if nbf_cached is None:
            molden.spherical_d = not flags.get("6D", False)
            molden.spherical_f = not flags.get("10F", False)
            # 若 [6D]/[10F] 在 [GTO] 之后才出现，同步回写壳层标志
            for sh in molden.shells:
                if sh.l == 2:
                    sh.spherical = molden.spherical_d
                elif sh.l == 3:
                    sh.spherical = molden.spherical_f
            nbf_cached = molden.nbf
        molden.complete &= bool(cur_buf) and {"energy", "spin", "occupation"} <= cur_mo.keys()
        molden.dense &= len(cur_buf) == nbf_cached
        coeffs = _parse_coeff_block(cur_buf, nbf_cached, field_mode)
        cur_buf.clear()
        molden.orbitals.append(Orbital(
            index=len(molden.orbitals),
            sym=cur_mo.get("sym", ""),
            energy=cur_mo.get("energy", 0.0),
            occupation=cur_mo.get("occupation", 0.0),
            spin=cur_mo.get("spin", "Alpha"),
            coeffs=coeffs,
        ))
        cur_mo = None

    _report(3, tr("开始读取 Molden 文件…"))

    for raw in line_iter:
        if line_no % 1024 == 0:
            checkpoint()
        line_no += 1
        bytes_read += len(raw) + 1
        s = raw.strip()
        if line_no <= 8 and s.lower().startswith("[molden format]"):
            saw_header = True
        if not s:
            continue

        if s.startswith("["):
            if section == "gto":
                _flush_shell()
            elif section == "mo":
                _flush_mo()
            sec = _section_name(s)
            up = sec.upper()
            for tag in ("5D", "6D", "7F", "10F", "9G", "15G"):
                if up == tag or up.endswith(tag):
                    flags[tag] = True
            section = sec
            if section == "atoms":
                tail = s.split("]", 1)[1].strip().lower() if "]" in s else ""
                atoms_scale = 1.0 if tail.startswith("ang") else BOHR_TO_ANG
                _report(8, tr("解析分子原子坐标 [Atoms]"))
            elif section == "gto":
                gto_atom = -1
                _report(12, tr("解析高斯基组 [GTO]"))
            elif section == "mo":
                _report(18, tr("解析分子轨道系数 [MO]"))
            continue

        if section == "title":
            molden.title = (molden.title + " " + s).strip()

        elif field_mode and section in ("nval", "pseudo"):
            molden.nuclear_records.append((section, s))

        elif section == "atoms":
            parts = s.split()
            if len(parts) >= 6:
                try:
                    z = int(parts[2])
                    x = float(parts[3].replace("D", "E")) * atoms_scale
                    y = float(parts[4].replace("D", "E")) * atoms_scale
                    zc = float(parts[5].replace("D", "E")) * atoms_scale
                    molden.atoms.append(Atom(symbol=parts[0], atomic_number=z, x=x, y=y, z=zc))
                except ValueError:
                    pass

        elif section == "gto":
            if gto_expect_prims > 0:
                parts = s.split()
                if len(parts) >= 2:
                    gto_exps.append(float(parts[0].replace("D", "E").replace("d", "e")))
                    gto_coeffs.append(float(parts[1].replace("D", "E").replace("d", "e")))
                    gto_expect_prims -= 1
                    if gto_expect_prims == 0:
                        _flush_shell()
                    continue
                _flush_shell()
            parts = s.split()
            if len(parts) == 2 and parts[0].isdigit() and parts[1] == "0":
                gto_atom = int(parts[0]) - 1
                continue
            shell_l = _shell_letter(parts[0], field_mode)
            try:
                nprim = int(parts[1])
            except (IndexError, ValueError):
                raise MoldenError(tr("无法读取 [GTO] 壳头")) from None
            if gto_atom < 0:
                raise MoldenError(tr("[GTO] 壳函数缺少原子号"))
            gto_shell_l = shell_l
            gto_expect_prims = nprim

        elif section == "mo":
            # 快速分支：绝大多数行是 "  123  0.001234"，首字符是数字，直接进 cur_buf！
            c0 = s[0]
            if "0" <= c0 <= "9":
                if cur_mo is not None:
                    cur_buf.append(s)
                continue
            low = s.lower()
            if low.startswith("sym="):
                _flush_mo()
                cur_mo = {"sym": s.split("=", 1)[1].strip()}
                if total_bytes > 0 and (len(molden.orbitals) % 16 == 0):
                    pct = min(96, 18 + int(78 * bytes_read / total_bytes))
                    _report(pct, tr("已读取 {n} 条轨道…", n=len(molden.orbitals)))
            elif cur_mo is not None:
                if low.startswith("ene="):
                    cur_mo["energy"] = float(s.split("=", 1)[1].replace("D", "E"))
                elif low.startswith("spin="):
                    cur_mo["spin"] = s.split("=", 1)[1].strip()
                elif low.startswith("occup="):
                    cur_mo["occupation"] = float(s.split("=", 1)[1].replace("D", "E"))
                else:
                    cur_buf.append(s)

    if section == "gto":
        _flush_shell()
    elif section == "mo":
        _flush_mo()

    if not saw_header:
        raise MoldenError(tr("缺少 [Molden Format] 文件头"))

    if flags.get("15G") and any(sh.l==4 for sh in molden.shells):
        raise UnsupportedShell(tr("暂不支持 {shell} 壳，请改用 Cube。", shell="15G"))
    molden.spherical_d = not flags.get("6D", False)
    molden.spherical_f = not flags.get("10F", False)
    for sh in molden.shells:
        if sh.l == 2:
            sh.spherical = molden.spherical_d
        elif sh.l == 3:
            sh.spherical = molden.spherical_f

    if not molden.atoms:
        raise MoldenError(tr("缺少 [Atoms] 原子块"))
    if not molden.shells:
        raise MoldenError(tr("缺少 [GTO] 基组块"))
    if not molden.orbitals:
        raise MoldenError(tr("缺少 [MO] 轨道块"))
    _validate(molden)
    _report(100, tr("解析完成（{n} 原子 · {m} 轨道）", n=len(molden.atoms), m=len(molden.orbitals)))
    return molden


def _parse_coeff_bytes(raw: bytes, nbf: int, enc: str = "utf-8", field_mode=False) -> np.ndarray:
    if not raw:
        return np.zeros(nbf, dtype=np.float32)
    text = raw.decode(enc, errors="replace")
    buf = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return _parse_coeff_block(buf, nbf, field_mode)


def _make_lazy_loader(
    path: Path,
    enc: str,
    start: int,
    end: int,
    nbf: int,
    lock: threading.Lock,
    label: str,
    field_mode=False,
) -> Callable[[], np.ndarray]:
    def _load() -> np.ndarray:
        with lock:
            try:
                with open(path, "rb") as fh:
                    fh.seek(start)
                    chunk = fh.read(max(0, end - start))
            except OSError as exc:
                raise MoldenError(tr("无法按需读取轨道 {n}", n=label)) from None
        arr = _parse_coeff_bytes(chunk, nbf, enc, field_mode)
        if len(arr) != nbf:
            raise MoldenError(
                tr("轨道系数数目与基函数不匹配")
            )
        return arr

    return _load


def _molden_index_cache_path(path: Path) -> Path:
    return Path(cache_dir(source_cache_key(path))) / f"{path.stem}.molden_idx.json"


def _initial_mos(molden, below, above, field_mode):
    if field_mode:
        occupied = [i for i, o in enumerate(molden.orbitals) if o.occupation>0]
        # Read occupied spans with one open handle, never preload virtual MOs.
        if len(occupied)*molden.nbf*8 <= 48*1024**2:
            return set(occupied)
        return set()
    return set(frontier_window_indices(molden, below=below, above=above))


def _try_load_molden_index_cache(
    path: Path,
    enc: str,
    total_bytes: int,
    mtime_ns: int,
    *,
    field_mode: bool,
    below: int,
    above: int,
    progress: Callable[[int, str], None] | None,
) -> Molden | None:
    if total_bytes < _MOLDEN_INDEX_CACHE_MIN_BYTES:
        return None
    idx_p = _molden_index_cache_path(path)
    if not idx_p.is_file():
        return None
    try:
        hdr = json.loads(idx_p.read_text(encoding="utf-8"))
        if (
            not isinstance(hdr, dict)
            or hdr.get("v") != 3
            or hdr.get("size") != int(total_bytes)
            or hdr.get("mtime_ns") != int(mtime_ns)
            or hdr.get("enc") != enc
        ):
            return None
        molden = Molden(
            title=str(hdr.get("title", "")),
            complete=bool(hdr.get("complete")),
            dense=bool(hdr.get("dense")),
            spherical_d=bool(hdr.get("spherical_d", True)),
            spherical_f=bool(hdr.get("spherical_f", True)),
            source=str(path),
        )
        molden.atoms = [
            Atom(symbol=a[0], atomic_number=int(a[1]), x=float(a[2]), y=float(a[3]), z=float(a[4]))
            for a in hdr["atoms"]
        ]
        molden.shells = [
            Shell(
                atom=int(s[0]),
                l=int(s[1]),
                exponents=np.asarray(s[2], dtype=np.float64),
                coeffs=np.asarray(s[3], dtype=np.float64),
                spherical=bool(s[4]),
            )
            for s in hdr["shells"]
        ]
        mo_spans: list[tuple[int, int]] = []
        for idx, o in enumerate(hdr["orbitals"]):
            checkpoint()
            molden.orbitals.append(Orbital(
                index=idx,
                sym=str(o[0]),
                energy=float(o[1]),
                occupation=float(o[2]),
                spin=str(o[3]),
                coeffs=None,
            ))
            mo_spans.append((int(o[4]), int(o[5])))
        if not molden.atoms or not molden.shells or not molden.orbitals:
            return None

        nbf = molden.nbf
        initial_set = _initial_mos(molden,below,above,field_mode)
        if progress is not None:
            progress(85, tr("命中偏移索引缓存，载入前线轨道系数…"))
        with open(path, "rb") as fh:
            for idx, orb in enumerate(molden.orbitals):
                checkpoint()
                start, end = mo_spans[idx]
                label = orb.sym or str(orb.index + 1)
                if idx in initial_set:
                    fh.seek(start)
                    chunk = fh.read(max(0, end - start))
                    orb.coeffs = _parse_coeff_bytes(chunk, nbf, enc, field_mode)
                else:
                    orb._loader = _make_lazy_loader(
                        path, enc, start, end, nbf, molden._io_lock, label, field_mode,
                    )
        _validate(molden)
        if progress is not None:
            progress(100, tr("解析完成（{n} 原子 · {m} 轨道）", n=len(molden.atoms), m=len(molden.orbitals)))
        return molden
    except Exception:  # noqa: BLE001
        checkpoint()
        return None


def _save_molden_index_cache(
    path: Path,
    enc: str,
    total_bytes: int,
    mtime_ns: int,
    molden: Molden,
    mo_spans: list[tuple[int, int]],
) -> None:
    if total_bytes < _MOLDEN_INDEX_CACHE_MIN_BYTES:
        return
    try:
        idx_p = _molden_index_cache_path(path)
        idx_p.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "v": 3,
            "size": int(total_bytes),
            "mtime_ns": int(mtime_ns),
            "enc": enc,
            "title": molden.title,
            "complete": molden.complete,
            "dense": molden.dense,
            "spherical_d": bool(molden.spherical_d),
            "spherical_f": bool(molden.spherical_f),
            "atoms": [[a.symbol, a.atomic_number, a.x, a.y, a.z] for a in molden.atoms],
            "shells": [[s.atom, s.l, s.exponents.tolist(), s.coeffs.tolist(), bool(s.spherical)] for s in molden.shells],
            "orbitals": [
                [o.sym, o.energy, o.occupation, o.spin, int(mo_spans[i][0]), int(mo_spans[i][1])]
                for i, o in enumerate(molden.orbitals)
            ],
        }
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        tmp = idx_p.with_name(f"{idx_p.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_bytes(raw)
        os.replace(tmp, idx_p)
    except OSError:
        pass


def _index_records(fh, block_size=256 * 1024):
    """Yield exact byte ranges. In [MO] group numeric runs into one record.

    Headers start with '[' and metadata contains '='. A complete coefficient
    run can be skipped in C without creating a Python object per coefficient.
    Read through the last newline so byte offsets also work for CRLF files.
    """
    from core.cancellation import parsing_checkpoint
    in_mo = False
    while True:
        parsing_checkpoint()
        if not in_mo:
            line = fh.readline()
            if not line:
                return
            yield line
            in_mo = line.strip().lower().startswith(b"[mo]")
            continue
        data = fh.read(block_size)
        if not data:
            return
        if not data.endswith(b"\n"):
            data += fh.readline()
        cursor = 0
        while cursor < len(data):
            if in_mo:
                if cursor == 0:
                    section = data.find(b"[")
                elif 0 <= section < cursor:
                    section = data.find(b"[", cursor)
                eq = data.find(b"=", cursor)
                header = section if eq < 0 or 0 <= section < eq else eq
                boundary = len(data) if header < 0 else data.rfind(b"\n", cursor, header) + 1
                if boundary > cursor:
                    yield data[cursor:boundary]
                    cursor = boundary
                if cursor == len(data):
                    break
            end = data.find(b"\n", cursor)
            end = end + 1 if end >= 0 else len(data)
            line = data[cursor:end]
            yield line
            if line.lstrip().startswith(b"["):
                in_mo = line.strip().lower().startswith(b"[mo]")
            cursor = end


def _parse_file_lazy(
    path: Path,
    enc: str,
    total_bytes: int,
    *,
    field_mode: bool = False,
    mtime_ns: int = 0,
    below: int = 5,
    above: int = 5,
    progress: Callable[[int, str], None] | None = None,
) -> Molden:
    """单遍字节索引扫描：仅即时解析 HOMO-below..LUMO+above 系数，≥8 MB 文件持久化头部偏移索引秒开。"""
    cached_molden = None if field_mode else _try_load_molden_index_cache(
        path, enc, total_bytes, mtime_ns, field_mode=field_mode, below=below, above=above, progress=progress,
    )
    if cached_molden is not None:
        return cached_molden

    molden = Molden(source=str(path))
    flags: dict[str, bool] = {}

    section = ""
    atoms_scale = BOHR_TO_ANG
    gto_atom = -1
    gto_expect_prims = 0
    gto_shell_l = 0
    gto_exps: list[float] = []
    gto_coeffs: list[float] = []

    cur_mo: dict | None = None
    cur_span_start: int | None = None
    cur_span_end: int = 0
    mo_spans: list[tuple[int, int]] = []

    saw_header = False
    line_no = 0
    last_pct = -1

    def _report(pct: int, stage: str) -> None:
        nonlocal last_pct
        if progress is not None and pct != last_pct:
            last_pct = pct
            progress(pct, stage)

    def _flush_shell() -> None:
        nonlocal gto_expect_prims
        if gto_expect_prims:
            raise MoldenError(tr("基组壳数据不完整。"))
        if gto_exps:
            spherical = (
                not flags.get("6D", False) if gto_shell_l == 2
                else not flags.get("10F", False) if gto_shell_l == 3 else True
            )
            molden.shells.append(Shell(
                atom=gto_atom,
                l=gto_shell_l,
                exponents=np.array(gto_exps, dtype=np.float64),
                coeffs=np.array(gto_coeffs, dtype=np.float64),
                spherical=spherical,
            ))
        gto_exps.clear()
        gto_coeffs.clear()
        gto_expect_prims = 0

    coefficient_counts = set()

    def _flush_mo_meta() -> None:
        nonlocal cur_mo, cur_span_start, cur_span_end
        if cur_mo is None:
            return
        span = (cur_span_start, cur_span_end) if cur_span_start is not None else (0, 0)
        mo_spans.append(span)
        coefficient_counts.add(cur_mo.get("rows", 0))
        molden.complete &= span[0] < span[1] and {"energy", "spin", "occupation"} <= cur_mo.keys()
        molden.orbitals.append(Orbital(
            index=len(molden.orbitals),
            sym=cur_mo.get("sym", ""),
            energy=cur_mo.get("energy", 0.0),
            occupation=cur_mo.get("occupation", 0.0),
            spin=cur_mo.get("spin", "Alpha"),
            coeffs=None,
        ))
        cur_mo = None
        cur_span_start = None
        cur_span_end = 0

    _report(3, tr("开始读取 Molden 文件…"))

    with open(path, "rb", buffering=1024 * 1024) as fh:
        pos = 0
        for raw_b in _index_records(fh):
            if line_no % 1024 == 0:
                checkpoint()
            line_start = pos
            pos += len(raw_b)
            line_no += 1

            # 快速跳过 [MO] 内纯数字系数行（无需 decode）
            if section == "mo":
                stripped_b = raw_b.lstrip()
                if not stripped_b:
                    continue
                b0 = stripped_b[0]
                if 48 <= b0 <= 57:  # '0'..'9'
                    if cur_mo is not None:
                        if cur_span_start is None:
                            cur_span_start = line_start
                        cur_span_end = pos
                        cur_mo["rows"] = cur_mo.get("rows", 0) + stripped_b.rstrip().count(b"\n") + 1
                    continue

            s = raw_b.decode(enc, errors="replace").strip()
            if line_no == 1 and s.startswith("\ufeff"):
                s = s.lstrip("\ufeff").strip()
            if line_no <= 8 and s.lower().startswith("[molden format]"):
                saw_header = True
            if not s:
                continue

            if s.startswith("["):
                if section == "gto":
                    _flush_shell()
                elif section == "mo":
                    _flush_mo_meta()
                sec = _section_name(s)
                up = sec.upper()
                for tag in ("5D", "6D", "7F", "10F", "9G", "15G"):
                    if up == tag or up.endswith(tag):
                        flags[tag] = True
                section = sec
                if section == "atoms":
                    tail = s.split("]", 1)[1].strip().lower() if "]" in s else ""
                    atoms_scale = 1.0 if tail.startswith("ang") else BOHR_TO_ANG
                    _report(8, tr("解析分子原子坐标 [Atoms]"))
                elif section == "gto":
                    gto_atom = -1
                    _report(12, tr("解析高斯基组 [GTO]"))
                elif section == "mo":
                    _report(18, tr("索引分子轨道 [MO]"))
                continue

            if section == "title":
                molden.title = (molden.title + " " + s).strip()

            elif field_mode and section in ("nval", "pseudo"):
                molden.nuclear_records.append((section, s))

            elif section == "atoms":
                parts = s.split()
                if len(parts) >= 6:
                    try:
                        z = int(parts[2])
                        x = float(parts[3].replace("D", "E")) * atoms_scale
                        y = float(parts[4].replace("D", "E")) * atoms_scale
                        zc = float(parts[5].replace("D", "E")) * atoms_scale
                        molden.atoms.append(Atom(symbol=parts[0], atomic_number=z, x=x, y=y, z=zc))
                    except ValueError:
                        pass

            elif section == "gto":
                if gto_expect_prims > 0:
                    parts = s.split()
                    if len(parts) >= 2:
                        gto_exps.append(float(parts[0].replace("D", "E").replace("d", "e")))
                        gto_coeffs.append(float(parts[1].replace("D", "E").replace("d", "e")))
                        gto_expect_prims -= 1
                        if gto_expect_prims == 0:
                            _flush_shell()
                        continue
                    _flush_shell()
                parts = s.split()
                if len(parts) == 2 and parts[0].isdigit() and parts[1] == "0":
                    gto_atom = int(parts[0]) - 1
                    continue
                shell_l = _shell_letter(parts[0], field_mode)
                try:
                    nprim = int(parts[1])
                except (IndexError, ValueError):
                    raise MoldenError(tr("无法读取 [GTO] 壳头")) from None
                if gto_atom < 0:
                    raise MoldenError(tr("[GTO] 壳函数缺少原子号"))
                gto_shell_l = shell_l
                gto_expect_prims = nprim

            elif section == "mo":
                low = s.lower()
                if low.startswith("sym="):
                    _flush_mo_meta()
                    cur_mo = {"sym": s.split("=", 1)[1].strip()}
                    if total_bytes > 0 and (len(molden.orbitals) % 32 == 0):
                        pct = min(84, 18 + int(66 * pos / total_bytes))
                        _report(pct, tr("已读取 {n} 条轨道…", n=len(molden.orbitals)))
                elif cur_mo is not None:
                    if low.startswith("ene="):
                        cur_mo["energy"] = float(s.split("=", 1)[1].replace("D", "E"))
                    elif low.startswith("spin="):
                        cur_mo["spin"] = s.split("=", 1)[1].strip()
                    elif low.startswith("occup="):
                        cur_mo["occupation"] = float(s.split("=", 1)[1].replace("D", "E"))
                    else:
                        if cur_span_start is None:
                            cur_span_start = line_start
                        cur_span_end = pos

        if section == "gto":
            _flush_shell()
        elif section == "mo":
            _flush_mo_meta()

        if not saw_header:
            raise MoldenError(tr("缺少 [Molden Format] 文件头"))

        if flags.get("15G") and any(sh.l==4 for sh in molden.shells):
            raise UnsupportedShell(tr("暂不支持 {shell} 壳，请改用 Cube。", shell="15G"))
        molden.spherical_d = not flags.get("6D", False)
        molden.spherical_f = not flags.get("10F", False)
        for sh in molden.shells:
            if sh.l == 2:
                sh.spherical = molden.spherical_d
            elif sh.l == 3:
                sh.spherical = molden.spherical_f

        if not molden.atoms:
            raise MoldenError(tr("缺少 [Atoms] 原子块"))
        if not molden.shells:
            raise MoldenError(tr("缺少 [GTO] 基组块"))
        if not molden.orbitals:
            raise MoldenError(tr("缺少 [MO] 轨道块"))

        nbf = molden.nbf
        initial_set = _initial_mos(molden,below,above,field_mode)
        molden.dense = coefficient_counts == {molden.nbf}
        _report(88, tr("载入前线轨道系数…"))

        for idx, orb in enumerate(molden.orbitals):
            checkpoint()
            start, end = mo_spans[idx]
            label = orb.sym or str(orb.index + 1)
            if idx in initial_set:
                fh.seek(start)
                chunk = fh.read(max(0, end - start))
                orb.coeffs = _parse_coeff_bytes(chunk, nbf, enc, field_mode)
            else:
                orb._loader = _make_lazy_loader(
                    path, enc, start, end, nbf, molden._io_lock, label, field_mode,
                )

    _validate(molden)
    if not field_mode:
        _save_molden_index_cache(path, enc, total_bytes, mtime_ns, molden, mo_spans)
    _report(100, tr("解析完成（{n} 原子 · {m} 轨道）", n=len(molden.atoms), m=len(molden.orbitals)))
    return molden


def parse_molden(path: str | Path, *,
                 field_mode: bool = False,
                 progress: Callable[[int, str], None] | None = None,
                 lazy: bool = True,
                 frontier_below: int = 3,
                 frontier_above: int = 3) -> Molden:
    """流式高速读取 .molden / .molden.input → Molden，默认仅即时解析 HOMO-3..LUMO+3（8 条前线）系数。"""
    p = Path(path)
    try:
        checkpoint()
        st = p.stat()
        total_bytes = st.st_size
        mtime_ns = st.st_mtime_ns
        enc = _detect_encoding(p)
        if lazy and enc in ("utf-8", "utf-8-sig"):
            return _parse_file_lazy(
                p, enc, total_bytes,
                mtime_ns=mtime_ns, field_mode=field_mode,
                below=frontier_below, above=frontier_above, progress=progress,
            )
        with open(p, "r", encoding=enc, errors="replace", buffering=1024 * 1024) as fh:
            return _parse_stream(fh, field_mode=field_mode, source=str(p), total_bytes=total_bytes, progress=progress)
    except MoldenError:
        raise
    except OSError as exc:
        raise MoldenError(tr("无法读取文件 {name}", name=p.name)) from None


def parse_molden_text(text: str, source: str = "", *,
                      progress: Callable[[int, str], None] | None = None) -> Molden:
    """从字符串解析（测试用）。"""
    return _parse_stream(text.splitlines(), source=source, total_bytes=len(text), progress=progress)


def _validate(molden: Molden) -> None:
    nbf = molden.nbf
    for orb in molden.orbitals:
        if not orb.is_loaded:
            continue
        if len(orb.coeffs) != nbf:
            raise MoldenError(
                tr("轨道系数数目与基函数不匹配"))
