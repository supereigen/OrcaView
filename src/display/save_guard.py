"""One decision on the final name for interactive writes, queue changes and launches."""

from __future__ import annotations

from functools import partial
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from core import job_files
from core.file_guard import Target, changed, numbered, revision, same_path
from core.i18n import tr


def decide(parent, title, message, detail, actions):
    box = QMessageBox(QMessageBox.Warning, title, message, parent=parent)
    box.setTextFormat(Qt.PlainText)
    text = str(detail)
    if max(map(len, text.splitlines()), default=0) > 84 or text.count("\n") > 7:
        from PySide6.QtGui import QFontMetrics

        metrics = QFontMetrics(box.font())
        box.setInformativeText(
            "\n".join(
                metrics.elidedText(line, Qt.ElideMiddle, 455)
                for line in text.splitlines()[:6]
            )
        )
        box.setDetailedText(text)
    else:
        box.setInformativeText(text)
    box.setTextInteractionFlags(Qt.TextSelectableByMouse)
    choices = {
        box.addButton(text, QMessageBox.AcceptRole): key for key, text in actions
    }
    cancel = box.addButton(tr("取消"), QMessageBox.RejectRole)
    box.setDefaultButton(cancel)
    box.setEscapeButton(cancel)
    box.exec()
    return choices.get(box.clickedButton())


