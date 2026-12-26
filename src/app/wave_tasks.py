"""Owner-aware wavefunction conversion, retries and binding."""
from __future__ import annotations

from pathlib import Path
import posixpath
import time
from PySide6.QtCore import QObject, Signal, QTimer, Qt
from PySide6.QtWidgets import QDialog, QLabel, QProgressBar, QVBoxLayout
from shiboken6 import isValid

from core import wave, sniff
from core.cancellation import CancellationToken
from core.i18n import tr
from core.tasks import run_in_background
from display.wave_tools import button
from core.wave_conversion import convert


def remote_dialog(host, doc=None, *, cluster=None, output=""):
    from display.ssh_profile import RemoteFileDialog
    config = cluster or wave.site_config()
    try:
        config.profile.validate()
    except Exception:
        start(host, wave.Request("", wave.Tool(mode="ssh"), remote=True),
              doc=doc, manual=True, error=wave.Result(mode="ssh", category="auth"))
        return
    dlg = RemoteFileDialog(config.profile, posixpath.dirname(output), host, waves=True)
    if dlg.exec() != QDialog.Accepted:
        return
    existing = dlg.selected.lower().endswith(wave.MOLDEN)
    options = wave.for_site(config)
    tool = options[0] if options else wave.Tool(mode="ssh")
    req = wave.Request(dlg.selected, tool, remote=True, confirmed=existing, existing=existing,
                       cluster=config, size=dlg.selected_size)
    start(host, req, doc=doc, manual=not existing, fixed_site=config)


def prepare_wave(m, output=""):
    """Resolve orbital centres in the loader thread, before creating any widgets."""
    from types import SimpleNamespace
    from core.gaussian_basis import inspect_basis
    from modules.structure_viewer.esp_centers import resolve
    if m is None or not hasattr(m, "shells"):
        return
    if m.source:
        try:
            opts = SimpleNamespace(output=str(output or ""), net=None, orbitals=())
            centers = resolve(m.source, m, opts, m.coords, sum(o.occupation for o in m.orbitals))
            if centers.source == "xtb_step":
                m.evaluation_coords = centers.xyz
                m.center_stamp = centers.revision
                m.center_fingerprint = centers.fingerprint
        except (ValueError, OSError):
            # A missing ECP record is relevant to the potential, not an MO.
            # The original centres still have to pass the independent AO check.
            pass
    inspect_basis(m)


def association(host, doc, parsed):
    symbols, coords = host._extract_last_step_geometry(doc)
    if symbols and not host._orbital_geometry_matches(symbols, coords, parsed):
        return "mismatch"
    if getattr(parsed, "provenance", "") == "fchk" and (doc.get("meta") or {}).get("program")=="Gaussian":
        from core.fchk import matches
        return "" if matches(doc["meta"],parsed) else "mismatch"
    rows = (doc.get("meta") or {}).get("orbital_energies")
    old = getattr(doc.get("orbital_panel"), "molden", None)
    if not rows and old and getattr(old, "complete", False):
        if len(old.orbitals) != len(parsed.orbitals):
            return "mismatch"
        rows = []
        counters = {"a": 0, "b": 0}
        for orbital in old.orbitals:
            key = "b" if orbital.spin.lower().startswith("b") else "a"
            rows.append(dict(spin=orbital.spin, index=counters[key],
                             energy_eh=orbital.energy, occ=orbital.occupation))
            counters[key] += 1
    if not getattr(parsed, "complete", True) or not symbols or not rows or any(any(r.get(k) is None for k in ("index", "energy_eh", "occ")) for r in rows):
        return "insufficient"
    def channels(values):
        return {"b" if str(x).lower().startswith("b") else "a" for x in values}
    if channels(r.get("spin") for r in rows) != channels(o.spin for o in parsed.orbitals):
        return "mismatch"
    return "" if host._orbital_table_matches(rows, parsed) else "mismatch"


def _remember(host, req, error=None, site=None):
    if req.source and isValid(host) and hasattr(host, "_wave_retry_action"):
        host._wave_retry = (req, error, site)
        host._wave_retry_action.setVisible(True)


def _discard(host, doc, opening):
    if not doc or not opening:
        return
    doc["loading"] = False
    doc["_converting_gbw"] = False
    host._file_open_failed(doc, tr("已取消"))


