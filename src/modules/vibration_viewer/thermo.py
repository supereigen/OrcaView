"""基于理想气体、刚性转子和谐振子的振动热化学计算。"""
from __future__ import annotations

from dataclasses import dataclass, replace
from math import exp, expm1, fsum, isfinite, log, pi
from numbers import Integral, Real

import numpy as np

from core.elements import atomic_mass


# CODATA 2018 及 SI 单位换算。
_PLANCK = 6.62607015e-34
_BOLTZMANN = 1.380649e-23
_AVOGADRO = 6.02214076e23
_LIGHT_CM_S = 2.99792458e10
_AMU_KG = 1.66053906660e-27
_ATM_PA = 101_325.0
_EH_J_MOL = 2_625_499.6394799
_EH_KCAL_MOL = _EH_J_MOL / 4184.0
_R = _BOLTZMANN * _AVOGADRO
_WAVENUMBER_K = _PLANCK * _LIGHT_CM_S / _BOLTZMANN
_WAVENUMBER_EH = _R * _WAVENUMBER_K / _EH_J_MOL
_ROTATION_K_AMU_A2 = _PLANCK**2 / (8 * pi**2 * _BOLTZMANN * _AMU_KG * 1e-20)
_GRIMME_B_AV = 1e-44  # kg·m²
_ROTOR_MOMENT_WAVENUMBER = _PLANCK / (8 * pi**2 * _LIGHT_CM_S)

# 由计算谐振频率拟合实验基频的因子，见 Scott 与 Radom 的表 1。
_SCOTT_RADOM = "Scott 与 Radom，J. Phys. Chem. 1996，100，16502，表 1"
COMMON_SCALE_FACTORS: list[tuple[str, float, str]] = [
    ("不缩放", 1.0, ""),
    ("HF/3-21G", 0.9085, _SCOTT_RADOM),
    ("HF/6-31G(d)", 0.8953, _SCOTT_RADOM),
    ("HF/6-31G(d,p)", 0.8992, _SCOTT_RADOM),
    ("MP2（冻结芯）/6-31G(d)", 0.9434, _SCOTT_RADOM),
    ("MP2（全电子）/6-31G(d)", 0.9427, _SCOTT_RADOM),
    ("BLYP/6-31G(d)", 0.9945, _SCOTT_RADOM),
    ("B3LYP/6-31G(d)", 0.9614, _SCOTT_RADOM),
]


@dataclass
class ThermoSettings:
    """温度以 K 计，压力以 atm 计，浓度以 mol/L 计，截止频率以 cm⁻¹ 计。

    指定浓度时按该浓度计算标准态平动熵。未指定零点能校正因子时沿用频率校正因子。
    低频处理可选谐振子（harmonic）、频率提升（raise）、准 RRHO（grimme），
    或附加热振动能阻尼的准 RRHO（grimme_hg）。
    """

    temperature: float = 298.15
    pressure_atm: float = 1.0
    concentration_molar: float | None = None
    freq_scale: float = 1.0
    zpe_scale: float | None = None
    lowfreq: str = "harmonic"
    lowfreq_cutoff: float = 100.0
    rotor_moment: float | None = None
    minimum_frequency: float = 0.
    imag_as_real_below: float = 0.0
    symmetry_number: int | None = None
    spin_multiplicity: int = 1
    linear: bool | None = None


@dataclass
class ModeContribution:
    """单个模式的贡献。热振动内能 u_eh 不含零点能。"""

    index: int
    freq_input: float
    freq_used: float
    treatment: str
    zpe_eh: float
    u_eh: float
    s_j_mol_k: float
    cv_j_mol_k: float


