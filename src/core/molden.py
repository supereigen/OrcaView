# -*- coding: utf-8 -*-
"""Streaming Molden reader. The index stores validated byte ranges, never derived fields."""
from __future__ import annotations

from core.cancellation import checkpoint
from core.i18n import tr

from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import threading
from typing import Callable

import numpy as np

from core.settings import cache_dir, source_cache_key

from core.molden_records import (Atom, BOHR_TO_ANG, Header, MoldenError, SHELL_LETTERS,
                                 Shell, UnsupportedShell, coefficients, metadata)

_INDEX_VERSION = 7
_MOLDEN_INDEX_CACHE_MIN_BYTES = 8 * 1024 * 1024

SPHERICAL_COMPONENTS = {0: 1, 1: 3, 2: 5, 3: 7, 4: 9}
CARTESIAN_COMPONENTS = {0: 1, 1: 3, 2: 6, 3: 10, 4: 15}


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

    spherical_g: bool = False
    coordinate_scale: float = 1.
    fingerprint: str = ""
    revision: tuple = ()
    provenance: str = ""
    evaluation_coords: np.ndarray | None = field(default=None, repr=False, compare=False)
    center_stamp: tuple = ()
    coefficient_step: float = 0.
    center_fingerprint: bytes = b""
    _prepared: dict = field(default_factory=dict, repr=False, compare=False)
    _prepare_lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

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
            raise UnsupportedShell(tr("暂不支持 {shell} 壳，请改用 Cube。", shell=f"l={l}"))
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


def _parse_coeff_bytes(raw, nbf, enc="utf-8", field_mode=False):
    return coefficients(raw, nbf)[0]


def _parse_coeff_block(buf, nbf, field_mode=False):
    return _parse_coeff_bytes("\n".join(buf).encode(), nbf)


def _revision(stat):
    return (stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_ino)


def _source_hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(2**20):
            checkpoint()
            digest.update(block)
    return digest.hexdigest()


def _read_records(records, source, total_bytes, progress, *, file=None, enc="utf-8",
                  field_mode=False, below=3, above=3, revision=()):
    wave = Molden(source=source)
    header = Header(wave)
    hasher = hashlib.sha256()
    spans, data, meta = [], bytearray(), {}
    offset = start = nbf = last_pct = 0
    lazy = file is not None
    initialized = False
    def report(pct, message):
        nonlocal last_pct
        if progress and last_pct != pct:
            progress(pct, message)
            last_pct = pct

    def finish():
        if not meta and not data:
            return
        if not data or not meta:
            raise MoldenError(tr("Molden 轨道记录不完整。"))
        values, count = coefficients(bytes(data), nbf)
        # Estimate the printed absolute rounding quantum at appreciable MO amplitudes.
        if len(spans) < 8:
            for row in data[:4096].splitlines()[:-1]:
                fields = row.split()
                if len(fields) != 2:
                    continue
                token = fields[1].lower().replace(b"d", b"e")
                mantissa, _, exponent = token.partition(b"e")
                places = len(mantissa.partition(b".")[2])
                if places >= 4 and abs(float(token)) >= .001:
                    wave.coefficient_step = max(wave.coefficient_step, 10.**(int(exponent or 0)-places))
        if count != nbf:
            wave.dense = False
        wave.complete &= {"energy", "spin", "occupation"} <= meta.keys()
        i = len(spans)
        spans.append((start, start + len(data), hashlib.sha256(data).hexdigest() if lazy else ""))
        wave.orbitals.append(Orbital(i, meta.get("sym", ""), meta.get("energy", 0.),
                                      meta.get("occupation", 0.), meta.get("spin", "Alpha"),
                                      None if lazy else values))
        meta.clear()
        data.clear()
        if progress and total_bytes:
            report(min(86, 18 + int(68*offset/total_bytes)), tr("已读取 {n} 条轨道…", n=i+1))

    report(3, tr("开始读取 Molden 文件…"))
    for pos, record in enumerate(records):
        if not pos % 512:
            checkpoint()
        begin = offset
        offset += len(record)
        hasher.update(record)
        if header.section == "mo" and b"=" not in record and not record.lstrip().startswith(b"["):
            if not data and not record.strip():
                continue
            if not data:
                start = begin
            data.extend(record)
            continue
        line = record.decode(enc, errors="replace").strip().lstrip("\ufeff")
        if not line:
            continue
        if line.startswith("["):
            finish()
            old = header.flags.copy()
            section = header.enter(line)
            if initialized and (header.flags != old or section in ("gto", "atoms")):
                raise MoldenError(tr("Molden 基函数类型标记冲突。"))
            if section == "mo" and not initialized:
                header.finish()
                nbf = wave.nbf
                initialized = True
                report(18, tr("解析分子轨道系数 [MO]"))
            continue
        if header.section != "mo":
            header.add(line)
            continue
        key, value = metadata(line)
        if data:
            finish()
        if key in meta:
            raise MoldenError(tr("Molden 轨道记录不完整。"))
        meta[key] = value
    finish()
    if not initialized:
        header.finish()
    if not wave.orbitals:
        raise MoldenError(tr("缺少 [MO] 轨道块"))
    wave.fingerprint = hasher.hexdigest()
    wave.revision = revision
    if lazy:
        report(88, tr("载入前线轨道系数…"))
        initial = _initial_mos(wave, below, above, field_mode)
        for i, (orb, (a, b, digest)) in enumerate(zip(wave.orbitals, spans)):
            checkpoint()
            if i in initial:
                file.seek(a)
                chunk = file.read(b-a)
                if hashlib.sha256(chunk).hexdigest() != digest:
                    raise MoldenError(tr("波函数文件已更改，请重新载入。"))
                orb.coeffs = _parse_coeff_bytes(chunk, nbf)
            else:
                orb._loader = _make_lazy_loader(Path(source), enc, a, b, nbf, wave._io_lock,
                                                 str(i+1), field_mode, revision, digest)
    _validate(wave)
    report(100, tr("解析完成（{n} 原子 · {m} 轨道）", n=len(wave.atoms), m=len(wave.orbitals)))
    return wave, spans


