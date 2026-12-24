"""Small, presentation-neutral readings taken from an existing monitor snapshot."""

from __future__ import annotations

from dataclasses import dataclass
import math
import os
from pathlib import Path, PurePosixPath
import re
import time

from core.cluster_jobs import FAILURES, status_text
from core.i18n import tr
from core.ssh_monitor import remote_path


def local_key(path):
    path = Path(path)
    if path.suffix.casefold() == ".inp":
        path = path.with_suffix(".out")
    return ("local", os.path.normcase(os.path.realpath(path)))


def ssh_key(profile, path):
    # Credentials are not an identity, and must never end up in tab data or tooltips.
    return (
        "ssh",
        profile.host.strip().casefold(),
        profile.port,
        profile.user,
        remote_path(path, output=True),
    )


def location(page):
    if page.remote:
        profile = page.remote.profile
        port = "" if profile.port == 22 else f":{profile.port}"
        account = f"{profile.user}@" if profile.user else ""
        host = f"{profile.host}{port}"
        site = getattr(getattr(page, "_queue_feed", None), "cluster", None)
        label = " · ".join(filter(None, ("SSH", getattr(site, "kind", ""), host)))
        return label, f"{account}{host}  ·  {page.remote.path}"
    return tr("本机"), page.output_path


def task_name(page):
    return page.remote.name if page.remote else Path(page.output_path).name


def distinguish(pages):
    """Shortest distinct location suffixes, without disclosing key filenames."""
    groups = {}
    names = {}
    for page in pages:
        groups.setdefault(task_name(page).casefold(), []).append(page)
        names[page] = task_name(page)
    for group in groups.values():
        if len(group) == 1:
            continue
        contexts = []
        for page in group:
            if page.remote:
                host = page.remote.profile.host
                profile = page.remote.profile
                job = getattr(page, "_queue_job_id", "")
                parts = (
                    host,
                    *reversed(PurePosixPath(page.remote.path).parent.parts),
                    profile.user,
                    str(profile.port),
                    job,
                )
            else:
                parts = tuple(reversed(Path(page.output_path).parent.parts)) + (tr("本机"),)
            contexts.append(parts)
        for page, parts in zip(group, contexts):
            n = next(
                (
                    k
                    for k in range(1, len(parts) + 1)
                    if sum(other[:k] == parts[:k] for other in contexts) == 1
                ),
                len(parts),
            )
            # Put the differing component first so a narrow tab can still distinguish it.
            prefix = parts[n - 1]
            if page.remote and getattr(page, "_queue_job_id", "") and n == len(parts):
                prefix = "#" + prefix
            elif n > 1:
                if page.remote:
                    # Only directory components belong in a directory suffix.
                    dir_parts = tuple(reversed(PurePosixPath(page.remote.path).parent.parts))
                    if n <= len(dir_parts) + 1:
                        prefix = "/".join(reversed(dir_parts[: n - 1]))
                    elif n == len(dir_parts) + 2:
                        prefix = page.remote.profile.user
                    else:
                        prefix = f"{page.remote.profile.host}:{page.remote.profile.port}"
                else:
                    prefix = "/".join(reversed(parts[:n]))
            names[page] = f"{prefix} · {task_name(page)}"
        seen = {}
        for page in group:
            caption = names[page]
            seen.setdefault(caption.casefold(), []).append(page)
        for conflict in seen.values():
            if len(conflict) > 1:
                for i, page in enumerate(conflict, 1):
                    names[page] = f"{i} · {names[page]}"
    return names


@dataclass(frozen=True)
class Reading:
    state: str
    label: str
    phase: str
    value: str
    secondary: str
    mini: str
    points: tuple[float, ...]
    metric: str
    reason: str = ""


def _recent(rows, field):
    return tuple(
        float(row[field])
        for row in rows[-12:]
        if row.get(field) is not None and math.isfinite(row[field])
    )


