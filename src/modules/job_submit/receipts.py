"""Recover interrupted submissions independently of ordinary pending jobs."""

from __future__ import annotations

from datetime import datetime

from PySide6.QtWidgets import QMessageBox
from shiboken6 import isValid

from core import submission_receipts as receipts
from core.i18n import tr
from core.ssh_monitor import SSHError
from core.tasks import run_in_background
from display.cluster_queue import session_for
from display.save_guard import decide


def check(parent, config, record, callback=None):
    if getattr(parent, "_checking_receipt", False):
        return
    parent._checking_receipt = True
    button = getattr(parent, "receipt_button", None)
    if button:
        button.setEnabled(False)
        button.setText(tr("正在核对…"))
    info = "\n".join(
        (
            record["source"],
            record["name"],
            config.profile.host,
            record["directory"],
            datetime.fromtimestamp(record["time"]).strftime("%Y-%m-%d %H:%M:%S"),
        )
    )

    def done(job, error):
        if not isValid(parent):
            return
        parent._checking_receipt = False
        if button and isValid(button):
            button.setEnabled(True)
            button.setText(tr("核对回执"))
        try:
            if error:
                QMessageBox.warning(parent, tr("回执未确认"), str(error))
            elif job:
                receipts.finish(record, "confirmed", job.id)
                session_for(config).submitted(job)
                QMessageBox.information(
                    parent,
                    tr("提交已确认"),
                    tr("已找到作业 {id}，未重复提交。", id=job.id) + "\n" + info,
                )
                if callback:
                    callback(job)
            elif (
                decide(
                    parent,
                    tr("回执未确认"),
                    tr("队列和历史记录无法确认此任务。再次提交可能产生重复费用。"),
                    info,
                    [("release", tr("我已核实，允许重新提交"))],
                )
                == "release"
            ):
                receipts.finish(record, "released")
                if callback:
                    callback(None)
        except (OSError, ValueError, SSHError) as exc:
            QMessageBox.warning(parent, tr("回执未确认"), str(exc))
        finally:
            if button and isValid(button):
                button.setVisible(any(receipts.unresolved(config)))

    run_in_background(receipts.recover, (config, record), on_done=done, ssh=True)
