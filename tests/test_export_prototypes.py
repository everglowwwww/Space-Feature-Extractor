"""Contract tests: input consistency, provenance, geometry and conservative output status."""
import csv
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/export_prototypes.py"
SPEC = importlib.util.spec_from_file_location("export_prototypes", SCRIPT)
bridge = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bridge)


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cluster = self.root / "output/cluster/shell"
        self.cluster.mkdir(parents=True)
        self.values = [dict(zip(bridge.FIELDS, v)) for v in
                       [(100, 3, 2, .4, .8), (120, 3.2, 2.2, .45, .9),
                        (30, 2.8, 3, .7, .7)]]
        self.labels = ["项目 有空格 单元-01", "项目 有空格 单元-02", "项目 有空格 单元-03"]
        for i, values in enumerate(self.values):
            path = self.root / f"output/项目 有空格/单元-{i+1:02d}/features.json"
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps({"case_name": self.labels[i], **values}), encoding="utf-8")
        self.assignments = [[self.labels[i], int(i == 2), *v.values()]
                            for i, v in enumerate(self.values)]
        self.prototypes = [[0, 110, 3.1, 2.1, .425, .85], [1, 30, 2.8, 3, .7, .7]]
        self.save()

    def csv(self, name, headers, rows):
        with (self.cluster / name).open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(headers)
            writer.writerows(rows)

    def save(self, english=False):
        fields = list(bridge.FIELDS) if english else list(bridge.FIELDS.values())
        self.csv("cluster_assignments.csv", ["case_name", "cluster_id", *fields] if english
                 else ["单元", "簇", *fields], self.assignments)
        self.csv("prototypes.csv", ["cluster_id" if english else "原型", *fields], self.prototypes)
        (self.cluster / "cluster_summary.json").write_text(json.dumps(
            {"mode": "shell", "k": 2, "n_samples": 3, "silhouette": .4}), encoding="utf-8")

    def build(self, selected=None):
        return bridge.build_packages(self.cluster, self.root / "output", self.root, selected)

    def test_draft_geometry_statistics_and_traceability(self):
        packages = self.build()
        first = packages[0]
        g = first["geometry"]
        self.assertAlmostEqual(g["length_m"] * g["width_m"], 110)
        self.assertAlmostEqual(g["length_m"] / g["width_m"], 2.1)
        self.assertAlmostEqual(1 - g["open_boundary_total_length_m"] /
                               (2*(g["length_m"]+g["width_m"])), .85)
        self.assertEqual(g["outline_xy_m"][0], g["outline_xy_m"][-1])
        self.assertIsNone(g["openings"])
        self.assertFalse(first["ready_for_stage2"])
        self.assertEqual(first["source"]["member_statistics"]["net_area_m2"]["min"], 100)
        self.assertIn(first["references"]["representative_candidate"], self.labels[:2])
        self.assertEqual(len(first["references"]["members"][0]["features"]["sha256"]), 64)
        self.assertTrue(any("Singleton" in w for w in packages[1]["validation"]["warnings"]))
        self.assertEqual(packages, self.build())

    def test_english_headers_and_selection(self):
        self.save(english=True)
        self.assertEqual([p["source"]["cluster_id"] for p in self.build([1])], [1])
        with self.assertRaisesRegex(ValueError, "selection"):
            self.build([55])

    def test_invalid_physical_values(self):
        for value in (-1, 0, "NaN", "inf"):
            with self.subTest(value=value):
                self.assignments[0][2] = value
                self.save()
                with self.assertRaises(ValueError):
                    self.build()

    def test_duplicate_unit(self):
        self.assignments[1][0] = self.assignments[0][0]
        self.save()
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            self.build()

    def test_stale_centroid(self):
        self.prototypes[0][1] += 1
        self.save()
        with self.assertRaisesRegex(ValueError, "Centroid/member"):
            self.build()

    def test_stale_feature(self):
        self.assignments[0][2] += 1
        self.save()
        with self.assertRaisesRegex(ValueError, "Stale assignment"):
            self.build()

    def test_summary_and_membership_mismatch(self):
        path = self.cluster / "cluster_summary.json"
        summary = json.loads(path.read_text())
        summary["n_samples"] = 4
        path.write_text(json.dumps(summary))
        with self.assertRaisesRegex(ValueError, "count mismatch"):
            self.build()
        self.save()
        self.assignments[-1][1] = 3
        self.save()
        with self.assertRaisesRegex(ValueError, "IDs differ"):
            self.build()

    def test_write_and_no_overwrite(self):
        packages = self.build()
        out = self.root / "new-parameters"
        index = bridge.write_packages(packages, out)
        path = out / index["prototypes"][0]["path"]
        self.assertEqual(bridge.sha256(path), index["prototypes"][0]["sha256"])
        with self.assertRaisesRegex(ValueError, "already exists"):
            bridge.write_packages(packages, out)


if __name__ == "__main__":
    unittest.main()
