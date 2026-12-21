# -*- coding: utf-8 -*-
"""spectrum_viewer —— 全谱种交互式光谱图（Origin 级绘图 + file_output 矢量/图像/数据导出）。

支持谱种（任务书 4.12.3）：
- IR（红外，含吸光度/透过率 %T）、Raman（拉曼）、UV-Vis（紫外-可见）、ECD（电子圆二色谱）、
  VCD（振动圆二色谱）、NMR（1D/2D 核磁）、荧光（Fluorescence / ESD）、XPS、XAS。
- 界面默认把当前文件有数据的光谱排在首位，其余无数据光谱置灰列出。
- 导出统一经由 file_output：PNG / BMP / TIFF / JPG / PDF（真矢量）及 CSV / TXT。
"""
from __future__ import annotations

from core.i18n import tr

__version__ = "0.2.0"

MODULE_INFO = {
    "id": "spectrum_viewer",
    "name": "光谱显示",
    "category": "spectroscopy",
    "version": __version__,
    "right_panel_priority": 60,
}

# 全谱种顺序（无数据的条目会在下拉框里置灰列出）
ALL_SPECTRUM_TYPES: tuple[str, ...] = (
    "IR",
    "Raman",
    "UV-Vis",
    "ECD",
    "UV-Vis（SOC）",
    "VCD",
    "NMR",
    "2D NMR",
    "荧光",
    "磷光",
    "XPS",
    "XAS",
)

_NMR_REF = {"H": 31.8, "C": 182.5, "N": 245.0, "F": 188.7,
            "O": 283.0, "Si": 368.5, "P": 328.0, "B": 96.0}

# 未计算谱种提示（不再输出命令行关键词教程，统一引导一键生成输入文件）
SPEC_HINTS: dict[str, str] = {
    name: "当前文件未计算此光谱，可点击右侧按钮一键生成对应输入文件"
    for name in ALL_SPECTRUM_TYPES
}


