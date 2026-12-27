"""Job previews, input validation and serial selection."""

from __future__ import annotations

import re
import copy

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

    def _mark_problems(self, problems, *, focus=False):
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
        elif self._echo_baseline is not None:
            self._sync_badge.setText(tr("已同步"))
            self._sync_badge.setToolTip(tr("已同步可识别的设置，手写内容保留在预览中。"))
            self._sync_badge.setStyleSheet(
                f"background: {T.SUCCESS_SOFT};color:{T.SUCCESS};border-radius:9px;padding:1px 7px;"
            )
        return not errors

    def _on_summary_text_changed(self, *_a):
        if self._updating_summary or getattr(self, "_reading_preview", False):
            return
        self._user_modified_any = True
        self._memory_cleared_by_reset = False
        self._echo_conflict = False
        self._echo_baseline = None
        self._summary_user_edited = True
        self._reading_preview = True
        try:
            if self._sync_preview_to_form():
                self._btn_resync.pulse.stop()
                self._btn_resync.update()
                self._btn_to_form.flash()
            else:
                for arrow in (self._btn_resync, self._btn_to_form):
                    arrow.pulse.stop()
                    arrow.update()
        finally:
            self._reading_preview = False

    def _refresh_version_marks(self):
        from .preview_validation import version_marks
        editor = self.summary_edit
        errors = [d for d in editor.issues if not d.warning]
        warnings = version_marks(editor.toPlainText(), self.current_orca_version())
        self._mark_problems(errors + warnings)

    def _write_preview(self, text, *, keep_undo=True):
        """A form update must not trigger the user-edit path or reparse the input."""
        editor = self.summary_edit
        if editor.toPlainText() == text:
            return
        self._updating_summary = True
        try:
            if keep_undo:
                cursor = editor.textCursor()
                anchor, position = cursor.anchor(), cursor.position()
                scroll = editor.verticalScrollBar().value()
                cursor.beginEditBlock()
                cursor.select(cursor.SelectionType.Document)
                cursor.insertText(text)
                cursor.endEditBlock()
                last = editor.document().characterCount() - 1
                cursor.setPosition(min(last, anchor))
                cursor.setPosition(min(last, position), cursor.MoveMode.KeepAnchor)
                editor.setTextCursor(cursor)
                editor.verticalScrollBar().setValue(scroll)
            else:
                editor.setPlainText(text)
        finally:
            self._updating_summary = False
        if self.isVisible():
            self._btn_to_form.pulse.stop()
            self._btn_to_form.update()
            self._btn_resync.flash()

    def _on_compact_changed(self, checked):
        if not self._summary_user_edited:
            self._refresh_summary()
            return
        self._user_modified_any = True
        text = self.summary_edit.toPlainText()
        formatted = format_input_layout(text, compact=checked)
        previous = self.summary_edit.issues
        self._write_preview(formatted)
        if any(not d.warning for d in previous):
            from dataclasses import replace
            def moved(issue):
                if not issue.token:
                    return issue
                old = text.splitlines()
                lines = formatted.splitlines()
                original = old[issue.line-1] if 0 < issue.line <= len(old) else ""
                occurrence = old[:max(0, issue.line-1)].count(original)
                candidates = [i for i, line in enumerate(lines) if line == original]
                if occurrence < len(candidates):
                    return replace(issue, line=candidates[occurrence]+1)
                return issue
            self._mark_problems([moved(d) for d in previous])
        elif getattr(self, "_preview_version_note", ""):
            self._refresh_version_marks()

    def _sync_preview_to_form(self):
        """Read the whole preview atomically, while keeping hand-written lines authoritative."""
        from .memory import parse_inp_to_jobs
        from .form_rules import _GEOM_PLACEHOLDER_RE

        if not getattr(self, "_reading_preview", False):
            return getattr(self, "_preview_checked", False) and not any(
                not d.warning for d in self.summary_edit.issues)
        from .preview_validation import diagnose

        self._preview_checked = True
        raw = self.summary_edit.toPlainText()
        centers={}
        if not self._mark_problems(diagnose(raw, self.current_orca_version(), symbols=self.structure["symbols"],centers_by_offset=centers)):
            return False
        previous, step = self._jobs, self._active_job_idx
        parts = re.split(r"(?im)^[ \t]*\$new_job\b[^\n]*\n?", raw)
        coord = re.compile(r"(?im)^[ \t]*\*[ \t]*(xyzfile|xyz|int|gzmt)\b[ \t]*([+-]?\d+)[ \t]+(\d+)")
        try:
            if not raw.strip() or any(
                not re.search(r"(?im)^[ \t]*(?:![ \t]*[^\s#]|%[ \t]*[a-z])", p) for p in parts
            ):
                raise ValueError
            full = bool(coord.search(raw) or re.search(r"(?im)^[ \t]*%coords\b", raw))
            if full and _GEOM_PLACEHOLDER_RE.search(raw):
                raise ValueError
            for i, part in enumerate(parts):
                from core.orca_syntax import uncomment
                code = uncomment(part)
                if re.search(r"(?im)^[ \t]*\*[ \t]*[A-Za-z]", code):
                    geometry = coord.search(code)
                    if not geometry or int(geometry[3]) < 1:
                        raise ValueError
                    if geometry[1].lower() != "xyzfile" and not re.search(
                        r"(?m)^[ \t]*\*[ \t]*$", code[geometry.end() :]
                    ):
                        raise ValueError
            if not hasattr(self,"_step_parse_cache"):
                self._step_parse_cache={}
            jobs = parse_inp_to_jobs(
                raw, default_nprocs=self._default_nprocs, default_maxcore=self._default_maxcore,
                step_cache=self._step_parse_cache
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
            idx = min(step, len(jobs) - 1)
            self._jobs, self._active_job_idx = jobs, idx
            # Comments, whitespace and changes in another step leave these controls alone.
            config = jobs[idx]
            last = getattr(self, "_parsed_controls", None)
            self._parsed_controls = copy.deepcopy(config)
            if last != config or idx != step or len(previous) != len(jobs) or len(jobs) > 1:
                self._rebuild_job_selector()
            changed = {k for k in config.keys() | (last or {}).keys()
                       if (last or {}).get(k) != config.get(k)}
            if last is not None and idx == step and changed <= {"nprocs", "maxcore"}:
                if changed:
                    self.nprocs_spin.setValue(int(config["nprocs"]))
                    self.maxcore_spin.setValue(int(config["maxcore"]))
            else:
                self._load_job_into_controls(config)
            self._echo_baseline = self.collect_settings()
        except (ValueError, TypeError, IndexError, KeyError, OverflowError):
            self._parsed_controls = None
            if self._jobs is not previous:
                self._jobs, self._active_job_idx = previous, step
                self._rebuild_job_selector()
                self._load_job_into_controls(previous[step])
            from .preview_validation import Diagnostic, Hint

            message = tr("预览格式或参数范围有误，左侧设置未更改。")
            self.summary_edit.annotate(
                [Diagnostic(1, 0, (raw.splitlines() or [""])[0][:40] or "!", Hint.tr("预览格式或参数范围有误，左侧设置未更改。"))], focus=False
            )
            self._sync_badge.setText(tr("输入有误"))
            self._sync_badge.setToolTip(message)
            self._sync_badge.setStyleSheet(
                f"background: {T.DANGER_SOFT}; color: {T.DANGER_TEXT}; border-radius: 9px; padding: 1px 7px;"
            )
            return False
        if "# <<< TEMPLATE_GEOMETRY >>>" not in raw:
            self._active_raw_template = None
        self._echo_conflict = False
        self._summary_user_edited = True
        self._verbatim_input = full
        if full and self._adopt_cartesian(raw,centers):
            self._validate_charge_mult()
            self._update_mol_badge()
        self._geom_card.setVisible(not full)
        self._update_geom_preview(self._echo_baseline)
        if getattr(self, "_preview_version_note", ""):
            self._sync_badge.setText(tr("已同步 · 版本提示"))
            return True
        self._sync_badge.setText(tr("已同步"))
        self._sync_badge.setToolTip(tr("已同步可识别的设置，手写内容保留在预览中。"))
        self._sync_badge.setStyleSheet(
            f"background: {T.SUCCESS_SOFT}; color: {T.SUCCESS}; border-radius: 9px; padding: 1px 7px;"
        )
        return True

    def _adopt_cartesian(self, text, verified=None):
        """Keep validated Cartesian input coordinates local to this dialog."""
        from core.orca_coordinates import HEADER, inline, attributes
        import numpy as np

        head = HEADER.search(text)
        if not head or head[1].lower() != "xyz":
            return False
        try:
            centers = (verified or {}).get(head.start()) or inline(text,head)
        except ValueError:
            return False
        if [a.symbol for a in centers] != self.structure["symbols"]:
            return False
        self._coords = np.asarray([c.xyz for c in centers], dtype=float)
        self.structure.update(attributes(centers), coords=self._coords)
        return True

    def _force_refresh(self) -> None:
        self._preview_checked = False
        self._parsed_controls = None
        self.summary_edit.clear_issues()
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
        self._refresh_summary()

    def _refresh_summary(self, *_a) -> None:
        if self._syncing_controls or getattr(self, "_reading_preview", False):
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
            if any(not d.warning for d in self.summary_edit.issues):
                return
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
                        tr("无法保留全部原文，请在预览中编辑此项。")
                    )
                    return
                self._write_preview(patched)
                self._echo_baseline = settings
                self._echo_conflict = False
                self._parsed_controls = None
                if getattr(self, "_preview_version_note", ""):
                    self._refresh_version_marks()
                self._sync_badge.setText(
                    tr("已同步 · 版本提示") if self.summary_edit.issues else tr("已同步")
                )
            return
        self._write_preview(
            build_multi_job_summary(self._jobs, self.n_atoms, compact=self.chk_compact.isChecked()),
            keep_undo=False,
        )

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
