"""Capture a user's exact destination before work, publish a complete sibling file once."""

from __future__ import annotations

import hashlib
import os
import stat
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .i18n import tr


def path_key(path):
    return os.path.normcase(str(Path(path).resolve(strict=False)))


def same_path(a, b):
    if not a or not b:
        return False
    if path_key(a) == path_key(b):
        return True
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def _identity(st):
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def revision(path, *, content=False):
    """Missing and inaccessible must be distinct. Always digest input files."""
    path = Path(path)
    try:
        st = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(st.st_mode) or path.is_symlink():
        raise FileExistsError(tr("目标不是普通文件。\n{path}", path=path))
    key = _identity(st)
    if content or path.suffix.lower() == ".inp" or st.st_size <= 2**20:
        with path.open("rb") as fh:
            digest = hashlib.file_digest(fh, "sha256").digest()
            # On Windows fstat and lstat may report different creation times.
            if _identity(os.fstat(fh.fileno()))[:4] != key[:4]:
                raise changed(path)
        if _identity(path.lstat()) != key:
            raise changed(path)
        return key + (digest,)
    return key


def changed(path):
    return FileExistsError(tr("文件已变化，请重新确认。\n{path}", path=path))


@dataclass(frozen=True)
class Target:
    path: Path
    key: str
    stamp: tuple | None
    check: Callable | None = None
    check_data: Callable | None = None

    @classmethod
    def capture(cls, path, check=None, check_data=None):
        p = Path(path).absolute()
        return cls(p, path_key(p), revision(p), check, check_data)

    def verify(self, path=None):
        if path_key(path or self.path) != self.key or revision(self.path) != self.stamp:
            raise changed(self.path)
        if self.check is not None:
            self.check()


def numbered(path, number):
    path = Path(path)
    return path if number == 1 else path.with_name(f"{path.stem}_{number}{path.suffix}")


_LOCK = threading.RLock()


def publish(staged, target, *, increment=False):
    """Use a no-replace operation for a new destination, including after a race."""
    staged = Path(staged)
    if target.check_data is not None:
        target.check_data(staged)
    for n in range(1, 100001):
        dest = numbered(target.path, n)
        with _LOCK:
            if n == 1 and target.stamp is not None:
                for attempt in range(6):
                    target.verify()
                    try:
                        os.replace(staged, dest)
                        return dest
                    except PermissionError:
                        if attempt == 5:
                            raise
                        time.sleep(0.05 * (attempt + 1))
            if path_key(dest.parent) != path_key(Path(target.key).parent):
                raise changed(dest)
            if target.check is not None:
                target.check()
            try:
                if os.name == "nt":
                    # Windows rename never replaces an existing object.
                    os.rename(staged, dest)
                else:
                    # Link and unlink operate on the same filesystem.
                    os.link(staged, dest)
                return dest
            except FileExistsError:
                if not increment:
                    raise changed(dest) from None
    raise FileExistsError(tr("无法找到可用的文件名。"))