def build_specs(data: dict) -> dict:
    """从中间 JSON 组装可绘制的谱集合。没有谱就返回空 dict。"""
    specs: dict[str, dict] = {}

    freqs = data.get("frequencies") or []
    ir_rows = [f for f in freqs if f.get("intensity") is not None and not f.get("imaginary")]
    if ir_rows:
        specs["IR"] = {"peaks": [(f["freq"], f["intensity"]) for f in ir_rows],
                       "ids": [int(f.get("mode", i)) for i, f in enumerate(ir_rows)],
                       "id_kind": "mode", "vibrational": True,
                       "assignment_input": (data.get("geometry"), data.get("normal_modes"), ir_rows),
                       "xlabel": tr("波数 (cm⁻¹)"), "fwhm": 20.0, "invert_x": True}

    raman = data.get("raman") or []
    if raman:
        specs["Raman"] = {"peaks": [(r["freq"], r["activity"]) for r in raman],
                          "ids": [int(r.get("mode", i)) for i, r in enumerate(raman)],
                          "id_kind": "mode", "vibrational": True,
                          "xlabel": tr("波数 (cm⁻¹)"), "fwhm": 20.0}

    uv = data.get("uvvis") or []
    if uv:
        uv_rows = [u for u in uv if u.get("fosc") is not None]
        if uv_rows:
            specs["UV-Vis"] = {"peaks": [(u["wavelength_nm"], u["fosc"]) for u in uv_rows],
                               "ids": [str(u.get("transition", i + 1)) for i, u in enumerate(uv_rows)],
                               "id_kind": "state",
                               "xlabel": tr("波长 (nm)"), "fwhm": 15.0}

    ecd = data.get("ecd") or []
    if ecd:
        ecd_rows = [e for e in ecd if e.get("rot_strength") is not None]
        if ecd_rows:
            specs["ECD"] = {"peaks": [(e["wavelength_nm"], e["rot_strength"]) for e in ecd_rows],
                            "ids": [str(e.get("state", i + 1)) for i, e in enumerate(ecd_rows)],
                            "id_kind": "state",
                            "xlabel": tr("波长 (nm)"), "fwhm": 15.0, "signed": True}

    soc = [u for u in (data.get("uvvis_soc") or []) if u.get("fosc") is not None]
    if soc:
        specs["UV-Vis（SOC）"] = {"peaks": [(u["wavelength_nm"], u["fosc"]) for u in soc],
                                 "ids": [str(u.get("transition", i + 1)) for i, u in enumerate(soc)],
                                 "id_kind": "state",
                                 "xlabel": tr("波长 (nm)"), "fwhm": 15.0}

    vcd = data.get("vcd") or []
    if vcd:
        specs["VCD"] = {"peaks": [(v["freq"], v["rot_strength"]) for v in vcd],
                        "ids": [int(v.get("mode", i)) for i, v in enumerate(vcd)],
                        "id_kind": "mode", "vibrational": True,
                        "xlabel": tr("波数 (cm⁻¹)"), "fwhm": 12.0, "signed": True}

    nmr = data.get("nmr") or []
    shift_by_idx: dict[int, tuple[float, str]] = {}
    if nmr:
        nmr_peaks = []
        nmr_ids = []
        for idx_r, row in enumerate(nmr):
            el = row.get("element", "")
            iso = row.get("isotropic")
            if iso is None:
                continue
            shift = _NMR_REF.get(el, 0.0) - float(iso) if el in _NMR_REF else float(iso)
            nmr_peaks.append((shift, 1.0))
            atom_idx = int(row.get("index", idx_r))
            nmr_ids.append(atom_idx)
            shift_by_idx[atom_idx] = (shift, el)
        if nmr_peaks:
            specs["NMR"] = {"peaks": nmr_peaks, "ids": nmr_ids, "id_kind": "atom",
                            "xlabel": tr("化学位移 δ (ppm)"),
                            "fwhm": 0.25, "invert_x": True, "nmr_2d": data.get("nmr_2d") or []}

    nmr2d_raw = data.get("nmr_2d") or []
    if nmr2d_raw:
        cross_peaks: list[dict] = []
        for item in nmr2d_raw:
            if not isinstance(item, dict):
                continue
            f1 = item.get("f1_ppm", item.get("x_ppm", item.get("shift_i")))
            f2 = item.get("f2_ppm", item.get("y_ppm", item.get("shift_j")))
            j_val = item.get("j_hz", item.get("coupling_hz", item.get("intensity", 1.0)))
            if (f1 is None or f2 is None) and shift_by_idx:
                ai = item.get("atom_i", item.get("i"))
                aj = item.get("atom_j", item.get("j"))
                if ai in shift_by_idx and aj in shift_by_idx:
                    f1 = shift_by_idx[ai][0]
                    f2 = shift_by_idx[aj][0]
            if f1 is not None and f2 is not None:
                lbl = item.get("label") or f"J={float(j_val):.1f} Hz"
                cross_peaks.append({
                    "f1": float(f1), "f2": float(f2),
                    "intensity": abs(float(j_val or 1.0)), "label": str(lbl),
                })
        if cross_peaks:
            specs["2D NMR"] = {
                "is_2d": True,
                "cross_peaks": cross_peaks,
                "peaks": [(p["f1"], p["intensity"]) for p in cross_peaks],
                "xlabel": tr("F2 化学位移 δ (ppm)"),
                "ylabel": tr("F1 化学位移 δ (ppm)"),
                "invert_x": True,
            }

    fluor = data.get("fluorescence") or []
    if fluor:
        specs["荧光"] = {"peaks": [(f.get("wavelength_nm", f.get("energy_cm", 0.0)),
                                    f.get("intensity", 0.0)) for f in fluor],
                         "xlabel": tr("发射波长 (nm)"), "fwhm": 18.0}

    phos = (data.get("phosphorescence") or {}).get("peaks") or []
    if phos:
        specs["磷光"] = {"peaks": [(f.get("wavelength_nm", f.get("energy_cm", 0.0)),
                                    f.get("intensity", 0.0)) for f in phos],
                         "xlabel": tr("发射波长 (nm)"), "fwhm": 18.0}

    xps = data.get("xps") or []
    if xps:
        specs["XPS"] = {"peaks": [(x["binding_ev"], x.get("intensity", 1.0)) for x in xps],
                        "xlabel": tr("结合能 (eV)"), "fwhm": 1.0}

    xas = data.get("xas") or []
    if xas:
        specs["XAS"] = {"peaks": [(x["energy_ev"], x.get("fosc", 1.0)) for x in xas],
                        "xlabel": tr("光子能量 (eV)"), "fwhm": 1.5}

    return specs


def open_window(specs: dict, parent=None, start: str | None = None):
    from modules.spectrum_viewer.window import SpectrumWindow
    win = SpectrumWindow(specs, parent=parent, start=start)
    win.show()
    return win


__all__ = ["MODULE_INFO", "ALL_SPECTRUM_TYPES", "build_specs", "open_window",
           "SpectrumWindow", "SpectrumPlot"]


def __getattr__(name: str):
    if name == "SpectrumWindow":
        from modules.spectrum_viewer.window import SpectrumWindow
        return SpectrumWindow
    if name == "SpectrumPlot":
        from modules.spectrum_viewer.window import SpectrumPlot
        return SpectrumPlot
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
