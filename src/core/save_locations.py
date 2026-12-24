"""Save destination policy shared by the structure editor and ORCA input writers."""

from __future__ import annotations

import os
from pathlib import Path
import sys

from core import settings

SOURCES = ("current", "recent", "fixed")


def normalized_order(value):
    order = []
    for item in value if isinstance(value, (list, tuple)) else ():
        if item in SOURCES and item not in order:
            order.append(item)
    return tuple(order + [item for item in SOURCES if item not in order])


def application_dir():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def fixed_folder(value=""):
    path = Path(os.path.expandvars(str(value or "").strip()) or "Inputs").expanduser()
    return path if path.is_absolute() else application_dir() / path


def initial_directory(source=None):
    order = normalized_order(settings.get("save_folder_priority", SOURCES))
    for key in order:
        try:
            if key == "current":
                if not source or not Path(source).is_absolute():
                    continue
                folder = Path(source).parent
            elif key == "recent":
                last = settings.get("last_input_directory", "")
                if not last or not Path(last).is_absolute():
                    continue
                folder = Path(last)
            else:
                folder = fixed_folder(settings.get("fixed_input_directory", ""))
                folder.mkdir(parents=True, exist_ok=True)
            if folder.is_dir() and os.access(folder, os.W_OK):
                return folder
        except (OSError, RuntimeError, ValueError):
            continue
    documents = Path.home() / "Documents"
    return documents if documents.is_dir() else Path.home()


def suggest(path, source=None):
    return initial_directory(source) / Path(path).name


def remember(target):
    folder = str(Path(target).absolute().parent)
    if settings.get("last_input_directory", "") != folder:
        settings.set("last_input_directory", folder)


def resources():
    def bounded(key, default, low, high):
        try:
            return min(high, max(low, int(settings.get(key, default))))
        except (TypeError, ValueError, OverflowError):
            return default

    return bounded("default_nprocs", 16, 1, 1024), bounded("default_maxcore_mb", 1500, 128, 1_000_000)