def _stage(snap):
    """Only real samples. In particular, do not interpolate a single measurement."""
    fq = snap.get("freq") or {}
    task = snap.get("task")
    prop = snap.get("active_property")
    active = prop or task
    ops = snap.get("opt_cycles") or ()
    if (info := snap.get("esd")) and info.get("kind"):
        from core.esd import KINDS
        from .esd_steps import STEPS
        index = info.get("stage", -1)
        return tr(KINDS[info["kind"]]), tr(STEPS[index]) if index >= 0 else "ESD", (), ""
    if active in ("response", "electric", "nmr", "freq"):
        groups = [g for g in snap.get("responses", ()) if g.get("kind") == active]
        rows = (groups[-1].get("iterations") or ()) if groups else ()
        if active == "freq":
            phase = tr("频率分析")
            rows = fq.get("iterations") or ()
            current = fq.get("numfreq_current")
            if current is not None:
                count = (
                    fq.get("numfreq_done", current)
                    if fq.get("phase") != "numerical"
                    else max(0, current - 1)
                )
                total = fq.get("numfreq_total")
                return phase, tr("位移 {n}", n=f"{count}/{total}" if total else count), (), ""
        elif active == "nmr":
            phase = "NMR"
            nmr = snap.get("nmr") or {}
            for stage, field, target, label in (
                ("coupling", "pair_count", "target_pairs", tr("J 耦合")),
                ("shield", "shield_count", "target_shield", tr("核屏蔽")),
            ):
                if nmr.get("phase") == stage:
                    count, total = nmr.get(field, 0), nmr.get(target)
                    return phase, f"{label} {count}/{total}" if total else f"{label} {count}", (), ""
        else:
            phase = tr("电响应") if active == "electric" else tr("响应方程")
        if rows:
            row = rows[-1]
            return (
                phase,
                tr("方程 {n}", n=f"{row['done']}/{row['total']}"),
                _recent(rows, "error"),
                tr("最大残差"),
            )
        return phase, "", (), ""
    for key, store, series, y, stage in (
        ("md", "md_data", "steps", "e_tot", tr("分子动力学")),
        ("irc", "irc_data", "path", "energy", "IRC"),
        ("neb", "neb_data", "iters", "max_fp", "NEB"),
        ("scan", "scan_data", "steps", "energy", tr("坐标扫描")),
    ):
        if task == key:
            rows = (snap.get(store) or {}).get(series) or ()
            step = rows[-1].get("step", rows[-1].get("iter", len(rows))) if rows else None
            return (
                stage,
                tr("第 {n} 步", n=step) if step is not None else "",
                _recent(rows, y),
                (tr("最大梯度") if key == "neb" else tr("能量")),
            )
    if active == "tddft":
        states = snap.get("tddft") or ()
        return tr("激发态"), tr("已读 {n} 条跃迁", n=len(states)) if states else "", (), ""
    if ops:
        return tr("几何优化"), tr("第 {n} 步", n=ops[-1]["cycle"]), _recent(ops, "energy"), tr("能量")
    steps = snap.get("scf") or ()
    if steps:
        return "SCF", tr("迭代 {i}", i=steps[-1]["iter"]), _recent(steps, "energy"), tr("能量")
    return (tr("几何优化") if task == "opt" else ""), "", (), ""


