# -*- coding: utf-8 -*-
"""display.settings_dialog 与 core.i18n 单元测试（offscreen 可独立运行）。"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from core import i18n, settings
from display.settings_dialog import SettingsDialog, _probe_orca_dir


def _app():
    return QApplication.instance() or QApplication([])


class SettingsAndI18nTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self._patch_env = patch.dict(os.environ, {"LOCALAPPDATA": self._tmp.name})
        self._patch_env.start()
        self.addCleanup(self._patch_env.stop)
        self._patch_path = patch.object(settings, "_PATH", None)
        self._patch_path.start()
        self.addCleanup(self._patch_path.stop)
        i18n._language = None
        i18n._settings_path = None
        self.addCleanup(lambda: i18n.set_language("zh_CN", persist=False))

    def test_i18n_switch_fallback_and_listeners(self):
        self.assertEqual(i18n.get_language(), "zh_CN")
        self.assertEqual(i18n.tr("打开文件"), "打开文件")

        fired = []
        cb = lambda: fired.append(i18n.get_language())
        i18n.register_listener(cb)
        self.addCleanup(lambda: i18n.unregister_listener(cb))

        i18n.set_language("en_US")
        self.assertEqual(i18n.get_language(), "en_US")
        self.assertEqual(i18n.tr("打开文件"), "Open File")
        self.assertEqual(i18n.tr("工具 ▾"), "Tools ▾")
        self.assertEqual(i18n.tr("{size} · {count} 个文件", size="1.2 MB", count=3), "1.2 MB · 3 file(s)")
        self.assertEqual(i18n.tr("未注册的自定义提示"), "未注册的自定义提示")
        self.assertEqual(fired, ["en_US"])

        i18n.set_language("invalid_locale")
        self.assertEqual(i18n.get_language(), "zh_CN")

    def test_settings_dialog_tabs_persist_and_cache(self):
        # 造一个模拟 ORCA 目录与缓存文件
        fake_orca = Path(self._tmp.name) / "fake_orca"
        fake_orca.mkdir()
        (fake_orca / "orca.exe").write_bytes(b"stub")
        (fake_orca / "orca_2mkl.exe").write_bytes(b"stub")
        probe = _probe_orca_dir(str(fake_orca))
        self.assertTrue(probe["orca"])
        self.assertTrue(probe["orca_2mkl"])
        self.assertFalse(probe["orca_plot"])

        cfile = Path(settings.cache_dir("orbitals")) / "mo_cache.npz"
        cfile.write_bytes(b"0" * 4096)

        dlg = SettingsDialog()
        self.addCleanup(dlg.close)
        emitted = []
        dlg.settings_applied.connect(emitted.append)

        for key in ("general", "display", "orca", "interaction", "storage", "update"):
            dlg.open_tab(key)
            self.assertFalse(dlg.grab().isNull())

        dlg.open_tab("general")
        dlg._select_combo(dlg.combo_lang, "en_US")
        dlg._select_combo(dlg.combo_energy_unit, "eV")
        dlg.open_tab("orca")
        dlg.edit_orca_dir.setText(str(fake_orca))
        dlg.spin_nprocs.setValue(16)
        dlg.open_tab("interaction")
        dlg.chk_invert_zoom.setChecked(True)
        dlg.slider_zoom_speed.setValue(140)
        dlg.open_tab("storage")
        dlg._select_combo(dlg.combo_export_fmt, "jpg")
        self.assertFalse(dlg.chk_export_trans.isEnabled())
        self.assertFalse(dlg.chk_export_trans.isChecked())
        dlg._select_combo(dlg.combo_export_fmt, "png")
        self.assertTrue(dlg.chk_export_trans.isEnabled())
        dlg.chk_export_trans.setChecked(True)

        payload = dlg._apply_changes()
        self.assertEqual(len(emitted), 1)
        self.assertEqual(payload["language"], "en_US")
        self.assertEqual(settings.get("language"), "en_US")
        self.assertEqual(settings.get("energy_unit"), "eV")
        self.assertEqual(settings.get("orca_dir"), str(fake_orca))
        self.assertEqual(settings.get("default_nprocs"), 16)
        self.assertTrue(settings.get("mouse_invert_zoom"))
        self.assertAlmostEqual(settings.get("mouse_zoom_speed"), 1.4, places=2)
        self.assertTrue(settings.get("export_transparent"))
        self.assertEqual(dlg.windowTitle(), "Settings")

        # 清理缓存仅清理衍生文件，不破坏 settings.json
        b0, n0 = settings.cache_usage()
        self.assertGreaterEqual(b0, 4096)
        self.assertGreaterEqual(n0, 1)
        settings.clear_cache()
        b1, n1 = settings.cache_usage()
        self.assertEqual((b1, n1), (0, 0))
        self.assertEqual(settings.get("energy_unit"), "eV")

    def test_settings_storage_atomic_and_corruption_safe(self):
        settings.set("energy_unit", "eV")
        appearance = settings.get("appearance", {}) or {}
        if isinstance(appearance, dict):
            appearance["__probe__"] = 1          # 修改返回值不得污染缓存
            self.assertNotIn("__probe__", settings.get("appearance", {}) or {})
        path = settings._path()
        folder = os.path.dirname(path)
        self.assertFalse([f for f in os.listdir(folder) if f.endswith(".tmp")])
        # 带 BOM 的 UTF-8（记事本另存）仍可读取
        raw = Path(path).read_text(encoding="utf-8")
        Path(path).write_text(raw, encoding="utf-8-sig")
        self.assertEqual(settings.get("energy_unit"), "eV")
        # 损坏的文件改名留档，不抛异常，不覆盖原件
        Path(path).write_bytes(b"\xff\xfe{ not json")
        self.assertEqual(settings.get("energy_unit", "Eh"), "Eh")
        self.assertTrue([f for f in os.listdir(folder) if ".corrupt-" in f])
        settings.set("energy_unit", "kcal")
        self.assertEqual(settings.get("energy_unit"), "kcal")

    def test_factory_defaults_and_legacy_migration(self):
        # 全新环境默认参数：16 核 / 1500 MB / 20 GB (20480 MB) / molden
        self.assertEqual(settings.get("default_nprocs"), 16)
        self.assertEqual(settings.get("default_maxcore_mb"), 1500)
        self.assertEqual(settings.get("cache_limit_mb"), 20480)
        # 外部文件修改自动加载与结果面板默认开启，半透红蓝为默认轨道样式，默认字号 10.5 pt
        self.assertTrue(settings.get("auto_detect_file_changes"))
        self.assertTrue(settings.get("auto_show_results_on_open"))
        self.assertEqual(settings.get("orbital_classic_preset"), "semi_red_blue")
        self.assertEqual(settings.get("ui_font_size"), 10.5)
        from core import ui_tokens as T
        self.assertEqual(T.apply_ui_font_size(12.5), 12.5)
        self.assertEqual(T.FONT_BODY, 12.5)
        self.assertEqual(T.FONT_CAPTION, 11.5)
        T.apply_ui_font_size(10.5)
        # 启动免责声明默认显示
        self.assertTrue(settings.get("show_startup_disclaimer"))
        self.assertEqual(settings.get("auto_molden"), "molden")

        # 模拟旧版 settings.json（无 defaults_rev 及 defaults_rev=3）：未自定义项自动升级至半透红蓝，自定义项保留
        import json
        with open(settings._path(), "w", encoding="utf-8") as fh:
            json.dump({
                "auto_molden": "molden.input",
                "default_nprocs": 4,
                "default_maxcore_mb": 3000,   # 用户自定义，应保留
                "cache_limit_mb": 2048,
                "auto_detect_file_changes": False,
                "orbital_classic_preset": "classic_glossy",
            }, fh)
        self.assertEqual(settings.get("auto_molden"), "molden")
        self.assertEqual(settings.get("default_nprocs"), 16)
        self.assertEqual(settings.get("default_maxcore_mb"), 3000)
        self.assertEqual(settings.get("cache_limit_mb"), 20480)
        self.assertTrue(settings.get("auto_detect_file_changes"))
        self.assertEqual(settings.get("orbital_classic_preset"), "semi_red_blue")

        with open(settings._path(), "w", encoding="utf-8") as fh:
            json.dump({
                "defaults_rev": 3,
                "orbital_classic_preset": "soft_artistic",  # 用户主动选择的非默认样式应保留
            }, fh)
        self.assertEqual(settings.get("orbital_classic_preset"), "soft_artistic")

    def test_table_value_coloring_toggle(self):
        dlg = SettingsDialog()
        self.addCleanup(dlg.close)
        self.assertTrue(hasattr(dlg, "chk_table_coloring"))
        self.assertTrue(dlg.chk_table_coloring.isChecked())
        self.assertTrue(dlg._collect_payload()["table_value_coloring"])
        dlg.chk_table_coloring.setChecked(False)
        self.assertFalse(dlg._collect_payload()["table_value_coloring"])

    def test_triad_scale_slider_persistence_and_reset(self):
        dlg = SettingsDialog()
        self.addCleanup(dlg.close)
        dlg.open_tab("interaction")
        self.assertEqual(dlg.slider_triad_scale.value(), 100)
        dlg.slider_triad_scale.setValue(150)
        payload = dlg._apply_changes()
        self.assertAlmostEqual(payload["triad_scale"], 1.5, places=2)
        self.assertAlmostEqual(settings.get("triad_scale"), 1.5, places=2)

        dlg2 = SettingsDialog()
        self.addCleanup(dlg2.close)
        self.assertEqual(dlg2.slider_triad_scale.value(), 150)
        from PySide6.QtWidgets import QMessageBox
        with patch("display.settings_dialog.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
            dlg2._on_reset_clicked()
        self.assertEqual(dlg2.slider_triad_scale.value(), 100)
        self.assertEqual(dlg2.combo_orb_preset.currentData(), "semi_red_blue")
        self.assertTrue(dlg2.chk_update_prerelease.isChecked())

    def test_update_tab_check_and_download_flow(self):
        from PySide6.QtWidgets import QMessageBox
        from core import updater

        fake_asset = updater.ReleaseAsset(
            name="ORCA-View-v1.0.6-win64-setup.exe",
            download_url="https://github.com/supereigen/OrcaView/releases/download/v1.0.6/ORCA-View-v1.0.6-win64-setup.exe",
            size=53000000,
            sha256="a" * 64,
        )
        fake_res = updater.UpdateCheckResult(
            current_version="1.0.5",
            latest_version="1.0.6",
            has_update=True,
            is_prerelease=True,
            release_name="OrcaView v1.0.6 (Pre-release)",
            published_at="2026-12-15T08:00:00Z",
            notes="- Added feature X",
            html_url="https://github.com/supereigen/OrcaView/releases/tag/v1.0.6",
            assets=(fake_asset,),
            preferred_asset=fake_asset,
        )

        dlg = SettingsDialog(initial_tab="update")
        self.addCleanup(dlg.close)
        self.assertTrue(dlg.chk_update_prerelease.isChecked())
        dlg.chk_update_prerelease.setChecked(False)
        payload = dlg._apply_changes()
        self.assertFalse(payload["update_include_prerelease"])
        self.assertFalse(settings.get("update_include_prerelease"))

        dlg._on_update_check_done(fake_res)
        self.assertFalse(dlg.update_card.isHidden())
        self.assertIn("v1.0.6", dlg.lbl_update_status.text())
        self.assertEqual(dlg.combo_update_asset.count(), 1)
        self.assertEqual(dlg.combo_update_asset.currentData(), fake_asset)
        self.assertIn("Added feature X", dlg.txt_release_notes.toPlainText())

        # 切换语言后仍保留已检查到的更新卡片并完整翻译
        dlg._select_combo(dlg.combo_lang, "en_US")
        dlg._apply_changes()
        self.assertIn("Update available: v1.0.6", dlg.lbl_update_status.text())
        self.assertFalse(dlg.update_card.isHidden())

        # 下载进度回调与完成弹窗（选择不立即重启，保存路径提示正确）
        dlg._on_update_download_progress(26500000, 53000000)
        self.assertEqual(dlg.prog_update.value(), 50)
        self.assertIn("50%", dlg.lbl_update_progress.text())

        dl_file = Path(self._tmp.name) / fake_asset.name
        dl_file.write_bytes(b"MZ_STUB")
        with patch("display.settings_dialog.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
            dlg._on_update_download_done(str(dl_file))
        self.assertIn(str(dl_file), dlg.lbl_update_status.text())


if __name__ == "__main__":
    unittest.main()