def output_target(parent, path):
    """Call after suffix selection with DontConfirmOverwrite on the native picker."""
    try:
        target = Target.capture(path)
        if (
            target.stamp is not None
            and QMessageBox.question(
                parent,
                tr("另存为"),
                tr("文件已存在，是否覆盖？\n{path}", path=str(target.path)),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            return None
        target.verify()
        return target
    except OSError as exc:
        QMessageBox.warning(parent, tr("写入失败"), str(exc))
        return None


def owner_of(path, current=None):
    for window in QApplication.topLevelWidgets():
        for i, doc in enumerate(getattr(window, "_docs", ())):
            if doc is not current and any(
                same_path(doc.get(k), path) for k in ("path", "saved_path")
            ):
                return window, i
    return None


def monitor_of(path, *, active=True):
    if Path(path).suffix.lower() != ".inp":
        return None
    output = Path(path).with_suffix(".out")
    for window in QApplication.topLevelWidgets():
        hub = getattr(window, "_monitor_hub", None)
        if hub is not None and not hub._closed:
            entry = hub.find_local(str(output))
            if entry and (not active or entry.session._is_running()):
                return partial(hub.activate, entry.uid)
            if hub.running_launch(str(output)):
                show = getattr(window, "_show_job_monitor", None)
                return partial(show, str(output)) if show else hub.activate
        if (
            not getattr(window, "remote", None)
            and same_path(getattr(window, "output_path", None), output)
            and (not active or getattr(window, "_is_running", lambda: False)())
        ):
            return lambda w=window: (w.showNormal(), w.raise_(), w.activateWindow())
    return None


def alternative(parent, path):
    suffix = path.suffix
    for seq in range(2, 10002):
        suggestion = numbered(path, seq)
        if not suggestion.exists() and not job_files.busy(suggestion, external=False):
            break
    selected, _ = QFileDialog.getSaveFileName(
        parent,
        tr("另存为"),
        str(suggestion),
        f"{suffix[1:].upper()} (*{suffix})",
        options=QFileDialog.DontConfirmOverwrite,
    )
    if not selected:
        return None
    return Path(
        selected if selected.lower().endswith(suffix.lower()) else selected + suffix
    )


def confirm(
    parent,
    path,
    *,
    run,
    save=True,
    current=None,
    direct=False,
    allow_queue=True,
    scheduled=None,
    allow_alternative=True,
):
    """Resolve conflicts before writing. The immutable target travels to the worker."""
    current = current if current is not None else getattr(parent, "_source_doc", None)
    path = Path(path).absolute()
    progress=getattr(parent,"_launch_progress",None) if run and save else None
    def io(operation):
        if progress:
            progress.stage(21,tr("正在检查作业文件…"))
            return progress.run(operation,phase="occupancy")
        return operation()
    try:
        while path is not None:
            conflict = owner_of(path, current) if save else None
            alternate = [("new", tr("另存为"))] if save and allow_alternative else []
            if conflict:
                w, i = conflict
                action = decide(
                    parent,
                    tr("另存为"),
                    tr("另一个标签页正在编辑此文件。"),
                    path,
                    [("switch", tr("切换标签页")), *alternate],
                )
                if action == "switch":
                    w._tabbar.setCurrentIndex(i)
                    w.raise_()
                    w.activateWindow()
            else:
                pick = monitor_of(path)
                queued = list(job_files.reservations(path, skip=scheduled))
                if not pick and not io(lambda:job_files.busy(path, skip=scheduled)):
                    break
                if not pick and scheduled is None:
                    window = next(
                        (
                            w
                            for w in QApplication.topLevelWidgets()
                            if hasattr(w, "_show_job_monitor")
                        ),
                        None,
                    )
                    if window and queued:
                        job = queued[0][1]
                        view_job = partial(window._monitor_local_job, job)
                    elif window and path.with_suffix(".out").is_file():
                        view_job = partial(
                            window._show_job_monitor, str(path.with_suffix(".out"))
                        )
                    else:
                        view_job = None
                else:
                    view_job = pick
                view = [("view", tr("查看任务"))] if view_job else []
                update = (
                    save
                    and not run
                    and allow_queue
                    and not pick
                    and len(queued) == 1
                    and queued[0][1].status == "queued"
                    and not job_files.busy(path, skip=queued[0][1])
                )
                actions = view + alternate
                if update:
                    actions.append(("update", tr("更新待运行任务并重新校验")))
                candidate = (
                    job_files.Approval(
                        path, not queued[0][1].override_resources, queued=queued[0]
                    )
                    if update
                    else None
                )
                action = decide(
                    parent,
                    tr("作业文件已存在"),
                    tr("同名任务正在排队或运行，请等待结束或另存文件。"),
                    path,
                    actions,
                )
                if action == "view":
                    view_job()
                if action == "update" and candidate is not None:
                    candidate.target.verify()
                    if candidate and not _approve_results(parent, candidate, False):
                        return None
                    return candidate
            if action != "new":
                return None
            direct = False
            path = alternative(parent, path)
        if path is None:
            return None
        approval=io(lambda:job_files.Approval(path,run))
        if progress and (approval or approval.target.stamp is not None):
            progress.pause()
            with progress.measure("user_confirm"):
                if not _approve_results(parent,approval,save and not direct):
                    return None
        elif not _approve_results(parent, approval, save and not direct):
            return None
        if save and (owner_of(path, current) or monitor_of(path)):
            raise changed(path)
        if progress:
            # The unique sibling is published only after Target.verify checks the
            # confirmed input, the result manifest and live owners in the worker.
            progress.check()
        elif scheduled is None:
            approval.target.verify()
        else:
            approval.verify_input(path)
        return approval
    except (OSError, ValueError) as exc:
        QMessageBox.warning(parent, tr("作业文件已存在"), str(exc))
        return None


def _approve_results(parent, approval, include_input):
    existing = (
        [approval.path] if include_input and approval.target.stamp is not None else []
    ) + list(approval)
    if not existing:
        return True
    title = tr("以下文件已存在，是否覆盖？")
    if approval:
        title += "\n" + tr("启动前将旧结果备份至 .OrcaView-history。")
    return (
        decide(
            parent,
            tr("作业文件已存在"),
            title,
            "\n".join(map(str, existing)),
            [("replace", tr("确认覆盖"))],
        )
        == "replace"
    )


def review_job(parent, queue, job, stamp):
    """Resume is not an unconditional approval of edits made after enqueue."""
    if not stamp or stamp != revision(job.inp_path):
        raise changed(job.inp_path)
    if stamp == job.verified_revision and not job.needs_review:
        return True
    from core.orca_scheduler import parse_inp_resources

    cores, memory = parse_inp_resources(job.inp_path)
    action = decide(
        parent,
        tr("输入文件已更改，请重新确认。"),
        tr("新输入使用 {cores} 核，每核 {memory} MB。", cores=cores, memory=memory),
        job.inp_path,
        [("accept", tr("采用新内容并重新校验")), ("skip", tr("跳过此任务"))],
    )
    if action == "skip" and job.status == "queued":
        queue.cancel_job(queue.jobs.index(job))
        return True
    if action != "accept":
        return False
    approved = confirm(
        parent, job.inp_path, save=False, run=not job.override_resources, scheduled=job
    )
    if approved is None:
        return False
    queue.accept_current(job, stamp, approved)
    return True


def pick_output(parent, title, suggested, filters="", *, suffixes=()):
    """Choose and approve the final suffix once, including names such as run.v2."""
    import re

    name, selected = QFileDialog.getSaveFileName(
        parent, title, suggested, filters, options=QFileDialog.DontConfirmOverwrite
    )
    if not name:
        return None, None

    def extensions(spec):
        return tuple(re.findall(r"\*(\.[a-z0-9.]+)", spec.lower()))

    allowed = suffixes or extensions(filters)
    if allowed and not name.lower().endswith(tuple(allowed)):
        name += (extensions(selected or "") or allowed)[0]
    target = output_target(parent, name)
    return (name, target) if target else (None, None)
