"""Trajectory playback and frame navigation."""
from __future__ import annotations

import numpy as np
from core.i18n import tr
from PySide6.QtCore import QTimer


class PlaybackMixin:
    def _set_frames(self, frames: list[dict]) -> None:
        self._frames = frames or []
        self._frame_idx = 0
        if getattr(self, "frame_dot_strip", None) is not None:
            self.frame_dot_strip.configure(len(self._frames), 0, labels=self._frame_labels())
        if len(self._frames) > 1:
            self.frame_bar.show()
            self._update_frame_label()
        else:
            self.frame_bar.hide()

    def _frame_labels(self) -> list[str]:
        return [f"E={frame['energy']:.6f} Eh" if frame.get("energy") is not None else ""
                for frame in self._frames]

    def _on_frame_playback_changed(self, playing: bool) -> None:
        if self.canvas is not None:
            if playing:
                self._stop_vibration()
            self.canvas.set_animation_mode(playing)

    def _goto_frame(self, idx: int, *, playback: bool = False) -> None:
        if not self._frames or self.canvas is None or self._editing:
            return
        if not playback:
            self.frame_dot_strip.pause()
            self._stop_vibration()
        idx = max(0, min(len(self._frames) - 1, int(idx)))
        if idx != self._frame_idx:
            dialog=getattr(self,"_appearance_dlg",None)
            if getattr(dialog,"session",None) is not None:
                dialog.close()
            previous=self._frame_idx
            self._frame_idx = idx
            frame = self._frames[idx]
            symbols = [a["symbol"] for a in frame["atoms"]]
            coords = np.array([[a["x"], a["y"], a["z"]] for a in frame["atoms"]])
            if getattr(self.canvas,"display_state",None) is not None or getattr(self.canvas,"_display_tracking",False):
                from .style_tracking import prepare_frame
                self.canvas._display_remapped=prepare_frame(self,previous,idx,coords)
            self._sync_frame_orbitals(symbols, coords)
            if frame.get("record"):
                self._show_record(frame,symbols,coords,playback,previous)
            else:
                self.canvas.set_trajectory_frame(symbols, coords, self._quality, refit=not playback)
                meta=getattr(self,"_meta",None) or {}
                if meta.get("property_source") and idx!=meta.get("selected_frame",len(self._frames)-1):
                    if getattr(self,"_last_charge_color_args",None):
                        self._clear_charge_overlay()
            if getattr(self, "_overview_widget", None) is not None or "overview" in self._structure_panels:
                self._overview_timer.start()
        self._update_frame_label()

    def _show_record(self, frame, symbols, coords, playback, previous):
        from collections import Counter
        from core.elements import lookup
        from core.elements import hill_formula

        doc=self._doc_by_path(None)
        data=self._meta
        atoms=frame["atoms"]
        for key in ("source_ids","residues","formal_charges","charge","multiplicity","multiplicity_inferred"):
            data.pop(key,None)
        data.update(geometry=atoms, n_atoms=len(symbols), bonds=frame.get("bonds",[]))
        if "charge" in frame:
            q=frame["charge"]
            data["charge"]=q
            data["formal_charges"]=[a.get("formal_charge",0) for a in atoms]
            data["multiplicity"]=frame.get("multiplicity") or 1+int(sum(lookup(s)["z"] for s in symbols)-q)%2
            data["multiplicity_inferred"]="multiplicity" not in frame
        if all("atom_id" in a for a in atoms):
            data["source_ids"]=[a["atom_id"] for a in atoms]
            data["residues"]=[dict(a) for a in atoms]
        if doc is not None:
            records=doc.setdefault("_record_settings",{})
            if previous>=0 and "job_submit_state" in doc:
                records[previous]=doc.pop("job_submit_state")
            if self._frame_idx in records:
                doc["job_submit_state"]=records[self._frame_idx]
            doc["meta"]=data
            doc["frame_idx"]=self._frame_idx
        self.canvas.explicit_graph=bool(frame.get("explicit_graph"))
        self.canvas.load_structure(symbols,coords,self._quality,preserve_view=True,
                                   bond_overrides=data["bonds"],refit=not playback)
        self._set_header(hill_formula(Counter(symbols)),data.get("charge"),data.get("multiplicity"),n_atoms=len(symbols))
        self.panel.set_elements(symbols)
        self._refresh_v2_priority_panel(data)

    def _sync_frame_orbitals(self, symbols, coords):
        doc = self._doc_by_path(None) or {}
        panel = doc.get("orbital_panel")
        parsed = getattr(panel, "molden", None)
        if parsed is None:
            return
        cv = self.canvas
        if not self._orbital_geometry_matches(symbols, coords, parsed):
            if cv.has_orbitals:
                doc["_frame_orbitals"] = (cv._last_orbital_surfaces, None, None, None)
                cv.clear_orbital_surfaces()
                self.lbl_status.setText(tr("当前结构与轨道不匹配，已暂时隐藏等值面。"))
        elif "_frame_orbitals" in doc and panel._orbitals_shown:
            surfs, pos, neg, opacity = doc.pop("_frame_orbitals")
            cv.set_orbital_surfaces(surfs, pos_color=pos, neg_color=neg, opacity=opacity)
            self.lbl_status.setText(tr("已恢复匹配的轨道等值面。"))

    def _update_frame_label(self):
        opt = getattr(self, "_opt_win", None)
        doc = self._doc_by_path(None) or {}
        md = doc.get("md_widget")
        if md is not None:
            from shiboken6 import isValid

            if isValid(md):
                md.highlight(self._frame_idx)
        if opt is not None and doc.get("opt_widget") is opt:
            if doc.get("curve_frames"):
                opt.highlight(self._frame_idx)
            elif not opt.is_path:
                opt.highlight(doc.get("frame_to_step", {}).get(self._frame_idx, -1))
        if self._frames:
            if getattr(self, "frame_dot_strip", None) is not None:
                self.frame_dot_strip.set_current(self._frame_idx)
            else:
                self.lbl_frame.setText(tr("帧 {i} / {n}", i=self._frame_idx + 1, n=len(self._frames)))
        if getattr(self, "vib_panel", None) is not None:
            self.vib_panel.set_motion_available(
                not self._frames or self._frame_idx == len(self._frames) - 1)

    # ---------------------------------------------------------------- 结构 morph

    def _animation_canvas_visible(self) -> bool:
        return (self.canvas is not None and not self.isMinimized()
                and self.canvas.native.isVisible())

    def _play_morph(self):
        """首帧→末帧平滑插值动画（结构 morph，任务书 4.9）。"""
        if len(self._frames) < 2:
            return
        self.frame_dot_strip.pause()
        self._stop_vibration()
        src = np.array([[a["x"], a["y"], a["z"]] for a in self._frames[0]["atoms"]],
                       dtype=np.float64)
        dst = np.array([[a["x"], a["y"], a["z"]] for a in self._frames[-1]["atoms"]],
                       dtype=np.float64)
        if src.shape != dst.shape:
            self.lbl_status.setText(tr("首末帧原子数不一致，无法插值。"))
            return
        self._cancel_morph()
        self._morph_src, self._morph_dst = src, dst
        self._morph_delta = dst - src
        self.canvas.set_animation_mode(True)
        self._morph_n = 60
        self._morph_i = 0
        self._morph_timer = QTimer(self)
        self._morph_timer.setInterval(30)
        self._morph_timer.timeout.connect(self._morph_tick)
        self._morph_timer.start()
        self.lbl_status.setText(tr("正在播放首末帧插值动画…"))

    def _morph_tick(self):
        if not self._animation_canvas_visible():
            return
        self._morph_i += 1
        if self._morph_i >= self._morph_n:
            self._stop_morph()
            return
        t = self._morph_i / self._morph_n
        self.canvas.set_coords(self._morph_src + self._morph_delta * t,
                               motion=(self._morph_src, self._morph_delta, t))
        self.lbl_frame.setText(f"morph {self._morph_i}/{self._morph_n}")

    def _cancel_morph(self):
        if getattr(self, "_morph_timer", None) is not None:
            self._morph_timer.stop()
            self._morph_timer.deleteLater()
            self._morph_timer = None
            if self.canvas is not None:
                self.canvas.set_animation_mode(False)
            self._morph_src = self._morph_dst = self._morph_delta = None

    def _stop_morph(self):
        dst = getattr(self, "_morph_dst", None)
        self._cancel_morph()
        # 停在末帧并同步帧导航
        if dst is not None and self.canvas is not None:
            self.canvas.set_coords(dst)
        self._frame_idx = len(self._frames) - 1
        self._update_frame_label()
        self.lbl_status.setText(tr("插值播放已到末帧。"))