@dataclass
class ThermoResult:
    """能量以 Eh 计，熵和定容热容以 J/(mol·K) 计。"""

    settings: ThermoSettings
    mass_amu: float
    moments_amu_a2: tuple[float, float, float]
    linear: bool
    rot_temperatures_k: tuple[float, ...]
    zpe_eh: float
    u_trans: float
    u_rot: float
    u_vib: float
    u_elec: float
    s_trans: float
    s_rot: float
    s_vib: float
    s_elec: float
    cv_trans: float
    cv_rot: float
    cv_vib: float
    cv_elec: float
    u_corr_eh: float
    h_corr_eh: float
    ts_eh: float
    g_corr_eh: float
    electronic_energy_eh: float | None
    totals: dict[str, float | None]
    modes: list[ModeContribution]
    n_ignored_imag: int

    def summary_rows(self) -> list[tuple[str, str, str]]:
        energies = (
            ("零点能 ZPE", self.zpe_eh),
            ("内能校正 U", self.u_corr_eh),
            ("焓校正 H", self.h_corr_eh),
            ("吉布斯自由能校正 G", self.g_corr_eh),
            ("熵项 T·S", self.ts_eh),
        )
        entropies_and_cv = (
            ("总熵 S", self.s_trans + self.s_rot + self.s_vib + self.s_elec),
            ("平动熵", self.s_trans),
            ("转动熵", self.s_rot),
            ("振动熵", self.s_vib),
            ("电子熵", self.s_elec),
            ("定容热容 Cv", self.cv_trans + self.cv_rot + self.cv_vib + self.cv_elec),
        )
        rows = [(label, f"{energy * _EH_KCAL_MOL:.3f} kcal/mol", f"{energy:.6f} Eh")
                for label, energy in energies]
        rows.extend((label, f"{value:.3f} J/(mol·K)", "") for label, value in entropies_and_cv)
        return rows


def _is_finite_real(value) -> bool:
    return isinstance(value, Real) and not isinstance(value, bool) and isfinite(value)


def _validate_settings(settings: ThermoSettings) -> None:
    positive = [
        ("温度", settings.temperature),
        ("压力", settings.pressure_atm),
        ("频率校正因子", settings.freq_scale),
    ]
    if settings.concentration_molar is not None:
        positive.append(("标准态浓度", settings.concentration_molar))
    if settings.zpe_scale is not None:
        positive.append(("零点能校正因子", settings.zpe_scale))
    for label, value in positive:
        if not _is_finite_real(value) or value <= 0:
            raise ValueError(f"{label}必须为有限正数。")

    for label, value in (("低频截止频率", settings.lowfreq_cutoff),
                         ("虚频转换阈值", settings.imag_as_real_below)):
        if not _is_finite_real(value) or value < 0:
            raise ValueError(f"{label}必须为有限非负数。")
    if settings.rotor_moment is not None and (
        not _is_finite_real(settings.rotor_moment) or settings.rotor_moment <= 0
    ):
        raise ValueError("Invalid rotor moment")
    if not _is_finite_real(settings.minimum_frequency) or settings.minimum_frequency < 0:
        raise ValueError("Invalid minimum frequency")
    if settings.lowfreq not in ("harmonic", "raise", "grimme", "grimme_hg","molecular"):
        raise ValueError("低频处理方式无效。")

    symmetry = 1 if settings.symmetry_number is None else settings.symmetry_number
    for label, value in (("转动对称数", symmetry), ("自旋多重度", settings.spin_multiplicity)):
        if not isinstance(value, Integral) or isinstance(value, bool) or value < 1:
            raise ValueError(f"{label}必须为正整数。")
    if settings.linear is not None and not isinstance(settings.linear, (bool, np.bool_)):
        raise ValueError("线性分子选项必须为布尔值或设为自动判定。")


