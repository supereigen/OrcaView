"""ORCA ESD spectra. Keep sampled densities separate from transition sticks."""

from __future__ import annotations

import math
from pathlib import Path
import re

from .absorption import HC, number
from .cancellation import parsing_checkpoint
from .i18n import tr

NAME = re.compile(r"(?i)\.spectrum(?:\.root(\d+))?$")
# Stable result keys, translated at paint time after any language change.
KINDS = {
    "ABS": tr("吸收（ESD）", _lang="zh_CN"),
    "FLUOR": tr("荧光", _lang="zh_CN"),
    "PHOSP": tr("磷光", _lang="zh_CN"),
    "": "ESD",
}
UNITS = ("cm⁻¹", "nm", "eV")


def kind(text):
    m = re.search(r"(?i)\bESD\s*\(\s*(ABS|FLUOR|PHOSP)\s*\)", text)
    return m[1].upper() if m else ""


def coordinate(x, source, target):
    """Relabel the abscissa. No Jacobian or intensity rescaling is implied."""
    if source not in UNITS or target not in UNITS or not math.isfinite(x):
        raise ValueError(tr("不支持的光谱坐标。"))
    if source == target:
        return x
    if x <= 0 and "nm" in (source, target):
        raise ValueError(tr("波长换算要求正能量。"))
    cm = 1e7 / x if source == "nm" else x * 1e7 / HC if source == "eV" else x
    return 1e7 / cm if target == "nm" else cm * HC / 1e7 if target == "eV" else cm


def axis_unit(header, fallback=None):
    units = set()
    if re.search(r"(?i)\bcm\s*(?:\^|\*\*)?[-−]?1\b|cm⁻¹|wavenumber", header):
        units.add("cm⁻¹")
    if re.search(r"(?i)\bnm\b|wavelength", header):
        units.add("nm")
    if re.search(r"(?i)\bev\b", header):
        units.add("eV")
    if len(units) > 1:
        raise ValueError(tr("光谱横轴单位有冲突。"))
    return next(iter(units), fallback)


def _columns(line):
    s = line.strip(" \t#;!")
    s = re.sub(r"(?i)(?:\[|\()\s*(?:cm(?:\^|\*\*)?[-−]?1|cm⁻¹|nm|eV|a\.?u\.?)\s*[\]\)]", "", s)
    s = re.sub(r"(?i)\bTotal\s+Spectrum\b", "TotalSpectrum", s)
    s = re.sub(r"(?i)\bIntensity[ \t]+(FC|HT)\b", r"Intensity\1", s)
    tokens = [x.lower().replace("_", "") for x in re.split(r"[\s,;]+", s.strip())]
    if not tokens or tokens[0] not in ("energy", "wavenumber", "wavelength", "cm-1", "nm", "ev", "cm⁻¹"):
        return None
    if tokens[0] == "energy" and len(tokens) >= 3 and tokens[1] in ("ev", "cm-1", "cm⁻¹", "nm"):
        tokens.pop(1)
    names = {
        "totalspectrum": "total",
        "total": "total",
        "intensity": "total",
        "intensityfc": "FC",
        "intensityht": "HT",
        "fc": "FC",
        "ht": "HT",
    }
    labels = [names.get(key) for key in tokens[1:]]
    if "total" not in labels or None in labels or len(set(labels)) != len(labels):
        return None
    return labels


