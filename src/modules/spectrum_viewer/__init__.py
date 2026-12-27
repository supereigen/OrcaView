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
    tr("吸收（ESD）", _lang="zh_CN"),
    "荧光",
    "磷光",
    "XPS",
    "XAS",
)

def build_specs(data: dict, *, nmr_references=None) -> dict:
    """从中间 JSON 组装可绘制的谱集合。没有谱就返回空 dict。"""
    specs: dict[str, dict] = {}

    freqs = data.get("frequencies") or []
    ir_rows = [f for f in freqs if f.get("intensity") is not None and not f.get("imaginary")]
    if ir_rows:
        geometry=data.get("geometry")
        masses=data.get("atomic_masses") or data.get("isotope_masses")
        if geometry and masses and len(geometry)==len(masses):
            geometry=[dict(atom,mass=m) for atom,m in zip(geometry,masses)]
        specs["IR"] = {"peaks": [(f["freq"], f["intensity"]) for f in ir_rows],
                       "ids": [int(f.get("mode", i)) for i, f in enumerate(ir_rows)],
                       "id_kind": "mode", "vibrational": True,
                       "assignment_input": (geometry, data.get("normal_modes"), ir_rows),
                       "xlabel": tr("波数 (cm⁻¹)"), "fwhm": 20.0, "invert_x": True}

    raman = data.get("raman") or []
    if raman:
        specs["Raman"] = {"activity":True,"peaks": [(r["freq"], r["activity"]) for r in raman],
                          "ids": [int(r.get("mode", i)) for i, r in enumerate(raman)],
                          "id_kind": "mode", "vibrational": True,
                          "xlabel": tr("波数 (cm⁻¹)"), "fwhm": 20.0}

    from .optical import make_spec
    tables = data.get("uvvis_tables") or [{"table":1,"rows":data.get("uvvis") or []}]
    choices = [s for t in tables if (s:=make_spec(t["rows"],t["table"]))]
    if choices:
        specs["UV-Vis"] = choices[-1]
        if len(choices)>1:
            specs["UV-Vis"]["show_table"] = True
            for candidate in choices[:-1]:
                specs[f"UV-Vis · #{candidate['table']}"] = candidate

    ecd = data.get("ecd") or []
    if ecd:
        ecd_rows = [e for e in ecd if e.get("rot_strength") is not None]
        if ecd_rows:
            specs["ECD"] = {"peaks": [(e["wavelength_nm"], e["rot_strength"]) for e in ecd_rows],
                            "ids": [e.get("transition") or str(e.get("state", i + 1)) for i, e in enumerate(ecd_rows)],
                            "id_kind": "state",
                            "xlabel": tr("波长 (nm)"), "fwhm": 15.0, "signed": True}

    soc = make_spec(data.get("uvvis_soc") or [],kind="UV-Vis (SOC)")
    if soc:
        specs["UV-Vis（SOC）"] = soc

    vcd = data.get("vcd") or []
    if vcd:
        specs["VCD"] = {"peaks": [(v["freq"], v["rot_strength"]) for v in vcd],
                        "ids": [int(v.get("mode", i)) for i, v in enumerate(vcd)],
                        "id_kind": "mode", "vibrational": True,
                        "xlabel": tr("波数 (cm⁻¹)"), "fwhm": 12.0, "signed": True}

    from .nmr import nmr_specs
    specs.update(nmr_specs(data,nmr_references))

    fluor = data.get("fluorescence") or []
    if fluor:
        specs["荧光"] = {"fluorescence":True,"peaks": [(f.get("wavelength_nm") or 1.e7/f["energy_cm"],
                                    f.get("intensity", 0.0)) for f in fluor if f.get("wavelength_nm") or (f.get("energy_cm") or 0)>0],
                         "xlabel": tr("发射波长 (nm)"), "fwhm": 18.0}

    phos = (data.get("phosphorescence") or {}).get("peaks") or []
    if phos:
        specs["磷光"] = {"peaks": [(f.get("wavelength_nm") or 1.e7/f["energy_cm"],
                                    f.get("intensity", 0.0)) for f in phos if f.get("wavelength_nm") or (f.get("energy_cm") or 0)>0],
                         "xlabel": tr("发射波长 (nm)"), "fwhm": 18.0}

    xps = data.get("xps") or []
    if xps:
        specs["XPS"] = {"peaks": [(x["binding_ev"], x.get("intensity", 1.0)) for x in xps],
                        "xlabel": tr("结合能 (eV)"), "fwhm": 1.0}

    xas = data.get("xas") or []
    if xas:
        specs["XAS"] = {"peaks": [(x["energy_ev"], x.get("fosc", 1.0)) for x in xas],
                        "xlabel": tr("光子能量 (eV)"), "fwhm": 1.5}

    from .sampled import attach
    attach(specs, data)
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
