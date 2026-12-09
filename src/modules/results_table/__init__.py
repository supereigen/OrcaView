"""Batch results table. The app coordinates parsing the requested files."""


def build_dialog(parent=None):
    from .window import ResultsTable
    return ResultsTable(parent)
