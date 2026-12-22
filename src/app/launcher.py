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


def _configure_linux_gl() -> None:
    """Linux 图形栈预配置（须在 Qt 载入 GL 之前执行）。

    1) 显式软件渲染开关：``ORCA_VIEW_SOFTWARE_GL=1`` 时强制 Mesa llvmpipe，
       用于显卡驱动异常或无 GPU 的机器；命令行写入方式见 README「Linux 版」。
    2) 依赖探测：系统缺 libGL / libEGL 时记录到 ``ORCAVIEW_GL_MISSING``，
       由启动日志明确提示安装 Mesa，避免用户只看到空白窗口却不知原因。
    """
    if sys.platform != "linux":
        return
    if os.environ.get("ORCA_VIEW_SOFTWARE_GL", "").strip().lower() in ("1", "true", "yes", "on"):
        os.environ.setdefault("LIBGL_ALWAYS_SOFTWARE", "1")
        os.environ.setdefault("GALLIUM_DRIVER", "llvmpipe")
    missing: list[str] = []
    for lib in ("libGL.so.1", "libEGL.so.1"):
        try:
            import ctypes

            ctypes.CDLL(lib)
        except OSError:
            missing.append(lib)
    if missing:
        os.environ["ORCAVIEW_GL_MISSING"] = ",".join(missing)


def _configure_linux_i18n_and_ime() -> None:
    """Linux 中文区域与输入法预配置（须在 QApplication 创建前执行）。

    - 避免极简容器/WSL 下 POSIX/C 区域导致中文文件名编解码异常；
    - 保留用户已设定的 fcitx5/fcitx/ibus 输入法环境。
    """
    if sys.platform != "linux":
        return
    lang = (os.environ.get("LANG") or "").strip()
    if not lang or lang.upper() in ("C", "POSIX"):
        os.environ["LANG"] = "C.UTF-8"
    if not os.environ.get("QT_IM_MODULE"):
        xmod = (os.environ.get("XMODIFIERS") or "").lower()
        if "fcitx" in xmod:
            os.environ["QT_IM_MODULE"] = "fcitx"
        elif "ibus" in xmod:
            os.environ["QT_IM_MODULE"] = "ibus"


_configure_linux_gl()
_configure_linux_i18n_and_ime()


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
    # 在启动卡片显示前即注册内置 CJK 字体与 Qt 中文翻译，避免 Linux 首个启动画面出现乱码/英文按钮
    try:
        from app.theme import register_bundled_fonts, sync_qt_locale, ui_font
        register_bundled_fonts()
        sync_qt_locale(app)
        app.setFont(ui_font())
    except Exception:  # noqa: BLE001
        pass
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
