# -*- coding: utf-8 -*-
"""tools/release/pack_sfx.py 与原生 C++ Win32 单文件启动器端到端单元测试。"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "release"))
import pack_sfx  # noqa: E402


def _find_vcvars64() -> Path | None:
    for base in (
        Path(r"C:\Program Files\Microsoft Visual Studio\2022"),
        Path(r"C:\Program Files (x86)\Microsoft Visual Studio\2022"),
    ):
        if base.is_dir():
            for hit in base.rglob("vcvars64.bat"):
                return hit
    return None


class SfxPackerTests(unittest.TestCase):
    def test_validate_archive_relpath_security(self):
        self.assertEqual(pack_sfx.validate_archive_relpath("ORCA-View.exe"), "ORCA-View.exe")
        self.assertEqual(pack_sfx.validate_archive_relpath("PySide6/Qt6Core.dll"), "PySide6/Qt6Core.dll")
        for bad in (
            "",
            "/etc/passwd",
            "\\Windows\\win.ini",
            "../escape.dll",
            "sub/../../escape.dll",
            "C:/evil.exe",
            "sub/CON.txt",
            "NUL",
            "sub/COM1.dll",
            "sub/COM¹.dll",
            "sub/LPT².txt",
            "trailing_dot.",
            "trailing_space ",
            "a//b.txt",
            "bad\x00name.txt",
        ):
            with self.assertRaises(ValueError, msg=f"Should reject {bad!r}"):
                pack_sfx.validate_archive_relpath(bad)

    def test_portable_zip_structure(self):
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "build"
            (bdir / "_internal" / "sub").mkdir(parents=True)
            (bdir / "ORCA-View.exe").write_bytes(b"MZ_PORTABLE")
            (bdir / "_internal" / "VERSION").write_text("0.0.6\n", encoding="utf-8")
            (bdir / "_internal" / "sub" / "lib.dll").write_bytes(b"DLLDATA" * 100)
            out_zip = Path(td) / "out.zip"
            info = pack_sfx.pack_portable_zip(bdir, out_zip, root_folder="ORCA-View-v0.0.6")
            self.assertEqual(info["file_count"], 3)
            with self.assertRaises(ValueError):
                pack_sfx.pack_portable_zip(bdir, out_zip, root_folder="../escape")
            with zipfile.ZipFile(out_zip) as zf:
                names = sorted(zf.namelist())
                self.assertEqual(
                    names,
                    [
                        "ORCA-View-v0.0.6/ORCA-View.exe",
                        "ORCA-View-v0.0.6/_internal/VERSION",
                        "ORCA-View-v0.0.6/_internal/sub/lib.dll",
                    ],
                )

    def test_portable_zip_with_readme_and_legal_files(self):
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "build"
            (bdir / "_internal").mkdir(parents=True)
            (bdir / "ORCA-View.exe").write_bytes(b"MZ_PORTABLE")
            (bdir / "LICENSE").write_text("MIT License\n", encoding="utf-8")
            (bdir / "THIRD_PARTY_NOTICES.md").write_text("# Notices\n", encoding="utf-8")
            (bdir / "_internal" / "VERSION").write_text("1.0.5\n", encoding="utf-8")
            out_zip = Path(td) / "ORCA-View-v1.0.5-win64-portable.zip"
            info = pack_sfx.pack_portable_zip(
                bdir,
                out_zip,
                root_folder="ORCA-View-v1.0.5-win64-portable",
                include_readme=True,
                version="1.0.5",
            )
            self.assertEqual(info["file_count"], 5)
            readme_entry = f"ORCA-View-v1.0.5-win64-portable/{pack_sfx.PORTABLE_README_NAME}"
            with zipfile.ZipFile(out_zip) as zf:
                names = set(zf.namelist())
                self.assertIn(readme_entry, names)
                self.assertIn("ORCA-View-v1.0.5-win64-portable/LICENSE", names)
                self.assertIn("ORCA-View-v1.0.5-win64-portable/THIRD_PARTY_NOTICES.md", names)
                self.assertIn("ORCA-View-v1.0.5-win64-portable/ORCA-View.exe", names)
                raw_readme = zf.read(readme_entry)
                self.assertTrue(raw_readme.startswith(b"\xef\xbb\xbf"), "必读-README.txt 应带 UTF-8 BOM 以便 Windows 记事本正常显示")
                self.assertIn(b"\r\n", raw_readme)
                text = raw_readme.decode("utf-8-sig")
                self.assertIn("v1.0.5", text)
                self.assertIn("默认同意", text)
                self.assertIn("免责声明", text)
                self.assertIn("不包含 Setup 交互式安装向导与首次引导配置流程", text)
                self.assertIn("ORCA-View-v1.0.5-win64-setup.exe", text)
                self.assertIn("FACCTs GmbH", text)
                self.assertIn("hanmy26@mails.tsinghua.edu.cn", text)
                self.assertIn("ce.hzguan24@gzu.edu.cn", text)

    @unittest.skipUnless(sys.platform == "win32", "Windows-only native SFX launcher test")
    def test_sfx_end_to_end_extract_reuse_upgrade_and_tamper(self):
        vcvars = _find_vcvars64()
        if vcvars is None:
            self.skipTest("Visual Studio 2022 vcvars64.bat 未安装")

        with tempfile.TemporaryDirectory() as td:
            tpath = Path(td)
            # 1. Compile real sfx_stub.exe + tiny dummy child ORCA-View.exe
            stub_exe = tpath / "sfx_stub.exe"
            dummy_cpp = tpath / "dummy_app.cpp"
            dummy_exe = tpath / "dummy_app.exe"
            dummy_cpp.write_text(
                r'''
#define UNICODE
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <cstdio>
int WINAPI wWinMain(HINSTANCE, HINSTANCE, PWSTR lpCmd, int) {
    wchar_t out_path[MAX_PATH] = L"";
    if (GetEnvironmentVariableW(L"OV_TEST_OUT", out_path, MAX_PATH) > 0) {
        wchar_t launcher[MAX_PATH] = L"";
        GetEnvironmentVariableW(L"ORCA_VIEW_LAUNCHER_EXE", launcher, MAX_PATH);
        FILE* fp = _wfopen(out_path, L"wb");
        if (fp) {
            fwprintf(fp, L"ARGS=%ls\nLAUNCHER=%ls\n", lpCmd ? lpCmd : L"", launcher);
            fclose(fp);
        }
    }
    return 42;
}
''',
                encoding="utf-8",
            )
            sfx_cpp = ROOT / "tools" / "release" / "sfx_launcher" / "sfx_launcher.cpp"
            build_bat = tpath / "compile.bat"
            build_bat.write_text(
                f'@echo off\r\n'
                f'call "{vcvars}" >nul || exit /b 1\r\n'
                f'cl /nologo /utf-8 /O2 /MT /std:c++20 /EHsc /W4 /WX /DUNICODE /D_UNICODE '
                f'"{sfx_cpp}" /Fe:"{stub_exe}" /Fo:"{tpath}\\\\" /link /SUBSYSTEM:WINDOWS || exit /b 1\r\n'
                f'cl /nologo /utf-8 /O2 /MT /DUNICODE /D_UNICODE '
                f'"{dummy_cpp}" /Fe:"{dummy_exe}" /Fo:"{tpath}\\\\" /link /SUBSYSTEM:WINDOWS || exit /b 1\r\n',
                encoding="utf-8",
            )
            r = subprocess.run(["cmd.exe", "/c", str(build_bat)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, msg=f"Compile failed:\n{r.stdout}\n{r.stderr}")

            # 2. Pack v1 payload across multiple chunks (chunk_bytes = 64 KiB, file > 150 KiB spans chunks!)
            src_v1 = tpath / "src_v1" / "_internal"
            (src_v1 / "nested").mkdir(parents=True)
            big_blob = (b"ORCA-VIEW-SFX-BLOB-0123456789ABCDEF" * 5000)  # ~175 KiB
            (src_v1 / "nested" / "big.bin").write_bytes(big_blob)
            (src_v1 / "empty.txt").write_bytes(b"")
            (src_v1 / "VERSION").write_text("0.0.6-v1\n", encoding="utf-8")

            run_dir = tpath / "run_folder"
            run_dir.mkdir()
            single_exe = run_dir / "ORCA-View-single.exe"
            info_v1 = pack_sfx.pack_sfx_exe(
                stub_exe, src_v1, dummy_exe, single_exe,
                alg_id=pack_sfx.ALG_LZMS, chunk_bytes=64 * 1024, workers=2,
            )
            self.assertGreaterEqual(info_v1["chunk_count"], 3)

            # Verify 64-byte trailer magic & SHA-256
            raw_exe = single_exe.read_bytes()
            magic, off, psz, unp, sha = struct.unpack("<8sQQQ32s", raw_exe[-64:])
            self.assertEqual(magic, pack_sfx.TRAILER_MAGIC)
            self.assertEqual(off + psz, len(raw_exe) - 64)
            self.assertEqual(hashlib.sha256(raw_exe[off : off + psz]).digest(), sha)

            # 3. First launch -> extracts _internal right beside EXE, forwards args & returns child exit code 42
            out_log = tpath / "child_out.txt"
            env = dict(os.environ)
            env["OV_TEST_OUT"] = str(out_log)
            r1 = subprocess.run([str(single_exe), "--silent", "caffeine.molden"], env=env)
            self.assertEqual(r1.returncode, 42)
            self.assertTrue((run_dir / "_internal" / "ORCA-View.exe").is_file())
            self.assertEqual((run_dir / "_internal" / "nested" / "big.bin").read_bytes(), big_blob)
            self.assertEqual((run_dir / "_internal" / "empty.txt").read_bytes(), b"")
            self.assertEqual((run_dir / "_internal" / "VERSION").read_text(encoding="utf-8"), "0.0.6-v1\n")
            txt1 = out_log.read_text(encoding="utf-16-le", errors="replace")
            self.assertIn("caffeine.molden", txt1)
            self.assertIn(single_exe.name, txt1)

            # 4. Second launch -> manifest matches, does NOT overwrite extra marker file inside _internal
            marker = run_dir / "_internal" / "_reuse_probe.txt"
            marker.write_text("kept", encoding="utf-8")
            r2 = subprocess.run([str(single_exe), "--silent", "second.out"], env=env)
            self.assertEqual(r2.returncode, 42)
            self.assertTrue(marker.is_file(), "Second launch must reuse existing _internal without re-extracting")

            # 5. Upgrade EXE in same directory -> hash changes, atomically refreshes _internal to v2!
            src_v2 = tpath / "src_v2" / "_internal"
            src_v2.mkdir(parents=True)
            (src_v2 / "VERSION").write_text("0.0.7-v2\n", encoding="utf-8")
            single_v2 = run_dir / "ORCA-View-single-v2.exe"
            pack_sfx.pack_sfx_exe(
                stub_exe, src_v2, dummy_exe, single_v2,
                alg_id=pack_sfx.ALG_XPRESS_HUFF, chunk_bytes=64 * 1024, workers=1,
            )
            err_log = tpath / "sfx_err.txt"
            env["ORCA_VIEW_SFX_ERR_LOG"] = str(err_log)
            r3 = subprocess.run([str(single_v2), "--silent"], env=env)
            err_txt = err_log.read_text(encoding="utf-8", errors="replace") if err_log.exists() else ""
            self.assertEqual(r3.returncode, 42, msg=f"Upgrade failed: {err_txt}")
            self.assertEqual((run_dir / "_internal" / "VERSION").read_text(encoding="utf-8"), "0.0.7-v2\n")
            self.assertFalse(marker.exists(), "Upgraded EXE must atomically replace old _internal")

            # 6. Corrupted/tampered payload -> refuses extraction and cleans staging dir
            tamper_dir = tpath / "tamper_dir"
            tamper_dir.mkdir()
            bad_exe = tamper_dir / "bad.exe"
            mut = bytearray(single_v2.read_bytes())
            mut[-80] ^= 0xFF  # flip 1 byte inside compressed payload
            bad_exe.write_bytes(mut)
            r4 = subprocess.run([str(bad_exe), "--silent"], env=env)
            self.assertNotEqual(r4.returncode, 0)
            self.assertFalse((tamper_dir / "_internal").exists())
            self.assertEqual(list(tamper_dir.glob("_internal.staging*")), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
