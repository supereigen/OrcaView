# -*- coding: utf-8 -*-
"""parsing.thermochemistry —— ORCA 热化学块解析（含自由能/焓校正，供热力学组合计算使用）。"""
from __future__ import annotations

import re

_HEADING = re.compile(r"^[ \t]*THERMOCHEMISTRY(?:[ \t]+AT[ \t]+[^\r\n]+)?[ \t]*\r?$", re.M | re.I)
_NUMBER = r"([-+]?\d+(?:\.\d*)?(?:[EeDd][-+]?\d+)?)"
_EH_J_MOL = 2_625_499.638
_POINT_GROUP = re.compile(r"Point\s+Group:\s*([^\s,]+)\s*,\s*Symmetry\s+Number:\s*(\d+)", re.I)


def _find(block: str, label: str, unit: str) -> float | None:
    match = re.search(
        rf"^[ \t]*{label}[ \t]*\.{{2,}}[ \t]*{_NUMBER}[ \t]+{unit}\b",
        block, re.M | re.I,
    )
    return float(match.group(1).upper().replace("D", "E")) if match else None


def parse_thermochemistry(text: str) -> list[dict]:
    headings = list(_HEADING.finditer(text))
    results: list[dict] = []
    for index, heading in enumerate(headings):
        end = min(len(text), heading.end() + 32_000)
        if index + 1 < len(headings):
            end = min(end, headings[index + 1].start())
        block = text[heading.end():end].split("ORCA TERMINATED", 1)[0]
        temperature = _find(block, "Temperature", "K")
        entropy_term = _find(block, "Final entropy term", "Eh")
        if entropy_term is None:
            correction = _find(block, "Total entropy correction", "Eh")
            entropy_term = -correction if correction is not None else None

        elec = _find(block, "Electronic energy", "Eh")
        zpe = _find(block, "Zero point energy", "Eh")
        inner_u = _find(block, "Total thermal energy", "Eh")
        enthalpy = _find(block, "Total Enthalpy", "Eh")
        gibbs = _find(block, "Final Gibbs free energy", "Eh")
        g_corr = _find(block, "G-E\\(el\\)", "Eh")
        if g_corr is None and gibbs is not None and elec is not None:
            g_corr = gibbs - elec
        h_corr = (enthalpy - elec) if (enthalpy is not None and elec is not None) else None

        flag = re.search(r"(?im)^\s*Quasi[ -]?RRHO\s*\.{2,}\s*(True|False|Yes|No|On|Off)\b", block)
        quasi = (
            (flag[1].lower() in ("true", "yes", "on"))
            if flag
            else (True if re.search(r"(?i)entropy computed according to the QRRHO", block) else None)
        )
        ref=re.search(r"(?i)reference frequency(?: of)?\s*(?:\.{2,}|=)?\s*"+_NUMBER+r"\s*cm",block)
        result = {
            "qrrho":quasi,"qrrho_reference_cm":float(ref[1]) if ref else None,
            "cutoff_cm":_find(block,r"Cut[ -]?Off Frequency","cm"),
            "temperature_k": temperature,
            "pressure_atm": _find(block, "Pressure", "atm"),
            "electronic_energy_eh": elec,
            "zpe_eh": zpe,
            "inner_energy_eh": inner_u,
            "enthalpy_eh": enthalpy,
            "enthalpy_corr_eh": h_corr,
            "entropy_j_mol_k": (entropy_term * _EH_J_MOL / temperature
                                if entropy_term is not None and temperature else None),
            "entropy_term_eh": entropy_term,
            "gibbs_eh": gibbs,
            "gibbs_corr_eh": g_corr,
            "point_group": None,
            "symmetry_number": None,
        }
        pg = _POINT_GROUP.search(block)
        if pg:
            result["point_group"] = pg.group(1)
            result["symmetry_number"] = int(pg.group(2))
        if any(result[key] is not None for key in
               ("zpe_eh", "enthalpy_eh", "entropy_j_mol_k", "gibbs_eh")):
            results.append(result)
    return results


def parse_thermochemistry_mmap(mm, encoding: str, start=0, stop=None) -> list[dict]:
    stop = len(mm) if stop is None else stop
    marker = "THERMOCHEMISTRY".encode(encoding)
    results: list[dict] = []
    offset = mm.find(marker, start, stop)
    while offset >= 0:
        next_offset = mm.find(marker, offset + len(marker), stop)
        end = min(stop, offset + (64_000 if encoding.startswith("utf-16") else 32_000))
        if next_offset >= 0:
            end = min(end, next_offset)
        results.extend(parse_thermochemistry(mm[offset:end].decode(encoding, errors="replace")))
        offset = next_offset
    return results