def start(host, request, *, doc=None, opening=False, manual=False, error=None, fixed_site=None, automatic=False):
    if doc is not None and (doc.get("_wave_task") or doc.get("_loading_orbitals")
                            or not any(item is doc for item in host._docs)):
        return
    if manual or error:
        from display.wave_dialog import WaveDialog
        dlg = WaveDialog(host, request, error, fixed_site=fixed_site)
        code = dlg.exec()
        req = dlg.req
        dlg.deleteLater()
        if code != QDialog.Accepted:
            if not code:
                _remember(host, request, error, fixed_site)
            _discard(host, doc, opening)
            if code == 2:
                host.open_file(req.source)
            elif code == 3:
                host._open_orca_plot()
            elif code == 4:
                from core.wave_conversion import _copy
                def saved(_, err):
                    if isValid(host):
                        host.lbl_status.setText(wave.message("storage") if err else tr("已生成：{path}", path=req.save))
                run_in_background(_copy, (Path(req.source), Path(req.save), lambda *_: None),
                                  kwargs={"overwrite": True, "guard": req.save_target}, on_done=saved)
            return
        request = req
    if not isValid(host) or doc is not None and not any(item is doc for item in host._docs):
        return
    task = WaveTask(host, doc, opening, request, fixed_site, automatic)
    task.run()