def _mass_and_moments(
    symbols: list[str], coords, masses=None,
) -> tuple[float, tuple[float, float, float]]:
    if not symbols:
        raise ValueError("至少需要一个原子。")
    try:
        positions = np.asarray(coords, dtype=float)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("原子坐标必须是有限的三维数值。") from exc
    if positions.shape != (len(symbols), 3) or not np.isfinite(positions).all():
        raise ValueError("原子坐标必须与元素列表一一对应，且为有限的三维数值。")
    if masses is not None and len(masses) == len(symbols):
        masses = np.array([float(m) for m in masses])   # 同位素质量（如 .hess 中给出）
    else:
        masses = np.array([atomic_mass(symbol) for symbol in symbols])
    if np.any(masses <= 0):
        raise ValueError("元素列表中含有无法确定原子质量的元素。")

    mass = float(masses.sum())
    if len(symbols) == 1:
        return mass, (0.0, 0.0, 0.0)

    positions = positions - positions[0]
    centered = positions - np.average(positions, axis=0, weights=masses)
    weighted = centered * np.sqrt(masses[:, None])
    gram = weighted.T @ weighted
    inertia = np.trace(gram) * np.eye(3) - gram
    smallest, middle, largest = np.linalg.eigvalsh(inertia).tolist()
    return mass, (max(0.0, smallest), middle, largest)


def _rotation(
    moments: tuple[float, float, float], n_atoms: int, settings: ThermoSettings,
) -> tuple[bool, tuple[float, ...], float, float]:
    if n_atoms == 1:
        return False, (), 0.0, 0.0

    smallest, middle, largest = moments
    if largest <= 0.0:
        raise ValueError("原子坐标重合，无法计算转动热化学性质。")
    linear = (smallest <= 1e-8 * largest if settings.linear is None
              else bool(settings.linear))
    log_temperature = log(settings.temperature)
    log_symmetry = log(settings.symmetry_number or 1)
    if linear:
        # 线性模型采用两个垂直于分子轴的主惯性矩的平均值。
        theta = _ROTATION_K_AMU_A2 / ((middle + largest) / 2.0)
        log_q = log_temperature - log(theta) - log_symmetry
        return True, (theta,), 1.0, _R * (log_q + 1.0)
    if smallest <= 0.0:
        raise ValueError("非线性转子模型要求三个主惯性矩均为正数。")
    temperatures = tuple(_ROTATION_K_AMU_A2 / moment for moment in moments)
    log_q = 0.5 * (log(pi) + 3.0 * log_temperature - fsum(map(log, temperatures)))
    return False, temperatures, 1.5, _R * (log_q - log_symmetry + 1.5)


def _translational_entropy(mass_amu: float, settings: ThermoSettings) -> float:
    log_kt = log(_BOLTZMANN) + log(settings.temperature)
    if settings.concentration_molar is None:
        log_volume = log_kt - log(settings.pressure_atm) - log(_ATM_PA)
    else:
        # 每个分子可用体积为 1/(1000·c·N_A)，等价于用 cRT 替换标准态气压。
        log_volume = -log(settings.concentration_molar) - log(1000.0 * _AVOGADRO)
    log_mass_term = log(2 * pi * mass_amu * _AMU_KG) + log_kt - 2 * log(_PLANCK)
    return _R * (1.5 * log_mass_term + log_volume + 2.5)


def _harmonic(frequency: float, temperature: float) -> tuple[float, float, float]:
    """返回无量纲的 U/(RT)、S/R、Cv/R。"""
    x = (frequency / temperature) * _WAVENUMBER_K
    if not isfinite(x):
        return 0.0, 0.0, 0.0
    if x == 0.0:
        log_x = log(frequency) + log(_WAVENUMBER_K) - log(temperature)
        return 1.0, 1.0 - log_x, 1.0
    population_denominator = -expm1(-x)
    half_boltzmann = exp(-0.5 * x)
    cv_root = (x / population_denominator) * half_boltzmann
    u_over_rt = cv_root * half_boltzmann
    return u_over_rt, u_over_rt - log(population_denominator), cv_root**2


