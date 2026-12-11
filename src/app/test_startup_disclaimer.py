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

    def test_boot_preferences_prompt_layout_and_language_default(self):
        from PySide6.QtWidgets import QFrame, QLabel, QPushButton, QRadioButton
        from app.main import show_boot_preferences_prompt
        from core import i18n

        i18n._language = None
        i18n._settings_path = None
        self.addCleanup(lambda: i18n.set_language("zh_CN", persist=False))

        host = QWidget()
        self.addCleanup(host.deleteLater)
        dlg = show_boot_preferences_prompt(host, force=True)
        self.assertIsNotNone(dlg)
        QApplication.processEvents()

        labels = [lbl.text() for lbl in dlg.findChildren(QLabel)]
        self.assertFalse(any("本次开机首次启动" in t for t in labels))
        # 不包含底部蓝色注释框
        self.assertEqual([f for f in dlg.findChildren(QFrame) if type(f) is QFrame], [])
        self.assertIn("启动显示偏好", dlg.windowTitle())

        rbs = dlg.findChildren(QRadioButton)
        self.assertEqual(len(rbs), 4)
        rb_show, rb_hide, rb_zh, rb_en = rbs
        self.assertTrue(rb_zh.isChecked())
        self.assertFalse(rb_en.isChecked())
        self.assertIn("默认", rb_zh.text())
        self.assertNotIn("默认", rb_en.text())

        rb_en.setChecked(True)
        QApplication.processEvents()
        self.assertIn("Startup Preferences", dlg.windowTitle())
        self.assertEqual(rb_zh.text(), "Simplified Chinese (Default)")
        self.assertEqual(rb_en.text(), "English")

        rb_zh.setChecked(True)
        QApplication.processEvents()
        self.assertIn("启动显示偏好", dlg.windowTitle())
        rb_hide.setChecked(True)
        btn_ok = next(b for b in dlg.findChildren(QPushButton) if b.isDefault())
        self.assertEqual(btn_ok.text(), "确定")
        btn_ok.click()
        QApplication.processEvents()

        self.assertEqual(settings.get("language"), "zh_CN")
        self.assertFalse(settings.get("auto_show_results_on_open"))

    def test_tooltip_style_guard_avoids_black_box(self):
        from PySide6.QtCore import QPoint
        from PySide6.QtWidgets import QPushButton, QToolTip
        from app import theme
        from modules.job_runner import JobRunnerWindow

        app = self.app
        theme.apply(app)

        # 1) 父容器带无作用域 background: transparent 时，QTipLabel 仍保持白底细边
        holder = QWidget()
        holder.setStyleSheet("background: transparent; border: none;")
        btn_child = QPushButton("Child", holder)
        holder.show()
        QToolTip.showText(QPoint(12, 12), "点群与对称性", btn_child)
        app.processEvents()
        tips = [w for w in app.topLevelWidgets() if w.metaObject().className() == "QTipLabel"]
        self.assertTrue(tips)
        img = tips[0].grab().toImage()
        self.assertEqual(img.pixelColor(4, 4).name(), "#ffffff")
        self.assertEqual(img.pixelColor(img.width() // 2, 0).name(), "#cbd5e1")
        QToolTip.hideText()
        holder.close()
        holder.deleteLater()

        # 2) JobRunnerWindow 内触发悬浮提示同样无黑框
        sp_out = os.path.join(self._tmp.name, "tip_sp.out")
        with open(sp_out, "w", encoding="utf-8") as fh:
            fh.write("|  1> ! B3LYP def2-SVP\nFINAL SINGLE POINT ENERGY -75.0\n")
        jm = JobRunnerWindow(sp_out, auto_start=False)
        jm.show()
        QToolTip.showText(QPoint(16, 16), jm.btn_open_3d.toolTip() or "Tip", jm.btn_open_3d)
        app.processEvents()
        tips2 = [w for w in app.topLevelWidgets() if w.metaObject().className() == "QTipLabel"]
        self.assertTrue(tips2)
        img2 = tips2[0].grab().toImage()
        self.assertEqual(img2.pixelColor(4, 4).name(), "#ffffff")
        self.assertEqual(img2.pixelColor(img2.width() // 2, 0).name(), "#cbd5e1")
        QToolTip.hideText()
        jm.close()
        jm.deleteLater()
        app.processEvents()


if __name__ == "__main__":
    unittest.main()
