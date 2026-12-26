"""Offline image export, including cooperative cancellation at tile boundaries."""

from __future__ import annotations

from concurrent.futures import CancelledError
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QDialog, QLabel, QProgressBar, QPushButton, QVBoxLayout, QMessageBox
from shiboken6 import isValid
from core.cancellation import CancellationToken, cancellation_scope, checkpoint
from core.i18n import tr
from core import ui_tokens as T
from core.tasks import run_in_background
from vendor.orcaview.publication import capture, render, legend_image
from file_output import export_image


def start(host, canvas, doc, path, options, fmt, transparent, *, target=None, increment=False):
    from display import style_legend
    key=style_legend.capture(canvas)
    w, h = options["width"], options["height"]
    try:
        scene = capture(canvas, w, h, "white" if options.get("white") else None,
                        legend_position=options["legend"], legend_size=options["legend_size"])
    except Exception as e:
        QMessageBox.warning(host, tr("导出失败"), str(e))
        return
    dialog = QDialog(host, Qt.Tool)
    title = tr("出版级光追")
    dialog.setWindowTitle(title)
    layout = QVBoxLayout(dialog)
    bar = QProgressBar()
    bar.setObjectName("publicationProgress")
    bar.setRange(0, 10000)
    bar.setFixedHeight(7)
    bar.setStyleSheet(
        f"QProgressBar {{ border: none; border-radius: 2px; background: {T.SURFACE_SUNKEN}; }}"
        f"QProgressBar::chunk {{ background: {T.ACCENT}; border-radius: 2px; }}")
    bar.setTextVisible(False)
    bar.setValue(0)
    stage = QLabel()
    dialog.setMinimumWidth(396)
    layout.setSpacing(12)
    cancel = QPushButton(tr("取消"))
    layout.addWidget(stage)
    layout.addWidget(bar)
    layout.addWidget(cancel, alignment=Qt.AlignRight)
    token = CancellationToken()
    dialog.rejected.connect(token.cancel)
    host.destroyed.connect(token.cancel)
    cancel.clicked.connect(dialog.reject)
    owner = (doc or {}).get("_load_token")
    generation = (doc or {}).get("_load_gen")
    status = [1.]
    phase = ["prepare"]
    shown = 0.
    finished = False
    started = time.monotonic()
    timer = QTimer(dialog)

    def dispose():
        if isValid(dialog):
            timer.stop()
            dialog.hide()
            dialog.deleteLater()

    def refresh():
        nonlocal shown
        if not isValid(host) or not isValid(dialog):
            token.cancel()
            return
        if doc is not None and (
            not any(d is doc for d in host._docs)
            or doc.get("_load_token") is not owner
            or doc.get("_load_gen") != generation
        ):
            token.cancel()
        if token.cancelled():
            dispose()
            return
        if finished and shown >= 100.:
            dispose()
            return
        age = time.monotonic() - started
        if age < .2:
            return
        elapsed = int(age)
        pct = status[0]
        if pct >= 97:
            text = tr("正在写入图像…")
        elif phase[0] == "lighting":
            text = tr("正在计算光照与阴影…")
        elif phase[0] == "render":
            text = tr("正在渲染图像…")
        else:
            text = tr("正在整理场景…")
        stage.setText(f"{text}  ·  {w} × {h}  ·  {elapsed // 60:02d}:{elapsed % 60:02d}")
        remaining = max(0., pct-shown)
        shown += min(remaining, 6. if finished else 3.5, remaining*.24 + (.8 if finished else .15))
        bar.setValue(round(shown*100))
        if dialog.isHidden():
            dialog.show()

    timer.timeout.connect(refresh)
    timer.start(30)

    def work():
        with cancellation_scope(token.cancelled):
            image, stats = render(
                scene,
                w,
                h,
                options["samples"],
                transparent,
                lambda pct: status.__setitem__(0, max(status[0], pct)),
                stage=lambda name: phase.__setitem__(0, name),
            )
            image = legend_image(image, scene.legend, options["legend"], options["legend_size"])
            image = style_legend.composite(image,key,left=bool(scene.legend) and options["legend"]=="right")
            checkpoint()
            status[0] = 98
            saved = export_image(path, image, fmt=fmt, overwrite=not increment, target=target,
                                 auto_increment=increment, dpi=300)
            saved.require_success()
            return dict(stats, output=saved.path)

    def done(result, error):
        nonlocal finished
        if isValid(dialog):
            if not result or error or token.cancelled() or dialog.isHidden():
                dispose()
            else:
                finished = True
                cancel.setEnabled(False)
                status[0] = 100.
                timer.start(16)
        if not isValid(host) or token.cancelled() or isinstance(error, CancelledError):
            return
        if error or not result:
            QMessageBox.warning(host, tr("导出失败"), str(error or tr("写入失败")))
        else:
            host.lbl_status.setText(f"{title} · {w} × {h} · {result['seconds']:.1f} s · {result['output']}")

    run_in_background(work, on_done=done)
