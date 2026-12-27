"""Nucleus-specific 1D sticks and J correlations. Input indices are always zero-based."""

from __future__ import annotations

from collections import defaultdict
import math

from core.i18n import tr
from core.nmr_reference import nucleus, reference, value, display, normalize
from . import nmr_lines, nmr_spin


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
        spec["xlabel"] = _axis_label(display(spec["nucleus"]), spec["coordinate"])
        spec["ylabel"] = tr("相对强度 (a.u.)")


def set_lines(spec, lines):
    spec["lines"] = tuple(lines)
    spec["peaks"] = [(line.ppm, line.area) for line in lines]
    spec["ids"] = [line.atoms[0] if len(line.atoms) == 1 else line.atoms for line in lines]
    spec["fwhm"] = nmr_lines.effective(nmr_lines.widths(spec["nucleus"], spec["options"]))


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
        by_nucleus[nu].append((x, idx, symbol, reference(row, refs), float(row["isotropic"])))
    result = {}
    system = nmr_spin.spin_system(data, indices) if indices else None
    imported = {normalize(k): v for k, v in (data.get("nmr_transitions") or {}).items()}
    for nu in sorted(set(by_nucleus) | set(imported), key=lambda key: (key != "H", key)):
        rows = by_nucleus[nu]
        key = "NMR" if not result else f"NMR · {nu}"
        source = imported.get(nu)
        custom_frequency = (data.get("nmr_observation_mhz") or {}).get(nu)
        options = nmr_lines.settings_for(nu, nominal=data.get("nmr_field") or 400., actual=custom_frequency)
        if source:
            lines = tuple(nmr_spin.Line(x, area, (atom,), "recorded") for atom, x, area in source["rows"])
            options["mode"] = "recorded"
        else:
            lines = tuple(nmr_spin.Line(x, 1., (atom,)) for x, atom, *_ in rows)
        spec = result[key] = dict(
            nucleus=nu, atom_rows=tuple(rows), system=system, options=options,
            id_kind="atom", unit="ppm", invert_x=True, nmr=True,
            reference=source["reference"] if source else rows[0][3],
            coordinate="δ" if source else rows[0][2],
            coalescence=data.get("nmr_coalescence"), recorded=bool(source),
            approximate=bool(not source and nu not in refs and rows[0][3] is not None),
            coupling_source=(data.get("nmr_status") or {}).get("paired_file"),
        )
        set_lines(spec, lines)
    maps = defaultdict(list)
    allowed={(a,b):coupling for a,b,coupling in system.couplings} if system else {}
    for entry in data.get("nmr_2d") or []:
        if not isinstance(entry, dict):
            continue
        a = entry.get("atom_a", entry.get("atom_i", entry.get("i")))
        b = entry.get("atom_b", entry.get("atom_j", entry.get("j")))
        j = entry.get("j_hz", entry.get("coupling_hz"))
        try:
            j=float(j)
        except (ValueError, TypeError):
            continue
        if not math.isfinite(j) or entry.get("computed") is False or entry.get("completed") is False:
            continue
        f1, f2 = _axes(entry)
        if a in indices and b in indices:
            key=tuple(sorted((a,b)))
            if key not in allowed or not math.isclose(allowed[key],j,abs_tol=1.e-8):
                continue
            allowed.pop(key)
            f1, n1, s1 = indices[a]
            f2, n2, s2 = indices[b]
            # Orient heteronuclear pairs consistently, protons on the horizontal axis.
            if (n1 in ("H", "1H"), n1) > (n2 in ("H", "1H"), n2):
                a, b, n1, n2, s1, s2, f1, f2 = b, a, n2, n1, s2, s1, f2, f1
        elif a is None and b is None and f1 is not None and f2 is not None:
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
