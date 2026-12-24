"""Agreement of streamed data, controls and plots. All inputs are local fixtures."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from .parser import parse_snapshot, _IncrementalCoreParser
from .charts import ProfileLinePlot, OptMetricPlot, ScfSinglePlot
from .ui import JobRunnerWindow, _fmt_mb
from .units import KCAL, EV, SYMBOL, ENERGY, fmt


DATA = Path(__file__).resolve().parents[3] / "tests/data"
OPT = DATA / "orca6/h2o_opt_freq_b3lyp.out"
UV = DATA / "orca611/h2_nevpt2.out"
MD = DATA / "orca611/water_md.out"
LEGACY = DATA / "orca_5.0.4_sp.out"


class PhysicalRecords(unittest.TestCase):
    def test_final_point_has_no_optimization_criteria(self):
        snap = parse_snapshot(OPT.read_text())
        self.assertEqual(len(snap["opt_cycles"]),4)
        self.assertEqual(len(snap["opt_points"]),5)
        cycle = snap["opt_cycles"][-1]
        self.assertAlmostEqual(cycle["energy"],-76.370560903613,places=11)
        self.assertAlmostEqual(cycle["delta_e_eh"],1.709464e-6,places=10)
        self.assertAlmostEqual(cycle["criteria"]["energy_change"]["value"],1.7095e-6,places=11)
        self.assertIsNone(snap["opt_points"][-1]["cycle"])
        self.assertAlmostEqual(snap["opt_points"][-1]["energy"],-76.370565030367,places=11)
        self.assertIsNone(snap["scf_blocks"][-1]["opt_cycle"])
        self.assertEqual(snap["opt_points"][-1]["phase"],"final")

    def test_restarted_job_and_partial_next_header(self):
        inc = _IncrementalCoreParser()
        inc.feed("Program Version 6.0\nGEOMETRY OPTIMIZATION CYCLE 1\nFINAL SINGLE POINT ENERGY -75\n"
                 "Geometry convergence\nRMS step 1e-4 1e-3 YES\nTHE OPTIMIZATION HAS CONVERGED\n"
                 "FINAL SINGLE POINT ENERGY -76\n")
        snap = inc.snapshot()
        inc.feed("Program Version 6.1\nFINAL SINGLE POINT ENE")
        inc.feed("RGY -90\n")
        after = inc.snapshot()
        self.assertEqual(after["energies"],[-90.])
        self.assertFalse(after["opt_cycles"])
        self.assertEqual(after["job"],2)
        self.assertEqual(snap["opt_cycles"][0]["energy"],-75.)

    def test_absorption_tables_and_previous_layout(self):
        s = parse_snapshot(UV.read_text())
        tables = s["absorption_tables"]
        self.assertEqual(len(tables),2)
        self.assertEqual([(t["rows"][0]["energy_ev"],t["rows"][0]["wavelength_nm"],
                           t["rows"][0]["fosc"]) for t in tables],
                         [(12.898105,96.1,.489095694),(13.191399,94.,.500217396)])
        self.assertEqual(s["tddft"],tables[1]["rows"])
        self.assertFalse(s["tddft"][0]["inconsistent"])
        legacy = parse_snapshot(LEGACY.read_text())["tddft"]
        self.assertEqual(len(legacy),5)
        self.assertTrue(all(r["fosc"] is not None for r in legacy))
        self.assertAlmostEqual(legacy[0]["fosc"],.440043847)
        self.assertEqual(legacy[1]["fosc"],0.)

    def test_pending_second_table_never_overwrites_first(self):
        inc = _IncrementalCoreParser()
        head = "ABSORPTION SPECTRUM VIA TRANSITION ELECTRIC DIPOLE MOMENTS\n"
        inc.feed(head+"0-1A -> 1-1A 3.0996 25000 400.0 0.2\n\n"+head)
        inc.feed("3-3A -> 1-3A 1.2 10000 1010 0.000\n")
        self.assertEqual(inc.snapshot()["tddft"][0]["fosc"],.2)
        inc.feed("\n")
        selected = inc.snapshot()["tddft"][0]
        self.assertEqual(selected["fosc"],0.)
        self.assertEqual((selected["initial"],selected["final_spin"]),(3,"3A"))
        self.assertTrue(selected["inconsistent"])

    def test_md_actual_table_missing_field_and_units(self):
        rows = parse_snapshot(MD.read_text())["md_data"]["steps"]
        self.assertEqual([row["time_fs"] for row in rows],[0.,.5,1.,1.5,2.,2.5])
        self.assertEqual(rows[0]["temp_k"],280.)
        self.assertEqual(rows[-1]["e_tot"],-74.959411)
        point = parse_snapshot("MD STEP 8\nTEMPERATURE: 298 K\nKINETIC ENERGY: 1.23 eV\n"
                               "POTENTIAL ENERGY: 42 ewhat\nTOTAL ENERGY: -123.4\n")["md_data"]["steps"][0]
        self.assertIsNone(point["time_fs"])
        self.assertAlmostEqual(point["e_kin"],1.23/EV)
        self.assertIsNone(point["e_pot"])
        self.assertIsNone(point["e_tot"])
        self.assertEqual(point["raw"]["e_pot"],(42.,"ewhat"))

    def test_md_block_times_and_restart(self):
        for dt in (.5,1.):
            text = f"Timestep {dt}_fs\nInitial time: 0.2 ps\nMD STEP 100\nTOTAL ENERGY: -627.5094740631 kcal/mol\n"
            point = parse_snapshot(text)["md_data"]["steps"][0]
            self.assertEqual(point["time_fs"],200+100*dt)
            self.assertAlmostEqual(point["e_tot"],-1.)
            text += "MD RESTART\nMD STEP 100\nTIME: 2.7 ps\nKINETIC ENERGY: 1.3 kJ/mol\n"
            rows = parse_snapshot(text)["md_data"]["steps"]
            self.assertEqual(len(rows),1)
            self.assertEqual(rows[0]["time_fs"],2700.)
            self.assertAlmostEqual(rows[0]["e_kin"],1.3/(KCAL*4.184))

    def test_whole_file_and_incremental_agree(self):
        for path in (OPT,UV,MD,LEGACY):
            content = path.read_text().replace("\n","\r\n")
            parser = _IncrementalCoreParser()
            for i in range(0,len(content),97):
                parser.feed(content[i:i+97])
            a = parser.snapshot(flush_tail=True)
            b = parse_snapshot(content)
            for field in ("md_data","opt_cycles","energy_points","tddft","absorption_tables"):
                self.assertEqual(a[field],b[field],(path,field))


class PlotQuantities(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def window(self,file=OPT):
        out = self.folder/file.name
        out.write_bytes(file.read_bytes())
        widget = JobRunnerWindow(out,auto_start=False)
        widget._timer.stop()
        self.addCleanup(widget.close)
        from PySide6.QtTest import QTest
        import time
        deadline = time.monotonic()+15
        while not widget._last_snap and time.monotonic()<deadline:
            QTest.qWait(20)
        self.assertTrue(widget._last_snap)
        return widget

    def test_profile_does_not_change_quantity(self):
        plot = ProfileLinePlot()
        plot.set_profile([dict(x=1,step=1,raw_eh=-100),dict(x=2,step=2,raw_eh=-99.99)])
        plot.set_selected_x(2)
        for key, factor in ENERGY.items():
            plot.set_unit(key)
            pt,y = plot.value_at_step(2)
            self.assertAlmostEqual(y,.01*factor,places=9)
            self.assertIn(SYMBOL[key],plot.hover_text(pt,y))
            self.assertIn(SYMBOL[key],plot._selected_callout()[2])
            self.assertEqual(pt["raw_eh"],-99.99)

    def test_optimization_six_axes_and_readouts(self):
        w = self.window()
        w._opt_scale["linear"].click()
        self.assertTrue(all(p._y_mode=="linear" for p in [w.energy_plot,*w._opt_plots.values()]))
        w.select_opt_step(4)
        for u in ("eh","ev","kj","kcal"):
            w._opt_unit.setCurrentIndex(w._opt_unit.findData(u))
            val,tol,ok = w._opt_plots["energy_change"].value_at_step(4)
            self.assertAlmostEqual(val,1.7095e-6*ENERGY[u])
            self.assertAlmostEqual(tol,5.e-6*ENERGY[u])
            self.assertTrue(ok)
            self.assertIn(SYMBOL[u],w._opt_cards["energy_change"].lbl_val.text())
        w._opt_scale["lg"].click()
        self.assertTrue(all(p._y_mode=="log_sci" for p in [w.energy_plot,*w._opt_plots.values()]))
        w._opt_ref.setCurrentIndex(w._opt_ref.findData("absolute"))
        self.assertEqual(w.energy_plot._y_mode,"linear")
        self.assertEqual(w.energy_plot._unit,"kcal")
        w.select_opt_step(5)
        self.assertIn(5,w._available_opt_steps())
        self.assertTrue(all(c.lbl_val.text()=="—" for c in w._opt_cards.values()))
        self.assertNotIn("-0.00 ",w._card_energy.lbl_sub.text())

    def test_invalid_threshold_and_signed_values(self):
        p = OptMetricPlot("energy_change","ΔE")
        c = [dict(cycle=1,criteria={"energy_change":dict(value=-1e-7,tol=0,converged=False)})]
        p.update_cycles(c)
        self.assertIsNone(p.value_at_step(1)[-1])
        self.assertFalse(p._series)
        p.configure("eh",True,False,True)
        p.update_cycles(c)
        self.assertEqual(p._y_mode,"linear")
        self.assertEqual(p._series[0].ys,[-1e-7])
        self.assertNotEqual(fmt(-1.e-7,2),"-0.00")

    def test_table_selection_is_stable_across_axis_changes(self):
        w = self.window(UV)
        w._td_tables.setCurrentIndex(0)
        w._td_select(0)
        w._tddft_unit = "ev"
        w._update_tddft(w._last_snap)
        self.assertEqual(w._td_selected,0)
        self.assertAlmostEqual(w._tddft_uv_plot._sticks[0]["x"],12.898105)
        self.assertAlmostEqual(float(w._tddft_table.item(0,3).text()),.489095694)

    def test_scf_gaps_and_reference(self):
        plot = ScfSinglePlot("residual")
        rows = [dict(iter=i+1,algo=a,diis_err=v,max_grad=g,energy=-5.)
                for i,(a,v,g) in enumerate([("DIIS",.2,None),("SOSCF",None,.1),("DIIS",.04,None)])]
        plot.update_scf(rows,dict(tol_diis=1.e-6,tol_grad=1.e-7))
        self.assertEqual(len(plot._series),3)
        self.assertTrue(all(len(item.xs)==1 for item in plot._series))

    def test_cpu_machine_fraction_and_binary_sizes(self):
        w = self.window()
        w._update_resources({},dict(cpu_count=16,orca_cpu_pct=800.,orca_cpu_machine_pct=50.,
                                host_cpu_pct=60.,orca_private_mb=1024.,orca_alive=True,processes=[
                                dict(cpu_pct=800.,pid=1,name="orca",private_mb=1024.)]))
        self.assertIn("50.0%",w._card_cpu.lbl_val.text())
        self.assertEqual(w._cpu_plot._s2[-1],50.)
        self.assertEqual(w._proc_table.item(0,3).text(),"50.0%")
        self.assertEqual(_fmt_mb(1.),"1.0 MiB")
        self.assertEqual(_fmt_mb(1024.),"1.00 GiB")

    def test_imperfect_scan_and_neb_do_not_mix_x_conventions(self):
        w = self.window()
        snap = {"scan_data":dict(mode="relaxed",coord_label="Dihedral (0,1,2,3)",steps=[
            dict(step=1,coord_val=-12.,energy=-100.),dict(step=2,coord_val=10.,energy=-99.99)])}
        w._last_snap = snap
        w._update_scan(snap)
        w.select_scan_step(2)
        self.assertEqual(w._scan_pes_plot._xs,[1.,2.])
        self.assertIn("°",w._scan_table.horizontalHeaderItem(1).text())
        self.assertIn("-12",w._scan_table.item(0,1).text())
        for u in ("eh","ev","kj","kcal"):
            w._scan_units.setCurrentIndex(w._scan_units.findData(u))
            self.assertEqual(w._selected_scan_step,2)
            self.assertAlmostEqual(float(w._scan_table.item(1,3).text()),.01*ENERGY[u],places=4)
            self.assertIn(SYMBOL[u],w._card_scan_pes.lbl_sub.text())
            self.assertIn(SYMBOL[u],w._scan_table.horizontalHeaderItem(3).text())
        snap = {"neb_data":dict(images=[dict(image=0,dist=0.,energy=-90.),
                                        dict(image=1,dist=None,energy=-89.99),
                                        dict(image=2,dist=3.5,energy=-90.05)])}
        w._last_snap = snap
        w._update_neb(snap)
        self.assertEqual(w._neb_mep_plot._xs,[0.,1.,2.])
        w._neb_units.setCurrentIndex(w._neb_units.findData("eh"))
        self.assertAlmostEqual(float(w._neb_table.item(2,2).text()),-.05)
        self.assertIn("Eh/Bohr",w._neb_table.horizontalHeaderItem(4).text())

    def test_irc_profile_and_md_step_axis(self):
        w = self.window()
        snap = {"irc_data":{"path":[dict(idx=1,energy=-100.),dict(idx=2,energy=-99.99)]}}
        w._last_snap = snap
        w._update_irc(snap)
        w.select_irc_step(2)
        w._irc_units.setCurrentIndex(w._irc_units.findData("eh"))
        self.assertEqual(w._selected_irc_step,2)
        self.assertIn("0.010000 Eh",w._card_irc_e.lbl_sub.text())
        self.assertAlmostEqual(float(w._irc_table.item(1,3).text()),.01,places=7)
        nd = parse_snapshot("MD STEP 8\nKINETIC ENERGY: 3.0 eV\n"
                            "MD STEP 9\nKINETIC ENERGY: 4.0 eV\n")
        w._last_snap = nd
        w._update_md(nd)
        w._md_units.setCurrentIndex(w._md_units.findData("ev"))
        self.assertEqual(w._md_ekin_plot._xs,[8.,9.])
        self.assertNotIn("fs",w._card_md_ekin.lbl_unit.text())
        self.assertAlmostEqual(w._md_ekin_plot.value_at_step(9)[1],1.)
        self.assertIn("eV",w._card_md_ekin.lbl_val.text())

    def test_synthetic_remote_resource_samples_do_not_reuse_local_cpu(self):
        w = self.window()
        with patch.object(w,"remote",True):
            w._update_resources({},dict(orca_cpu_machine_pct=99.,orca_alive=True))
            self.assertNotIn("99", w._card_cpu.lbl_val.text())

    def test_missing_threshold_does_not_inherit_previous(self):
        snap = parse_snapshot("GEOMETRY OPTIMIZATION CYCLE 1\nFINAL SINGLE POINT ENERGY -1\n"
            "Geometry convergence\nEnergy change 0.012 0.000005 NO\n"
            "GEOMETRY OPTIMIZATION CYCLE 2\nFINAL SINGLE POINT ENERGY -1.02\n"
            "Geometry convergence\nRMS step 0.001 0.001 YES\n")
        self.assertNotIn("energy_change",snap["opt_cycles"][1]["criteria"])