def _vibration_modes(
    frequencies: list[dict], settings: ThermoSettings, rt_eh: float,
) -> list[ModeContribution]:
    results = []
    zpe_scale = settings.freq_scale if settings.zpe_scale is None else settings.zpe_scale
    for mode in frequencies:
        if mode.get("kind") in ("translation", "rotation"):
            continue
        raw_frequency = mode.get("freq")
        if not _is_finite_real(raw_frequency):
            raise ValueError("振动频率必须为有限数值。")
        freq_input = float(raw_frequency)
        magnitude = abs(freq_input)
        if magnitude < max(1e-3,settings.minimum_frequency):
            continue
        index = mode["mode"]
        imaginary = freq_input < 0.0 or mode.get("imaginary", False)
        if imaginary and magnitude >= settings.imag_as_real_below:
            results.append(ModeContribution(index, freq_input, 0.0, "忽略（虚频）",
                                            0.0, 0.0, 0.0, 0.0))
            continue

        freq_used = magnitude * settings.freq_scale
        freq_zpe = magnitude * zpe_scale
        if not isfinite(freq_used) or freq_used <= 0.0 or not isfinite(freq_zpe):
            raise ValueError("缩放后的振动频率超出数值范围。")
        treatment = "谐振子"
        cutoff = settings.lowfreq_cutoff
        if settings.lowfreq == "raise" and freq_used < cutoff:
            freq_used = cutoff
            treatment = "提升至截止频率"

        u, s, cv = _harmonic(freq_used, settings.temperature)
        if cutoff > 0.0 and settings.lowfreq in ("grimme", "grimme_hg"):
            treatment = "准RRHO"
            # 两个权重共用同一归一化尺度，避免四次幂溢出。
            scale = max(freq_used, cutoff)
            harmonic_weight = (freq_used / scale)**4
            rotor_weight = (cutoff / scale)**4
            weight_sum = harmonic_weight + rotor_weight
            log_moment = log(_ROTOR_MOMENT_WAVENUMBER) - log(
                freq_used + _ROTOR_MOMENT_WAVENUMBER / (settings.rotor_moment or _GRIMME_B_AV)
            )
            log_rotor_q = 0.5 * (log(8 * pi**3 * _BOLTZMANN / _PLANCK**2)
                                 + log_moment + log(settings.temperature))
            s = (harmonic_weight * s + rotor_weight * (0.5 + log_rotor_q)) / weight_sum
            if settings.lowfreq == "grimme_hg":
                u = (harmonic_weight * u + 0.5 * rotor_weight) / weight_sum
                # 权重与温度无关，定容热容为修正内能对温度的导数。
                cv = (harmonic_weight * cv + 0.5 * rotor_weight) / weight_sum
        if imaginary:
            treatment = "虚频按实频"
        results.append(ModeContribution(
            index, freq_input, freq_used, treatment, 0.5 * _WAVENUMBER_EH * freq_zpe,
            u * rt_eh, s * _R, cv * _R,
        ))
    return results


