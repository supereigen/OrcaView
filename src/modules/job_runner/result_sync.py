"""Live and manual synchronization of monitored results."""
from __future__ import annotations

import os
import time
from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from core.i18n import tr


class ResultSyncMixin:
    def _open_job_dir(self) -> None:
        if os.path.isdir(self.job_dir):
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.job_dir))

    def _open_in_main_viewer(self) -> None:
        if self._on_open_result is not None and os.path.isfile(self.output_path):
            self._linked_to_main = True
            self._on_open_result(self.output_path)
            if self._selected_opt_step is not None and self._on_select_step is not None:
                self._on_select_step(self.output_path, int(self._selected_opt_step), self._live_sync)

    def _on_toggle_live_sync(self, checked: bool) -> None:
        """切换持续实时同步：开启后立即同步一次，并在计算产生新步骤/能量时自动热更新主窗口。"""
        self._live_sync = bool(checked)
        if self._live_sync:
            self._linked_to_main = True
            self.btn_sync.setToolTip(tr("实时同步已开启：新步骤产生时自动更新主窗口（点击关闭）"))
            if os.path.isfile(self.output_path):
                snap = self._last_snap or {}
                cur_sig = self._sync_signature(snap)
                accepted = self._sync_to_main_viewer(
                    target_step=self._selected_opt_step,
                    live_banner=True,
                )
                if accepted is False:
                    self._live_sync_pending = True
                else:
                    self._live_sync_pending = False
                    self._last_synced_sig = cur_sig
                    self._last_live_sync_ts = time.monotonic()
            else:
                self._live_sync_pending = True
        else:
            self._live_sync_pending = False
            self.btn_sync.setToolTip(tr("点击开启持续实时同步：计算产生新数据时自动更新到主窗口"))
            self._set_footer_text(tr("已关闭实时同步"))
        self._sync_buttons()

    def _sync_to_main_viewer(
        self,
        *,
        target_step: int | None = None,
        live_banner: bool = False,
        background: bool = False,
    ) -> bool | None:
        """将主窗口中的同名文档替换为磁盘上最新的输出文件（未打开时直接打开）。"""
        if background:
            if self._on_background_sync is None:
                return False
            return self._on_background_sync(self.output_path, target_step)
        if self._on_sync_result is None or not os.path.isfile(self.output_path):
            return False
        self._linked_to_main = True
        try:
            accepted = self._on_sync_result(self.output_path, target_step)
        except TypeError:
            accepted = self._on_sync_result(self.output_path)
            if accepted is not False and target_step is not None and self._on_select_step is not None:
                self._on_select_step(self.output_path, int(target_step), self._live_sync)
        name = self._full_job_name
        if accepted is False:
            if not live_banner:
                self._set_footer_text(tr("未同步：主窗口暂时无法重新载入 {name}（详见主窗口状态栏）", name=name))
        else:
            if live_banner:
                self._set_footer_text(tr("实时同步中：主窗口已关联并持续跟踪 {name}").format(name=name))
            else:
                self._set_footer_text(tr("已发起同步：主窗口正在载入最新文件 {name}", name=name))
        return accepted
