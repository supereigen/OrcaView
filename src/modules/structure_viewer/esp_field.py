"""One immutable calculation request feeds both the surface and the uncoloured Cube."""

from __future__ import annotations

from dataclasses import dataclass
from contextlib import contextmanager
from pathlib import Path
import re
import subprocess
import tempfile
import time
import numpy as np

from core import esp, wave
from core.i18n import tr
from core.cancellation import checkpoint
from core.volume import parse_cube
from vendor.orcaview.esp_surface import cube_grid, samples, density_surface, potential


@dataclass(frozen=True)
class Request:
    mode: str = "auto"
    net: int | None = None
    density: str = ""
    field: str = ""
    level: float = esp.ISO
    tool: str = ""
    frame: int = -1
    state: str = "SCF"
    charge_origin: str = ""
    formal: tuple = ()
    molden: str = ""
    orbitals: tuple = ()
    molden_stamp: tuple = ()
    gpu: bool = False
    auto_level: bool = False
    output: str = ""


def stamp(file):
    path = Path(file).absolute()
    stat = path.stat()
    return str(path), stat.st_size, stat.st_mtime_ns


def _checked(cmd, work, stdin="", timeout=180):
    checkpoint()
    with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as data:
        data.write(stdin.encode("ascii"))
        data.seek(0)
        try:
            with subprocess.Popen(
                [str(v) for v in cmd],
                cwd=work,
                stdin=data,
                stdout=output,
                stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ) as p:
                try:
                    deadline = time.monotonic() + timeout
                    while p.poll() is None:
                        checkpoint()
                        if time.monotonic() > deadline or output.tell() > 4 * 1024 * 1024:
                            raise ValueError(tr("ORCA 工具超时或交互菜单不兼容。"))
                        time.sleep(0.05)
                finally:
                    if p.poll() is None:
                        p.kill()
        except OSError:
            raise ValueError(tr("无法启动 ORCA 工具，请检查目录和权限。")) from None
        output.seek(0)
        msg = output.read().decode("utf8", "replace").replace("\r", "")
        if p.returncode or re.search(
            r"(?im)^\s*(?:fatal error|error\s*\(ORCA_|.*cannot read density matrix)", msg
        ):
            raise ValueError(
                tr(
                    "{name} 未能读取目标密度，退出码 {n}。请检查版本和密度文件。",
                    name=Path(cmd[0]).stem,
                    n=p.returncode,
                )
            )
        return msg


@dataclass(frozen=True)
class Quantum:
    gbw: str
    folder: str
    revisions: tuple
    density: str
    explicit: bool


def locate(path, req):
    from .surfaces import _find_orca_dir, _tool

    if path and str(path).lower().endswith(".molden.input"):
        path = str(path)[:-6]
    gbw = Path(path).with_suffix(".gbw") if path else None
    if not gbw or not gbw.is_file():
        return None
    files = [gbw]
    explicit = bool(req.density and not req.density.lower().endswith((".cub", ".cube")))
    chosen = Path(req.density) if explicit else gbw.with_suffix(".scfp")
    if chosen.is_file() and chosen.suffix.lower() == ".scfp":
        files.append(chosen)
    else:
        source = chosen if explicit else gbw.with_suffix(".densities")
        if not source.is_file() or source.suffix.lower() != ".densities":
            if explicit:
                raise ValueError(tr("需要 SCF 总密度 .scfp 或 .densities 容器。"))
            return None
        files.append(source)
        info = source.with_suffix(".densitiesinfo")
        if info.is_file():
            files.append(info)
    install = Path(req.tool) if req.tool else None
    if not install:
        try:
            config = wave.select_tool(wave.calc_version(gbw))
            if config.mode == "local" and wave.executable(config.path):
                install = Path(wave.executable(config.path)).parent
        except wave.Failure:
            pass
    install = install or _find_orca_dir()
    if not install or not (install / _tool("orca_plot")).is_file():
        raise ValueError(tr("找不到 orca_plot，请选择 ORCA 工具目录。"))
    return Quantum(str(gbw), str(install), tuple(stamp(p) for p in files), gbw.stem + ".scfp", explicit)


