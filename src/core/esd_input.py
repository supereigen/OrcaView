"""Validate the dependencies of an individual ESD job before execution."""

from __future__ import annotations

from pathlib import Path
import re
import shlex

from .absorption import number
from .esd import kind
from .i18n import tr
from .orca_coordinates import BOHR, read_centers

_FILE = re.compile(
    r"""(?i)\b(GSHessian|TSHessian|ESHessian)\s*(?:=\s*)?(?:"([^"\n]*)"|'([^'\n]*)'|([^\s#]+))"""
)
_JOB = re.compile(r"(?im)^\s*\$new_job\b.*?$")


def _clean(text):
    return re.sub(r'("[^"\r\n]*")|#[^\n]*', lambda m: m[1] or "", text)


def dependencies(text, target, remote=False):
    """List paths for confirmation without opening files referenced by imported text."""
    paths = {}
    local = {}
    for segment in _JOB.split(_clean(text)):
        task = kind(segment)
        if not task:
            continue
        match = re.search(r"(?i)\biroot\s*=?\s*(\d+)\b", segment)
        if not match or int(match[1]) < 1:
            raise ValueError(tr("ESD 需指定 IRoot。"))
        if task == "PHOSP":
            if not re.search(r"(?i)\bDoSOC\s*=?\s*(?:true|1)\b", segment):
                raise ValueError(tr("磷光需要 DoSOC true。"))
            gap = re.search(r"(?i)\bDELE\s*=?\s*([-+.\dDEe]+)\b", segment)
            if not gap or (number(gap[1]) or 0) <= 0:
                raise ValueError(tr("请填写 DELE（cm⁻¹），不含零点能校正。"))
        roots = re.search(r"(?i)\bNRoots\s*=?\s*(\d+)", segment)
        if task != "PHOSP" and roots and int(match[1]) > int(roots[1]):
            raise ValueError(tr("IRoot 不能大于 NRoots。"))
        actual = {m[1].lower(): m[2] or m[3] or m[4] for m in _FILE.finditer(segment)}
        if not actual.get("gshessian"):
            if remote:
                raise ValueError(tr("请指定 GSHessian 文件。"))
            actual["gshessian"] = Path(target).with_suffix(".hess").name
        if task == "PHOSP" and not actual.get("tshessian"):
            raise ValueError(tr("请指定 TSHessian 文件。"))
        if (
            task != "PHOSP"
            and re.search(r"(?i)\bHessFlag\s*=?\s*AH\b", segment)
            and not actual.get("eshessian")
        ):
            raise ValueError(tr("AH 近似需要 ESHessian 文件。"))
        for key, raw in actual.items():
            if not raw or any(ord(c) < 32 for c in raw) or raw.startswith(("//", "\\\\")):
                raise ValueError(tr("Hessian 路径无效。"))
            if remote and raw.startswith("/"):
                paths[raw] = None
            else:
                path = Path(target).parent / raw
                if path.is_symlink() or not path.is_file():
                    raise ValueError(tr("找不到 Hessian 文件 {file}", file=path))
                stat = path.stat()
                paths[raw] = (path.absolute(), stat.st_size, stat.st_mtime_ns)
                local.setdefault(raw, []).append((key, segment))
    return paths, local


def _validate(content, key, segment, target):
    import numpy as np

    table = re.search(r"(?im)^\s*\$atoms\s+(\d+)[^\n]*\n([^$]+)", content)
    dimension = re.search(r"(?im)^\s*\$hessian\s+(\d+)", content)
    if not table or not dimension or int(dimension[1]) != int(table[1]) * 3:
        raise ValueError(tr("Hessian 数据缺失或维数错误。"))
    rows = [line.split() for line in table[2].strip().splitlines() if line.strip()]
    if len(rows) != int(table[1]) or any(len(r) < 5 for r in rows):
        raise ValueError(tr("Hessian 原子表不完整。"))
    # Later steps may inherit the geometry from an earlier job.
    if not re.search(r"(?im)^\s*\*\s*xyz(?:file)?\b", segment):
        return
    atoms = read_centers(segment, Path(target).parent)
    if [a.symbol for a in atoms] != [r[0].capitalize() for r in rows]:
        raise ValueError(tr("Hessian 与输入结构的原子顺序不符。"))
    if key == "gshessian":
        xyz = np.asarray([a.xyz for a in atoms])
        orig = np.array([[float(s.replace("D", "E")) for s in r[2:5]] for r in rows]) * BOHR
        orig -= orig.mean(axis=0)
        xyz -= xyz.mean(axis=0)
        u, _, vt = np.linalg.svd(orig.T @ xyz)
        u[:, -1] *= np.linalg.det(u @ vt)
        if not np.allclose(orig @ u @ vt, xyz, atol=0.002, rtol=0):
            raise ValueError(tr("基态结构与 GSHessian 不匹配。"))


def prepare(text, target, approved=None):
    """Build an upload only from the exact file revisions explicitly confirmed."""
    remote = approved is not None
    if not kind(_clean(text)):
        return text, ""
    paths, local = dependencies(text, target, remote)
    if remote and approved != paths:
        raise ValueError(tr("Hessian 文件已更改，请重新确认。"))
    checks, transfers, names = [], [], {}
    for i, (raw, revision) in enumerate(paths.items(), 1):
        if revision is None:
            q = shlex.quote(raw)
            checks.append(f"test -f {q} && test -s {q} && test -r {q} || exit 73")
            continue
        path, size, stamp = revision
        if remote and size > 32 * 1024**2:
            raise ValueError(tr("Hessian 大于 32 MiB，请使用集群绝对路径。"))
        data = path.read_bytes()
        if len(data) != size or path.stat().st_mtime_ns != stamp or path.is_symlink():
            raise ValueError(tr("Hessian 文件已更改，请重新确认。"))
        content = data.decode("utf-8-sig", errors="replace")
        for key, segment in local[raw]:
            _validate(content, key, segment, target)
        if remote:
            import base64

            name = names[raw] = f"ov_esd_{i}.hess"
            payload = base64.encodebytes(data).decode("ascii")
            transfers.append(
                f"base64 -d > {name} <<'OV_HESS_END'\n{payload}OV_HESS_END\n"
                f'test "$(wc -c < {name})" -eq {size} || exit 73'
            )

    def replace(match):
        name = names.get(match[2] or match[3] or match[4])
        return f'{match[1]} "{name}"' if name else match[0]

    if transfers:
        checks.append("command -v base64 >/dev/null || exit 74")
    return _FILE.sub(replace, text) if remote else text, "\n".join(checks + transfers)
