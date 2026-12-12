"""Deterministic completion order without a Qt window or a physical disk cache."""
import unittest
from unittest.mock import Mock, patch

import numpy as np

from . import render_queue as rq


class RenderQueueTests(unittest.TestCase):
    def setUp(self):
        q = self.q = rq.OrbitalRenderQueue()
        q._closed = False
        q._current = 0
        q._iso = .02
        q._eval_seq = 0
        q._iso_timer = Mock()
        q._present_surfaces = Mock()
        q._mark_orbital_cached = Mock()
        q.grid = Mock(size=50)
        q.evaluator = Mock()
        q.molden = Mock()
        q._prog_bridge = Mock()
        q._disk_cache = Mock()
        q._disk_cache.get_surfaces.return_value = None
        q._disk_cache.get.return_value = np.zeros(50)
        q.lbl_status = Mock()
        self.ram = {}
        q._get_ram_cache = lambda idx, **kw: self.ram.get(idx)
        q._put_ram_cache = self.ram.__setitem__
        self.surfaces = {}
        q._get_surf_cache = lambda idx, iso: self.surfaces.get((idx, iso))
        q._put_surf_cache = lambda idx, iso, data: self.surfaces.update({(idx, iso): data})
        self.tasks = []
        worker = patch.object(rq, "run_in_background", side_effect=lambda fn, on_done: self.tasks.append((fn, on_done)))
        worker.start()
        self.addCleanup(worker.stop)

    def test_surface_cache_caps_bytes_and_keeps_recent_mesh(self):
        from collections import OrderedDict
        from threading import Lock
        from types import SimpleNamespace
        q = rq.OrbitalRenderQueue()
        q._cache_lock = Lock()
        q._surf_cache = OrderedDict()
        q._surface_limit = 60
        for idx in range(3):
            q._put_surf_cache(idx, .02, [SimpleNamespace(vertices=np.zeros(3))])
        self.assertIsNone(q._get_surf_cache(0, .02))
        self.assertIsNotNone(q._get_surf_cache(1, .02))
        self.assertIsNotNone(q._get_surf_cache(2, .02))

    def test_late_result_after_cache_hit(self):
        q = self.q
        q._show_orbital(0)
        q._disk_cache.get_surfaces.assert_not_called()
        _, done = self.tasks.pop()
        q._current = 1
        self.surfaces[1, .02] = [Mock(is_empty=True)]
        q._show_orbital(1)
        done((np.zeros(50), ["obsolete"]), None)
        self.assertEqual(q._displayed_idx, 1)
        self.assertIsNone(q._values)
        q._present_surfaces.assert_called_once_with(self.surfaces[1, .02], False)

    def test_latest_only_and_grid_change(self):
        q = self.q
        q._show_orbital(0)
        for i in range(100):
            q._iso = (i + 1) / 1000
            q._refresh_surface(interactive=True)
        q.grid = Mock(size=40)
        q._refresh_surface()
        self.assertEqual(len(self.tasks), 1)
        self.tasks.pop()[1]((np.zeros(50), ["obsolete"]), None)
        self.assertEqual(len(self.tasks), 1)
        self.assertEqual(self.ram, {})
        q._present_surfaces.assert_not_called()
        self.tasks.pop()[1]((np.ones(40), ["final"]), None)
        q._present_surfaces.assert_called_once_with(["final"], False)

    def test_ongoing_drag_presents_completed_frame_until_release(self):
        q = self.q
        q._refresh_surface(interactive=True)
        q._iso = .03
        q._refresh_surface(interactive=True)
        self.tasks.pop()[1]((np.zeros(50), ["first"]), None)
        q._present_surfaces.assert_called_once_with(["first"], True)
        q._refresh_surface(interactive=False)
        self.tasks.pop()[1]((np.zeros(50), ["stale"]), None)
        self.assertEqual(q._present_surfaces.call_count, 1)
        self.tasks.pop()[1]((np.zeros(50), ["final"]), None)
        q._present_surfaces.assert_called_with(["final"], False)

    def test_close_discards_pending(self):
        q = self.q
        q._show_orbital(0)
        q._refresh_surface()
        q._closed = True
        q._invalidate_render()
        self.tasks.pop()[1](None, RuntimeError("late failure"))
        q._present_surfaces.assert_not_called()
        self.assertFalse(self.tasks)