def compute_thermo(
    symbols: list[str], coords, frequencies: list[dict], settings: ThermoSettings | None = None,
    electronic_energy_eh: float | None = None,
    masses=None,
) -> ThermoResult:
    """读取 Å 坐标及解析器的频率列表，计算热化学校正及各项贡献。"""
    settings = ThermoSettings() if settings is None else replace(settings)
    _validate_settings(settings)
    if electronic_energy_eh is not None and not _is_finite_real(electronic_energy_eh):
        raise ValueError("电子能必须为有限数值。")

    mass, moments = _mass_and_moments(symbols, coords, masses)
    linear, rot_temperatures, rot_degrees_over_two, s_rot = _rotation(
        moments, len(symbols), settings,
    )
    temperature = settings.temperature
    rt_eh = (_R / _EH_J_MOL) * temperature
    s_trans = _translational_entropy(mass, settings)
    s_elec = _R * log(settings.spin_multiplicity)
    u_trans = 1.5 * rt_eh
    u_rot = rot_degrees_over_two * rt_eh
    model = settings
    if settings.lowfreq == "molecular":
        inertia = sum(moments) / 3 * _AMU_KG * 1.0e-20
        model = replace(settings, lowfreq="grimme", rotor_moment=inertia or None)
    modes = _vibration_modes(frequencies, model, rt_eh)
    zpe = fsum(mode.zpe_eh for mode in modes)
    u_vib = fsum(mode.u_eh for mode in modes)
    s_vib = fsum(mode.s_j_mol_k for mode in modes)
    cv_vib = fsum(mode.cv_j_mol_k for mode in modes)
    u_corr = zpe + u_trans + u_rot + u_vib
    h_corr = u_corr + rt_eh
    ts = (temperature / _EH_J_MOL) * (s_trans + s_rot + s_vib + s_elec)
    g_corr = h_corr - ts
    totals = {
        label: None if electronic_energy_eh is None else electronic_energy_eh + correction
        for label, correction in (("U", u_corr), ("H", h_corr), ("G", g_corr))
    }
    return ThermoResult(
        settings=settings, mass_amu=mass, moments_amu_a2=moments, linear=linear,
        rot_temperatures_k=rot_temperatures, zpe_eh=zpe,
        u_trans=u_trans, u_rot=u_rot, u_vib=u_vib, u_elec=0.0,
        s_trans=s_trans, s_rot=s_rot, s_vib=s_vib, s_elec=s_elec,
        cv_trans=1.5 * _R, cv_rot=rot_degrees_over_two * _R, cv_vib=cv_vib, cv_elec=0.0,
        u_corr_eh=u_corr, h_corr_eh=h_corr, ts_eh=ts, g_corr_eh=g_corr,
        electronic_energy_eh=electronic_energy_eh, totals=totals, modes=modes,
        n_ignored_imag=sum(mode.freq_used == 0.0 for mode in modes),
    )


def scan_temperatures(
    symbols: list[str], coords, frequencies: list[dict], settings: ThermoSettings | None,
    temperatures: list[float],
    electronic_energy_eh: float | None = None,
    masses=None,
) -> list[ThermoResult]:
    """按输入顺序计算各温度的热化学结果。"""
    base = ThermoSettings() if settings is None else settings
    return [
        compute_thermo(symbols, coords, frequencies, replace(base, temperature=temperature),
                       electronic_energy_eh, masses)
        for temperature in temperatures
    ]


def recompute_reference(source, reference, temperature, cutoff, *, quasi=False, scale=1.0):
    """Rebuild the partition functions at one temperature, never add to printed G."""
    atoms = source.get("low_geometry") or source.get("geometry") or []
    freqs = source.get("frequencies") or []
    if (
        not atoms
        or len(freqs) != 3 * len(atoms)
        or not reference.get("pressure_atm")
        or not source.get("multiplicity")
        or not reference.get("symmetry_number")
        or (not quasi and reference.get("qrrho") is None)
    ):
        return None
    energy = (
        source.get("e_high_eh") if "low_geometry" in source else reference.get("electronic_energy_eh")
    )
    if energy is None:
        return None
    symbols = [a["symbol"] for a in atoms]
    coords = [[a[k] for k in "xyz"] for a in atoms]
    masses = source.get("masses") or source.get("atomic_masses")
    original = reference.get("qrrho") is True
    rotor = None
    if original and not quasi:
        _, moments = _mass_and_moments(symbols, coords, masses)
        rotor = sum(moments) / 3 * _AMU_KG * 1.0e-20
        if rotor <= 0 or reference.get("qrrho_reference_cm") is None:
            return None
        cutoff = reference["qrrho_reference_cm"]
    settings = ThermoSettings(
        temperature=temperature,
        pressure_atm=reference["pressure_atm"],
        symmetry_number=reference["symmetry_number"],
        spin_multiplicity=source["multiplicity"],
        freq_scale=scale,
        lowfreq="grimme" if original or quasi else "harmonic",
        lowfreq_cutoff=cutoff,
        rotor_moment=rotor,
        minimum_frequency=reference.get("cutoff_cm") or 0.0,
    )
    result = compute_thermo(symbols, coords, freqs, settings, energy, masses=masses)
    return {
        "g": result.totals["G"],
        "h": result.totals["H"],
        "s": result.s_trans + result.s_rot + result.s_vib + result.s_elec,
    }
