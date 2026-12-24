"""Job previews, input validation and serial selection."""

from __future__ import annotations

import re

from core import ui_tokens as T
from core.i18n import tr
from .builder import build_multi_job_summary, format_input_layout
from modules.job_submit.form_rules import TASK_KEYWORDS


class JobPreviewMixin:
    def _preview_note(self, issues=()):
        note = ""
        if issues:
            terms = list(dict.fromkeys(d.token for d in issues if d.warning))
            if terms:
                from .data import orca_version_tuple, version_message
                floor = max((d.required for d in issues if d.warning), key=orca_version_tuple)
                note = version_message(terms, self.current_orca_version(), floor)
        if getattr(self, "_preview_version_note", "") != note:
            self._preview_version_note = note
            self._show_method_version()

    def _check_manual_text(self, *, focus=True):
        from .preview_validation import diagnose

        problems = diagnose(self.summary_edit.toPlainText(), self.current_orca_version())
        self.summary_edit.annotate(problems, focus=focus)
        errors = [d for d in problems if not d.warning]
        self._preview_note(() if errors else problems)
        if problems:
            fore, back = (T.DANGER_TEXT, T.DANGER_SOFT) if errors else (T.WARNING_TEXT, T.WARNING_SOFT)
            self._sync_badge.setText(tr("输入有误") if errors else tr("版本提示"))
            self._sync_badge.setToolTip("\n".join(d.message for d in problems))
            self._sync_badge.setStyleSheet(
                f"background:{back};color:{fore};border-radius:9px;padding:1px 7px;"
            )
            self._btn_to_form.setEnabled(bool(errors or self._echo_baseline is None))
        elif self._echo_baseline is not None:
            self._sync_badge.setText(tr("已同步"))
            self._sync_badge.setToolTip(tr("已同步可识别的设置，手写内容保留在预览中。"))
            self._sync_badge.setStyleSheet(
                f"background: {T.SUCCESS_SOFT};color:{T.SUCCESS};border-radius:9px;padding:1px 7px;"
            )
        return not errors

    def _on_summary_text_changed(self, *_a) -> None:
        if self._updating_summary:
            return
        self._preview_note()
        self._user_modified_any = True
        self._memory_cleared_by_reset = False
        self._echo_conflict = False
        self._echo_baseline = None
        self._summary_user_edited = True
        self._sync_badge.setText(tr("已手动编辑"))
        self._sync_badge.setStyleSheet(
            f"background: {T.WARNING_SOFT}; color: {T.ORANGE_ACCENT}; border-radius: 9px; padding: 1px 7px;"
        )
        self._btn_resync.setEnabled(True)
        self._btn_to_form.setEnabled(True)
        self._sync_badge.setToolTip("")

    def _on_compact_changed(self, checked: bool) -> None:
        if not self._summary_user_edited:
            self._refresh_summary()
            return
        # A style switch must not resync over hand edits or a restored input.
        self._user_modified_any = True
        text = self.summary_edit.toPlainText()
        formatted = format_input_layout(text, compact=checked)
        if text != formatted:
            baseline = self._echo_baseline
            conflict = getattr(self, "_echo_conflict", False)
            cursor = self.summary_edit.textCursor()
            cursor.select(cursor.SelectionType.Document)
            cursor.insertText(formatted)
            self.summary_edit.moveCursor(cursor.MoveOperation.Start)
            self._echo_conflict = conflict
            if baseline is not None:
                self._echo_baseline = baseline
                self._sync_badge.setText(tr("还原原文") if self._verbatim_input else tr("已同步"))

    def _sync_preview_to_form(self):
        """Read the whole preview atomically, while keeping hand-written lines authoritative."""
        from .memory import parse_inp_to_jobs
        from .form_rules import _GEOM_PLACEHOLDER_RE

        self._preview_checked = True
        if not self._check_manual_text():
            return False
        raw = self.summary_edit.toPlainText()
        previous, step = self._jobs, self._active_job_idx
        parts = re.split(r"(?im)^[ \t]*\$new_job\b[^\n]*\n?", raw)
        coord = re.compile(r"(?im)^[ \t]*\*[ \t]*(xyzfile|xyz|int|gzmt)\b[ \t]*([+-]?\d+)[ \t]+(\d+)")
        try:
            if not raw.strip() or any(
                not re.search(r"(?im)^[ \t]*(?:![ \t]*[^\s#]|%[ \t]*[a-z])", p) for p in parts
            ):
                raise ValueError
            full = bool(coord.search(raw) or re.search(r"(?im)^\s*%coords\b", raw))
            if full and _GEOM_PLACEHOLDER_RE.search(raw):
                raise ValueError
            for i, part in enumerate(parts):
                code = re.sub(r"#[^\n]*", "", part)
                if re.search(r"(?im)^\s*\*\s*[A-Za-z]", code):
                    geometry = coord.search(code)
                    if not geometry or int(geometry[3]) < 1:
                        raise ValueError
                    if geometry[1].lower() != "xyzfile" and not re.search(
                        r"(?m)^[ \t]*\*[ \t]*$", code[geometry.end() :]
                    ):
                        raise ValueError
            jobs = parse_inp_to_jobs(
                raw, default_nprocs=self._default_nprocs, default_maxcore=self._default_maxcore
            )
            if len(jobs) != len(parts):
                raise ValueError
            for i, (job, part) in enumerate(zip(jobs, parts)):
                mat = _GEOM_PLACEHOLDER_RE.search(part)
                if mat:
                    if int(mat[1]) != i + 1:
                        raise ValueError
                    params = re.search(r"\* (xyz|int) ([+-]?\d+) (\d+)", mat[0], re.I)
                    if not params:
                        raise ValueError
                    job.update(
                        charge=int(params[2]),
                        mult=int(params[3]),
                        coord_mode=params[1].lower(),
                        inherit_geometry=False,
                    )
                elif not coord.search(part) and i < len(previous):
                    for key in ("charge", "mult", "coord_mode", "inherit_geometry"):
                        if key in previous[i]:
                            job[key] = previous[i][key]
                for key, widget in (("charge", self.charge_spin), ("mult", self.mult_spin)):
                    if not widget.minimum() <= job[key] <= widget.maximum():
                        raise ValueError
            self._jobs, self._active_job_idx = jobs, min(step, len(jobs) - 1)
            self._rebuild_job_selector()
            self._load_job_into_controls(jobs[self._active_job_idx])
            self._echo_baseline = self.collect_settings()
        except (ValueError, TypeError, IndexError, KeyError, OverflowError):
            if self._jobs is not previous:
                self._jobs, self._active_job_idx = previous, step
                self._rebuild_job_selector()
                self._load_job_into_controls(previous[step])
            from .preview_validation import Diagnostic

            message = tr("预览格式或参数范围有误，左侧设置未更改。")
            self.summary_edit.annotate(
                [Diagnostic(1, 0, raw.splitlines()[0][:40] or "!", message)], focus=True
            )
            self._sync_badge.setText(tr("输入有误"))
            self._sync_badge.setToolTip(message)
            self._sync_badge.setStyleSheet(
                f"background: {T.DANGER_SOFT}; color: {T.DANGER_TEXT}; border-radius: 9px; padding: 1px 7px;"
            )
            return False
        self._active_raw_template = None
        self._echo_conflict = False
        self._summary_user_edited = True
        self._verbatim_input = full
        if full and self._adopt_cartesian(raw):
            self._validate_charge_mult()
            self._update_mol_badge()
        self._geom_card.setVisible(not full)
        self._update_geom_preview(self._echo_baseline)
        if getattr(self, "_preview_version_note", ""):
            self._sync_badge.setText(tr("已同步 · 版本提示"))
            self._btn_to_form.setEnabled(False)
            self._btn_resync.setEnabled(True)
            return True
        self._sync_badge.setText(tr("已同步"))
        self._sync_badge.setToolTip(tr("已同步可识别的设置，手写内容保留在预览中。"))
        self._sync_badge.setStyleSheet(
            f"background: {T.SUCCESS_SOFT}; color: {T.SUCCESS}; border-radius: 9px; padding: 1px 7px;"
        )
        self._btn_to_form.setEnabled(False)
        self._btn_resync.setEnabled(True)
        return True

    def _adopt_cartesian(self, text):
        """Keep validated Cartesian input coordinates local to this dialog."""
        from core.orca_coordinates import HEADER, inline, attributes
        import numpy as np

        head = HEADER.search(text)
        if not head or head[1].lower() != "xyz":
            return False
        try:
            centers = inline(text, head)
        except ValueError:
            return False
        if [a.symbol for a in centers] != self.structure["symbols"]:
            return False
        self._coords = np.asarray([c.xyz for c in centers], dtype=float)
        self.structure.update(attributes(centers), coords=self._coords)
        return True

    def _regenerate_preview(self):
        """The right arrow may replace route options, never a different molecular system."""
        from core.orca_coordinates import HEADER, NEW_JOB, inline
        from .preview_validation import Diagnostic

        raw = self.summary_edit.toPlainText()
        if self._summary_user_edited and self._verbatim_input:
            sections = NEW_JOB.split(raw)
            # A single Cartesian form cannot reproduce distinct external
            # files, z-matrices or independently supplied geometries.
            geometries = []
            try:
                for section in sections:
                    if re.search(r"(?im)^\s*(?:\*\s*(?:xyzfile|int|gzmt)\b|%coords\b)", section):
                        raise ValueError
                    if HEADER.search(section):
                        centers = inline(section)
                        if [c.symbol for c in centers] != self.structure["symbols"]:
                            raise ValueError
                        geometries.append([(c.label, c.annotation, c.xyz) for c in centers])
                if any(g != geometries[0] for g in geometries[1:]):
                    raise ValueError
            except ValueError:
                msg = tr("坐标来源与表单不一致。请在原文中编辑。")
                self.summary_edit.annotate([Diagnostic(1, 0, "*", msg)], focus=True)
                self._sync_badge.setText(tr("请核对原文"))
                self._sync_badge.setToolTip(msg)
                return
            if geometries:
                self._adopt_cartesian(sections[0])
        self._force_refresh()

    def _force_refresh(self) -> None:
        self._preview_checked = False
        self._preview_note()
        self._echo_conflict = False
        self._echo_baseline = None
        self._verbatim_input = False
        self._geom_card.show()
        self._sync_badge.setToolTip("")
        self._active_raw_template = None
        self._summary_user_edited = False
        self._sync_badge.setText(tr("实时同步"))
        self._sync_badge.setStyleSheet(
            f"background: {T.SUCCESS_SOFT}; color: {T.SUCCESS}; border-radius: 9px; padding: 1px 7px;"
        )
        self._btn_resync.setEnabled(False)
        self._btn_to_form.setEnabled(False)
        self._refresh_summary()

    def _refresh_summary(self, *_a) -> None:
        if self._syncing_controls:
            return
        self.method_options.refresh()
        self._sync_keyword_options()
        self._update_aux_label()
        self._user_modified_any = True
        self._memory_cleared_by_reset = False
        settings = self._sync_active_job()
        self._update_geom_preview(settings)
        if self._summary_user_edited:
            baseline = getattr(self, "_echo_baseline", None)
            if baseline is not None and settings != baseline:
                from .builder import patch_restored

                try:
                    patched = patch_restored(
                        self.summary_edit.toPlainText(),
                        self._active_job_idx,
                        dict(baseline, _full_geometry=self._verbatim_input),
                        settings,
                        self.n_atoms,
                    )
                except (ValueError, IndexError, KeyError, TypeError):
                    self._echo_conflict = True
                    self._sync_badge.setText(tr("请核对原文"))
                    self._sync_badge.setToolTip(
                        tr("无法无损同步。请手动编辑原文，或重新同步以按表单生成。")
                    )
                    return
                self._updating_summary = True
                self.summary_edit.setPlainText(patched)
                self._updating_summary = False
                self._echo_baseline = settings
                if getattr(self, "_preview_checked", False):
                    if not self._check_manual_text(focus=False):
                        return
                if not getattr(self, "_echo_conflict", False):
                    self._sync_badge.setText(
                        tr("已同步 · 版本提示") if self.summary_edit.issues else tr("已同步")
                    )
            return
        self._updating_summary = True
        self.summary_edit.setPlainText(
            build_multi_job_summary(self._jobs, self.n_atoms, compact=self.chk_compact.isChecked())
        )
        self._updating_summary = False

    # ------------------------------------------------------------ 多任务串联（$new_job）

    def _job_display_label(self, idx: int, cfg: dict) -> str:
        task_key = cfg.get("task") or "sp"
        task_kw = TASK_KEYWORDS.get(task_key) or (task_key.upper() if task_key else "SP")
        method = (cfg.get("method") or "B3LYP").strip()
        basis = (cfg.get("basis") or "").strip()
        lvl = f"{method}/{basis}" if basis else method
        return tr("任务 {idx} · {task} ({lvl})").format(idx=idx + 1, task=task_kw, lvl=lvl)

    def _sync_active_job(self) -> dict:
        settings = self.collect_settings()
        if not self._jobs:
            self._jobs = [settings]
            self._active_job_idx = 0
        else:
            idx = max(0, min(self._active_job_idx, len(self._jobs) - 1))
            self._active_job_idx = idx
            self._jobs[idx] = settings
        if self.job_selector.count() == len(self._jobs):
            lbl = self._job_display_label(self._active_job_idx, settings)
            self.job_selector.setItemText(self._active_job_idx, lbl)
            self.job_selector.setToolTip(lbl)
            if self.serial_step_list.count() == len(self._jobs):
                it = self.serial_step_list.item(self._active_job_idx)
                if it is not None:
                    it.setText(lbl)
        return settings

    def _rebuild_job_selector(self) -> None:
        self.job_selector.blockSignals(True)
        self.serial_step_list.blockSignals(True)
        self.job_selector.clear()
        self.serial_step_list.clear()
        for i, cfg in enumerate(self._jobs):
            lbl = self._job_display_label(i, cfg)
            self.job_selector.addItem(lbl, i)
            from PySide6.QtCore import Qt
            self.job_selector.setItemData(i,lbl,Qt.ToolTipRole)
            self.serial_step_list.addItem(lbl)
        if self._jobs:
            self._active_job_idx = max(0, min(self._active_job_idx, len(self._jobs) - 1))
            self.job_selector.setCurrentIndex(self._active_job_idx)
            self.serial_step_list.setCurrentRow(self._active_job_idx)
        self.serial_step_list.blockSignals(False)
        self.job_selector.blockSignals(False)
        self.job_selector.setToolTip(self.job_selector.currentText())

    def _on_serial_list_clicked(self, row: int) -> None:
        if 0 <= row < self.job_selector.count() and row != self.job_selector.currentIndex():
            self.job_selector.setCurrentIndex(row)