@contextmanager
def staged(q):
    # Container names are embedded in the index. Keep the original basename.
    with tempfile.TemporaryDirectory(prefix="ov-esp-") as td:
        work = Path(td)
        for original in q.revisions:
            src = Path(original[0])
            if stamp(src) != original:
                raise ValueError(wave.message("changed"))
            dst = work / (Path(q.gbw).stem + src.suffix)
            with src.open("rb") as f, dst.open("xb") as g:
                while block := f.read(1024 * 1024):
                    checkpoint()
                    g.write(block)
            if stamp(src) != original:
                raise ValueError(wave.message("changed"))
        yield work
        if any(stamp(r[0]) != r for r in q.revisions):
            raise ValueError(wave.message("changed"))


def select_density(q, work):
    from .surfaces import _tool

    vpot = Path(q.folder) / _tool("orca_vpot")
    container = Path(q.gbw).with_suffix(".densities").name
    if (work / container).exists() and vpot.is_file() and (work / (container + "info")).exists():
        message = _checked([vpot, container], work)
        available = re.findall(r"(?im)^\s*\d+:\s*(.+?\.scfp)\s*$", message)
        if len(available) != 1 or available[0] != q.density:
            raise ValueError(tr("无法唯一匹配 SCF 总密度。请核对原始任务及文件名。"))
    return vpot


def plot(q, work, n, *, potential_grid=False):
    from .surfaces import _tool

    command = [Path(q.folder) / _tool("orca_plot"), Path(q.gbw).name, "-i"]
    if potential_grid:
        listing = _checked(command, work, "1\n2\ny\n12\n")
        hit = re.search(r"(?im)^\s*(\d+)\s*-\s*Electrostatic Potential\s*$", listing)
        if not hit:
            raise ValueError(tr("此工具未提供 ESP 网格选项，请使用 orca_vpot。"))
        choice = hit[1] + "\n" + q.density
    else:
        choice = "2\ny"
    before = set(work.glob("*.cube"))
    msg = _checked(command, work, f"1\n{choice}\n4\n{int(n)}\n11\n12\n")
    files = [p for p in work.glob("*.cube") if p not in before and p.stat().st_size]
    if len(files) != 1:
        raise ValueError(tr("未生成唯一的新 Cube，请检查密度或工具版本。"))
    cube = parse_cube(files[0])
    match = wave.VERSION.search(msg)
    return cube, match[1] if match else ""


def vpot_points(q, work, points_ang, progress=None):
    from .surfaces import _tool

    exe = Path(q.folder) / _tool("orca_vpot")
    out = np.empty(len(points_ang))
    for j in range(0, len(out), 80000):
        checkpoint()
        pts = np.asarray(points_ang[j : j + 80000], float) / esp.BOHR
        pos = work / "points.xyz"
        dest = work / "values.dat"
        dest.unlink(missing_ok=True)
        with pos.open("w", encoding="ascii") as f:
            f.write(f"{len(pts)}\n")
            np.savetxt(f, pts, fmt="%.13g")
        _checked([exe, Path(q.gbw).name, q.density, pos.name, dest.name], work)
        try:
            with dest.open("r", encoding="ascii") as f:
                if int(f.readline()) != len(pts):
                    raise ValueError
                v = np.loadtxt(f, ndmin=2)
            if (
                v.shape != (len(pts), 4)
                or not np.isfinite(v).all()
                or not np.allclose(v[:, :3], pts, atol=2.0e-6, rtol=0)
            ):
                raise ValueError
        except (OSError, ValueError):
            raise ValueError(tr("电势点数、顺序或坐标不符，已停止。")) from None
        out[j : j + len(v)] = v[:, 3]
        if progress:
            progress(j + len(v), len(out))
    return out


