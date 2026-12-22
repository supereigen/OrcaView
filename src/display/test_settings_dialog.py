# -*- coding: utf-8 -*-
"""display.settings_dialog 与 core.i18n 单元测试（offscreen 可独立运行）。"""
from __future__ import annotations

import os
import sys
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
        self.assertEqual(i18n.tr("等值面"), "Surface")
        self.assertEqual(i18n.tr("等值阈值"), "Isovalue")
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

    def test_single_write_and_only_dirty_controls_are_published(self):
        dlg = SettingsDialog(initial_tab="display")
        self.addCleanup(dlg.close)
        changes = []
        dlg.settings_applied.connect(changes.append)
        dlg._select_combo(dlg.combo_preset, "graphite_satin")
        with patch.object(settings, "_write_data", wraps=settings._write_data) as write:
            dlg._apply_changes()
            write.assert_called_once()
            self.assertEqual(set(changes[-1]), {"appearance", "display_preset", "bg_color"})
            dlg._apply_changes()
            self.assertEqual(changes[-1], {})
            write.assert_called_once()
            dlg.spin_nprocs.setValue(3)
            dlg._apply_changes()
            self.assertEqual(changes[-1], {"default_nprocs": 3})
            self.assertEqual(write.call_count, 2)

    def test_storage_and_directory_checks_ignore_obsolete_results(self):
        with patch("display.settings_dialog.run_in_background") as runner:
            dlg = SettingsDialog(initial_tab="display")
            self.addCleanup(dlg.close)
            self.assertFalse(any(c.args[0] is settings.cache_usage for c in runner.call_args_list))
            dlg.open_tab("storage")
            first = runner.call_args.kwargs["on_done"]
            dlg._refresh_cache_usage()
            second = runner.call_args.kwargs["on_done"]
            second((1000, 13), None)
            first((2000, 25), None)
            self.assertIn("13", dlg.lbl_cache_usage.text())
            dlg.edit_orca_dir.setText("A")
            dlg._run_probe()
            stale = runner.call_args.kwargs["on_done"]
            dlg.edit_orca_dir.setText("B")
            dlg._run_probe()
            runner.call_args.kwargs["on_done"]({"orca": True}, None)
            current = dlg._orca_badges["orca"].text()
            stale({"orca": False}, None)
            self.assertEqual(dlg._orca_badges["orca"].text(), current)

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

    def test_graphics_options_snapshot_and_reset(self):
        from PySide6.QtWidgets import QMessageBox
        keys = {"view_detail", "view_ssao", "view_oit", "adaptive_preview"}
        dlg = SettingsDialog()
        self.addCleanup(dlg.close)
        self.assertEqual(set(dlg._view_options), keys)
        for switch in dlg._view_options.values():
            self.assertFalse(switch.isChecked())
            switch.setChecked(True)
        snap = dlg._collect_payload(draft=True)
        dlg._apply_changes()
        for key in keys:
            self.assertIs(settings.get(key), True)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            dlg._on_reset_clicked()
        self.assertFalse(any(s.isChecked() for s in dlg._view_options.values()))
        dlg._apply_snapshot_to_widgets(snap)
        self.assertTrue(all(s.isChecked() for s in dlg._view_options.values()))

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

    def test_portable_update_waits_for_ready_and_respects_close_veto(self):
        from unittest.mock import Mock
        from PySide6.QtWidgets import QMessageBox, QWidget
        from core import updater

        host = QWidget()
        self.addCleanup(host.close)
        dlg = SettingsDialog(host, initial_tab="update")
        self.addCleanup(dlg.close)
        path = Path(self._tmp.name) / "portable.zip"
        path.touch()
        self.enterContext(patch("display.settings_dialog.sys")).platform = "win32"
        self.enterContext(patch.object(updater, "detect_install_mode", return_value="portable"))
        self.enterContext(patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes))
        warn = self.enterContext(patch.object(QMessageBox, "warning"))
        worker = self.enterContext(patch("display.settings_dialog.run_in_background"))
        close = self.enterContext(patch.object(host, "close", return_value=False))
        qt = self.enterContext(patch("display.settings_dialog.QApplication"))

        def start():
            dlg._on_update_download_done(str(path))
            self.assertFalse(dlg.btn_check_updates.isEnabled())
            self.assertEqual(worker.call_args.args, (updater.begin_portable_update, (path,)))
            return worker.call_args.kwargs["on_done"]

        fail = start()
        close.assert_not_called()
        fail(None, updater.UpdateError("no READY"))
        close.assert_not_called()
        warn.assert_called_once()
        self.assertIn("no READY", dlg.lbl_update_status.text())
        self.assertTrue(dlg.btn_check_updates.isEnabled())

        pending = Mock()
        cancel = start()
        dlg._on_cancel_download_clicked()
        cancel(pending, None)
        close.assert_not_called()
        pending.cancel.assert_called_once()
        pending.apply.assert_not_called()

        pending = Mock()
        start()(pending, None)
        close.assert_called_once()
        pending.cancel.assert_called_once()
        pending.apply.assert_not_called()
        qt.instance.return_value.quit.assert_not_called()

        close.return_value = True
        pending = Mock()
        start()(pending, None)
        pending.apply.assert_called_once()
        pending.cancel.assert_not_called()
        qt.instance.return_value.quit.assert_called_once()

    def test_closing_settings_disarms_a_late_updater(self):
        from unittest.mock import Mock
        dlg = SettingsDialog(initial_tab="update")
        with patch("display.settings_dialog.run_in_background") as worker:
            dlg._prepare_portable_update(Path("portable.zip"))
            dlg.reject()
            pending = Mock()
            worker.call_args.kwargs["on_done"](pending, None)
            pending.cancel.assert_called_once()
            pending.apply.assert_not_called()

    def test_wave_tools_are_independent_bilingual_and_preserve_entered_data(self):
        from core import wave
        from display.wave_dialog import WaveDialog
        from PySide6.QtWidgets import QAbstractButton, QLabel
        from core import i18n
        self.addCleanup(i18n.set_language, i18n.get_language(), persist=False)
        i18n.set_language("zh_CN", persist=False)
        tool = wave.Tool(mode="ssh", path="/opt/orca 7/orca_2mkl", version="7.0")
        dlg = WaveDialog(None, wave.Request("demo.gbw", tool), wave.Result(mode="ssh", category="version"))
        self.addCleanup(dlg.close)
        dlg.form.advanced.setChecked(True)
        dlg.form.queue.setText("batch")
        dlg.form.init.setText("module load example")
        snapshot = dlg.form.value()
        i18n.set_language("en_US", persist=False)
        self.assertEqual(snapshot, dlg.form.value())
        self.assertIn("incompatible", dlg.failure_note.text())
        self.assertNotIn("/opt/", dlg.details.toPlainText())
        for w in dlg.findChildren(QAbstractButton) + dlg.findChildren(QLabel):
            if not w.isHidden():
                self.assertNotRegex(w.text(), r"[\u4e00-\u9fff]")
        original = settings.get("orca_dir")
        dlg.form.mode.setCurrentIndex(0)
        dlg.form.mode.setCurrentIndex(2)
        self.assertEqual(dlg.form.queue.text(), "batch")
        self.assertEqual(dlg.form.path.text(), tool.path)
        self.assertEqual(settings.get("orca_dir"), original)

    def test_load_orbitals_action_only_for_gbw_errors(self):
        from core.wave import Request,Result
        from display.wave_dialog import WaveDialog
        for src,error,visible in (("job.gbw",None,False),("a.molden",Result(category="invalid"),False),
                                 ("job.GBW",Result(category="exit"),True)):
            dialog=WaveDialog(None,Request(src),error)
            self.assertEqual(not dialog.load_orbitals.isHidden(),visible)
            dialog.close()

    def test_both_windows_modes_skip_setup_and_continue_progress(self):
        from core import updater
        dlg = SettingsDialog(initial_tab="update")
        self.addCleanup(dlg.close)
        for mode in ("installed", "portable"):
            with patch("sys.platform", "win32"), patch("sys.frozen", True, create=True), \
                    patch.object(updater, "detect_install_mode", return_value=mode), \
                    patch.object(dlg, "_prepare_portable_update") as prepare, \
                    patch("display.settings_dialog.QMessageBox.question") as question:
                dlg.prog_update.setValue(0)
                dlg._on_update_download_progress(50, 100)
                first = dlg.prog_update.value()
                dlg._on_update_download_progress(100, 100)
                self.assertLess(first, dlg.prog_update.value())
                self.assertLess(dlg.prog_update.value(), 90)
                dlg._on_update_download_done("portable.zip")
                prepare.assert_called_once_with(Path("portable.zip"))
                question.assert_not_called()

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
        dlg._on_update_download_progress(1024, 0)
        dlg._advance_update_bar()
        self.assertGreater(dlg.prog_update.maximum(), 0)
        self.assertGreater(dlg.prog_update.value(), 0)
        dlg._on_update_download_progress(26500000, 53000000)
        self.assertFalse(dlg._estimate_timer.isActive())
        self.assertEqual(dlg.prog_update.value(), 50)
        self.assertIn("50%", dlg.lbl_update_progress.text())

        dl_file = Path(self._tmp.name) / fake_asset.name
        dl_file.write_bytes(b"MZ_STUB")
        with patch("display.settings_dialog.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
            dlg._on_update_download_done(str(dl_file))
        if sys.platform == "win32":
            self.assertIn(str(dl_file), dlg.lbl_update_status.text())
        else:
            # 非 Windows 无「自动安装并重启」能力：改为询问是否打开下载目录；
            # 这里覆盖 Yes 分支，确认确实调用了打开目录（Linux 发行包为 tar.gz，需用户自行安装）
            with patch("core.updater.open_updates_folder") as open_folder, \
                    patch("display.settings_dialog.QMessageBox.question",
                          return_value=QMessageBox.StandardButton.Yes):
                dlg._on_update_download_done(str(dl_file))
            open_folder.assert_called_once()

    def test_multi_version_orca_discovery_sync_and_bilingual(self):
        from core import orca_discovery

        fake_found = [
            orca_discovery.OrcaInstallation(
                path="/home/u/Apps/orca700", version="7.0.0", env="local",
                has_orca=True, has_2mkl=True, has_plot=True, variant="orca700",
            ),
            orca_discovery.OrcaInstallation(
                path="/home/u/Apps/orca611", version="6.1.1", env="local",
                has_orca=True, has_2mkl=True, has_plot=False, variant="orca611",
            ),
            orca_discovery.OrcaInstallation(
                path="/opt/orca601", version="6.0.1", env="wsl", distro="Ubuntu-24.04",
                has_orca=True, has_2mkl=True, has_plot=True, variant="orca601",
            ),
        ]

        dlg = SettingsDialog(initial_tab="orca")
        self.addCleanup(dlg.close)
        self.assertFalse(dlg._btn_sync_wave.isEnabled())

        with patch("display.settings_dialog.run_in_background") as runner:
            dlg._auto_detect_orca_clicked()
            on_done = runner.call_args.kwargs["on_done"]
            on_done(fake_found, None)

        self.assertEqual(dlg.edit_orca_dir.text(), "/home/u/Apps/orca700")
        self.assertEqual(dlg.edit_wsl_orca_dir.text(), "/opt/orca601")
        self.assertEqual(dlg.edit_wsl_distro.text(), "Ubuntu-24.04")
        self.assertEqual(dlg.combo_orca_versions.count(), 3)
        self.assertTrue(dlg._btn_sync_wave.isEnabled())
        self.assertIn("3", dlg._lbl_orca_versions.text())

        # 下拉切换版本：选中本机 6.1.1 -> 更新 edit_orca_dir；选中 WSL 6.0.1 -> 更新 edit_wsl_orca_dir
        dlg._on_orca_version_activated(1)
        self.assertEqual(dlg.edit_orca_dir.text(), "/home/u/Apps/orca611")
        dlg._on_orca_version_activated(2)
        self.assertEqual(dlg.edit_wsl_orca_dir.text(), "/opt/orca601")
        self.assertEqual(dlg.edit_wsl_distro.text(), "Ubuntu-24.04")

        # 同步到波函数转换工具（幂等，不重复追加）
        dlg._sync_discovered_to_wave_tools()
        self.assertEqual(len(dlg.wave_tools.records), 3)
        self.assertEqual(dlg.wave_tools.records[2].mode, "wsl")
        self.assertEqual(dlg.wave_tools.records[2].distro, "Ubuntu-24.04")
        dlg._sync_discovered_to_wave_tools()
        self.assertEqual(len(dlg.wave_tools.records), 3)

        # 应用保存并切换英文，验证完整保留并重译
        dlg._select_combo(dlg.combo_lang, "en_US")
        payload = dlg._apply_changes()
        self.assertEqual(payload["wsl_distro"], "Ubuntu-24.04")
        self.assertEqual(len(payload["orca_installations"]), 3)
        self.assertEqual(len(settings.get("orca_installations", [])), 3)
        self.assertEqual(dlg.combo_orca_versions.count(), 3)
        self.assertIn("Detected 3 ORCA version(s)", dlg._lbl_orca_versions.text())
        self.assertIn("Local", dlg.combo_orca_versions.itemText(0))


if __name__ == "__main__":
    unittest.main()
