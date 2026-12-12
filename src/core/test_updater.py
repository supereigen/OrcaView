# -*- coding: utf-8 -*-
"""core.test_updater —— 在线检查更新、安全下载校验与便携版更新脚本单元测试（全离线）。"""
from __future__ import annotations

import hashlib
import io
from pathlib import Path
import tempfile
import subprocess
import os
import threading
import unittest
from unittest.mock import patch
import zipfile

from core import updater


def _make_zip_bytes(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


class UpdaterTests(unittest.TestCase):
    def test_version_parsing_and_comparison(self):
        self.assertTrue(updater.is_newer_version("1.0.6", "1.0.5"))
        self.assertTrue(updater.is_newer_version("v1.0.10", "1.0.9"))
        self.assertTrue(updater.is_newer_version("1.1", "1.0.9"))
        self.assertTrue(updater.is_newer_version("1.0.5", "1.0.5-beta1"))
        self.assertFalse(updater.is_newer_version("v1.0.5", "1.0.5"))
        self.assertFalse(updater.is_newer_version("1.0.4", "1.0.5"))
        self.assertFalse(updater.is_newer_version("1.0.5-rc1", "1.0.5"))
        self.assertFalse(updater.is_newer_version("invalid", "1.0.5"))

    def test_validate_github_url_security(self):
        self.assertEqual(
            updater.validate_github_url("https://api.github.com/repos/supereigen/OrcaView/releases"),
            "https://api.github.com/repos/supereigen/OrcaView/releases",
        )
        self.assertEqual(
            updater.validate_github_url("https://objects.githubusercontent.com/github-production/pkg.zip"),
            "https://objects.githubusercontent.com/github-production/pkg.zip",
        )
        for bad in (
            "",
            "http://github.com/supereigen/OrcaView/releases",
            "file:///C:/Windows/win.ini",
            "https://evil.example.com/payload.exe",
            "https://evil@github.com/payload.exe",
        ):
            with self.assertRaises(updater.UpdateError, msg=f"Should reject {bad!r}"):
                updater.validate_github_url(bad)

    def test_detect_install_mode_and_asset_selection(self):
        self.assertEqual(updater.detect_install_mode(frozen=False), "source")
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            self.assertEqual(updater.detect_install_mode(d, frozen=True), "installed")
            (d / updater._PORTABLE_README_NAME).write_text("readme", encoding="utf-8")
            self.assertEqual(updater.detect_install_mode(d, frozen=True), "portable")
            (d / "ov.cmd").write_text("@echo off\n", encoding="utf-8")
            self.assertEqual(updater.detect_install_mode(d, frozen=True), "installed")

        payload = [
            {
                "tag_name": "v1.0.7-rc1",
                "name": "OrcaView v1.0.7-rc1",
                "draft": True,
                "prerelease": True,
                "assets": [],
            },
            {
                "tag_name": "v1.0.6",
                "name": "OrcaView v1.0.6 (Pre-release)",
                "draft": False,
                "prerelease": True,
                "published_at": "2026-12-15T08:00:00Z",
                "body": "- Feature X",
                "html_url": "https://github.com/supereigen/OrcaView/releases/tag/v1.0.6",
                "assets": [
                    {
                        "name": "ORCA-View-v1.0.6-linux64-setup.tar.gz",
                        "browser_download_url": "https://github.com/supereigen/OrcaView/releases/download/v1.0.6/ORCA-View-v1.0.6-linux64-setup.tar.gz",
                        "size": 70000000,
                        "digest": "sha256:" + ("a" * 64),
                    },
                    {
                        "name": "ORCA-View-v1.0.6-win64-portable.zip",
                        "browser_download_url": "https://github.com/supereigen/OrcaView/releases/download/v1.0.6/ORCA-View-v1.0.6-win64-portable.zip",
                        "size": 50000000,
                        "digest": "sha256:" + ("b" * 64),
                    },
                    {
                        "name": "ORCA-View-v1.0.6-win64-setup.exe",
                        "browser_download_url": "https://github.com/supereigen/OrcaView/releases/download/v1.0.6/ORCA-View-v1.0.6-win64-setup.exe",
                        "size": 53000000,
                        "digest": "sha256:" + ("c" * 64),
                    },
                ],
            },
            {
                "tag_name": "v1.0.4",
                "name": "OrcaView v1.0.4",
                "draft": False,
                "prerelease": False,
                "html_url": "https://github.com/supereigen/OrcaView/releases/tag/v1.0.4",
                "assets": [
                    {
                        "name": "ORCA-View-v1.0.4-win64-setup.exe",
                        "browser_download_url": "https://github.com/supereigen/OrcaView/releases/download/v1.0.4/ORCA-View-v1.0.4-win64-setup.exe",
                        "size": 53000000,
                    },
                ],
            },
        ]

        res_pre = updater.select_release_from_payload(
            payload, "1.0.5", include_prerelease=True, platform="win32", install_mode="portable"
        )
        self.assertTrue(res_pre.has_update)
        self.assertEqual(res_pre.latest_version, "1.0.6")
        self.assertTrue(res_pre.is_prerelease)
        self.assertEqual(res_pre.preferred_asset.name, "ORCA-View-v1.0.6-win64-portable.zip")
        self.assertEqual(res_pre.preferred_asset.sha256, "b" * 64)

        res_inst = updater.select_release_from_payload(
            payload, "1.0.5", include_prerelease=True, platform="win32", install_mode="installed"
        )
        self.assertEqual(res_inst.preferred_asset.name, "ORCA-View-v1.0.6-win64-setup.exe")

        res_linux = updater.select_release_from_payload(
            payload, "1.0.5", include_prerelease=True, platform="linux", install_mode="installed"
        )
        self.assertEqual(res_linux.preferred_asset.name, "ORCA-View-v1.0.6-linux64-setup.tar.gz")

        res_stable = updater.select_release_from_payload(
            payload, "1.0.5", include_prerelease=False, platform="win32", install_mode="installed"
        )
        self.assertFalse(res_stable.has_update)
        self.assertEqual(res_stable.latest_version, "1.0.4")

    def test_download_asset_verification_and_cancel(self):
        zip_bytes = _make_zip_bytes({"ORCA-View/ORCA-View.exe": b"MZstub", "ORCA-View/_internal/V": b"1.0.6"})
        sha_hex = hashlib.sha256(zip_bytes).hexdigest()
        asset = updater.ReleaseAsset(
            name="ORCA-View-v1.0.6-win64-portable.zip",
            download_url="https://github.com/supereigen/OrcaView/releases/download/v1.0.6/ORCA-View-v1.0.6-win64-portable.zip",
            size=len(zip_bytes),
            sha256=sha_hex,
        )

        with tempfile.TemporaryDirectory() as td:
            dest = Path(td)

            def _fake_get_ok(url, *, stream_file=None, progress_cb=None, cancel_event=None, **_kw):
                mid = len(zip_bytes) // 2
                stream_file.write(zip_bytes[:mid])
                if progress_cb:
                    progress_cb(mid, len(zip_bytes))
                stream_file.write(zip_bytes[mid:])
                if progress_cb:
                    progress_cb(len(zip_bytes), len(zip_bytes))
                return 200, {"content-length": str(len(zip_bytes))}, b""

            prog_events: list[tuple[int, int]] = []
            with patch.object(updater, "_http_get", side_effect=_fake_get_ok):
                out = updater.download_asset(asset, dest, progress_cb=lambda d, t: prog_events.append((d, t)))
            self.assertEqual(out, dest / asset.name)
            self.assertEqual(out.read_bytes(), zip_bytes)
            self.assertGreaterEqual(len(prog_events), 2)
            self.assertFalse(list(dest.glob("*.part")))

            # 大小不匹配
            bad_size_asset = updater.ReleaseAsset(
                name=asset.name, download_url=asset.download_url, size=len(zip_bytes) + 10, sha256=sha_hex
            )
            with patch.object(updater, "_http_get", side_effect=_fake_get_ok):
                with self.assertRaises(updater.UpdateError):
                    updater.download_asset(bad_size_asset, dest)
            self.assertFalse(list(dest.glob("*.part")))

            # SHA-256 不匹配
            bad_sha_asset = updater.ReleaseAsset(
                name=asset.name, download_url=asset.download_url, size=len(zip_bytes), sha256="0" * 64
            )
            with patch.object(updater, "_http_get", side_effect=_fake_get_ok):
                with self.assertRaises(updater.UpdateError):
                    updater.download_asset(bad_sha_asset, dest)
            self.assertFalse(list(dest.glob("*.part")))

            # 无效 MZ 头
            bad_exe = updater.ReleaseAsset(
                name="ORCA-View-v1.0.6-win64-setup.exe",
                download_url="https://github.com/supereigen/OrcaView/releases/download/v1.0.6/ORCA-View-v1.0.6-win64-setup.exe",
                size=5,
                sha256="",
            )
            def _fake_bad_exe(url, *, stream_file=None, **_kw):
                stream_file.write(b"NOTMZ")
                return 200, {}, b""
            with patch.object(updater, "_http_get", side_effect=_fake_bad_exe):
                with self.assertRaises(updater.UpdateError):
                    updater.download_asset(bad_exe, dest)
            self.assertFalse(list(dest.glob("*.part")))

            # 取消下载清理临时文件
            evt = threading.Event()
            evt.set()
            def _fake_cancel(url, *, stream_file=None, cancel_event=None, **_kw):
                if cancel_event and cancel_event.is_set():
                    raise updater.UpdateError("cancelled")
                return 200, {}, b""
            with patch.object(updater, "_http_get", side_effect=_fake_cancel):
                with self.assertRaises(updater.UpdateError):
                    updater.download_asset(asset, dest, cancel_event=evt)
            self.assertFalse(list(dest.glob("*.part")))

    @unittest.skipUnless(os.name == "nt", "PowerShell rollback")
    def test_partial_upgrade_restores_all_old_files(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            app = root / "旧版 [test]"
            (app / "_internal").mkdir(parents=True)
            (app / "_internal" / "VERSION").write_bytes(b"old")
            (app / "ORCA-View.exe").write_bytes(b"old-exe")
            (app / "user.xyz").write_bytes(b"keep")
            zip_path = root / "test.zip"
            zip_path.write_bytes(_make_zip_bytes({
                "ORCA-View.exe": b"new-exe", "_internal/VERSION": b"new", "user.xyz": b"unsafe",
            }))
            script = updater.prepare_portable_update_script(
                zip_path, app, current_pid=99999999, staging_dir=root / "stage")
            body = script.read_text(encoding="utf-8-sig")
            injection = "if ($n -eq '_internal') { throw 'Injected failure' }"
            script.write_text(body.replace("Move-Item -LiteralPath $next -Destination $cur", injection +
                              "\n        Move-Item -LiteralPath $next -Destination $cur"), encoding="utf-8-sig")
            result = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                                     "-File", str(script)], capture_output=True, timeout=20)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"Injected failure", result.stderr)
            self.assertEqual((app / "ORCA-View.exe").read_bytes(), b"old-exe")
            self.assertEqual((app / "_internal" / "VERSION").read_bytes(), b"old")
            self.assertEqual((app / "user.xyz").read_bytes(), b"keep")

    def test_prepare_portable_update_script_and_zip_slip_guard(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            app_dir = root / "app"
            (app_dir / "_internal").mkdir(parents=True)
            (app_dir / "ORCA-View.exe").write_bytes(b"OLD")

            zip_path = root / "update.zip"
            zip_path.write_bytes(
                _make_zip_bytes({
                    "ORCA-View-v1.0.6-win64-portable/ORCA-View.exe": b"NEW_EXE",
                    "ORCA-View-v1.0.6-win64-portable/_internal/VERSION": b"1.0.6\n",
                    f"ORCA-View-v1.0.6-win64-portable/{updater._PORTABLE_README_NAME}": b"README",
                })
            )
            script = updater.prepare_portable_update_script(
                zip_path, app_dir, current_pid=999999, staging_dir=root / "staging"
            )
            self.assertTrue(script.is_file())
            txt = script.read_text(encoding="utf-8-sig")
            self.assertIn("$targetPid = 999999", txt)
            self.assertIn("ORCA-View.exe", txt)
            self.assertIn("_old_update_999999", txt)

            bad_zip = root / "evil.zip"
            bad_zip.write_bytes(_make_zip_bytes({"../escape.txt": b"boom"}))
            with self.assertRaises(updater.UpdateError):
                updater.prepare_portable_update_script(
                    bad_zip, app_dir, current_pid=999999, staging_dir=root / "staging_bad"
                )


if __name__ == "__main__":
    unittest.main()
