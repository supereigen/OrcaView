# -*- coding: utf-8 -*-
"""parsing.versions —— ORCA 版本差异规则（版本嗅探）。"""
from __future__ import annotations

import re
from dataclasses import dataclass

from core.i18n import tr


@dataclass
class VersionRule:
    orca_version: str
    display: str
    energy_re: str = r"FINAL SINGLE POINT ENERGY\s+(-?\d+\.\d+)"
    geometry_marker: str = "CARTESIAN COORDINATES (ANGSTROEM)"
    notes: str = ""


REGISTRY: dict[str, VersionRule] = {
    "3": VersionRule("3", "ORCA 3.x", notes="老版本；CARTESIAN 块格式与 4.x 相同。"),
    "4": VersionRule("4", "ORCA 4.x", notes="4.2 常见；FINAL SINGLE POINT ENERGY 行已定型。"),
    "5": VersionRule("5", "ORCA 5.x", notes="5.0/5.1；引入更长的版本串（含 git hash），正则不变。"),
    "6": VersionRule("6", "ORCA 6.x", notes="6.0/6.1；支持 UTF-16/UTF-8 双编码自动探测。"),
    "7": VersionRule("7", "ORCA 7.x", notes=tr("7.0+；支持 Skala/g-xTB/SURFF/SmartSCF/CI-OPT 等新特性。")),
}


def sniff_version(text_head: str) -> str | None:
    m = re.search(r"Program Version\s+(\d+)", text_head)
    return m.group(1) if m else None


def rule_for(major: str | None) -> VersionRule:
    if major in REGISTRY:
        return REGISTRY[major]
    return VersionRule(major or "?", f"ORCA {major or '?'}.x",
                       notes="未登记版本，按基线规则解析。")