def _parse_stream(line_iter, *, field_mode=False, source="", total_bytes=0, progress=None):
    def lines():
        for line in line_iter:
            yield (line.rstrip("\r\n")+"\n").encode()
    return _read_records(lines(), source, total_bytes, progress, field_mode=field_mode)[0]


def _make_lazy_loader(
    path: Path,
    enc: str,
    start: int,
    end: int,
    nbf: int,
    lock: threading.Lock,
    label: str,
    field_mode=False,
    revision=(),
    digest="",
) -> Callable[[], np.ndarray]:
    def _load() -> np.ndarray:
        with lock:
            try:
                with open(path, "rb") as fh:
                    fh.seek(start)
                    chunk = fh.read(max(0, end - start))
                    if (revision and _revision(path.stat()) != revision
                            or digest and hashlib.sha256(chunk).hexdigest() != digest):
                        raise MoldenError(tr("波函数文件已更改，请重新载入。"))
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
            or hdr.get("v") != _INDEX_VERSION
            or hdr.get("size") != int(total_bytes)
            or hdr.get("mtime_ns") != int(mtime_ns)
            or hdr.get("enc") != enc
            or hdr.get("hash") != _source_hash(path)
        ):
            return None
        molden = Molden(
            title=str(hdr.get("title", "")),
            complete=bool(hdr.get("complete")),
            dense=bool(hdr.get("dense")),
            spherical_d=bool(hdr.get("spherical_d", True)),
            spherical_f=bool(hdr.get("spherical_f", True)),
            source=str(path), fingerprint=hdr["hash"], revision=_revision(path.stat()),
            coefficient_step=float(hdr["step"]),
            nuclear_records=[tuple(record) for record in hdr["nuclear"]],
            spherical_g=bool(hdr["spherical_g"]), coordinate_scale=float(hdr["scale"]),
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
        mo_spans: list[tuple[int, int, str]] = []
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
            mo_spans.append((int(o[4]), int(o[5]), str(o[6])))
        if not molden.atoms or not molden.shells or not molden.orbitals:
            return None

        nbf = molden.nbf
        initial_set = _initial_mos(molden,below,above,field_mode)
        if progress is not None:
            progress(85, tr("命中偏移索引缓存，载入前线轨道系数…"))
        with open(path, "rb") as fh:
            for idx, orb in enumerate(molden.orbitals):
                checkpoint()
                start, end, digest = mo_spans[idx]
                if not 0 <= start < end <= total_bytes or idx and start < mo_spans[idx-1][1]:
                    return None
                label = orb.sym or str(orb.index + 1)
                if idx in initial_set:
                    fh.seek(start)
                    chunk = fh.read(max(0, end - start))
                    if hashlib.sha256(chunk).hexdigest() != digest:
                        return None
                    orb.coeffs = _parse_coeff_bytes(chunk, nbf, enc, field_mode)
                else:
                    orb._loader = _make_lazy_loader(
                        path, enc, start, end, nbf, molden._io_lock, label, field_mode, molden.revision, digest,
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
    mo_spans: list[tuple[int, int, str]],
) -> None:
    if total_bytes < _MOLDEN_INDEX_CACHE_MIN_BYTES:
        return
    try:
        idx_p = _molden_index_cache_path(path)
        idx_p.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "v": _INDEX_VERSION,
            "size": int(total_bytes),
            "mtime_ns": int(mtime_ns),
            "enc": enc,
            "step": molden.coefficient_step, "title": molden.title, "hash": molden.fingerprint,
            "nuclear": molden.nuclear_records, "spherical_g": molden.spherical_g,
            "scale": molden.coordinate_scale,
            "complete": molden.complete,
            "dense": molden.dense,
            "spherical_d": bool(molden.spherical_d),
            "spherical_f": bool(molden.spherical_f),
            "atoms": [[a.symbol, a.atomic_number, a.x, a.y, a.z] for a in molden.atoms],
            "shells": [[s.atom, s.l, s.exponents.tolist(), s.coeffs.tolist(), bool(s.spherical)] for s in molden.shells],
            "orbitals": [
                [o.sym, o.energy, o.occupation, o.spin, *mo_spans[i]]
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


def parse_molden(path: str | Path, *, field_mode: bool = False,
                 progress: Callable[[int, str], None] | None = None, lazy: bool = True,
                 frontier_below: int = 3, frontier_above: int = 3) -> Molden:
    p = Path(path)
    if p.suffix.lower() in (".fch",".fchk"):
        from .fchk import read_fchk
        return read_fchk(p, progress=progress, lazy=lazy, field_mode=field_mode,
                         frontier_below=frontier_below, frontier_above=frontier_above)
    try:
        checkpoint()
        st = p.stat()
        revision = _revision(st)
        enc = _detect_encoding(p)
        m = None
        lazy = lazy and enc != "utf-16"
        if lazy:
            m = _try_load_molden_index_cache(p, enc, st.st_size, st.st_mtime_ns,
                                              field_mode=field_mode, below=frontier_below,
                                              above=frontier_above, progress=progress)
        if m is None:
            with p.open("rb", buffering=1024 * 1024) as stream:
                if enc == "utf-16":
                    import io
                    m = _parse_stream(io.TextIOWrapper(stream, encoding=enc), field_mode=field_mode,
                                      source=str(p), total_bytes=st.st_size, progress=progress)
                    m.fingerprint = _source_hash(p)
                    m.revision = revision
                else:
                    m, spans = _read_records(_index_records(stream), str(p), st.st_size, progress,
                                             file=stream if lazy else None, enc=enc, revision=revision,
                                             field_mode=field_mode, below=frontier_below,
                                             above=frontier_above)
                    if lazy:
                        _save_molden_index_cache(p, enc, st.st_size, st.st_mtime_ns, m, spans)
        if revision != _revision(p.stat()):
            raise MoldenError(tr("波函数文件已更改，请重新载入。"))
        return m
    except MoldenError:
        raise
    except (OSError, UnicodeError, ValueError, OverflowError):
        raise MoldenError(tr("无法读取文件 {name}", name=p.name)) from None


def parse_molden_text(text: str, source: str = "", *,
                      progress: Callable[[int, str], None] | None = None) -> Molden:
    """从字符串解析（测试用）。"""
    return _parse_stream(text.splitlines(), source=source, total_bytes=len(text), progress=progress)


def _validate(molden: Molden) -> None:
    nbf = molden.nbf
    if not np.isfinite(molden.coords).all():
        raise MoldenError(tr("Molden 文件包含无效数值。"))
    for sh in molden.shells:
        if (not 0 <= sh.atom < len(molden.atoms) or not len(sh.coeffs)
                or len(sh.coeffs) != len(sh.exponents) or not np.all(sh.exponents > 0)
                or not np.isfinite(sh.exponents).all() or not np.isfinite(sh.coeffs).all()):
            raise MoldenError(tr("基组壳数据不完整。"))
        sh.exponents.setflags(write=False)
        sh.coeffs.setflags(write=False)
    for orb in molden.orbitals:
        if not np.isfinite(orb.occupation) or not np.isfinite(orb.energy):
            raise MoldenError(tr("Molden 文件包含无效数值。"))
        if not orb.is_loaded:
            continue
        if len(orb.coeffs) != nbf:
            raise MoldenError(
                tr("轨道系数数目与基函数不匹配"))
