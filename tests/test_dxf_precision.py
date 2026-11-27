"""Numerical joins and explicit wall-band recovery must not invent floor geometry."""
import copy
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest

import ezdxf
from shapely.geometry import LineString, Polygon

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import dxf_geometry as geo


class BoundaryPrecisionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "unit.dxf"
        self.doc = ezdxf.new()
        self.doc.units = 6
        self.msp = self.doc.modelspace()

    def line(self, a, b, role="wall"):
        if role not in self.doc.layers:
            self.doc.layers.new(role)
        return self.msp.add_line(a, b, dxfattribs={"layer": role}).dxf.handle

    def room(self, gap=0, scale=1):
        edges = [((0, 0), (8, 0), "virtual"), ((8, 0), (8, 5), "glass"),
                 ((8, 5), (0, 5), "wall"), ((0, 5), (0, gap), "wall")]
        return [self.line(tuple(v * scale for v in a), tuple(v * scale for v in b), role)
                for a, b, role in edges]

    def rules(self):
        self.doc.saveas(self.path)
        rules = geo.analyze(self.path)["review_template"]
        rules["unit"] = {"insunits": self.doc.units, "basis": "Synthetic known units."}
        for name, item in rules["layers"].items():
            item.update(role=name, confirmed=True, basis="Synthetic role.")
        return rules

    def choose(self, rules):
        discovered = geo.analyze(self.path, rules)
        self.assertEqual(len(discovered["boundary_candidates"]), 1)
        rules["boundary"] = {"candidate_id": discovered["boundary_candidates"][0]["id"],
                             "fixed_exclusions_complete": True, "basis": "Known synthetic room."}
        return geo.analyze(self.path, rules)

    def test_floating_endpoint_join_preserves_virtual_and_glass_semantics(self):
        self.room(gap=4e-14)
        rules = self.rules()
        before = hashlib.sha256(self.path.read_bytes()).hexdigest()
        result = self.choose(rules)
        self.assertAlmostEqual(result["features"]["net_area_m2"], 40, places=10)
        self.assertAlmostEqual(result["features"]["perimeter_m"], 26, places=10)
        self.assertAlmostEqual(result["features"]["enclosure_ratio"], 18 / 26, places=10)
        self.assertAlmostEqual(result["enclosure"]["open_length_m"], 8, places=10)
        self.assertTrue(result["_meta"]["numerical_noding"]["adjustments"])
        self.assertEqual(before, hashlib.sha256(self.path.read_bytes()).hexdigest())

    def test_real_gaps_remain_open_even_below_curve_tolerance(self):
        for gap in (1e-8, 1e-6, .001, .01):
            with self.subTest(gap=gap):
                self.doc = ezdxf.new()
                self.doc.units = 6
                self.msp = self.doc.modelspace()
                self.room(gap=gap)
                result = geo.analyze(self.path, self.rules())
                self.assertEqual(result["boundary_candidates"], [])
                self.assertIsNone(result["features"]["net_area_m2"])

    def test_meter_tolerance_is_applied_after_unit_conversion(self):
        self.doc.units = 4
        self.room(gap=4e-14, scale=1000)
        result = self.choose(self.rules())
        self.assertAlmostEqual(result["features"]["net_area_m2"], 40)
        self.assertEqual(result["_meta"]["numerical_noding"]["tolerance_m"], 1e-9)

    def test_unknown_units_do_not_apply_meter_tolerance(self):
        self.doc.units = 0
        self.room(gap=4e-14)
        self.doc.saveas(self.path)
        rules = geo.analyze(self.path)["review_template"]
        for name, item in rules["layers"].items():
            item.update(role=name, confirmed=True, basis="Role known, scale unknown.")
        result = geo.analyze(self.path, rules)
        self.assertFalse(result["_meta"]["numerical_noding"]["enabled"])
        self.assertEqual(result["boundary_candidates"], [])

    def test_t_junction_is_noded_without_grid_rounding_spike(self):
        self.line((0, 0), (8, 0))
        self.line((8, 0), (8, 5))
        self.line((8, 5), (0, 3))
        self.line((0, 3), (0, 0))
        self.line((4, 0), (4, 4 + 2e-14))
        result = geo.analyze(self.path, self.rules())
        areas = sorted(c["area_drawing_units_or_m2"] for c in result["boundary_candidates"])
        self.assertEqual(len(areas), 2)
        self.assertAlmostEqual(areas[0], 14)
        self.assertAlmostEqual(areas[1], 18)

    def wall_band(self, extra=False):
        self.room()
        refs = [self.line(a, b) for a, b in (
            ((-.2, 0), (0, 0)), ((0, 0), (0, 5)), ((0, 5), (-.2, 5)), ((-.2, 5), (-.2, 0)))]
        if extra:
            refs.append(self.line((-.2, 2), (-.4, 2)))
        return refs

    def test_line_wall_bands_require_explicit_grouping_not_largest_face(self):
        refs = self.wall_band()
        rules = self.rules()
        raw = geo.analyze(self.path, rules)
        self.assertEqual(sorted(c["area_drawing_units_or_m2"] for c in raw["boundary_candidates"]), [1, 40])
        self.assertIsNone(raw["features"]["net_area_m2"])
        rules["boundary_bands"] = [{"id": "left-wall", "handles": refs, "basis": "Known 0.2m wall band."}]
        result = self.choose(rules)
        self.assertEqual(result["features"]["net_area_m2"], 40)
        self.assertEqual(len(result["boundary_band_objects"]), 1)
        self.assertAlmostEqual(result["features"]["enclosure_ratio"], 18 / 26)

    def test_all_wall_closed_room_not_automatically_filled_as_wall(self):
        for a, b in (((0, 0), (8, 0)), ((8, 0), (8, 5)), ((8, 5), (0, 5)), ((0, 5), (0, 0))):
            self.line(a, b)
        result = self.choose(self.rules())
        self.assertEqual(result["features"]["net_area_m2"], 40)
        self.assertEqual(result["features"]["enclosure_ratio"], 1)

    def test_invalid_band_handles_duplicates_and_mixed_roles_rejected(self):
        refs = self.wall_band()
        rules = self.rules()
        band = {"id": "left", "handles": refs, "basis": "Known wall band."}
        variants = [[dict(band, handles=["MISSING"])], [band, dict(band, id="duplicate")]]
        for bands in variants:
            with self.subTest(bands=bands), self.assertRaises(ValueError):
                geo.analyze(self.path, dict(rules, boundary_bands=bands))
        mixed = copy.deepcopy(rules)
        mixed["boundary_bands"] = [band]
        mixed["role_overrides"] = {refs[0]: {"role": "virtual", "basis": "Contradictory group role."}}
        with self.assertRaises(ValueError):
            geo.analyze(self.path, mixed)

    def test_unconfirmed_wall_band_cannot_be_subtracted(self):
        refs = self.wall_band()
        rules = self.rules()
        rules["layers"]["wall"]["confirmed"] = False
        rules["boundary_bands"] = [{"id": "left", "handles": refs, "basis": "Unconfirmed role."}]
        with self.assertRaises(ValueError):
            geo.analyze(self.path, rules)

    def test_incomplete_or_extra_strokes_cannot_be_wall_band(self):
        refs = self.wall_band(extra=True)
        rules = self.rules()
        for bad in (refs[:3], refs):
            with self.subTest(handles=bad), self.assertRaises(ValueError):
                geo.analyze(self.path, dict(rules, boundary_bands=[
                    {"id": "left", "handles": bad, "basis": "Missing edge or stray stroke."}]))

    def test_canonical_noding_does_not_chain_beyond_tolerance(self):
        eps = geo.NUMERICAL_TOLERANCE_M
        paths = {str(i): [("wall", LineString([(i * .75 * eps, 0), (i * .75 * eps, 1)]))]
                 for i in range(5)}
        rules = {"layers": {"wall": {"role": "wall"}}}
        original = copy.deepcopy(paths)
        failures = {}
        geo.normalize_boundary_paths(paths, rules, failures, True)
        self.assertFalse(failures)
        for h in paths:
            self.assertLessEqual(original[h][0][1].hausdorff_distance(paths[h][0][1]), eps)
        self.assertGreater(paths["4"][0][1].distance(paths["0"][0][1]), eps)

    def test_furniture_vertices_do_not_attract_boundary(self):
        eps = geo.NUMERICAL_TOLERANCE_M
        wall = LineString([(0, 0), (1, 0)])
        paths = {"w": [("wall", wall)], "t": [("table", Polygon([(-eps/2, 0), (-eps/2, 1), (-1, 1)]))]}
        rules = {"layers": {"wall": {"role": "wall"}, "table": {"role": "table"}}}
        geo.normalize_boundary_paths(paths, rules, {}, True)
        self.assertTrue(wall.equals_exact(paths["w"][0][1], 0))

    def test_oblique_wall_bands_regression_has_no_perimeter_spikes(self):
        # Real drawing's numerical junction pattern, independent of local input files.
        polygons = [
            ("wall", [(-41.67519139935655,13.12476253460546),(-40.07519139935653,13.12476253460546),(-40.07519139935653,12.92476253460546),(-41.67519139935655,12.92476253460546)]),
            ("wall", [(-41.87519139935657,13.12476253460546),(-41.67519139935656,13.12476253460546),(-41.67519139935656,12.92476253460546),(-41.87519139935657,12.92476253460546)]),
            ("glass", [(-41.87519139935657,16.22476253460546),(-41.67519139935656,16.22476253460546),(-41.67519139935656,13.92476253460546),(-41.87519139935657,13.92476253460546)]),
            ("wall", [(-37.93282565644541,13.82217824762661),(-37.85914520535558,13.6461638366898),(-37.66833146965966,13.70828044678541),(-39.54201192074949,18.18429485772221),(-39.73282565644541,18.12217824762661)]),
            ("wall", [(-40.07519139935657,12.92476253460546),(-40.07519139935657,13.12476253460546),(-37.93282565644541,13.82217824762661),(-37.85914520535558,13.6461638366898)]),
            ("wall", [(-39.6553394166637,17.9370722303703),(-41.87519139935657,17.21443200965457),(-41.87519139935657,17.42476253460546),(-39.73282565644541,18.12217824762661)]),
            ("virtual", [(-41.87519139935657,13.92476253460546),(-41.67519139935656,13.92476253460546),(-41.67519139935656,13.12476253460546),(-41.87519139935657,13.12476253460546)]),
        ]
        for role, vertices in polygons:
            if role not in self.doc.layers:
                self.doc.layers.new(role)
            self.msp.add_polyline2d(vertices, close=True, dxfattribs={"layer": role})
        vertices = [(-41.87519139935657,17.21443200965457),(-41.67519139935656,17.27953907322005),
                    (-41.67519139935656,16.22476253460546),(-41.87519139935657,16.22476253460546)]
        refs = [self.line(a,b) for a,b in zip(vertices, vertices[1:]+vertices[:1])]
        rules = self.rules()
        rules["boundary_bands"] = [{"id": "wall-band", "handles": refs, "basis": "Verified four-line band."}]
        result = self.choose(rules)
        self.assertAlmostEqual(result["features"]["net_area_m2"], 13.054322604501426, places=9)
        self.assertAlmostEqual(result["features"]["perimeter_m"], 14.592858776884524, places=9)
        self.assertAlmostEqual(result["enclosure"]["open_length_m"], .8, places=9)
        self.assertAlmostEqual(result["features"]["enclosure_ratio"], 1-.8/14.592858776884524, places=9)
        self.assertEqual(result["enclosure"]["unknown_boundary"]["coordinates"], ())


if __name__ == "__main__":
    unittest.main()
