"""Nucleus-specific 1D sticks and J correlations. Input indices are always zero-based."""

from __future__ import annotations

from collections import defaultdict
import math

from core.i18n import tr
from core.nmr_reference import nucleus, reference, value


def _axes(entry):
    return (
        entry.get("f1_ppm", entry.get("y_ppm", entry.get("shift_i"))),
        entry.get("f2_ppm", entry.get("x_ppm", entry.get("shift_j"))),
    )


def _atom_name(index, element):
    return f"{element}{index + 1}" if isinstance(index, int) else element


def _axis_label(name, symbol):
    title = tr("化学位移 δ (ppm)") if symbol == "δ" else tr("屏蔽 σ (ppm)")
    return f"{name}  {title}" if name else title


def retranslate_axes(spec):
    if spec.get("is_2d"):
        a, b = spec["nuclei"]
        s1, s2 = spec["coordinates"]
        spec["xlabel"] = "F2  " + _axis_label(b, s2)
        spec["ylabel"] = "F1  " + _axis_label(a, s1)
    else:
        spec["xlabel"] = _axis_label(spec["nucleus"], spec["coordinate"])
        spec["ylabel"] = tr("相对强度 (a.u.)")


def nmr_specs(data, custom=None):
    """One spectrum per nucleus type and one correlation map per pair of compatible axes."""
    refs = custom if custom is not None else data.get("nmr_references") or {}
    indices = {}
    by_nucleus = defaultdict(list)
    for i, row in enumerate(data.get("nmr") or []):
        if row.get("isotropic") is None:
            continue
        idx = int(row.get("index", i))
        nu = nucleus(row)
        x, symbol = value(row, refs)
        if not math.isfinite(x):
            continue
        indices[idx] = x, nu, symbol
        by_nucleus[nu].append((x, idx, symbol, reference(row, refs)))
    result = {}
    for nu in sorted(by_nucleus, key=lambda key: (key not in ("H", "1H"), key)):
        rows = by_nucleus[nu]
        key = "NMR" if not result else f"NMR · {nu}"
        result[key] = dict(
            nucleus=nu,
            peaks=[(r[0], 1.0) for r in rows],
            ids=[r[1] for r in rows],
            id_kind="atom",
            unit="ppm",
            invert_x=True,
            fwhm=0.25,
            reference=rows[0][3],
            coordinate=rows[0][2],
            nmr=True,
        )
    maps = defaultdict(list)
    for entry in data.get("nmr_2d") or []:
        if not isinstance(entry, dict):
            continue
        a = entry.get("atom_a", entry.get("atom_i", entry.get("i")))
        b = entry.get("atom_b", entry.get("atom_j", entry.get("j")))
        j = entry.get("j_hz", entry.get("coupling_hz"))
        if j is None or not math.isfinite(float(j)):
            continue
        f1, f2 = _axes(entry)
        if a in indices and b in indices:
            f1, n1, s1 = indices[a]
            f2, n2, s2 = indices[b]
            # Orient heteronuclear pairs consistently, protons on the horizontal axis.
            if (n1 in ("H", "1H"), n1) > (n2 in ("H", "1H"), n2):
                a, b, n1, n2, s1, s2, f1, f2 = b, a, n2, n1, s2, s1, f2, f1
        elif f1 is not None and f2 is not None:
            n1, n2 = entry.get("element_a", ""), entry.get("element_b", "")
            s1, s2 = "δ", "δ"
        else:
            continue
        if not all(math.isfinite(float(v)) for v in (f1, f2)):
            continue
        names = "–".join(v for v in (_atom_name(a, n1), _atom_name(b, n2)) if v)
        label = f"{names}  J = {float(j):.6g} Hz".strip()
        maps[n1, n2, s1, s2].append(
            dict(
                f1=float(f1),
                f2=float(f2),
                j_hz=float(j),
                intensity=abs(float(j)),
                atom_a=a,
                atom_b=b,
                label=label,
            )
        )
    for idx, ((n1, n2, s1, s2), points) in enumerate(sorted(maps.items())):
        key = "2D NMR" if idx == 0 else f"2D NMR · {n1}/{n2}"
        result[key] = dict(
            is_2d=True,
            nmr=True,
            nuclei=(n1, n2),
            cross_peaks=points,
            coordinates=(s1, s2),
            peaks=[(p["f2"], p["intensity"]) for p in points],
            invert_x=True,
        )
    for spec in result.values():
        retranslate_axes(spec)
    return result
