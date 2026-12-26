"""Regression fixtures for display boundaries, semantic filtering and visual navigation."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from core import ui_tokens as T

from .log_format import classify
from .log_view import filtered, scan_log, trimmed
from .ui import JobRunnerWindow

SUMMARY = """Nucleus 13C :
Total shielding tensor (ppm):
     23.481 23.782 30.026
Total 23.481 23.782 30.026 iso= 25.763
CHEMICAL SHIELDING SUMMARY (ppm)
-----------------
 Nucleus  Element    Isotropic     Anisotropy
 -------  -------  ------------   ------------
     13     C       22.554       30.140
ORCA JOB NUMBER 2
     14     C       85.223       40.10
SUMMARY OF ISOTROPIC COUPLING CONSTANTS J (Hz)
      0 C        1 H
 0 C 0.000   7.5
 1 H 7.5     0.000
NO LB ZA FRAG MASS
RMS gradient 2.1D-06 2E-06 NO
Error calling orca_scf
***imaginary mode***
"""


class LogDisplayTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.tmp / "display.out"

    def monitor(self, raw):
        self.path.write_bytes(raw.encode())
        w = JobRunnerWindow(self.path, auto_start=False, managed=True)
        self.addCleanup(w.close)
        w._ensure_analysis("log")
        w._monitor.read_new()
        w._refresh_log(force=True)
        return w

    def test_bounded_tail_keeps_partial_and_complete_rows(self):
        for count in (3999, 4000, 4001, 6000):
            for end in ("", "\n"):
                raw = "\n".join(f"r{i}" for i in range(count)) + end
                shown = trimmed(raw)
                self.assertEqual(shown.endswith("\n"), bool(end))
                self.assertLessEqual(len(shown.split("\n")), 4000)
                self.assertTrue(shown.endswith(f"r{count - 1}" + end))
        for raw in ("noise\n" + "a" * 511997 + "\nb\n", "x" * 570000 + "\nwhole\npart"):
            self.assertTrue(raw.endswith(trimmed(raw)))
            self.assertLessEqual(len(trimmed(raw)), 512000)
        self.assertEqual(trimmed("x" * 570000 + "\nwhole\npart"), "whole\npart")
        self.assertTrue(trimmed("x\n" + "a" * 511999 + "\n").startswith("a"))

    def test_real_append_crlf_huge_block_and_truncation(self):
        w = self.monitor("".join(f"row{i}\n" for i in range(4001)))

        def append(s):
            with self.path.open("ab") as f:
                f.write(s.encode())
            w._monitor.read_new()
            w._refresh_log()
            return w._log_view.toPlainText()

        self.assertTrue(append("Nucleus 13").endswith("row4000\nNucleus 13"))
        append("C :\r")
        self.assertTrue(append("\nTotal").endswith("Nucleus 13C :\nTotal"))
        self.assertTrue(
            append(" shielding tensor (ppm):\n" + "big output\n" * 22000).endswith(
                "big output\n"
            )
        )
        self.assertTrue(append("Nucleus 1H :\n").endswith("big output\nNucleus 1H :\n"))
        self.assertLessEqual(w._log_view.document().blockCount(), 4000)
        self.path.write_bytes(b"NEW FILE\n")
        w._monitor.read_new()
        w._refresh_log()
        self.assertEqual(w._log_view.toPlainText(), "NEW FILE\n")

    def test_classification_and_split_context(self):
        self.assertEqual(classify("NO LB ZA FRAG MASS")[0], "header")
        self.assertEqual(classify("WARNING")[0], "text")
        self.assertEqual(classify("   Orientation:")[0], "header")
        self.assertEqual(classify("0.1  1.23E-05  -3D-5")[0], "matrix")
        self.assertEqual(
            list(filtered(SUMMARY.splitlines(), "alert", "")),
            ["Error calling orca_scf", "***imaginary mode***"],
        )
        key = list(filtered(SUMMARY.splitlines(), "key", ""))
        self.assertTrue(any("22.554" in r for r in key))
        self.assertFalse(any("85.223" in r for r in key))
        self.assertTrue(any("7.5" in r for r in key))
        cut = SUMMARY.index("22.554") + 2
        self.path.write_bytes(SUMMARY.encode())
        prev = scan_log(self.path, "utf8", cut, "key", "", chunk=9)
        after = scan_log(self.path, "utf8", len(SUMMARY), "key", "", prev, chunk=11)
        self.assertEqual(after.text().splitlines(), key)
        self.assertEqual(after.scanned, len(SUMMARY) - cut)

    def test_scrolling_pauses_follow_and_preserves_the_reading_position(self):
        w = self.monitor("".join(f"row {i}\n" for i in range(1000)))
        w._switch_view("log")
        w.show()
        self.app.processEvents()
        w._scroll_log_bottom()
        bar = w._log_view.verticalScrollBar()
        self.assertGreater(bar.maximum(), 100)
        bar.setValue(100)
        self.assertFalse(w._chk_autoscroll.isChecked())
        w._show_log(delta="more\n")
        self.assertEqual(bar.value(), 100)
        bar.setValue(bar.maximum())
        self.assertTrue(w._chk_autoscroll.isChecked())
        w._show_log(delta="last\n")
        self.assertEqual(bar.value(), bar.maximum())

    def test_find_copy_and_emphasis(self):
        w = self.monitor(SUMMARY)
        w._log_highlighter.rehighlight()
        doc = w._log_view.document()

        def color(text):
            cur = doc.find(text)
            self.assertFalse(cur.isNull())
            block = cur.block()
            pos = cur.selectionStart() - block.position()
            spans = block.layout().formats()
            fmt = next(
                span.format
                for span in spans
                if span.start <= pos < span.start + span.length
            )
            return fmt.foreground().color().name().upper()

        self.assertEqual(color("iso="), T.LOG_ENERGY)
        self.assertNotEqual(color("NO LB"), T.DANGER_TEXT)
        self.assertEqual(color("Error calling"), T.DANGER_TEXT)
        self.assertEqual(color("imaginary"), T.WARNING_TEXT)
        self.assertEqual(color("22.554"), T.LOG_ENERGY)
        w._log_search.setText("7.5")
        w._filter_kind.setCurrentIndex(1)
        self.assertEqual(len(w._hits), 2)
        self.assertIn("Total", w._log_view.toPlainText())
        w._jump_match(1)
        self.assertEqual(w._counter.text(), "2/2")
        w._jump_match(1)
        self.assertEqual(w._counter.text(), "1/2")
        w._filter_kind.setCurrentIndex(0)
        self.assertNotIn("Total", w._log_view.toPlainText())
        w._log_search.clear()
        w._set_log_mode("all")
        self.assertIn("Total", w._log_view.toPlainText())
        cur = doc.find("iso= 25.763")
        w._log_view.setTextCursor(cur)
        from unittest.mock import patch

        with patch.object(QApplication, "clipboard") as cb:
            w._copy_log()
            cb.return_value.setText.assert_called_with("iso= 25.763")
            cur.clearSelection()
            w._log_view.setTextCursor(cur)
            w._copy_log()
            cb.return_value.setText.assert_called_with(w._log_view.toPlainText())
