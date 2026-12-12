import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from .v2_bridge_mixin import V2BridgeMixin


class PairLifecycleTests(unittest.TestCase):
    def test_ignored_after_reload_and_close(self):
        low = dict(path="a", meta=dict(geometry=[1], thermochemistry=[1]), thermo_candidates=[{}])
        high = dict(path="b", meta=dict(geometry=[1], task="sp"))
        view = SimpleNamespace(_docs=[low, high], _active=0, _editing=False,
                               _refresh_v2_priority_panel=Mock())
        pair = dict(low_level_path="a", high_level_path="b")
        with patch("core.tasks.run_in_background") as worker:
            check = V2BridgeMixin._check_composite_thermo_pairs
            check(view)
            self.assertEqual(low["thermo_candidates"], [])
            high["meta"] = dict(high["meta"])
            worker.call_args.kwargs["on_done"]([pair], None)
            self.assertEqual(low["thermo_candidates"], [])
            check(view)
            finished = worker.call_args.kwargs["on_done"]
            finished([pair], None)
            self.assertEqual(low["thermo_candidates"], [pair])
            view._docs.pop()
            check(view)
            finished([pair], None)
            self.assertEqual(low["thermo_candidates"], [])