def empirical(symbols, xyz, req):
    from .surfaces import _gasteiger_charges
    from .geometry import guess_bonds

    if req.net is None:
        raise ValueError(tr("净电荷未知。请先核实并输入净电荷。"))
    bad = tr("经验模型不能可靠处理离子、金属或独立片段。请使用量化数据或可靠原子电荷。")
    if req.net or any(req.formal) or set(symbols) - set("H B C N O F Si P S Cl Br I".split()):
        raise ValueError(bad)
    graph = [[] for _ in symbols]
    for i, j in guess_bonds(symbols, xyz):
        graph[i].append(j)
        graph[j].append(i)
    seen = set()
    stack = [0]
    while stack:
        i = stack.pop()
        if i in seen:
            continue
        seen.add(i)
        if symbols[i] == "N" and len(graph[i]) >= 4:
            raise ValueError(bad)
        stack.extend(graph[i])
    if len(seen) != len(symbols):
        raise ValueError(bad)
    values = _gasteiger_charges(symbols, xyz)
    if values is None:
        raise ValueError(bad)
    return esp.charges(values, symbols, req.net)


def build(symbols, xyz, quality, mapping, source, req, *, checked=None, refresh=False, progress=None):
    from .surfaces import SURFACE_QUALITIES

    quality_settings = SURFACE_QUALITIES[quality]
    request = req
    field = quantum = charges = None
    density = None
    version = ""
    role = req.mode
    if role == "molden":
        from .molden_esp import build as build_molden
        if source:
            from dataclasses import replace
            req = replace(req, output=str(source))
        return build_molden(symbols, np.asarray(xyz,dtype=float), quality, req, checked=checked, refresh=refresh, progress=progress)
    revisions = ()
    label = ""
    if role == "cube":
        revisions = tuple(stamp(f) for f in (req.density, req.field) if f)
        if req.density:
            density = parse_cube(req.density)
            density.check(symbols, xyz, "density")
        if req.field:
            field = parse_cube(req.field)
            field.check(symbols, xyz, "esp")
        if not density and not field:
            raise ValueError(tr("请选择密度或 ESP Cube。"))
        if any(stamp(r[0]) != r for r in revisions):
            raise ValueError(wave.message("changed"))
        label = "Cube" if density and field else ("ESP Cube" if field else tr("电子密度"))
        if field and field.unit_assumed:
            label += tr("（未注明电势单位，按原子单位读取）")
    elif role in ("auto", "quantum"):
        quantum = locate(source, req)
        if quantum:
            role = "quantum"
            revisions = quantum.revisions
        elif role == "quantum":
            raise ValueError(tr("请提供原始 GBW 及对应的总密度文件。"))
        elif not mapping or not any(
            len(mapping.get(k, ())) for k in esp.CHARGES if mapping.get(k) is not None
        ):
            raise ValueError(tr("请选择 Molden 文件、电子密度或原子电荷。"))
        else:
            role = next(k for k in esp.CHARGES if mapping.get(k) is not None and len(mapping[k]))
    if role in esp.CHARGES:
        charges = esp.charges((mapping or {}).get(role), symbols, req.net)
        if req.net is None and abs(charges.sum() - round(charges.sum())) > max(0.001, len(charges) * 0.5e-5):
            raise ValueError(tr("电荷合计明显偏离整数，请核对来源。"))
        label = esp.CHARGES[role]
    elif role == "estimate":
        charges = empirical(symbols, xyz, req)
        label = "Gasteiger"
    elif role not in ("cube", "quantum"):
        raise ValueError(tr("电势为空或含无效值。"))
    if progress:
        progress(24, tr("正在生成分子表面…"))
    if quantum:
        with staged(quantum) as work:
            exe = select_density(quantum, work)
            density, version = plot(quantum, work, quality_settings["orca_n"])
            density.check(symbols, xyz, "density")
            grid = cube_grid(density)
            version = version or wave.calc_version(quantum.gbw)
            level = esp.density_level(density.datasets[0], req.level, automatic=req.auto_level)
            result = density_surface(density.datasets[0], grid, level)
            if progress:
                progress(60, tr("正在计算表面静电势…"))
            if exe.is_file():
                values = vpot_points(quantum, work, result["vertices"])
                label = "ORCA · SCF · orca_vpot"
            else:
                field, _ = plot(quantum, work, quality_settings["orca_n"], potential_grid=True)
                field.check(symbols, xyz, "esp")
                values = samples(field.datasets[0], cube_grid(field), result["vertices"])
                label = "ORCA · SCF · orca_plot"
            potential(result, values)
    else:
        if density:
            grid = cube_grid(density)
            level = esp.density_level(density.datasets[0], req.level, automatic=req.auto_level)
            result = density_surface(density.datasets[0], grid, level)
        else:
            from vendor.orcaview.esp_surface import approximate_shell

            result = approximate_shell(symbols, xyz, quality)
            grid = result["grid"]
        if progress:
            progress(74, tr("正在计算表面静电势…"))
        if field:
            potential(result, samples(field.datasets[0], cube_grid(field), result["vertices"]))
        elif charges is not None:
            potential(result, esp.point_potential(result["vertices"], xyz, charges))
    if progress:
        progress(96, tr("正在核对并着色…"))
    result.update(
        esp_source=label,
        role=role,
        request=request,
        source=source,
        revisions=revisions,
        real_density=density is not None,
        quantum=quantum,
        field=field,
        tool_version=version,
        point_charges=charges,
        net=req.net,
        symbols=list(symbols),
        coords=np.asarray(xyz).copy(),
        step=float(np.max(np.linalg.norm(grid.axes, axis=1))) if grid.axes is not None else grid.step,
        cube_path=None,
    )
    return result


