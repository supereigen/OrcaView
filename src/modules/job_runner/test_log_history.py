import tempfile
import unittest
from pathlib import Path

from .log_view import scan_log


class LogTests(unittest.TestCase):
    def test_binary_boundaries_and_resume(self):
        source=Path(__file__).resolve().parents[3]/"tests/data/orca_6.0.0_sp.out"
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/"test.out"
            for enc in ("utf-8","utf-16"):
                for newline in ("\n","\r\n"):
                    raw=(source.read_text(encoding="utf8").replace("\n",newline)*3).encode(enc)
                    path.write_bytes(raw)
                    for mode,q,count in (("all","energy",78),("key","",27),("alert","",9)):
                        result=scan_log(path,enc,len(raw),mode,q)
                        self.assertEqual(len(result.text().splitlines()),count)
                    raw=("中αβ\r\nA\r\n"*2+"Ener").encode(enc)
                    path.write_bytes(raw)
                    prev=scan_log(path,enc,len(raw)-1,"all","energy",chunk=3)
                    extra="gy\n".encode("utf-16-le" if enc=="utf-16" else "utf8")
                    path.write_bytes(raw+extra)
                    result=scan_log(path,enc,len(raw)+len(extra),"all","energy",prev,chunk=3)
                    self.assertEqual(result.text(),"Energy")
                    self.assertEqual(result.scanned,len(extra)+1)
                    path.write_bytes("new".encode(enc))
                    self.assertFalse(scan_log(path,enc,path.stat().st_size,"all","energy",result).text())
            path.write_bytes(b"Warning: test\n"*4050)
            self.assertEqual(len(scan_log(path,"utf8",path.stat().st_size,"alert","").text().splitlines()),4000)
