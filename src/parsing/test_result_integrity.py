"""Data provenance, file size parity and composite candidate regressions."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import parsing
from . import shards, orca_out
from .composite import _geometry_distance_rmsd


class ResultIntegrityTests(unittest.TestCase):
    def test_final_bonds_and_timings(self):
        src = Path(__file__).resolve().parents[2] / "tests/data/orca6/h2o_opt_freq_b3lyp.out"
        small = orca_out.parse_orca_out(src)
        self.assertEqual([p["order"] for p in small["bond_orders"]], [0.8082, 0.8082])
        with tempfile.TemporaryDirectory() as td:
            big = Path(td) / src.name
            raw = src.read_bytes()
            pos = raw.index(b"Mayer bond orders")
            big.write_bytes(raw[:pos] + b"header padding\n" * 360000 + raw[pos:])
            large = orca_out.parse_orca_out(big)
            for key in ("bond_orders", "bond_orders_by_type", "detailed_timings", "final_energy"):
                self.assertEqual(small[key], large[key], key)

    def test_changed_while_writing_never_validates(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "a.xyz"
            src.write_text("1\natom\nH 0 0 0\n")
            delayed = []
            with patch.object(parsing._CACHE_WRITER, "submit", side_effect=delayed.append):
                parsing.parse_file(src, output_dir=td, async_write=True)
            src.write_text("1\nnew atom\nO 0 0 1\n")
            delayed.pop()()
            self.assertIsNone(shards.read_cached_sharded_json(src, output_dir=td))

    def test_md_has_only_one_frame_store(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "md.out"
            src.write_text("base")
            doc = dict(schema_version=2, source_file=src.name, frames=list(range(6)), md_steps=[1], is_md=True)
            self.assertEqual(set(shards.write_sharded_json(doc, src, output_dir=td)), {"md"})
            cached = shards.read_cached_sharded_json(src, output_dir=td, summary_only=True)
            self.assertEqual(cached["frames"], [5])
            self.assertEqual(parsing.load_shard(cached, "md")["frames"], doc["frames"])
            self.assertEqual(shards.read_cached_sharded_json(src, output_dir=td)["frames"], doc["frames"])
            with patch.object(shards, "_read_part", side_effect=ValueError("mixed")):
                self.assertIsNone(shards.read_cached_sharded_json(src, output_dir=td))

    def test_reordered_rotated_and_distinct_structures(self):
        abc = [dict(symbol=s, x=x, y=0, z=0) for s, x in zip("HCN", [0, 1.1, 2.3])]
        other = [dict(a, symbol=s) for a, s in zip(abc, "HNC")]
        self.assertGreater(_geometry_distance_rmsd(abc, other), .35)
        rotated = [dict(a, x=2, y=a["x"] + 3) for a in reversed(abc)]
        self.assertAlmostEqual(_geometry_distance_rmsd(abc, rotated), 0)
