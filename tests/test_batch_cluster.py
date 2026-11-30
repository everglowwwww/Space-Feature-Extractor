"""Synthetic contract/negative tests; real inference is recorded in output/_validation/."""
import contextlib
import copy
import csv
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import aggregate_features as aggregate
import batch_features as batch
import cluster_spaces as cluster
import export_prototypes as exporter
from validate_contract import load_contracts, read_json


class DatasetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.features_root = self.root / "output/batch/units"
        self.schema = load_contracts()[0]["features"]
        self.paths = []
        for i, scale in enumerate((1, 1.1, 2, 2.1), 1):
            source = f"input/project/unit-{i:02d}"
            material = self.root / source / "plan.png"
            material.parent.mkdir(parents=True)
            material.write_bytes(b"synthetic source inventory, not an image")
            row = copy.deepcopy(self.schema["examples"][0])
            row["case_name"] = f"示例市-测试项目-{i:02d}"
            for f in ("length_m", "width_m", "perimeter_m"):
                row[f] *= scale
            row["net_area_m2"] *= scale ** 2
            row["volume_m3"] = row["net_area_m2"] * row["ceiling_height_m"]
            row["height_width_ratio"] = row["ceiling_height_m"] / row["width_m"]
            row["num_visible_lights"] = None
            path = self.features_root / "project" / f"unit-{i:02d}" / "features.json"
            path.parent.mkdir(parents=True)
            self.save(path, row)
            audit = {"_meta": {"case_name": row["case_name"], "source_unit": source,
                               "feature_version": self.schema["version"], "rule_revision": self.schema["rule-revision"],
                               "code_and_contract_hashes": {"references/feature_dictionary.json": "synthetic-shared-contract"},
                               "input_hashes": {str(material.relative_to(self.root)): aggregate.digest(material)}},
                     "validation": {"contract_passed": True, "pixel_execution_ok": True,
                                    "status": "completed_with_unknowns", "field_count": 44, "populated_count": 43,
                                    "missing_fields": ["num_visible_lights"]},
                     "field_status": dict.fromkeys(row, "computed"),
                     "height_resolution": {"source_type": "photo_estimate", "value_m": row["ceiling_height_m"]},
                     "review_required": []}
            audit["field_status"]["num_visible_lights"] = "unknown"
            self.save(path.with_name("features_provenance.json"), audit)
            self.paths.append(path)

    def save(self, path, data):
        path.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False), encoding="utf-8")

    def collect(self):
        return aggregate.collect(self.features_root, self.root)

    def write_dataset(self):
        target = self.root / "output/batch/dataset"
        aggregate.write_dataset(self.collect(), target, self.root)
        return target / "features_all.json"

    def use_cross_city_layout(self):
        paths = []
        for i, path in enumerate(self.paths):
            city, unit = ("甲市" if i < 2 else "乙市"), f"unit-{i % 2 + 1:02d}"
            relative = Path(city) / "project" / unit
            target = self.features_root / relative / "features.json"
            target.parent.parent.mkdir(parents=True, exist_ok=True)
            path.parent.rename(target.parent)
            source = self.root / "input" / relative
            source.parent.mkdir(parents=True, exist_ok=True)
            (self.root / "input/project" / path.parent.name).rename(source)
            row = read_json(target)
            row["case_name"] = f"{city}-测试项目-{i % 2 + 1:02d}"
            self.save(target, row)
            audit = read_json(target.with_name("features_provenance.json"))
            audit["_meta"].update(case_name=row["case_name"], source_unit=source.relative_to(self.root).as_posix(),
                                  input_hashes={(source / "plan.png").relative_to(self.root).as_posix():
                                                aggregate.digest(source / "plan.png")})
            self.save(target.with_name("features_provenance.json"), audit)
            paths.append(target)
        self.paths = paths

    def write_legacy_cluster(self, labels):
        directory = self.root / "output/legacy-cluster/shell"
        directory.mkdir(parents=True)
        rows = [{"case_name": label, "cluster_id": 0,
                 **{field: read_json(path)[field] for field in exporter.FIELDS}}
                for path, label in zip(self.paths, labels)]
        centroid = {"cluster_id": 0,
                    **{field: sum(row[field] for row in rows) / len(rows) for field in exporter.FIELDS}}
        for name, records in (("cluster_assignments.csv", rows), ("prototypes.csv", [centroid])):
            with (directory / name).open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=list(records[0]))
                writer.writeheader()
                writer.writerows(records)
        self.save(directory / "cluster_summary.json", {"mode": "shell", "n_samples": len(rows),
                                                       "k": 1, "silhouette": 0.5})
        return directory

    def test_rows_keep_all_44_fields_and_nulls(self):
        data = self.collect()
        self.assertEqual(data["_meta"]["unit_count"], 4)
        self.assertTrue(all(len(row) == 44 for row in data["units"]))
        self.assertTrue(all(row["num_visible_lights"] is None for row in data["units"]))
        self.assertEqual(self.collect(), data)

    def test_saved_dataset_is_bound_to_unit_results(self):
        path = self.write_dataset()
        aggregate.load_dataset(path, self.root)
        row = read_json(self.paths[0])
        row["estimated_illuminance_lux"] += 50
        self.save(self.paths[0], row)
        with self.assertRaisesRegex(ValueError, "differs"):
            aggregate.load_dataset(path, self.root)

    def test_input_change_is_detected(self):
        source = self.root / "input/project/unit-01/plan.png"
        source.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Input changed"):
            self.collect()

    def test_legacy_extra_field_is_rejected(self):
        row = read_json(self.paths[0])
        row["daylight_factor"] = .5
        self.save(self.paths[0], row)
        with self.assertRaises(ValueError):
            self.collect()

    def test_duplicates_are_rejected(self):
        row = read_json(self.paths[1])
        row["case_name"] = read_json(self.paths[0])["case_name"]
        self.save(self.paths[1], row)
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            self.collect()

    def test_mixed_contracts_are_rejected(self):
        path = self.paths[1].with_name("features_provenance.json")
        audit = read_json(path)
        audit["_meta"]["code_and_contract_hashes"]["references/feature_dictionary.json"] = "different"
        self.save(path, audit)
        with self.assertRaisesRegex(ValueError, "Mixed"):
            self.collect()

    def test_failed_module_is_not_successful_dataset(self):
        path = self.paths[1].with_name("features_provenance.json")
        audit = read_json(path)
        audit["validation"]["pixel_execution_ok"] = False
        self.save(path, audit)
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            self.collect()

    def test_wrong_identity_and_audit_counts_rejected(self):
        path = self.paths[0].with_name("features_provenance.json")
        original = read_json(path)
        for mutate in (lambda a: a["_meta"].update(case_name="wrong"),
                       lambda a: a["validation"].update(populated_count=44),
                       lambda a: a["_meta"].update(rule_revision="old")):
            with self.subTest(mutate=mutate):
                audit = copy.deepcopy(original)
                mutate(audit)
                self.save(path, audit)
                with self.assertRaises(ValueError):
                    self.collect()

    def test_no_overwrite_or_output_outside_repo(self):
        self.write_dataset()
        with self.assertRaisesRegex(ValueError, "exists"):
            self.write_dataset()
        with self.assertRaisesRegex(ValueError, "inside output"):
            aggregate.write_dataset(self.collect(), self.root / "wrong", self.root)

    def test_path_escape_rejected(self):
        with self.assertRaises(ValueError):
            aggregate.resolve_ref("../outside", self.root)

    def test_prepared_but_unfinished_unit_blocks_aggregation(self):
        (self.features_root / "project/unit-05/process_data").mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "Incomplete unit"):
            self.collect()

    def test_city_layout_is_discovered_and_keeps_identity_binding(self):
        city = self.features_root / "city"
        city.mkdir()
        (self.features_root / "project").rename(city / "project")
        (self.root / "input/city").mkdir()
        (self.root / "input/project").rename(self.root / "input/city/project")
        self.paths = [city / "project" / path.parent.name / path.name for path in self.paths]
        for path in self.paths:
            audit = read_json(path.with_name("features_provenance.json"))
            audit["_meta"]["source_unit"] = f"input/city/project/{path.parent.name}"
            source = self.root / audit["_meta"]["source_unit"] / "plan.png"
            audit["_meta"]["input_hashes"] = {source.relative_to(self.root).as_posix(): aggregate.digest(source)}
            self.save(path.with_name("features_provenance.json"), audit)
        self.test_dataset_cluster_export_complete_and_stale_guard()

    def test_cross_city_same_project_units_export_with_full_case_names(self):
        self.use_cross_city_layout()
        expected = {read_json(path)["case_name"]: path for path in self.paths}
        self.assertEqual(len(expected), 4)
        self.assertEqual(len({f"{path.parent.parent.name} {path.parent.name}" for path in self.paths}), 2)
        _, _, directory = self.run_dataset_cluster()
        packages = exporter.build_packages(directory, self.features_root, self.root)
        self.assertEqual(len(packages), 2)
        self.assertEqual(sum(package["source"]["sample_count"] for package in packages), 4)
        self.assertEqual({name for package in packages for name in package["source"]["member_ids"]}, set(expected))
        for package in packages:
            for member in package["references"]["members"]:
                self.assertEqual(self.root / member["features"]["path"], expected[member["case_name"]])
                self.assertEqual(len(member["materials"]), 1)
        output = self.root / "output/batch/prototypes"
        index = exporter.write_packages(packages, output)
        self.assertEqual(len(index["prototypes"]), 2)
        self.assertTrue(all((output / row["path"]).is_file() for row in index["prototypes"]))

    def use_direct_city_output(self):
        target = self.root / "output/北京"
        self.features_root.rename(target)
        self.features_root = target
        (self.root / "input/北京").mkdir()
        (self.root / "input/project").rename(self.root / "input/北京/project")
        self.paths = [target / "project" / p.parent.name / p.name for p in self.paths]
        for path in self.paths:
            audit = read_json(path.with_name("features_provenance.json"))
            source = Path("input/北京/project") / path.parent.name
            material = source / "plan.png"
            audit["_meta"].update(source_unit=source.as_posix(),
                                  input_hashes={material.as_posix(): aggregate.digest(self.root / material)})
            self.save(path.with_name("features_provenance.json"), audit)

    def test_direct_city_output_aggregates_clusters_and_exports_materials(self):
        self.use_direct_city_output()
        _, data, directory = self.run_dataset_cluster()
        self.assertEqual(data["_meta"]["features_root"], "output/北京")
        packages = exporter.build_packages(directory, self.features_root, self.root)
        members = [m for p in packages for m in p["references"]["members"]]
        self.assertEqual(len(members), 4)
        for member in members:
            self.assertTrue(member["features"]["path"].startswith("output/北京/project/"))
            self.assertEqual(len(member["materials"]), 1)
            self.assertTrue(member["materials"][0]["path"].startswith("input/北京/project/"))

    def test_city_identity_mismatch_is_rejected(self):
        self.use_direct_city_output()
        path = self.paths[0].with_name("features_provenance.json")
        audit = read_json(path)
        audit["_meta"]["source_unit"] = "input/深圳/project/unit-01"
        self.save(path, audit)
        with self.assertRaisesRegex(ValueError, "Source directory mismatch"):
            self.collect()

    def test_all_cities_direct_output_can_be_aggregated(self):
        self.use_cross_city_layout()
        previous = self.features_root
        self.features_root = self.root / "output"
        for city in ("甲市", "乙市"):
            (previous / city).rename(self.features_root / city)
        self.paths = [self.features_root / p.relative_to(previous) for p in self.paths]
        data = self.collect()
        self.assertEqual(data["_meta"]["unit_count"], 4)
        self.assertEqual({s["source_unit"].split("/")[1] for s in data["sources"]}, {"甲市", "乙市"})

    def test_unique_legacy_aliases_still_export(self):
        labels = [f"{path.parent.parent.name} {path.parent.name}" for path in self.paths]
        directory = self.write_legacy_cluster(labels)
        packages = exporter.build_packages(directory, self.features_root, self.root)
        self.assertEqual(packages[0]["source"]["sample_count"], 4)
        self.assertEqual(packages[0]["source"]["member_ids"], sorted(labels))

    def test_used_ambiguous_legacy_alias_is_rejected(self):
        self.use_cross_city_layout()
        labels = [read_json(path)["case_name"] for path in self.paths]
        labels[0] = "project unit-01"
        directory = self.write_legacy_cluster(labels)
        with self.assertRaisesRegex(ValueError, "Ambiguous feature label: project unit-01"):
            exporter.build_packages(directory, self.features_root, self.root)

    def test_duplicate_full_case_names_still_rejected_by_exporter(self):
        labels = [read_json(path)["case_name"] for path in self.paths]
        directory = self.write_legacy_cluster(labels)
        row = read_json(self.paths[1])
        row["case_name"] = labels[0]
        self.save(self.paths[1], row)
        with self.assertRaisesRegex(ValueError, "Ambiguous feature label"):
            exporter.build_packages(directory, self.features_root, self.root)

    def test_missing_selected_field_defaults_to_error_then_explicit_exclusion(self):
        data = self.collect()
        data["units"][0]["enclosure_ratio"] = None
        with self.assertRaisesRegex(ValueError, "incomplete"):
            cluster.build_dataset_matrix(data, "shell")
        X, _, _, labels, excluded = cluster.build_dataset_matrix(data, "shell", "exclude")
        self.assertEqual(X.shape, (3, 5))
        self.assertEqual(len(labels), 3)
        self.assertEqual(excluded[0]["fields"], ["enclosure_ratio"])

    def test_unrelated_missing_lamp_count_does_not_exclude_shell(self):
        X, _, _, labels, excluded = cluster.build_dataset_matrix(self.collect(), "shell")
        self.assertEqual(X.shape, (4, 5))
        self.assertEqual(len(labels), 4)
        self.assertEqual(excluded, [])

    def test_needs_review_selected_field_is_not_used(self):
        data = self.collect()
        data["sources"][0]["field_status"]["enclosure_ratio"] = "needs_review"
        with self.assertRaisesRegex(ValueError, "incomplete"):
            cluster.build_dataset_matrix(data, "shell")

    def test_removed_style_fields_are_not_silently_zero_filled(self):
        with self.assertRaisesRegex(ValueError, "removed fields"):
            cluster.build_dataset_matrix(self.collect(), "style")

    def test_current_furnishing_uses_independent_object_counts(self):
        data = self.collect()
        X, names, _, labels, excluded = cluster.build_dataset_matrix(data, "furnishing")
        fields = cluster.MODES["furnishing"]["num_fields"]
        self.assertIn("chair_count", fields)
        self.assertIn("sofa_count", fields)
        self.assertNotIn("total_seats", fields)
        self.assertNotIn("seating_density_per_m2", fields)
        self.assertEqual(X.shape, (4, 11))
        self.assertEqual(X[0, fields.index("chair_count")], 12)
        self.assertEqual(X[0, fields.index("sofa_count")], 2)
        self.assertEqual(len(labels), 4)
        self.assertEqual(excluded, [])
        self.assertIn("椅子数量", names)
        data["units"][0]["sofa_count"] = None
        with self.assertRaisesRegex(ValueError, "incomplete"):
            cluster.build_dataset_matrix(data, "furnishing")
        X, _, _, labels, excluded = cluster.build_dataset_matrix(data, "furnishing", "exclude")
        self.assertEqual(len(labels), 3)
        self.assertEqual(excluded[0]["fields"], ["sofa_count"])

    def test_legacy_matrix_retains_capacity_field_semantics(self):
        fields = cluster.LEGACY_MODES["furnishing"]["num_fields"]
        self.assertIn("total_seats", fields)
        self.assertIn("seating_density_per_m2", fields)
        row = {field:1 for field in fields}
        row.update(total_seats=58, seating_density_per_m2=.28)
        with patch.object(cluster, "load_features", return_value=row):
            X, names, _, _ = cluster.build_matrix([("project", "unit")], "furnishing")
        self.assertEqual(X[0, fields.index("total_seats")], 58)
        self.assertIn("总座位数", names)

    def test_small_or_identical_samples_do_not_invent_clusters(self):
        with self.assertRaises(ValueError):
            cluster.kmeans_best_k(np.ones((4, 5)))
        data = self.collect()
        data["units"] = data["units"][:2]
        with self.assertRaisesRegex(ValueError, "three"):
            cluster.build_dataset_matrix(data, "shell")

    def run_dataset_cluster(self):
        path = self.write_dataset()
        data = aggregate.load_dataset(path, self.root)
        X, names, cats, labels, excluded = cluster.build_dataset_matrix(data, "shell")
        Xenc, encoded_names, scaler, cats = cluster.encode_matrix(X, cats, names)
        directory = self.root / "output/batch/cluster/shell"
        context = {"dataset": {"path": str(path.relative_to(self.root)), "sha256": aggregate.digest(path)},
                   "input_units": 4, "included_units": labels, "excluded_units": excluded}
        with contextlib.redirect_stdout(io.StringIO()):
            cluster.run_cluster(Xenc, labels, encoded_names, names, cats, scaler, "shell",
                                fixed_k=2, out_dir=str(directory), analysis_context=context)
        return path, data, directory

    def test_dataset_cluster_export_complete_and_stale_guard(self):
        path, data, directory = self.run_dataset_cluster()
        packages = exporter.build_packages(directory, self.features_root, self.root)
        self.assertEqual(len(packages), 2)
        self.assertEqual(sum(p["source"]["sample_count"] for p in packages), 4)
        self.assertTrue(all(not p["ready_for_stage2"] for p in packages))
        self.assertIn("height_resolution", packages[0]["references"]["members"][0]["quality"])
        exporter.write_packages(packages, self.root / "output/batch/prototypes")
        with self.assertRaisesRegex(ValueError, "Wrong features-root"):
            exporter.build_packages(directory, self.root / "output", self.root)
        data["_meta"]["unit_count"] = 999
        self.save(path, data)
        with self.assertRaisesRegex(ValueError, "changed"):
            exporter.build_packages(directory, self.features_root, self.root)


class BatchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.out = self.root / "output/new-batch"
        self.manifest = self.root / "output/manifest.json"
        self.manifest.parent.mkdir()
        jobs = []
        for i in (1, 2):
            name, source = f"示例市-测试项目-{i:02d}", f"input/project/unit-{i:02d}"
            raw = self.root / f"output/observation-{i}.json"
            raw.write_text(json.dumps({"_meta": {"case_name": name, "source_unit": source}}))
            jobs.append({"case_name": name, "source_unit": source,
                         "understanding": str(raw.relative_to(self.root)), "dxf_geometry": f"output/geo-{i}.json"})
        self.manifest.write_text(json.dumps({"schema_version": "batch-input-44-1", "units": jobs}))
        for module in (batch, sys.modules["run_features"]):
            patcher = patch.object(module, "ROOT", self.root)
            patcher.start()
            self.addCleanup(patcher.stop)

    def fake_run(self, raw, geometry, out, model_dir, **kwargs):
        name = read_json(raw)["_meta"]["case_name"]
        return {"case_name": name, "status": "preflight_only" if kwargs.get("dry_run") else "completed"}

    def prepare_city_manifest(self):
        self.out = self.root / "output/北京"
        data = read_json(self.manifest)
        for unit in data["units"]:
            unit["source_unit"] = unit["source_unit"].replace("input/project", "input/北京/project")
            target = self.out / Path(*Path(unit["source_unit"]).parts[2:]) / "process_data"
            target.mkdir(parents=True)
            raw = target / "llm_understanding.json"
            raw.write_text(json.dumps({"_meta": {"case_name": unit["case_name"],
                                                  "source_unit": unit["source_unit"]}}))
            unit["understanding"] = raw.relative_to(self.root).as_posix()
        self.manifest = self.out / "batch_inputs.json"
        self.manifest.write_text(json.dumps(data))

    def test_default_city_batch_targets_projects_directly_and_collects_city(self):
        self.prepare_city_manifest()
        before = self.manifest.read_bytes()
        with patch.object(batch, "run", side_effect=self.fake_run) as run, \
                patch.object(batch, "LocalSegmenter") as model, \
                patch.object(batch, "collect", return_value={"units": []}) as collect, \
                patch.object(batch, "write_dataset") as writer:
            result = batch.execute(self.manifest, self.out, self.root)
        self.assertEqual(result["completed_units"], 2)
        self.assertEqual(result["output_layout"], "city")
        self.assertEqual(self.manifest.read_bytes(), before)
        self.assertFalse((self.out / "units").exists())
        self.assertFalse((self.out / "北京").exists())
        for call in run.call_args_list:
            self.assertIn(call.args[2], [(self.out / "project/unit-01").resolve(),
                                         (self.out / "project/unit-02").resolve()])
        model.assert_called_once()
        collect.assert_called_once_with(self.out.resolve())
        writer.assert_called_once_with({"units": []}, self.out.resolve() / "dataset")

    def test_height_region_is_forwarded_to_preflight_and_execution(self):
        self.prepare_city_manifest()
        data = read_json(self.manifest)
        data['units'][0]['height_selection'] = {'region': 'main', 'basis': 'Reviewed main activity zone.'}
        self.manifest.write_text(json.dumps(data))
        with patch.object(batch, 'run', side_effect=self.fake_run) as run, \
                patch.object(batch, 'LocalSegmenter'), \
                patch.object(batch, 'collect', return_value={'units': []}), \
                patch.object(batch, 'write_dataset'):
            result = batch.execute(self.manifest, self.out, self.root)
        self.assertEqual(result['completed_units'], 2)
        calls = [c for c in run.call_args_list if c.args[2].name == 'unit-01']
        self.assertEqual(len(calls), 2)
        self.assertEqual({c.kwargs.get('dry_run', False) for c in calls}, {True, False})
        for c in calls:
            self.assertEqual(c.kwargs['height_region'], 'main')
            self.assertEqual(c.kwargs['height_basis'], 'Reviewed main activity zone.')
        for bad in ({'region': 'main'}, {'region': 'main', 'basis': ''}, ['main'],
                    {'region': 'main', 'basis': 'ok', 'extra': True}):
            with self.assertRaises(ValueError):
                batch.height_options({'height_selection': bad})

    def test_city_batch_rejects_other_city_or_extra_wrapper(self):
        self.prepare_city_manifest()
        for out in (self.root / "output/深圳", self.root / "output/batch/北京", self.root / "output"):
            with self.subTest(out=out), patch.object(batch, "LocalSegmenter") as model:
                with self.assertRaisesRegex(ValueError, "City output"):
                    batch.execute(self.manifest, out, self.root)
                model.assert_not_called()

    def test_city_batch_rejects_unlisted_units(self):
        self.prepare_city_manifest()
        (self.out / "project/unlisted/process_data").mkdir(parents=True)
        with patch.object(batch, "run", side_effect=self.fake_run), patch.object(batch, "LocalSegmenter") as model:
            with self.assertRaisesRegex(ValueError, "already contains"):
                batch.execute(self.manifest, self.out, self.root)
            model.assert_not_called()

    def test_dry_run_no_model_and_no_write(self):
        with patch.object(batch, "run", side_effect=self.fake_run), patch.object(batch, "LocalSegmenter") as model:
            result = batch.execute(self.manifest, self.out, self.root, layout="legacy", dry_run=True)
            self.assertEqual(result["unit_count"], 2)
            model.assert_not_called()
            self.assertFalse(self.out.exists())

    def test_batch_shares_one_model_and_writes_aggregate_once(self):
        with patch.object(batch, "run", side_effect=self.fake_run), patch.object(batch, "LocalSegmenter") as model, \
                patch.object(batch, "collect", return_value={"units": []}), patch.object(batch, "write_dataset") as writer:
            result = batch.execute(self.manifest, self.out, self.root, layout="legacy")
            self.assertEqual(result["completed_units"], 2)
            model.assert_called_once()
            writer.assert_called_once()

    def test_duplicate_manifest_identity_rejected_before_model(self):
        value = read_json(self.manifest)
        value["units"].append(value["units"][0])
        self.manifest.write_text(json.dumps(value))
        with patch.object(batch, "run", side_effect=self.fake_run), patch.object(batch, "LocalSegmenter") as model:
            with self.assertRaisesRegex(ValueError, "Duplicate"):
                batch.execute(self.manifest, self.out, self.root, layout="legacy")
            model.assert_not_called()
            self.assertFalse(self.out.exists())

    def test_prepared_batch_can_continue_without_overwriting_inputs(self):
        data = read_json(self.manifest)
        for unit in data["units"]:
            target = self.out / "units" / Path(unit["source_unit"]).relative_to("input") / "process_data"
            target.mkdir(parents=True)
            raw = target / "llm_understanding.json"
            raw.write_bytes((self.root / unit["understanding"]).read_bytes())
            unit["understanding"] = raw.relative_to(self.root).as_posix()
        internal_manifest = self.out / "batch_inputs.json"
        internal_manifest.write_text(json.dumps(data))
        before = internal_manifest.read_bytes()
        with patch.object(batch, "run", side_effect=self.fake_run), patch.object(batch, "LocalSegmenter") as model, \
                patch.object(batch, "collect", return_value={"units": []}), patch.object(batch, "write_dataset"):
            result = batch.execute(internal_manifest, self.out, self.root, layout="legacy")
        self.assertEqual(result["completed_units"], 2)
        self.assertEqual(internal_manifest.read_bytes(), before)
        model.assert_called_once()
        self.assertFalse((self.out / ".running").exists())

    def test_batch_refuses_existing_results_or_unlisted_units(self):
        for relative in ("batch_summary.json", "units/project/unlisted/process_data/llm_understanding.json"):
            target = self.out / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("{}")
            with patch.object(batch, "run", side_effect=self.fake_run), patch.object(batch, "LocalSegmenter") as model:
                with self.assertRaisesRegex(ValueError, "already contains"):
                    batch.execute(self.manifest, self.out, self.root, layout="legacy")
                model.assert_not_called()
            target.unlink()

    def test_partial_failure_does_not_publish_partial_population_as_success(self):
        def fail(raw, geometry, out, model_dir, **kwargs):
            if not kwargs.get("dry_run") and "2" in raw.name:
                raise ValueError("synthetic failure")
            return self.fake_run(raw, geometry, out, model_dir, **kwargs)
        with patch.object(batch, "run", side_effect=fail), patch.object(batch, "LocalSegmenter"), \
                patch.object(batch, "write_dataset") as writer:
            result = batch.execute(self.manifest, self.out, self.root, layout="legacy")
            self.assertEqual(result["status"], "partial_execution")
            self.assertEqual(result["completed_units"], 1)
            writer.assert_not_called()


if __name__ == "__main__":
    unittest.main()
