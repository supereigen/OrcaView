"""Run the official converter in isolation and validate this invocation's output."""
from __future__ import annotations

from concurrent.futures import CancelledError
from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
import threading
import time
from uuid import uuid4

from core import settings, wave
from core.cancellation import checkpoint
from core.wave import BLOCK, Failure, FORMATS, Result, identity
from .molden import UnsupportedShell, parse_molden

_guard = threading.Lock()
_active = set()


@contextmanager
def exclusive(key):
    with _guard:
        if key in _active:
            raise Failure("busy")
        _active.add(key)
    try:
        yield
    finally:
        with _guard:
            _active.discard(key)


def revision(path):
    st = path.stat()
    if not path.is_file() or not st.st_size:
        raise Failure("source")
    digest = hashlib.sha256()
    with path.open("rb") as src:
        while chunk := src.read(BLOCK):
            checkpoint()
            digest.update(chunk)
    if path.stat().st_mtime_ns != st.st_mtime_ns:
        raise Failure("changed")
    return [str(path.absolute()), st.st_size, st.st_mtime_ns, digest.hexdigest()]


def _copy(path, dest, progress, *, overwrite=False, guard=None):
    from .file_guard import Target, publish
    if guard is None:
        guard = Target.capture(dest)
    if guard.stamp is not None and not overwrite:
        raise FileExistsError(str(dest))
    guard.verify(dest)
    total = path.stat().st_size
    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as tmp:
        part = Path(tmp.name)
    try:
        with path.open("rb") as src, part.open("wb") as dst:
            while chunk := src.read(BLOCK):
                checkpoint()
                dst.write(chunk)
                progress(dst.tell(), total)
        checkpoint()
        publish(part, guard)
    finally:
        part.unlink(missing_ok=True)


def validate(file, fmt, progress=None, *, generated=True):
    if not file.is_file() or not file.stat().st_size:
        raise Failure("invalid")
    with file.open("rb") as stream:
        head = stream.read(4096).lower()
        stream.seek(max(0, file.stat().st_size - 65536))
        tail = stream.read().strip().lower()
    if fmt == "mkl":
        if b"$coord" not in head or b"$end" not in tail or b"$basis" not in head and not _has_basis(file):
            raise Failure("invalid")
        return None
    if not generated and file.suffix.lower() in (".fch",".fchk"):
        return parse_molden(file,progress=progress)
    if b"[molden format]" not in head and head[:2] not in (b"\xff\xfe",b"\xfe\xff"):
        raise Failure("invalid")
    try:
        parsed = parse_molden(file, progress=progress)
        if not parsed.orbitals or not parsed.nbf or any(
                not math.isfinite(o.energy) or not math.isfinite(o.occupation)
                or o.spin.lower() not in ("alpha", "beta") for o in parsed.orbitals):
            raise Failure("invalid")
        # ORCA emits dense coefficient rows. User-provided sparse Molden is also legal.
        if generated:
            if not parsed.complete or not parsed.dense:
                raise Failure("invalid")
            # The shared parser already verified the full AO permutation for
            # each dense orbital. [Nval] or [Pseudo] may legally follow [MO].
        return parsed
    except UnsupportedShell:
        raise Failure("unsupported") from None
    except (ValueError, IndexError, ArithmeticError):
        raise Failure("invalid") from None


def _has_basis(path):
    with path.open("rb") as stream:
        for line in stream:
            checkpoint()
            if line.strip().lower() == b"$basis":
                return True
    return False


def _cached(root, key):
    try:
        meta = json.loads((root / (key + ".json")).read_text("utf8"))
        file = root / Path(meta["name"]).name
        if file.is_file() and revision(file) == meta["revision"]:
            return file
    except (ValueError, KeyError, OSError, Failure):
        pass


def _remember(root, key, file):
    row = dict(name=file.name, revision=revision(file))
    tmp = root / (uuid4().hex + ".tmp")
    tmp.write_text(json.dumps(row), encoding="utf8")
    os.replace(tmp, root / (key + ".json"))


