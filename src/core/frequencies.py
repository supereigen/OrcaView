"""Shared display criterion. The sign never disappears from raw output."""

from __future__ import annotations

DEFAULT_CUTOFF = 1.0  # cm^-1, for reports without explicit ORCA flags


def imaginary(value, marked=None, cutoff=None):
    if value >= 0:
        return False
    if marked is not None and cutoff is None:
        return bool(marked)
    return -value >= (DEFAULT_CUTOFF if cutoff is None else max(0.0, float(cutoff)))


def classify(value, marked=None, cutoff=None):
    return {
        "negative": value < 0,
        "orca_imaginary": marked,
        "imaginary": imaginary(value, marked, cutoff),
        "imaginary_cutoff": None
        if marked is not None and cutoff is None
        else (DEFAULT_CUTOFF if cutoff is None else cutoff),
    }
