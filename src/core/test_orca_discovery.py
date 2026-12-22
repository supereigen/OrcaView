# -*- coding: utf-8 -*-
"""core.orca_discovery 单元测试（跨平台多版本 ORCA + WSL 发现，无外部依赖）。"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import orca_discovery, settings, wave


def _make_fake_orca_dir(
    root: Path,
    name: str,
    *,
    win: bool = False,
    with_2mkl: bool = True,
    with_plot: bool = True,
) -> Path:
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    ext = ".exe" if win else ""
    (d / f"orca{ext}").write_bytes(b"\x7fELF" if not win else b"MZ\x90\x00")
    if with_2mkl:
        (d / f"orca_2mkl{ext}").write_bytes(b"\x7fELF" if not win else b"MZ\x90\x00")
    if with_plot:
        (d / f"orca_plot{ext}").write_bytes(b"\x7fELF" if not win else b"MZ\x90\x00")
    return d


class OrcaDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self._patch_path = patch.object(settings, "_PATH", str(self.root / "settings.json"))
        self._patch_path.start()
        self.addCleanup(self._patch_path.stop)

    def test_infer_version_and_sort_key(self):
        self.assertEqual(orca_discovery.infer_orca_version("/home/u/Apps/orca700g"), ("7.0.0", "orca700g"))
        self.assertEqual(orca_discovery.infer_orca_version("/home/u/Apps/orca611"), ("6.1.1", "orca611"))
        self.assertEqual(orca_discovery.infer_orca_version("D:\\Apps\\ORCA_6_0_1"), ("6.0.1", "ORCA_6_0_1"))
        self.assertEqual(orca_discovery.infer_orca_version("/opt/orca-5.0.4/bin"), ("5.0.4", "orca-5.0.4"))
        self.assertEqual(orca_discovery.version_key("7.0.0"), (7, 0, 0))
        self.assertGreater(orca_discovery.version_key("6.1.1"), orca_discovery.version_key("6.0.1"))
        self.assertGreater(orca_discovery.version_key("6.0.1"), orca_discovery.version_key(""))

    def test_wrapper_script_skipped_and_roots_extracted(self):
        apps = self.root / "Apps"
        bin_dir = apps / "bin"
        bin_dir.mkdir(parents=True)
        real_700 = _make_fake_orca_dir(apps, "orca700")
        real_611 = _make_fake_orca_dir(apps, "orca611")
        wrapper = bin_dir / "orca"
        wrapper.write_text(
            "#!/usr/bin/env bash\n"
            f"echo 'Available ORCA versions in {apps.as_posix()}/orca700 and {apps.as_posix()}/orca611'\n",
            encoding="utf-8",
        )
        # 单独的 wrapper 脚本目录不含配套工具，不应被误判为真实 ORCA 安装目录
        probe = orca_discovery.probe_orca_dir(str(bin_dir))
        self.assertFalse(probe["orca"])
        self.assertFalse(probe["orca_2mkl"])

        # 真实 ORCA 目录应被正确探测
        self.assertEqual(
            orca_discovery.probe_orca_dir(str(real_700)),
            {"orca": True, "orca_2mkl": True, "orca_plot": True},
        )
        self.assertEqual(
            orca_discovery.probe_orca_dir(str(real_611)),
            {"orca": True, "orca_2mkl": True, "orca_plot": True},
        )
        # wrapper 内容中的父目录应被提取出来（POSIX 路径）
        posix_wrapper = self.root / "posix_wrapper"
        posix_wrapper.write_text(
            "#!/usr/bin/env bash\n"
            "echo 'Available ORCA versions in /home/u/Apps/orca700 and /home/u/Apps/orca611'\n",
            encoding="utf-8",
        )
        with patch.object(orca_discovery.os.path, "isdir", side_effect=lambda p: p in ("/home/u/Apps", "/home/u/Apps/orca700", "/home/u/Apps/orca611")):
            roots = orca_discovery._extract_wrapper_dirs(str(posix_wrapper))
        self.assertIn("/home/u/Apps/orca700", roots)
        self.assertIn("/home/u/Apps/orca611", roots)

    def test_shell_rc_parsing_discovers_path_and_orca_vars(self):
        home = self.root / "home_u"
        home.mkdir(parents=True)
        (home / ".bashrc").write_text(
            'case $- in *i*) ;; *) return;; esac\n'
            'export ORCA_DIR="/opt/orca611"\n'
            'export PATH="/opt/orca504:$PATH"\n',
            encoding="utf-8",
        )
        with patch.object(orca_discovery.os.path, "isdir", side_effect=lambda p: p in ("/opt/orca611", "/opt/orca504")):
            found = orca_discovery._parse_shell_rc_paths(home)
        self.assertIn("/opt/orca611", found)
        self.assertIn("/opt/orca504", found)

    def test_multi_version_sorting_and_dedup(self):
        apps = self.root / "Apps"
        d504 = _make_fake_orca_dir(apps, "orca504", win=(sys.platform == "win32"))
        d611 = _make_fake_orca_dir(apps, "orca611", win=(sys.platform == "win32"))
        d700 = _make_fake_orca_dir(apps, "orca700", win=(sys.platform == "win32"))
        d700_partial = _make_fake_orca_dir(
            apps, "orca700_lite", win=(sys.platform == "win32"), with_2mkl=False, with_plot=False
        )
        empty_home = self.root / "empty_home"
        empty_home.mkdir()
        with (
            patch.object(orca_discovery, "_windows_fixed_drives", return_value=[]),
            patch.object(orca_discovery, "_parse_shell_rc_paths", return_value=[]),
            patch.object(orca_discovery.Path, "home", return_value=empty_home),
            patch.object(orca_discovery.shutil, "which", return_value=None),
            patch.dict(os.environ, {"ORCA_DIR": "", "ORCA_HOME": "", "ORCA_PATH": "", "ORCA_ROOT": "", "ORCA_BIN": "", "PATH": ""}),
        ):
            items = orca_discovery.discover_orca_installations(
                include_wsl=False, include_windows_mnt=False, extra_roots=[str(apps)]
            )
        # 过滤掉宿主机 /opt 等全局目录（Linux 测试环境），只校验沙箱内的 4 个目录排序
        sandbox_items = [i for i in items if os.path.normpath(i.path).startswith(os.path.normpath(str(apps)))]
        paths = [os.path.normpath(i.path) for i in sandbox_items]
        self.assertEqual(len(paths), 4)
        # 排序规则：完整套件优先于残缺套件，同完整度按版本降序
        self.assertEqual(paths[0], os.path.normpath(str(d700)))
        self.assertEqual(paths[1], os.path.normpath(str(d611)))
        self.assertEqual(paths[2], os.path.normpath(str(d504)))
        self.assertEqual(paths[3], os.path.normpath(str(d700_partial)))
        self.assertEqual(sandbox_items[0].version, "7.0.0")
        self.assertEqual(sandbox_items[1].version, "6.1.1")
        self.assertEqual(sandbox_items[2].version, "5.0.4")

    def test_wsl_distro_listing_and_multi_version_probe(self):
        utf16_out = "Ubuntu-24.04\r\ndocker-desktop\r\nDebian\r\n".encode("utf-16le")
        probe_out = (
            "/home/u/Apps/orca700|1|1|1\n"
            "/home/u/Apps/orca611|1|1|0\n"
        )

        def fake_run(cmd, **kwargs):
            if cmd[:3] == ["wsl.exe", "-l", "-q"]:
                return subprocess.CompletedProcess(cmd, 0, stdout=utf16_out, stderr=b"")
            if cmd[:3] == ["wsl.exe", "-d", "Ubuntu-24.04"]:
                return subprocess.CompletedProcess(cmd, 0, stdout=probe_out, stderr="")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        with (
            patch.object(os, "name", "nt"),
            patch.object(orca_discovery.shutil, "which", return_value="C:\\Windows\\System32\\wsl.exe"),
            patch.object(orca_discovery.subprocess, "run", side_effect=fake_run),
        ):
            distros = orca_discovery.list_wsl_distros()
            self.assertEqual(distros, ["Ubuntu-24.04", "Debian"])
            wsl_items = orca_discovery.discover_wsl_installations()
            self.assertEqual(len(wsl_items), 2)
            self.assertEqual(wsl_items[0].path, "/home/u/Apps/orca700")
            self.assertEqual(wsl_items[0].version, "7.0.0")
            self.assertEqual(wsl_items[0].distro, "Ubuntu-24.04")
            self.assertEqual(wsl_items[0].env, "wsl")
            self.assertTrue(wsl_items[0].has_2mkl)
            self.assertEqual(wsl_items[1].version, "6.1.1")

    def test_match_orca_2mkl_for_version_and_wave_select_tool(self):
        d611 = _make_fake_orca_dir(self.root, "orca611", win=(sys.platform == "win32"))
        d504 = _make_fake_orca_dir(self.root, "orca504", win=(sys.platform == "win32"))
        cached = [
            orca_discovery.OrcaInstallation(
                path=str(d611), version="6.1.1", env="local", has_orca=True, has_2mkl=True, has_plot=True
            ),
            orca_discovery.OrcaInstallation(
                path=str(d504), version="5.0.4", env="local", has_orca=True, has_2mkl=True, has_plot=True
            ),
            orca_discovery.OrcaInstallation(
                path="/home/u/Apps/orca700", version="7.0.0", env="wsl", distro="Ubuntu-24.04",
                has_orca=True, has_2mkl=True, has_plot=True,
            ),
        ]
        m504 = orca_discovery.match_orca_2mkl_for_version("5.0.4", cached)
        self.assertIsNotNone(m504)
        self.assertEqual(m504.path, str(d504))
        m700 = orca_discovery.match_orca_2mkl_for_version("7.0.0", cached)
        self.assertIsNotNone(m700)
        self.assertEqual(m700.env, "wsl")
        self.assertEqual(m700.distro, "Ubuntu-24.04")

        # 存入 settings["orca_installations"] 后，wave.select_tool 按版本自动选中对应工具
        settings.update({
            "orca_dir": "",
            "wsl_orca_dir": "",
            "wave_tools": [],
            "wave_default": "",
            "orca_installations": [c.payload() for c in cached],
        })
        chosen = wave.select_tool("5.0.4")
        self.assertIsNotNone(chosen)
        self.assertEqual(chosen.mode, "local")
        self.assertEqual(chosen.version, "5.0.4")
        self.assertIn("orca504", chosen.path)


if __name__ == "__main__":
    unittest.main()