class WaveTask(QObject):
    changed = Signal(str, int, object, object)

    def __init__(self, host, doc, opening, req, fixed_site, automatic):
        super().__init__(host)
        self.host, self.doc, self.opening, self.req = host, doc, opening, req
        self.site, self.automatic = fixed_site, automatic
        self.token = CancellationToken()
        self.epoch = doc.get("_load_token") if doc is not None else None
        self.generation = doc.get("_load_gen") if doc is not None else None
        self.started = self.sent = time.monotonic()
        self.dialog = None
        self.latest = ("inspect", 2, 0, 0)
        self.changed.connect(self.progress)
        self.timer = QTimer(self)
        self.timer.setInterval(200)
        self.timer.timeout.connect(self.tick)
        self.host.destroyed.connect(self.token.cancel)
        if doc is not None:
            doc["_wave_task"] = self
            doc["_converting_gbw"] = True
            if opening:
                doc["loading"] = True

    def alive(self):
        return (isValid(self) and isValid(self.host) and not self.token.cancelled() and
                (self.doc is None or self.doc.get("_wave_task") is self
                 and self.doc.get("_load_token") is self.epoch
                 and self.doc.get("_load_gen") == self.generation
                 and any(item is self.doc for item in self.host._docs)))

    def run(self):
        self.timer.start()
        def report(stage, pct, done, total):
            now = time.monotonic()
            if now - self.sent > .08 or not done or done == total:
                self.sent = now
                if isValid(self):
                    self.changed.emit(stage, pct, done, total)
        output = (self.doc or {}).get("path", "")
        if not str(output).lower().endswith((".out", ".log")):
            output = ""

        def checked_conversion(req, callback):
            from vendor.orcaview import iso_native as _native
            result = convert(req, callback)
            if not result.category and result.parsed is not None:
                prepare_wave(result.parsed, output)
            return result

        run_in_background(checked_conversion, (self.req, report), on_done=self.done, token=self.token,
                          ssh=bool(self.req.tool and self.req.tool.mode == "ssh"))

    def progress(self, stage, pct, done, total):
        self.latest = (stage, pct, done, total)

    def tick(self):
        if not self.alive():
            self.stop(dispose=True)
            return
        if self.doc is not None and self.host._doc_by_path(None) is not self.doc:
            if self.dialog:
                self.dialog.hide()
            return
        stage, pct, n, total = self.latest
        msg = wave.stage_text(stage)
        if total:
            msg += f"  {n/1048576:.1f} / {total/1048576:.1f} MiB"
        if self.opening:
            self.host._on_v2_progress(pct, msg, owner_doc=self.doc)
            return
        if self.automatic:
            return
        if self.dialog is None:
            self.dialog = QDialog(self.host, Qt.Tool)
            self.dialog.setWindowTitle(tr("波函数转换"))
            self.dialog.setMinimumWidth(350)
            lay = QVBoxLayout(self.dialog)
            self.label = QLabel()
            self.bar = QProgressBar()
            self.bar.setRange(0, 100)
            lay.addWidget(self.label)
            lay.addWidget(self.bar)
            text = tr("停止本地等待") if self.req.tool and self.req.tool.mode == "ssh" else tr("取消")
            lay.addWidget(button(text, self.dialog.reject))
            self.dialog.rejected.connect(self.stop)
            self.dialog.setAttribute(Qt.WA_ShowWithoutActivating)
        elapsed = int(time.monotonic() - self.started)
        self.label.setText(f"{msg}    {elapsed//60:02d}:{elapsed%60:02d}")
        from display.progress_overlay import estimated_fill
        estimate = estimated_fill(pct, elapsed) if not total else pct
        self.bar.setValue(max(self.bar.value(), int(estimate)))
        self.dialog.show()

    def release(self):
        self.timer.stop()
        if self.dialog and isValid(self.dialog):
            self.dialog.hide()
            self.dialog.deleteLater()
        if self.doc is not None and self.doc.get("_wave_task") is self:
            self.doc.pop("_wave_task")
            self.doc["_converting_gbw"] = False
            if self.opening:
                self.doc["loading"] = False
        self.deleteLater()

    def pending(self):
        if self.req.tool and self.req.tool.mode == "ssh" and self.req.cluster and not self.req.existing:
            from core.wave_remote import pending_result
            return pending_result(self.req)
        return None

    def stop(self, dispose=False):
        if self.token.cancelled() or not isValid(self):
            return
        self.token.cancel()
        self.release()
        if not dispose and isValid(self.host):
            _remember(self.host, self.req, self.pending(), self.site)
            _discard(self.host, self.doc, self.opening)

    def done(self, result, err):
        if not self.alive():
            return
        host, doc, opening = self.host, self.doc, self.opening
        req, site, auto = self.req, self.site, self.automatic
        result = result or wave.Result(category="invalid")
        self.release()
        def publish():
            if not isValid(host):
                return
            if doc is not None:
                if (not any(d is doc for d in host._docs) or doc.get("_load_token") is not self.epoch
                        or doc.get("_load_gen") != self.generation):
                    return
                if host._doc_by_path(None) is not doc:
                    doc["_wave_resume"] = publish
                    return
            if not opening:
                host._sync_v2_progress_visibility()
            if result.ok and doc is not None and not opening and req.open_result:
                result.category = association(host, doc, result.parsed)
                if result.category:
                    result.stage = "match"
            if not result.ok:
                host._hide_v2_progress()
                if auto:
                    host.lbl_status.setText(wave.message(result.category))
                elif result.category == "cancelled":
                    _discard(host, doc, opening)
                else:
                    start(host, req, doc=doc, opening=opening, error=result, fixed_site=site)
                return
            if host._wave_retry and host._wave_retry[0].source == req.source:
                host._wave_retry = None
                host._wave_retry_action.setVisible(False)
            if not req.open_result or req.fmt == "mkl":
                _discard(host, doc, opening)
                host.lbl_status.setText(tr("已生成：{path}", path=req.save or result.path))
            elif opening:
                doc.update(kind=sniff.KIND_MOLDEN, molden_path=result.path, _wave_parsed=result.parsed,
                           _continue_gbw=True)
                host._activate_doc(host._active)
            elif doc is not None:
                panel = host._v2_priority_panel
                active = host._v2_priority_dock.isVisible() and panel.current_tab_id() == "orbitals"
                previous = doc.get("orbital_panel") or panel.widget_for_tab("orbitals")
                levels = getattr(previous, "levels_widget", None)
                if levels is not None:
                    selected = levels.current_orbital_index()
                    if selected is not None and 0 <= selected < len(result.parsed.orbitals):
                        original = getattr(previous, "molden", None)
                        if original is not None and selected < len(original.orbitals):
                            spin = original.orbitals[selected].spin.lower()
                            number = sum(orb.spin.lower() == spin for orb in original.orbitals[:selected])
                            candidates = [i for i, orb in enumerate(result.parsed.orbitals) if orb.spin.lower() == spin]
                            if number < len(candidates):
                                doc["_wave_selection"] = candidates[number]
                        else:
                            doc["_wave_selection"] = selected
                host._attach_orbital_panel(doc, result.path, result.parsed, select_tab=active,
                                           auto_molden=bool(auto and req.existing and not req.remote))
                host.lbl_status.setText(tr("已载入 {name} · {count} 条轨道",
                                           name=Path(req.source).name, count=len(result.parsed.orbitals)))
            else:
                host.open_file(result.path)
                linked=host._doc_by_path(None)
                if (linked and not req.remote and not req.existing and
                        Path(linked.get("path") or "")==Path(result.path)):
                    linked["wave_source"]=req.source
                    if linked.get("canvas") is not None:
                        linked["canvas"]._surface_source_path=req.source
        publish()
