# -*- coding: utf-8 -*-
"""vibration_viewer.model —— 振动模式的纯计算层（无 Qt、可单测）。

关键约定（任务书 4.6.1，v1.36 物理勘误）：
- ORCA ``NORMAL MODES`` 表输出向量已经是 ORCA 内部乘完 M(i,i)=1/√m 后的**真实笛卡尔位移**
  （实测水/紫杉醇满足质心守恒 ‖Σ m_i·d_i‖ < 5e-5 且 ‖v‖=1）；**不再乘 √m**。
- 每个模式按最大 3D 原子位移欧氏模长 ``max_i ‖d_i‖`` 归一化到 1 Å，所以 UI 振幅即真实 Å。
- 双模/多模叠加：``d = Σ A_k·u_k``（静态）；
  动画：``d(t) = Σ A_k·sin(2π·ν_k/ν_ref·t + φ_k)·u_k``，虚频取 |ν|。
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from core.cancellation import checkpoint

CM_TO_HZ = 2.99792458e10


@dataclass
class Mode:
    index: int                 # ORCA mode 号
    freq: float                # cm^-1（虚频为负）
    intensity: float | None    # IR 强度 km/mol（虚频/平动/转动通常无）
    imaginary: bool
    vectors: np.ndarray        # (N,3) 笛卡尔位移，最大原子位移 = 1 Å
    kind: str = "vibration"    # "translation" | "rotation" | "vibration"

    has_vectors: bool = True
    ir_t2: float | None = None

    @property
    def can_animate(self) -> bool:
        return self.has_vectors and not self.is_transrot

    @property
    def label(self) -> str:
        return f"{self.index}  {self.freq:8.2f} cm⁻¹"

    @property
    def is_transrot(self) -> bool:
        """平动/转动零频：列出但不可播放为振动模式。"""
        return self.kind in ("translation", "rotation")


class _PackedMode(Mode):
    """Decompress and normalize only the selected displacement column."""
    @property
    def vectors(self):
        from core.mode_vectors import column_array
        a=column_array(self._column)
        return a/self._column["peak"] if self.has_vectors else np.zeros_like(a)

    @vectors.setter
    def vectors(self,data):
        self._column=data


def build_modes(data: dict) -> list[Mode]:
    """从 output_parser 的 JSON 合同构建模式列表。

    以 ``frequencies``（含 kind）为准遍历：平动/转动零频**保留**（其 NORMAL MODES
    位移向量在 ORCA 输出里全为 0，仅列出展示、不参与播放）；有频率而缺位移的模式也列出，只允许查看。
    """
    geometry = data.get("geometry") or []
    if not geometry:
        return []
    n_atoms = len(geometry)

    freq_by_mode = {int(f["mode"]): f for f in (data.get("frequencies") or [])}
    vec_by_mode = {int(nm["mode"]): nm["vectors"] for nm in (data.get("normal_modes") or [])}
    out: list[Mode] = []
    for idx in sorted(freq_by_mode):
        f = freq_by_mode[idx]
        kind = str(f.get("kind", "vibration"))
        checkpoint()
        vec = vec_by_mode.get(idx)
        if isinstance(vec,dict) and vec.get("n")==n_atoms and "z64" in vec:
            peak=vec.get("peak",0.)
            out.append(_PackedMode(idx,float(f.get("freq",0)),f.get("intensity"),
                       bool(f.get("imaginary")),vec,kind,np.isfinite(peak) and peak>=1e-8,f.get("ir_t2")))
            continue
        if vec is not None:
            vec = np.asarray(vec, dtype=np.float64)
        if vec is None or vec.shape != (n_atoms, 3):
            vec = np.zeros((n_atoms, 3))
        peak = float(np.linalg.norm(vec, axis=1).max())
        has_vectors = np.isfinite(peak) and peak >= 1e-8
        cart = vec / peak if has_vectors else np.zeros_like(vec)
        out.append(Mode(index=idx,
                        freq=float(f.get("freq", 0.0)),
                        intensity=f.get("intensity"),ir_t2=f.get("ir_t2"),
                        imaginary=bool(f.get("imaginary", False)),
                        vectors=cart,
                        kind=kind, has_vectors=has_vectors))
    out.sort(key=lambda m: m.index)
    return out


def displacement(modes: list[Mode], amps: list[float],
                 phases: list[float] | None = None,
                 t: float = 0.0, animate: bool = False) -> np.ndarray:
    """按振幅（Å）叠加模式位移；animate=True 时按频率比振荡。

    ``t`` 的单位是「最快模式的周期数」（一个周期 = 1），便于 UI 用固定步长播放。
    """
    if not modes:
        return np.zeros((0, 3))
    phases = phases or [0.0] * len(modes)
    ref = max((abs(m.freq) for m in modes), default=1.0) or 1.0
    total = np.zeros_like(modes[0].vectors)
    for mode, amp, ph in zip(modes, amps, phases):
        if animate:
            speed = abs(mode.freq) / ref
            factor = math.sin(2.0 * math.pi * speed * t + ph)
        else:
            factor = 1.0
        total += float(amp) * factor * mode.vectors
    return total


def displacement_stats(disp: np.ndarray) -> dict:
    """最大原子位移 / RMS 位移（Å），状态栏显示用。"""
    if disp.size == 0:
        return {"max": 0.0, "rms": 0.0}
    norm = np.linalg.norm(disp, axis=1)
    return {"max": float(norm.max()),
            "rms": float(np.sqrt((norm ** 2).mean()))}


def xyz_text(symbols: list[str], coords: np.ndarray, title: str) -> str:
    coords = np.asarray(coords, dtype=np.float64)
    lines = [str(len(symbols)), title]
    for s, (x, y, z) in zip(symbols, coords):
        lines.append(f"{s:<2s} {x:14.8f} {y:14.8f} {z:14.8f}")
    return "\n".join(lines) + "\n"


def save_structure(symbols: list[str], coords: np.ndarray,
                   source: str | Path, tag: str = "vib") -> Path:
    """一键保存：源文件同目录、自动命名/递增，经 file_output 写出（不弹对话框）。"""
    import file_output
    src = Path(source)
    base = src.with_suffix("")
    safe_tag = "".join(c for c in tag if c.isalnum() or c in "-_") or "vib"
    target = base.parent / f"{base.name}_{safe_tag}.xyz"
    res = file_output.export_xyz(
        target, symbols, coords, comment=f"{src.name} · {tag}",
        overwrite=False, auto_increment=True,
    )
    return Path(res.path) if res.ok else target
