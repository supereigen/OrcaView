"""Plan all names first. No Qt calls in the batch worker."""

from __future__ import annotations

import os
from concurrent.futures import CancelledError
from dataclasses import dataclass
from pathlib import Path

import file_output
from core.cancellation import checkpoint
from core.file_guard import Target, changed, numbered, path_key, revision
from core.i18n import tr
from core.job_files import Approval, busy


@dataclass
class Item:
    source: Path
    destination: Path
    stamp: tuple | None = None
    target: Target | None = None
    reason: str = ""


def plan(paths, folder, suffix, *, mode="number", parent=None):
    from display.save_guard import confirm, monitor_of, owner_of

    sources = [Path(p).absolute() for p in paths]
    protected = {path_key(p) for p in sources}
    reserved = set()
    items = []
    for source in sources:
        base = (Path(folder) if folder else source.parent) / (source.stem + suffix)
        item = Item(source, base)
        items.append(item)
        try:
            item.stamp = revision(source)
            if item.stamp is None:
                raise FileNotFoundError(str(source))
            for n in range(1, 100002):
                candidate = numbered(base, n)
                key = path_key(candidate)
                unavailable = (
                    key in reserved
                    or busy(candidate, external=False)
                    or parent is not None
                    and (owner_of(candidate) or monitor_of(candidate))
                )
                exists = os.path.lexists(candidate)
                if unavailable or exists or key in protected:
                    if mode == "number":
                        continue
                    if (
                        mode == "confirm"
                        and parent is not None
                        and not unavailable
                        and (key not in protected or key == path_key(source))
                    ):
                        approval = confirm(
                            parent,
                            candidate,
                            run=False,
                            allow_queue=False,
                            allow_alternative=False,
                        )
                        if approval is not None:
                            item.target = approval.target
                            item.destination = candidate
                            reserved.add(key)
                            break
                    item.reason = tr("已跳过重名或占用的文件")
                    break
                approval = Approval(candidate)
                if approval.target.stamp is not None:
                    if mode == "number":
                        continue
                    raise changed(candidate)
                item.target = approval.target
                item.destination = candidate
                reserved.add(key)
                break
            else:
                item.reason = tr("无法找到可用的文件名。")
        except (OSError, ValueError) as exc:
            item.reason = str(exc)
    return items


def execute(items, build):
    results = []
    for item in items:
        checkpoint()
        src, dest = item.source, item.destination
        try:
            if not item.target:
                raise ValueError(item.reason)
            if revision(src) != item.stamp:
                raise changed(src)
            writer, args, options = build(src)
            checkpoint()
            if revision(src) != item.stamp:
                raise changed(src)
            result = writer(
                dest,
                *args,
                **options,
                overwrite=item.target.stamp is not None,
                target=item.target,
            )
        except CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - preserve one failure receipt per source
            result = file_output.OutputResult(False, str(dest), message=str(exc))
        results.append(result)
    return results