def convert(req, report=lambda *args: None, *, root=None):
    start = time.monotonic()
    result = Result()
    settings.hold_wave_files(result)
    last = 0

    def progress(stage, pct, done=0, total=0):
        nonlocal last
        checkpoint()
        result.stage = stage
        last = max(last, int(pct))
        report(stage, last, done, total)

    try:
        if req.save:
            from .file_guard import Target
            if req.save_target is None:
                req.save_target = Target.capture(req.save)
            req.save_target.verify(req.save)
        progress("inspect", 2)
        source = Path(req.source)
        suffix = source.suffix.lower()
        if req.fmt not in FORMATS or not req.source:
            raise Failure("source")
        if not req.remote:
            if not source.is_file() or not source.stat().st_size:
                raise Failure("source")
            req.size = source.stat().st_size
            req.version = wave.calc_version(source)
        if not req.tool and not req.existing:
            req.tool = wave.select_tool(req.version)
        tool = req.tool or wave.Tool()
        result.mode = tool.mode
        root = Path(root or settings.cache_dir("wave"))
        root.mkdir(parents=True, exist_ok=True)
        if tool.mode == "ssh":
            if not req.confirmed:
                raise Failure("consent")
            from core import wave_remote
            cluster = req.cluster or wave.site_config(tool.site)
            req.cluster = cluster
            progress("connect", 4)
            endpoint = wave_remote.endpoint(cluster)
        elif req.remote:
            raise Failure("consent")
        else:
            endpoint = ""
        # Existing files are parsed directly. Only conversion inputs need a cache fingerprint.
        stamp = wave_remote.revision(req) if req.remote else (None if req.existing else revision(source))
        key = identity((stamp, endpoint, tool.payload(), wave.tool_stamp(tool), req.fmt, 2))
        lock_key = identity((endpoint, req.source, req.remote, req.fmt)) if endpoint else key
        with exclusive(lock_key):
            checkpoint()
            target = source if req.existing and not req.remote else _cached(root, key)
            result.cached = bool(target and target != source)
            if not target:
                ext = FORMATS[req.fmt]
                target = root / (key[:12] + "-" + uuid4().hex[:16] + ext)
                if tool.mode == "ssh":
                    wave_remote.perform(req, result, root, key, stamp, target, progress)
                else:
                    args = wave.arguments(suffix, req.fmt)
                    with tempfile.TemporaryDirectory(dir=root, prefix="ov-") as tmp:
                        work = Path(tmp)
                        wave.command(tool, work, args)
                        dest = work / ("input" + suffix)
                        _copy(source, dest, lambda n, size: progress("copy", 5 + 17*n/size, n, size), overwrite=True)
                        if revision(dest)[-1] != stamp[-1]:
                            raise Failure("changed")
                        progress("convert", 25)
                        wave.local_run(tool, work, args)
                        result.code = 0
                        candidates = [work / ("input" + s) for s in ((ext,) if req.fmt == "mkl" else wave.MOLDEN)]
                        product = next((p for p in candidates if p.is_file() and not p.is_symlink() and p.stat().st_size), None)
                        if not product:
                            raise Failure("invalid")
                        os.replace(product, target)
                if not req.remote and revision(source) != stamp:
                    target.unlink(missing_ok=True)
                    raise Failure("changed")
            progress("parse", 78)
            result.path = str(target)
            try:
                result.parsed = validate(target, req.fmt, lambda n, _: progress("parse", 78 + min(100, n)*.15),
                                         generated=not req.existing)
            except Failure as failure:
                if failure.category != "unsupported":
                    result.path = ""
                    if not result.cached and target != source:
                        target.unlink(missing_ok=True)
                raise
            if result.parsed is not None and not req.existing:
                from .gaussian_basis import record_conversion
                record_conversion(result.parsed, tool.mode)
            if not result.cached and target != source:
                _remember(root, key, target)
                if tool.mode == "ssh":
                    wave_remote.completed(req, root)
            if req.save and Path(req.save).resolve() != target.resolve():
                if not req.remote and Path(req.save).resolve() == source.resolve():
                    raise Failure("permission")
                _copy(target, Path(req.save), lambda n, size: progress("save", 93 + 3*n/size, n, size), overwrite=True, guard=req.save_target)
            if req.tool and tool.name and not req.existing and tool.mode == "local":
                if any(t == tool for t in wave.tools()) and settings.get("wave_last") != tool.name:
                    settings.set("wave_last", tool.name)
    except CancelledError:
        result.category = "cancelled"
    except Failure as error:
        result.category, result.detail = error.category, error.detail
        if error.code is not None:
            result.code = error.code
    except FileExistsError as exc:
        result.category, result.detail = "changed", str(exc)
    except PermissionError:
        result.category = "permission"
    except OSError:
        result.category = "storage"
    except Exception:
        result.category = "ssh" if result.mode == "ssh" and result.stage != "parse" else "invalid"
    result.seconds = time.monotonic() - start
    return result
