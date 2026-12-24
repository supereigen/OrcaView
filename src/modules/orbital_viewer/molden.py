"""Backward-compatible public API for the shared streaming reader."""
from vendor.orcaview import iso_native as _native  # also registers the optional coefficient reader
from core.molden import (Atom, Shell, Molden, Orbital, MoldenError, UnsupportedShell,
                            BOHR_TO_ANG, SHELL_LETTERS, frontier_window_indices,
                            parse_molden, parse_molden_text, _index_records)
