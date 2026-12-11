# -*- coding: utf-8 -*-
"""optviewer.plot —— 收敛六分图绘制（matplotlib Agg，无 GUI）。

移植自独立工具 optviewer；只吃 parse.Result，吐 matplotlib Figure。
"""
from __future__ import annotations

import math
from pathlib import Path

from .parse import Result, METRICS

LABELS = {
    "energy_change": "|Energy change|",
    "rms_gradient": "RMS gradient",
    "max_gradient": "Max gradient",
    "rms_step": "RMS displacement",
    "max_step": "Max displacement",
}


def _positive_floor(values: list[float]) -> float:
    positive = [abs(v) for v in values if math.isfinite(v) and v != 0]
    return min(positive) / 10 if positive else 1e-16


def plot_result(
    result: Result,
    title: str | None = None,
    dpi: float = 180,
    width: float = 13.2,
    height: float = 8.2,
    tail_points: int = 8,
    gaussian_energy_change_guide: float = 5e-6,
    transparent: bool = False,
    style: str = "default",
) -> "object":
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import LogLocator

    try:
        plt.style.use(style)
    except OSError:
        plt.style.use("default")

    fig, axes = plt.subplots(2, 3, figsize=(width, height), constrained_layout=True)
    axes = axes.ravel()
    x = list(range(1, len(result.steps) + 1))

    energies = [s.energy for s in result.steps]
    known = [e for e in energies if e is not None and math.isfinite(e)]
    if known:
        reference = known[-1]
        rel = [(e - reference) * 627.509474 if e is not None else math.nan for e in energies]
        abs_rel = [abs(v) for v in rel]
        floor = _positive_floor(abs_rel)
        shown = [max(v, floor) if math.isfinite(v) else math.nan for v in abs_rel]
        point_colors = ["#1769aa" if v >= 0 else "#7b2cbf" for v in rel]
        axes[0].plot(x, shown, color="#555555", lw=1.1, zorder=1)
        axes[0].scatter(x, shown, c=point_colors, s=19, zorder=2)
        axes[0].set_yscale("log")
        axes[0].set_ylabel("|E - E(last)| (kcal/mol, log)")
        axes[0].annotate("0", (x[-1], shown[-1]), xytext=(-5, 6),
                         textcoords="offset points", ha="right", fontsize=8)
    else:
        axes[0].text(0.5, 0.5, "Energy not found", ha="center", va="center",
                     transform=axes[0].transAxes)
    axes[0].set_title("Electronic energy")

    for ax, key in zip(axes[1:], METRICS):
        raw = [s.values.get(key, math.nan) for s in result.steps]
        fallback_target = (
            float(gaussian_energy_change_guide)
            if result.program == "Gaussian" and key == "energy_change" else math.nan
        )
        targets = [s.targets.get(key, fallback_target) for s in result.steps]
        ratios: list[float] = []
        for val, target_value in zip(raw, targets):
            ratios.append(
                abs(val) / abs(target_value)
                if math.isfinite(val) and math.isfinite(target_value) and target_value != 0
                else math.nan
            )
        finite = [v for v in ratios if math.isfinite(v)]
        if finite:
            floor = _positive_floor(finite)
            shown = [max(v, floor) if math.isfinite(v) else math.nan for v in ratios]
            colors = ["#238b45" if v <= 1 else "#d1495b" for v in ratios]
            ax.plot(x, shown, color="#555555", lw=1.1, zorder=1)
            ax.scatter(x, shown, c=colors, s=19, zorder=2, edgecolors="white", linewidths=0.35)
            ax.axhline(1.0, color="#e07a00", lw=1.2, ls="--", label="threshold")
            ax.set_yscale("log")
            ax.yaxis.set_major_locator(LogLocator(base=10, numticks=8))
            latest_i = max(i for i, v in enumerate(ratios) if math.isfinite(v))
            ax.text(
                0.02, 0.04,
                f"last: {raw[latest_i]:.3g} / {targets[latest_i]:.3g}\n"
                f"ratio {ratios[latest_i]:.3g}",
                transform=ax.transAxes, ha="left", va="bottom", fontsize=7.5,
                bbox=dict(boxstyle="round,pad=0.25", facecolor="white", alpha=0.78, edgecolor="none"),
            )
        else:
            ax.text(0.5, 0.5, "Not available", ha="center", va="center",
                    transform=ax.transAxes)
        ax.set_title(LABELS[key])
        ax.set_ylabel("value / threshold (log)")

    tail_start = max(1, len(x) - tail_points + 1)
    for ax in axes:
        ax.set_xlabel("Optimization step")
        ax.grid(True, which="both", alpha=0.22)
        if len(x) > tail_points:
            ax.axvspan(tail_start - 0.4, len(x) + 0.4, color="#ffd166", alpha=0.09, lw=0)
        ax.set_xlim(0.6, max(1.4, len(x) + 0.4))

    status = "CONVERGED" if result.converged else "NOT CONVERGED / INCOMPLETE"
    status_color = "#137333" if result.converged else "#b3261e"
    freq_note = ""
    if result.frequencies:
        imaginary = sum(f < -0.5 for f in result.frequencies)
        freq_note = f"  |  frequencies: {len(result.frequencies)}, imaginary: {imaginary}"
    name = Path(result.source).name if result.source else "output"
    version_note = f" {result.version}" if result.version else ""
    main_title = title or f"{name} — {result.program}{version_note} optimization"
    fig.suptitle(
        f"{main_title}\n{status}  |  {len(result.steps)} steps{freq_note}",
        fontsize=13, weight="bold", color=status_color,
    )
    return fig


def save(result: Result, output: str | Path, title: str | None = None,
         dpi: float = 180, **kwargs) -> str:
    """把收敛图写到 output（PNG 等），返回输出路径。"""
    out = Path(output)
    out.parent.mkdir(parents=True, exist_ok=True)
    fig = plot_result(result, title=title, dpi=dpi, **kwargs)
    fmt = out.suffix.lstrip(".").lower() or "png"
    fig.savefig(out, format=fmt, dpi=dpi, metadata={"Software": "optviewer 1.0.0"})
    import matplotlib.pyplot as plt

    plt.close(fig)
    return str(out)
