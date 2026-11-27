"""Unknown heights must not become negative physical quantities or defaults."""

import importlib.util
from pathlib import Path
import sys
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/dxf_parser.py"
SPEC = importlib.util.spec_from_file_location("dxf_parser_height_test", SCRIPT)
parser = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = parser
SPEC.loader.exec_module(parser)


class HeightMergeTests(unittest.TestCase):
    def metrics(self, **changes):
        values = dict(length_m=9.7, width_m=4.7, net_area_m2=40.92,
                      perimeter_m=28.8, enclosure_ratio=0.84)
        values.update(changes)
        return parser.DxfMetrics(**values)

    def record(self, height):
        return {"空间绝对尺度": {"ceiling_height_m": height, "volume_m3": 999},
                "空间比例": {"height_width_ratio": 999}}

    def assert_unknown(self, record):
        self.assertEqual(record["空间绝对尺度"]["ceiling_height_m"], -1)
        self.assertEqual(record["空间绝对尺度"]["volume_m3"], -1)
        self.assertEqual(record["空间比例"]["height_width_ratio"], -1)

    def test_unknown_height(self):
        result = parser.merge_into_llm(self.record(-1), self.metrics())
        self.assert_unknown(result)
        self.assertEqual(result["空间比例"]["length_width_ratio"], 2.06)
        self.assertTrue(result["_meta"]["dxf_fused"])

    def test_valid_height_preserves_existing_calculation(self):
        result = parser.merge_into_llm(self.record(3.0), self.metrics())
        self.assertEqual(result["空间绝对尺度"]["ceiling_height_m"], 3.0)
        self.assertEqual(result["空间绝对尺度"]["volume_m3"], 122.76)
        self.assertEqual(result["空间比例"]["height_width_ratio"], 0.64)

    def test_missing_height_never_uses_default(self):
        for apply_height in (True, False):
            with self.subTest(apply_height=apply_height):
                self.assert_unknown(parser.merge_into_llm({}, self.metrics(), apply_height=apply_height))

    def test_invalid_height_values(self):
        for height in (None, 0, -2, True, "3.0", float("nan"), float("inf")):
            with self.subTest(height=height):
                self.assert_unknown(parser.merge_into_llm(self.record(height), self.metrics()))

    def test_no_height_flag_preserves_valid_height(self):
        result = parser.merge_into_llm(self.record(3), self.metrics(), apply_height=False)
        self.assertEqual(result["空间绝对尺度"]["ceiling_height_m"], 3)
        self.assertEqual(result["空间绝对尺度"]["volume_m3"], 122.76)

    def test_missing_geometry_invalidates_stale_derivatives(self):
        result = parser.merge_into_llm(self.record(3), self.metrics(width_m=0, net_area_m2=0))
        self.assertEqual(result["空间绝对尺度"]["volume_m3"], -1)
        self.assertEqual(result["空间比例"]["height_width_ratio"], -1)
        self.assertEqual(result["空间比例"]["length_width_ratio"], -1)


if __name__ == "__main__":
    unittest.main()
