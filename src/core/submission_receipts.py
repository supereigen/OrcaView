"""Small, durable scheduler receipts. Do not store input, scripts or credentials."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import tempfile
import time
from pathlib import Path, PurePosixPath

from . import settings
from .file_guard import path_key
from .i18n import tr
from .ssh_monitor import SSHError, remote_path


def _directory():
    return Path(settings._settings_base()) / "submission-receipts"


def _site(config):
    host = config.profile
    return [host.host.lower(), int(host.port), host.user, config.kind]


def _key(config, source, content):
    canonical = (
        content.removeprefix("\ufeff")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .rstrip("\n")
    )
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    identity = [_site(config), path_key(source), digest]
    return hashlib.sha256(json.dumps(identity).encode("utf-8")).hexdigest(), digest


def _path(key):
    if not re.fullmatch("[a-f0-9]{64}", key):
        raise ValueError(tr("回执记录无效。"))
    return _directory() / (key + ".json")


def pending(config, source, content):
    key, _ = _key(config, source, content)
    try:
        return _read(_path(key), config)
    except FileNotFoundError:
        return None


def unresolved(config):
    for p in _directory().glob("*.json"):
        try:
            entry = _read(p, config)
            if entry:
                yield entry
        except (OSError, ValueError):
            continue


def _read(path, config):
    entry = json.loads(path.read_text(encoding="utf-8"))
    if (
        not isinstance(entry, dict)
        or entry.get("key") != path.stem
        or not re.fullmatch(r"ov_orca_[A-Za-z0-9_]+", str(entry.get("name", "")))
        or not isinstance(entry.get("directory"), str)
        or PurePosixPath(entry["directory"]).name != entry["name"]
    ):
        raise ValueError(tr("回执记录无效。"))
    return entry if entry.get("site") == _site(config) else None


def begin(config, source, content, name):
    key, digest = _key(config, source, content)
    path = _path(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    directory = str(PurePosixPath(remote_path(config.workdir)) / name)
    entry = {
        "key": key,
        "digest": digest,
        "source": Path(source).name,
        "name": name,
        "directory": directory,
        "site": _site(config),
        "time": time.time(),
        "status": "unconfirmed",
    }
    # Publish before opening the connection. A second process must never replace it.
    from .file_guard import Target, publish

    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as fh:
        tmp = Path(fh.name)
        fh.write(json.dumps(entry, ensure_ascii=False).encode("utf-8"))
        fh.flush()
        os.fsync(fh.fileno())
    try:
        publish(tmp, Target(path, path_key(path), None))
    except FileExistsError:
        raise SSHError(tr("上次提交尚未确认，请先核对回执。")) from None
    finally:
        tmp.unlink(missing_ok=True)
    return entry


def finish(entry, status, job_id=""):
    if not entry:
        return
    path = _path(entry["key"])
    if json.loads(path.read_text(encoding="utf-8")) != entry:
        raise SSHError(tr("回执记录已更新，请重新核对。"))
    # Keep the decision for diagnostics, separate from the pending set.
    record = dict(entry, status=status, job_id=job_id, checked=time.time())
    history = path.parent / "history"
    history.mkdir(exist_ok=True)
    with (history / (entry["name"] + ".json")).open("x", encoding="utf-8") as fh:
        json.dump(record, fh, ensure_ascii=False)
        fh.flush()
        os.fsync(fh.fileno())
    path.unlink()


def recover(config, entry):
    """Read only. A queue miss never proves a job was rejected."""
    from .cluster import execute, submitted_id
    from .cluster_jobs import Job, fetch_jobs

    if entry != _read(_path(entry["key"]), config):
        raise SSHError(tr("回执记录已更新，请重新核对。"))
    name = entry["name"]
    folder = remote_path(entry["directory"])
    try:
        jobs, _ = fetch_jobs(config, include_all=True)
        exact = [
            job
            for job in jobs.values()
            if job.name == name
            and (not job.directory or PurePosixPath(job.directory).name == name)
        ]
        if len(exact) == 1:
            return exact[0]
    except SSHError:
        pass
    # The marker is generated in this attempt's private directory; never rerun submit.
    tag = "OV_CHECK_" + name
    program = (
        f"cd -- {shlex.quote(folder)} || exit 1\n"
        f"test -s .ov-submitted || exit 1\nprintf '%s\\n' '{tag}' \"$PWD\"\n"
        "cat .ov-submitted\n"
    )
    try:
        response = execute(config.profile, program)
        _, sep, reply = response.replace("\r\n", "\n").partition(tag + "\n")
        directory, _, answer = reply.partition("\n")
        if (
            not sep
            or not directory.startswith("/")
            or PurePosixPath(directory).name != name
        ):
            return None
        job_id = submitted_id(config.kind, answer)
        return Job(job_id, "SUBMITTED", name, directory, directory + "/job.out")
    except SSHError:
        return None