def reading(page):
    snap = page._last_snap or {}
    phase, val, points, metric = _stage(snap)
    remote = page.remote
    queue = getattr(page, "_scheduler_job", None)
    state = queue.state if queue else ""
    job_id = getattr(page, "_queue_job_id", "") or (queue.id if queue else "")
    site = f"#{job_id}" if job_id else ""
    scheduled = getattr(page, "_scheduled", None)
    local = getattr(scheduled, "status", "")
    running = page._is_running()
    last = getattr(page, "_last_received", None)
    clock = time.strftime("%H:%M:%S", time.localtime(last)) if last else ""
    elapsed = format_runtime(snap.get("total_run_time"))
    if not elapsed and page._started_at is not None and running:
        elapsed = format_elapsed(time.monotonic() - page._started_at)
    issue = getattr(page, "_transport_issue", "")
    kind, label, reason = "unknown", tr("状态待核实"), ""
    if state in FAILURES:
        kind, label, reason = "failed", status_text(state), queue.description
    elif local in ("failed", "cancelled"):
        kind = "failed"
        label = tr("已取消") if local == "cancelled" else tr("异常结束")
        reason = scheduled.diagnostic or label
    elif local == "queued":
        kind, label = "queued", tr("排队中")
        phase, val, points, metric = tr("本机队列"), "", (), ""
    elif remote and (page._remote_paused or issue):
        label = tr("已暂停读取") if page._remote_paused else tr("连接中断")
    elif (
        remote
        and getattr(getattr(page, "_queue_feed", None), "warning", "")
        and state not in ("COMPLETED",)
        and not snap.get("error_terminated")
    ):
        label = tr("状态待核实")
    elif state in ("PENDING", "SUBMITTED", "SUSPENDED"):
        kind, label = "queued", status_text(state)
        phase, val, points, metric = "", "", (), ""
    elif snap.get("error_terminated") or (page._proc and page._proc.poll() not in (0, None)):
        kind, label = "failed", tr("异常结束")
        reason = {"input": tr("输入错误"), "memory": tr("内存不足"), "scf": tr("SCF 未收敛")}.get(
            snap.get("failure_detail"), ""
        )
        if not reason and page._proc and page._proc.poll() not in (0, None):
            reason = tr("退出码 {code}", code=page._proc.poll())
        reason = reason or label
    elif page._result_ready(snap):
        kind, label = "done", tr("已完成")
    elif state == "COMPLETED" or snap.get("terminated"):
        label = tr("待核对输出") if snap.get("properties_complete", True) else tr("输出不完整")
    elif remote and job_id and state in ("", "UNKNOWN"):
        label = tr("状态待核实")
    elif state in ("RUNNING", "FINISHING") or running or local == "running":
        kind, label = "running", status_text(state) if state else tr("运行中")
    elif local == "done" or (page._proc is not None and not running):
        label = tr("输出不完整")
    elif page.is_inp and not snap.get("version"):
        label = tr("待启动")
    elif not remote and page._last_res.get("orca_alive") and page._last_res.get("attributed"):
        kind, label = "running", tr("外部运行中")
    elif not last and remote:
        label = tr("等待输出") if getattr(page, "_remote_read_succeeded", False) else tr("正在连接…")
    elif time.monotonic() - getattr(page, "_last_growth", float("-inf")) < 30:
        kind, label = "running", tr("输出更新中")
    if kind == "done":
        extra, mini = elapsed or site, elapsed or label
    elif kind == "queued":
        extra, mini = site, " ".join(filter(None, (label, site)))
    elif kind == "failed":
        extra, mini = site, (label if state in FAILURES else reason if len(reason) <= 22 else label)
    elif kind == "unknown":
        short = val.rsplit(" ", 1)[-1] if "/" in val else val
        extra, mini = clock or site, " · ".join(filter(None, (short, clock))) or label
    else:
        extra, mini = site or elapsed, val or phase or label
        if not extra and not remote and getattr(page,"_t0",None) is not None:
            # For an output opened mid-run only monitoring duration is known.
            extra = tr("跟踪 {time}",time=format_elapsed(time.monotonic()-page._t0))
    return Reading(kind, label, phase, val, extra, mini, points, metric, reason)


def format_elapsed(sec: float) -> str:
    s = max(0, int(sec))
    h, rem = divmod(s, 3600)
    m, sec_i = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{sec_i:02d}" if h > 0 else f"{m:02d}:{sec_i:02d}"


def format_runtime(raw: str | None) -> str:
    if not raw:
        return ""
    m = re.search(
        r"(\d+)\s*days?\s+(\d+)\s*hours?\s+(\d+)\s*minutes?\s+(\d+)\s*seconds?(?:\s+(\d+)\s*msec)?",
        raw,
        re.I,
    )
    if not m:
        return raw.strip()
    d, h, mn, s, ms = (int(m.group(i) or 0) for i in range(1, 6))
    parts: list[str] = []
    if d:
        parts.append(f"{d}d")
    if h or d:
        parts.append(f"{h}h")
    if mn or h or d:
        parts.append(f"{mn}m")
    sec_val = s + ms / 1000.0
    parts.append(f"{sec_val:.1f}s" if not (d or h) else f"{s}s")
    return " ".join(parts)