def read_spectrum(path):
    """Parse one complete, monotonically sampled ORCA spectrum by column name."""
    path = Path(path)
    before = path.stat()
    if before.st_size > 128 * 1024**2:
        raise ValueError(tr("光谱文件超过 128 MiB。"))
    with path.open("rb") as f:
        enc = "utf-16" if f.read(2) in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
    header = None
    values = {}
    x = []
    direction = 0
    unit = None
    with path.open("r", encoding=enc, errors="replace") as f:
        for lineno, raw in enumerate(f, 1):
            if lineno % 1024 == 1:
                parsing_checkpoint()
            row = raw.strip()
            if not row or not row.strip("=-* "):
                continue
            if header is None:
                header = _columns(row)
                if not header:
                    if lineno < 40 and row.startswith(("#", "!", ";")):
                        continue
                    raise ValueError(tr("缺少 ESD 能量和总谱列。"))
                unit = axis_unit(row, "cm⁻¹")
                values = {k: [] for k in header}
                continue
            if row.startswith(("#", "!", ";")):
                continue
            fields = [number(t) for t in row.replace(",", " ").split()]
            if len(fields) != len(header) + 1 or None in fields or (unit == "nm" and fields[0] <= 0):
                raise ValueError(tr("光谱第 {n} 行数据无效。", n=lineno))
            if x:
                dx = fields[0] - x[-1]
                if not dx or (direction and dx * direction < 0):
                    raise ValueError(tr("光谱第 {n} 行坐标不连续。", n=lineno))
                direction = 1 if dx > 0 else -1
            x.append(fields[0])
            for k, y in zip(header, fields[1:]):
                values[k].append(y)
    after = path.stat()
    if len(x) < 2 or (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError(tr("光谱数据不完整或仍在写入。"))
    root = NAME.search(path.name)
    return dict(
        file=path.name,
        unit=unit,
        x=x,
        components=values,
        root=int(root[1]) if root and root[1] else None,
    )


def curve_points(curve, component, unit):
    source = curve["unit"]
    if source != unit and "nm" in (source, unit) and min(curve["x"]) <= 0:
        raise ValueError(tr("波长换算要求正能量。"))
    return [(coordinate(x, source, unit), y) for x, y in zip(curve["x"], curve["components"][component])]


def read_companions(result, output):
    """Only consider local siblings from the active ESD calculation."""
    esd = result.get("esd")
    if not esd:
        return
    result.pop("esd_curves", None)
    output = Path(output)
    recorded = [Path(s.replace("\\", "/")).name for s in esd.get("files", [])]
    state = esd["state"] = esd.get("status", "missing")
    if state in ("running", "failed"):
        return
    try:
        stamp = output.stat().st_mtime
        expected = output.with_suffix(".spectrum").name
        directory = output.parent
        candidates = [n for n in dict.fromkeys(recorded + [expected]) if NAME.search(n)]
        associated = []
        for filename in candidates:
            if any(ch in filename for ch in '<>:|?*"\0'):
                continue
            p = directory / filename
            if p.is_file():
                associated.append(p)
        if associated:
            # The explicitly recorded name wins over a different fallback basename.
            preferred = [p for p in associated if p.name in recorded]
            associated = preferred or associated[:1]
        prefixes = {re.sub(r"(?i)\.root\d+$", "", n).casefold() for n in (recorded or [expected])}
        roots = [
            f
            for f in directory.iterdir()
            if NAME.search(f.name)
            and NAME.search(f.name)[1]
            and f.name.rsplit(".", 1)[0].casefold() in prefixes
        ]
        associated.extend(sorted(roots, key=lambda p: int(NAME.search(p.name)[1])))
        curves = []
        rejected = 0
        for path in dict.fromkeys(associated):
            parsing_checkpoint()
            try:
                if (
                    path.is_symlink()
                    or path.resolve().parent != directory.resolve()
                    or abs(path.stat().st_mtime - stamp) > 120
                ):
                    rejected += 1
                    continue
                curve = read_spectrum(path)
                declared = esd.get("root_files", {}).get(path.name)
                if declared is not None and curve["root"] is None:
                    curve["root"] = declared
                curves.append(curve)
            except (OSError, ValueError):
                rejected += 1
        if curves:
            result["esd_curves"] = curves
            esd["state"] = "partial" if rejected or len(set(recorded)) > len(curves) else "ready"
        elif rejected:
            esd["state"] = "mismatch"
        elif recorded:
            esd["state"] = "missing"
    except OSError:
        esd["state"] = "missing"
