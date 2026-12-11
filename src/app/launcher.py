# -*- coding: utf-8 -*-
"""app.launcher —— 极速启动入口（先弹免责声明与进度条，再加载主窗口）。"""
from __future__ import annotations

import os
import sys

# 限制底层 BLAS/OpenMP 默认线程内存池，防止多核主机启动即预留数百 MB 私有提交内存
for _blas_var in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_blas_var, "2")

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)


def _install_frozen_vispy_qt_shims() -> None:
    """仅在冻结打包环境中为 VisPy 遗留探针提供零开销 QtOpenGL/QtTest 占位模块。

    VisPy `_pyside6.py` 仅在 import 阶段探测 `PySide6.QtOpenGL` 与 `PySide6.QtTest`（实际渲染使用
    `PySide6.QtOpenGLWidgets.QOpenGLWidget` + `Qt6OpenGL.dll`），裁剪 8.85 MB 无用绑定后需此占位层。
    """
    if not getattr(sys, "frozen", False):
        return
    import types
    import PySide6

    for mod_name, attr_name, attrs in (
        ("PySide6.QtOpenGL", "QtOpenGL", {}),
        ("PySide6.QtTest", "QtTest", {"QTest": type("QTest", (), {})}),
    ):
        try:
            __import__(mod_name)
        except ImportError:
            stub = types.ModuleType(mod_name)
            for k, v in attrs.items():
                setattr(stub, k, v)
            sys.modules[mod_name] = stub
            setattr(PySide6, attr_name, stub)


_install_frozen_vispy_qt_shims()


def main() -> None:
    from PySide6.QtWidgets import QApplication

    from core.logs import setup_logging
    setup_logging()   # 文件日志 + 未捕获异常 / 后台线程异常兜底
    app = QApplication(sys.argv)
    if "--setup" in sys.argv:
        from app.setup_wizard import run_setup_wizard

        payload_dir = ""
        for idx, arg in enumerate(sys.argv):
            if arg == "--payload-dir" and idx + 1 < len(sys.argv):
                payload_dir = sys.argv[idx + 1]
                break
            if arg.startswith("--payload-dir="):
                payload_dir = arg.split("=", 1)[1]
                break
        sys.exit(run_setup_wizard(app=app, payload_dir=payload_dir))

    automated = "--verify-shot" in sys.argv
    splash = None
    if not automated:
        from app.splash import StartupSplash

        splash = StartupSplash()
        splash.show()
        splash.set_status(22, "正在加载界面主题与核心模块…")

    from app.main import run_app

    if splash is not None:
        splash.set_status(68, "正在构建主窗口…")

    run_app(app=app, splash=splash)


if __name__ == "__main__":
    main()
