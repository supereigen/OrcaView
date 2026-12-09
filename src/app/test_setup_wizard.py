# -*- coding: utf-8 -*-
"""app.test_setup_wizard —— 交互式安装向导（滚动协议解锁 + 开源确认选择题 + 可跳过 ORCA + 文件关联）单测。"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PySide6.QtWidgets import QApplication


class SetupWizardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])

    def test_agreement_scroll_and_quiz_gate_and_oobe_flow(self):
        from app.setup_wizard import SUPPORTED_FILE_ASSOCS, SetupWizard, default_install_dir
        from app.splash import EMAIL_GUAN, EMAIL_HAN, LEGAL_AGREEMENT_TEXT

        self.assertIn("Mengyang Han", LEGAL_AGREEMENT_TEXT)
        self.assertIn("Haozong Guan", LEGAL_AGREEMENT_TEXT)
        self.assertNotIn("MengYang", LEGAL_AGREEMENT_TEXT)
        self.assertIn(EMAIL_HAN, LEGAL_AGREEMENT_TEXT)
        self.assertIn(EMAIL_GUAN, LEGAL_AGREEMENT_TEXT)
        self.assertIn("侵权", LEGAL_AGREEMENT_TEXT)

        wiz = SetupWizard()
        self.addCleanup(wiz.close)

        # 第 1 页：初始时「下一步」禁用、协议勾选框在未滚到底前禁用
        self.assertEqual(wiz.stack.currentIndex(), 0)
        self.assertFalse(wiz.btn_next.isEnabled())
        self.assertFalse(wiz.chk_agree.isEnabled())

        # 滚到底部解锁勾选框，但未答对确认题前仍不允许进入下一步
        sb = wiz.txt_legal.verticalScrollBar()
        wiz._on_legal_scrolled(max(0, sb.maximum()))
        self.assertTrue(wiz.chk_agree.isEnabled())
        wiz.chk_agree.setChecked(True)
        self.assertFalse(wiz.btn_next.isEnabled())

        # 选错（“是，官方程序”）仍禁用并提示错误
        wiz.rb_quiz_yes.setChecked(True)
        self.assertFalse(wiz.btn_next.isEnabled())
        self.assertIn("不正确", wiz.lbl_quiz_feedback.text())

        # 选对（“否，第三方免费开源程序”）解锁下一步
        wiz.rb_quiz_no.setChecked(True)
        self.assertTrue(wiz.btn_next.isEnabled())

        # 第 2 页：默认安装路径位于 Program Files\ORCA View
        wiz._on_next()
        self.assertEqual(wiz.stack.currentIndex(), 1)
        self.assertEqual(wiz.edit_install_dir.text(), default_install_dir())
        self.assertIn("Program", wiz.edit_install_dir.text())

        # 第 3 页：ORCA 路径支持「暂时跳过」（类 Win11 初始化）
        wiz._on_next()
        self.assertEqual(wiz.stack.currentIndex(), 2)
        self.assertFalse(wiz.btn_skip.isHidden())
        wiz.edit_orca_dir.setText(r"C:\FakeORCA")
        wiz._on_skip_orca()
        self.assertEqual(wiz.stack.currentIndex(), 3)
        self.assertEqual(wiz.edit_orca_dir.text(), "")

        # 第 4 页：完整列出支持的文件扩展名（含 .out / .inp / .com / .log / .xyz / .molden / .cube / .gbw / .hess）
        exts = set(wiz.selected_extensions())
        for expected in (".out", ".inp", ".xyz", ".molden", ".cube", ".gbw", ".hess", ".com", ".log"):
            self.assertIn(expected, exts)
        self.assertGreaterEqual(len(SUPPORTED_FILE_ASSOCS), 12)

        wiz._set_assoc_preset("none")
        self.assertEqual(wiz.selected_extensions(), [])
        wiz._set_assoc_preset("all")
        self.assertEqual(len(wiz.selected_extensions()), len(SUPPORTED_FILE_ASSOCS))

    def test_pack_setup_zip_contains_setup_exe_and_payload(self):
        import zipfile
        import sys
        tools_rel = Path(__file__).resolve().parents[2] / "tools" / "release"
        if str(tools_rel) not in sys.path:
            sys.path.insert(0, str(tools_rel))
        from pack_sfx import pack_setup_zip

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bdir = root / "build"
            (bdir / "_internal").mkdir(parents=True)
            (bdir / "ORCA-View.exe").write_bytes(b"MZ_APP")
            (bdir / "_internal" / "ov_iso.dll").write_bytes(b"DLL")
            (bdir / "LICENSE").write_text("MIT", encoding="utf-8")
            setup_exe = root / "ORCA-View-Setup.exe"
            setup_exe.write_bytes(b"MZ_SETUP")
            out_zip = root / "ORCA-View-v1.0.1-win64-setup.zip"

            info = pack_setup_zip(bdir, setup_exe, out_zip, root_folder="ORCA-View-v1.0.1-Setup")
            self.assertGreaterEqual(info["file_count"], 4)
            with zipfile.ZipFile(out_zip, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("ORCA-View-v1.0.1-Setup/ORCA-View-Setup.exe", names)
                self.assertIn("ORCA-View-v1.0.1-Setup/_payload/ORCA-View.exe", names)
                self.assertIn("ORCA-View-v1.0.1-Setup/_payload/_internal/ov_iso.dll", names)


if __name__ == "__main__":
    unittest.main()
