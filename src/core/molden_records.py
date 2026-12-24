"""Shared Molden syntax, independent of orbital or geometry consumers."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

import numpy as np

from core.i18n import tr

BOHR_TO_ANG = 0.529177210903
SHELL_LETTERS = {k: n for n, k in enumerate("spdfg")}
_SECTIONS = re.compile(r"\[([^\]\r\n]+)\](.*)")
_FLAGS = re.compile(r"5D|6D|7F|10F|9G|15G")
_METADATA = {"sym": "sym", "ene": "energy", "spin": "spin", "occup": "occupation"}
_COEFF_LINE = re.compile(rb"[ \t]*(\d+)[ \t]+([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)[ \t]*")
_vector_reader = None


def install_reader(reader):
    """Optional native implementation, installed by the rendering adapter."""
    global _vector_reader
    _vector_reader = reader


class MoldenError(ValueError):
    """A malformed or unsupported wavefunction."""


class UnsupportedShell(MoldenError):
    pass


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


def number(token):
    try:
        value = float(token.replace("D", "E").replace("d", "e"))
        if math.isfinite(value):
            return value
    except (ValueError, OverflowError):
        pass
    raise MoldenError(tr("Molden 文件包含无效数值。"))


def atom_scale(tail):
    unit = tail.strip().casefold().strip("()").strip().replace(".", "")
    if unit in ("au", "a u", "bohr", "bohrs"):
        return BOHR_TO_ANG
    if unit in ("", "ang", "angs", "angstrom", "angstroms", "å", "ångström"):
        return 1.
    raise MoldenError(tr("无法识别 Molden 坐标单位。"))


def atom_record(line, scale, *, geometry_only=False):
    fields = line.split()
    if len(fields) < 6 and not (geometry_only and len(fields) == 4):
        raise MoldenError(tr("Molden 原子记录不完整。"))
    symbol = re.sub(r"\d+$", "", fields[0]).capitalize()
    z = 0
    if len(fields) >= 6:
        charge = number(fields[2])
        if not charge.is_integer() or not 0 <= charge <= 118:
            raise MoldenError(tr("Molden 原子序数无效。"))
        z = int(charge)
    return Atom(symbol, z, *(number(x) * scale for x in fields[-3:]))


def read_atoms(text):
    match = re.search(r"(?im)^\s*\[atoms\]([^\r\n]*)", text.lstrip("\ufeff"))
    if not match:
        raise MoldenError(tr("缺少 [Atoms] 原子块"))
    scale = atom_scale(match[1])
    result = []
    text = match.string
    end = text.find("[", match.end())
    for raw in text[match.end():end if end >= 0 else None].splitlines():
        if raw.strip():
            result.append(atom_record(raw, scale, geometry_only=True))
    if not result:
        raise MoldenError(tr("缺少 [Atoms] 原子块"))
    return result


def metadata(line):
    key, sep, value = line.partition("=")
    field = _METADATA.get(key.strip().lower())
    if not sep or not field:
        raise MoldenError(tr("Molden 轨道记录无效。"))
    value = value.strip()
    if field in ("energy", "occupation"):
        value = number(value)
    elif field == "spin":
        value = value.capitalize()
        if value not in ("Alpha", "Beta"):
            raise MoldenError(tr("请核对 Molden 轨道占据数和自旋。"))
    return field, value


def coefficients(raw, nbf):
    """Read a dense or sparse MO. Never size an array from an AO index."""
    def invalid():
        return MoldenError(tr("轨道系数数目与基函数不匹配"))
    if not raw or nbf <= 0:
        raise invalid()
    raw = raw.replace(b"D", b"E").replace(b"d", b"e")
    out = np.zeros(nbf, dtype=np.float64)
    count = _vector_reader(raw, out) if _vector_reader else None
    # from_chars can reject a legitimate subnormal that rounds to zero.
    if count is None or count < 0:
        seen = set()
        out.fill(0.)
        for row in raw.splitlines():
            if not row.strip():
                continue
            pair = _COEFF_LINE.fullmatch(row)
            if pair is None or len(pair[1]) > 16:
                raise invalid()
            index = int(pair[1])
            value = float(pair[2])
            if index in seen or not 1 <= index <= nbf or not math.isfinite(value):
                raise invalid()
            seen.add(index)
            out[index-1] = value
        count = len(seen)
    if not count:
        raise invalid()
    out.setflags(write=False)
    return out, count


class Header:
    """Collect GTO declarations before deciding the size of each shell."""
    def __init__(self, wave):
        self.wave = wave
        self.flags = {}
        self.center = -1
        self.count = 0
        self.primitives = []
        self.unit = 1.
        self.section = ""
        self.seen = False
        self.centers = {}

    def check(self):
        if self.count:
            raise MoldenError(tr("基组壳数据不完整。"))

    def enter(self, line):
        self.check()
        match = _SECTIONS.match(line)
        if not match:
            raise MoldenError(tr("Molden 区段标题无效。"))
        sec = self.section = match[1].strip().lower()
        if sec == "molden format":
            self.seen = True
        if sec == "atoms":
            self.unit = self.wave.coordinate_scale = atom_scale(match[2])
        if sec == "gto":
            self.center = -1
        flags = sec.upper().replace(" ", "")
        tags = _FLAGS.findall(flags)
        if tags and "".join(tags) == flags:
            for tag in tags:
                l = SHELL_LETTERS[tag[-1].lower()]
                spherical = tag in ("5D", "7F", "9G")
                if l in self.flags and self.flags[l] != spherical:
                    raise MoldenError(tr("Molden 基函数类型标记冲突。"))
                self.flags[l] = spherical
        return sec

    def add(self, line):
        if self.section == "title":
            self.wave.title = (self.wave.title + " " + line).strip()
        elif self.section in ("nval", "pseudo"):
            self.wave.nuclear_records.append((self.section, line))
        elif self.section == "atoms":
            index = line.split()[1:2]
            if not index or not index[0].isdecimal() or int(index[0]) in self.centers or int(index[0]) < 1:
                raise MoldenError(tr("Molden 原子编号无效或重复。"))
            self.centers[int(index[0])] = len(self.wave.atoms)
            self.wave.atoms.append(atom_record(line, self.unit))
        elif self.section == "gto":
            self._gto(line.split())

    def _gto(self, fields):
        if self.count:
            if len(fields) != 1 + len(self.labels):
                raise MoldenError(tr("基组壳数据不完整。"))
            row = [number(x) for x in fields]
            if row[0] <= 0:
                raise MoldenError(tr("高斯指数必须是有限正数。"))
            self.primitives.append(row)
            self.count -= 1
            if not self.count:
                data = np.array(self.primitives, dtype=np.float64).T.copy()
                data.setflags(write=False)
                for n, label in enumerate(self.labels, 1):
                    self.wave.shells.append(Shell(self.center, SHELL_LETTERS[label], data[0], data[n]))
                self.primitives.clear()
            return
        if fields[0].isdecimal():
            if len(fields) > 2 or len(fields) == 2 and fields[1] != "0":
                raise MoldenError(tr("无法读取 [GTO] 壳头"))
            self.center = int(fields[0])
            return
        if self.center < 1:
            raise MoldenError(tr("[GTO] 壳函数缺少原子号"))
        labels = fields[0].lower()
        if labels != "sp" and labels not in SHELL_LETTERS:
            raise UnsupportedShell(tr("暂不支持 {shell} 壳，请改用 Cube。", shell=labels[:12]))
        if len(fields) not in (2, 3) or not fields[1].isdecimal() or int(fields[1]) <= 0:
            raise MoldenError(tr("无法读取 [GTO] 壳头"))
        self.labels = labels
        self.count = int(fields[1])

    def finish(self):
        self.check()
        wave = self.wave
        if not self.seen:
            raise MoldenError(tr("缺少 [Molden Format] 文件头"))
        if not wave.atoms:
            raise MoldenError(tr("缺少 [Atoms] 原子块"))
        if not wave.shells:
            raise MoldenError(tr("缺少 [GTO] 基组块"))
        wave.spherical_d = self.flags.get(2, False)
        wave.spherical_f = self.flags.get(3, wave.spherical_d)
        wave.spherical_g = self.flags.get(4, False)
        for sh in wave.shells:
            if sh.atom not in self.centers:
                raise MoldenError(tr("Molden 基组中心编号超出范围。"))
            sh.atom = self.centers[sh.atom]
            sh.spherical = (True, True, wave.spherical_d, wave.spherical_f, wave.spherical_g)[sh.l]