def export(result, dest, progress=None, *, target=None):
    """Never switch the preview's density or potential model while saving."""
    from .surfaces import write_gaussian_cube
    from core.file_guard import Target
    if target is None:
        target = Target.capture(dest)

    if "esp_values" not in result:
        raise ValueError(tr("电势为空或含无效值。"))
    if "fingerprints" in result:
        from .field_cache import digest
        if any(stamp(rev[0]) != rev or digest(rev[0]) != fingerprint
               for rev, fingerprint in zip(result["revisions"], result["fingerprints"])):
            raise ValueError(wave.message("changed"))
    field = result["field"]
    grid = cube_grid(field) if field else result["grid"]
    if field:
        values = field.datasets[0]
    else:
        values = np.empty(grid.size, dtype="f8")

        def fill(function, *, tracked=False):
            batch_size = 80000
            for i in range(0, grid.size, batch_size):
                checkpoint()
                end = min(i + batch_size, grid.size)
                points = grid.world(np.column_stack(np.unravel_index(np.arange(i, end), grid.shape)))
                if tracked:
                    def update(t):
                        progress(i + t * (end-i), grid.size)
                    values[i:end] = function(points, update if progress else None)
                else:
                    values[i:end] = function(points)
                if progress:
                    progress(end, grid.size)

        q = result.get("quantum")
        if result["role"] == "molden":
            from .molden_esp import fill_grid, inspect_input
            if not result.get("molden_calc"):
                req = result["request"]
                calc = inspect_input(req.molden, result["symbols"], result["coords"], req)
                if (calc.fingerprints != result["fingerprints"]
                        or calc.basis_key != result.get("basis_key")):
                    raise ValueError(wave.message("changed"))
                result = dict(result, molden_calc=calc)
            fill_grid(result, fill)
        elif q:
            with staged(q) as work:
                fill(lambda pts: vpot_points(q, work, pts))
        else:
            fill(lambda pts: esp.point_potential(pts, result["coords"], result["point_charges"]))
        values = values.reshape(grid.shape)
    checkpoint()
    label = result["esp_source"].replace("·", "/").encode("ascii", "replace").decode()
    return write_gaussian_cube(
        dest,
        result["symbols"],
        result["coords"],
        grid,
        values,
        nuclear_charges=result.get("nuclei"), target=target,
        atom_records=result["field"].atoms[:,:2] if result.get("field") is not None else None,
        comment1=f"OrcaView Electrostatic Potential ({label})",
        comment2="Bohr, Hartree/e (a.u.) | "
        + ("total density" if result["real_density"] else "approximate surface"),
    )
