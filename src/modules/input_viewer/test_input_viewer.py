# -*- coding: utf-8 -*-
"""modules.input_viewer —— 输入文件还原纯逻辑测试。"""
import unittest

from modules.input_viewer import reconstruct_input


class TestReconstructInput(unittest.TestCase):
    def test_echo_present(self):
        doc = {"input_echo": "! B3LYP def2-SVP Opt\n* xyz 0 1\n O 0 0 0\n*\n"}
        self.assertEqual(reconstruct_input(doc), "! B3LYP def2-SVP Opt\n* xyz 0 1\n O 0 0 0\n*")

    def test_echo_missing(self):
        self.assertIsNone(reconstruct_input({}))
        self.assertIsNone(reconstruct_input({"input_echo": ""}))
        self.assertIsNone(reconstruct_input({"input_echo": "   \n  "}))

    def test_echo_non_string(self):
        self.assertIsNone(reconstruct_input({"input_echo": 123}))


if __name__ == "__main__":
    unittest.main()
