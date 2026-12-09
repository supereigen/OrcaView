# -*- coding: utf-8 -*-
"""启动流程：加载卡片只显示进度；免责声明为须手动关闭的独立窗口，可勾选“下次启动时不显示”。"""
from __future__ import annotations

import os
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QWidget

from core import settings


class StartupDisclaimerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        env = patch.dict(os.environ, {"LOCALAPPDATA": self._tmp.name})
        env.start()
        self.addCleanup(env.stop)
        path = patch.object(settings, "_PATH", None)
        path.start()
        self.addCleanup(path.stop)

    def test_splash_has_no_disclaimer_and_dialog_persists_choice(self):
        from PySide6.QtWidgets import QLabel
        from app.main import show_startup_disclaimer
        from app.splash import DISCLAIMER_TEXT, StartupSplash

        splash = StartupSplash("test")
        texts = [lbl.text() for lbl in splash.findChildren(QLabel)]
        self.assertFalse(any("免责声明" in t or DISCLAIMER_TEXT in t for t in texts))
        splash.close()

        host = QWidget()
        self.addCleanup(host.deleteLater)
        self.assertTrue(settings.get("show_startup_disclaimer", True))
        dlg = show_startup_disclaimer(host)
        self.assertIsNotNone(dlg)
        self.assertFalse(dlg.isModal())
        QApplication.processEvents()
        self.assertTrue(dlg.isVisible())       # 不会自动关闭
        dlg.close()                            # 未勾选 → 下次仍显示
        QApplication.processEvents()
        self.assertTrue(settings.get("show_startup_disclaimer", True))

        dlg = show_startup_disclaimer(host)
        dlg.chk_hide.setChecked(True)
        dlg.btn_ok.click()
        QApplication.processEvents()
        self.assertFalse(settings.get("show_startup_disclaimer", True))
        self.assertIsNone(show_startup_disclaimer(host))
        forced = show_startup_disclaimer(host, force=True)
        self.assertIsNotNone(forced)
        self.assertIn("OrcaView", forced.lbl_title.text())
        self.assertEqual(len(forced.dev_labels), 2)
        from PySide6.QtWidgets import QFrame
        frames = [f for f in forced.findChildren(QFrame) if type(f) is QFrame]
        self.assertEqual([f.objectName() for f in frames], ["disclaimerBox"])
        dev_txt = forced.developers_text()
        self.assertIn("Mengyang Han", dev_txt)
        self.assertIn("Haozong Guan", dev_txt)
        self.assertIn("@supereigen", dev_txt)
        self.assertIn("@WilliamWhite080808", dev_txt)
        self.assertIn("Mengyang Han", forced.dev_labels[0].text())
        self.assertIn("@WilliamWhite080808", forced.dev_labels[0].text())
        self.assertIn("Haozong Guan", forced.dev_labels[1].text())
        self.assertIn("@supereigen", forced.dev_labels[1].text())
        self.assertIn("Tsinghua University", dev_txt)
        self.assertIn("Guizhou University", dev_txt)
        self.assertIn("hanmy26@mails.tsinghua.edu.cn", forced.lbl_contact.text())
        self.assertIn("ce.hzguan24@gzu.edu.cn", forced.lbl_contact.text())
        self.assertTrue(all(lbl.openExternalLinks() for lbl in forced.dev_link_labels))
        self.assertIn("MIT License", forced.lbl_license_repo.text())
        self.assertIn("https://github.com/supereigen/OrcaView", forced.lbl_license_repo.text())
        self.assertTrue(forced.lbl_license_repo.openExternalLinks())
        self.assertIn("FACCTs GmbH", forced.lbl_disclaimer.text())
        self.assertNotIn("hanmy26@mails.tsinghua.edu.cn", forced.lbl_disclaimer.text())
        self.assertNotIn("ce.hzguan24@gzu.edu.cn", forced.lbl_disclaimer.text())
        self.assertIn("若有任何想法、建议或使用反馈", forced.lbl_feedback.text())
        self.assertIn("GitHub Issues", forced.lbl_feedback.text())
        self.assertTrue(forced.lbl_feedback.openExternalLinks())
        forced.close()

        from app.splash import DisclaimerDialog
        about = DisclaimerDialog(host, show_checkbox=False)
        self.assertTrue(about.chk_hide.isHidden())
        self.assertEqual(about.btn_ok.text(), "关闭")
        about.close()


if __name__ == "__main__":
    unittest.main()
