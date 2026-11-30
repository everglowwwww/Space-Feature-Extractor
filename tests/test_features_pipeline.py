"""End-to-end wiring with synthetic model output, plus immutable output guards."""

import copy
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import run_features as pipeline
import aggregate_features
import photo_pixels
import photo_summary
import test_photo_summary as photo_test_helpers
from test_photo_pixels import FakeSegmenter
from validate_contract import load_contracts, validate


class AssemblyTests(unittest.TestCase):
    def setUp(self):
        schemas, _ = load_contracts()
        self.data = copy.deepcopy(schemas["understanding"]["examples"][0])
        sample = copy.deepcopy(schemas["features"]["examples"][0])
        self.photos = photo_summary.aggregate(self.data, {"net_area_m2":40, "width_m":5})
        self.pixels = {"_meta":self.data["_meta"], "features":{key:sample[key] for key in photo_pixels.FIELDS},
                       "field_status":dict.fromkeys(photo_pixels.FIELDS, "computed"), "review_required":[]}
        keys = set(sample) - set(photo_pixels.FIELDS) - set(photo_summary.FIELDS) - {"case_name", "space_type"}
        self.geometry = {"features":{key:sample[key] for key in keys},
                         "field_status":dict.fromkeys(keys, "computed"), "review_required":[]}
        self.data["plan"]["seating_review"].update({k:sample[k] for k in ("chair_count", "sofa_count")})

    def assemble(self):
        return pipeline.assemble(self.data, self.geometry, self.photos, self.pixels)

    def test_exact_44_and_no_old_fields_or_metadata(self):
        features, audit = self.assemble()
        self.assertEqual(len(features), 44)
        self.assertEqual(list(features), list(load_contracts()[0]["features"]["properties"]))
        self.assertNotIn("_meta", features)
        self.assertEqual(len(audit["field_provenance"]), 44)
        validate(features, "features")

    def test_subjective_illuminance_and_null_lamp_count_reach_final_independently(self):
        for photo, value in zip(self.data["photos"], (300, 350)):
            photo["observations"]["num_visible_lights"].update(value=None, status="unknown")
            photo["observations"]["estimated_illuminance_lux"].update(
                value=value, status="usable", evidence="Synthetic visible lighting supports a rough subjective estimate.",
                limitations="Exposure unknown; not a calibrated measurement.")
        self.photos = photo_summary.aggregate(self.data, {"net_area_m2":40, "width_m":5})
        features, audit = self.assemble()
        self.assertEqual(len(features), 44)
        self.assertEqual(features["estimated_illuminance_lux"], 325)
        self.assertIsNone(features["num_visible_lights"])
        self.assertEqual(audit["field_status"]["estimated_illuminance_lux"], "subjective_estimate")
        details = audit["field_provenance"]["estimated_illuminance_lux"]["details"]
        self.assertFalse(details["measurement_verified"])
        self.assertEqual(details["valid_photo_count"], 2)

    def test_space_type_pending_candidate_keeps_label_and_review_state(self):
        before, _ = self.assemble()
        self.data["plan"]["space_type"]["status"] = "needs_review"
        original = copy.deepcopy(self.data)
        features, audit = self.assemble()
        self.assertEqual(features, before)
        self.assertEqual(features["space_type"], self.data["plan"]["space_type"]["value"])
        self.assertEqual(audit["field_status"]["space_type"], "needs_review")
        self.assertEqual(audit["field_provenance"]["space_type"]["observation"], self.data["plan"]["space_type"])
        self.assertIn("space_type_needs_review", [i["code"] for i in audit["review_required"]])
        self.assertEqual(self.data, original)

    def test_unknown_space_type_is_not_given_a_default(self):
        self.data["plan"]["space_type"].update(value=None, status="unknown")
        with self.assertRaisesRegex(ValueError, "primary-use label"):
            self.assemble()

    def test_human_confirmed_type_is_preserved_without_plan_heuristics(self):
        self.data["plan"].update(image=None, purpose_source="human_confirmed")
        self.data["plan"]["space_type"].update(value="会议洽谈", evidence="Researcher confirmed meeting use")
        review = self.data["plan"]["seating_review"]
        review.update(chair_count=None, sofa_count=None,
                      confirmed_partial={"chair_count":None, "sofa_count":None})
        features, audit = self.assemble()
        self.assertEqual(features["space_type"], "会议洽谈")
        self.assertEqual(audit["field_provenance"]["space_type"]["purpose_source"], "human_confirmed")

    def test_furniture_conflict_pauses_only_affected_category(self):
        for field, other in (("chair_count", "sofa_count"), ("sofa_count", "chair_count")):
            with self.subTest(field=field):
                old = self.data["plan"]["seating_review"][field]
                self.data["plan"]["seating_review"][field] = 999
                features, audit = self.assemble()
                self.assertIsNone(features[field])
                self.assertEqual(features[other], self.geometry["features"][other])
                self.assertEqual(features["net_area_m2"], 40)
                issue = next(i for i in audit["review_required"] if i["code"] == "plan_dxf_furniture_count_conflict")
                self.assertEqual(issue["fields"], [field])
                self.assertEqual(issue["png_candidate"], 999)
                self.data["plan"]["seating_review"][field] = old

    def test_unclassified_sofa_does_not_clear_known_chairs(self):
        details = {"count_unit":"complete_furniture_object", "people_capacity_calculated":False}
        self.geometry["field_provenance"] = {key:details for key in ("chair_count", "sofa_count")}
        self.geometry["features"]["sofa_count"] = None
        self.geometry["field_status"]["sofa_count"] = "needs_review"
        self.data["plan"]["seating_review"].update(sofa_count=None)
        features, audit = self.assemble()
        self.assertEqual(features["chair_count"], 12)
        self.assertIsNone(features["sofa_count"])
        self.assertEqual(audit["field_provenance"]["chair_count"]["details"], details)
        self.assertNotIn("total_seats", features)
        self.assertNotIn("seating_density_per_m2", features)

    def test_default_height_still_derived_in_final(self):
        for photo in self.data["photos"]:
            photo["observations"]["ceiling_height_m"].update(value=None, status="unknown")
            photo["height_basis"] = None
        self.photos = photo_summary.aggregate(self.data, {"net_area_m2":40, "width_m":5})
        features, audit = self.assemble()
        self.assertEqual(features["volume_m3"], 120)
        self.assertEqual(features["height_width_ratio"], .6)
        self.assertEqual(audit["height_resolution"]["source_type"], "default_assumption")

    def test_ambiguous_height_cannot_be_final_success(self):
        self.data["photos"][1]["height_region"] = "upper"
        self.photos = photo_summary.aggregate(self.data, {"net_area_m2":40, "width_m":5})
        with self.assertRaises(ValueError): self.assemble()

    def test_missing_module_field_wrong_unit_and_extra_keys_fail(self):
        original = copy.deepcopy(self.pixels)
        for mutate in (lambda p:p["features"].pop("cv_brightness"),
                       lambda p:p["features"].update(window_count=2),
                       lambda p:p["_meta"].update(case_name="other")):
            self.pixels = copy.deepcopy(original); mutate(self.pixels)
            with self.assertRaises(ValueError): self.assemble()


class PipelineFileTests(unittest.TestCase):
    write_observations = photo_test_helpers.PhotoFileTests.write_observations
    geometry_record = photo_test_helpers.PhotoFileTests.geometry_record

    def setUp(self):
        photo_test_helpers.PhotoFileTests.setUp(self)
        patcher = patch.object(pipeline, "ROOT", self.root); patcher.start(); self.addCleanup(patcher.stop)
        for index, name in enumerate(("plan.png", "photo_01.jpg", "photo_02.jpg")):
            Image.new("RGB", (12, 10), (10 + index * 40, 20, 30)).save(self.case / name)
        self.geometry = self.geometry_record()
        # The fixture's repository contains source files only for hash provenance.
        for name in ("run_features.py", "aggregate_features.py", "photo_pixels.py", "photo_summary.py", "dxf_geometry.py",
                     "dxf_review_plot.py", "llm_phase_a.py", "validate_contract.py"):
            path = self.root / "scripts" / name; path.parent.mkdir(exist_ok=True)
            path.write_text("test fixture")
        for name in ("feature_dictionary.json", "llm_understanding.schema.json", "llm_prompt_template.md"):
            path = self.root / "references" / name; path.parent.mkdir(exist_ok=True)
            path.write_text("test fixture")

    def run_pipeline(self, out, **kwargs):
        return pipeline.run(self.observations, self.geometry, out, None,
                            segmenter=FakeSegmenter(), **kwargs)

    def test_full_pipeline_publishes_exact_schema_and_preserves_inputs(self):
        before = self.observations.read_bytes()
        out = self.out / "full"
        result = self.run_pipeline(out)
        self.assertTrue(result["contract_passed"])
        self.assertTrue(result["pixel_execution_ok"])
        self.assertEqual(len(json.loads((out / "features.json").read_text())), 44)
        self.assertEqual(self.observations.read_bytes(), before)
        self.assertEqual({p.name for p in out.iterdir()},
                         {"features.json", "features_provenance.json", "process_data", "processed_images"})
        self.assertEqual({p.name for p in (out / "process_data").iterdir()},
                         pipeline.PREPARED_FILES | {"photo_summary.json", "pixel_summary.json"})
        self.assertEqual({p.name for p in (out / "processed_images").iterdir()},
                         {"dxf_review.png", "photo_01_analysis.png", "photo_01_overlay.png",
                          "photo_02_analysis.png", "photo_02_overlay.png"})
        audit = json.loads((out / "features_provenance.json").read_text())
        for record in audit["field_provenance"].values():
            self.assertTrue((out / record["record"]).is_file())
        pixels = json.loads((out / "process_data/pixel_summary.json").read_text())
        for photo in pixels["photos"]:
            self.assertTrue(all((out / path).is_file() for path in photo["assets"].values()))

    def prepare_unit(self, out):
        process = out / "process_data"
        process.mkdir(parents=True)
        raw, geometry = process / "llm_understanding.json", process / "dxf_geometry.json"
        raw.write_bytes(self.observations.read_bytes())
        geometry.write_bytes(self.geometry.read_bytes())
        pipeline.write_json(process / "dxf_review.json", json.loads(geometry.read_text())["review"])
        return raw, geometry

    def test_prepared_unit_preserves_all_original_bytes_and_blocks_rerun(self):
        out = self.out / "prepared"
        raw, geometry = self.prepare_unit(out)
        before = {p: p.read_bytes() for p in (out / "process_data").iterdir()}
        with patch.object(photo_pixels, "analyze_photos") as analyzer:
            result = pipeline.run(raw, geometry, out, None, dry_run=True)
            analyzer.assert_not_called()
        self.assertEqual(result["status"], "preflight_only")
        self.assertEqual(set(out.iterdir()), {out / "process_data"})
        pipeline.run(raw, geometry, out, None, segmenter=FakeSegmenter())
        self.assertTrue(all(p.read_bytes() == content for p, content in before.items()))
        with self.assertRaises(ValueError):
            pipeline.run(raw, geometry, out, None, segmenter=FakeSegmenter())

    def test_conflicting_review_or_prepared_input_fails_before_inference(self):
        out = self.out / "prepared_conflict"
        raw, geometry = self.prepare_unit(out)
        review = out / "process_data/dxf_review.json"
        review.write_text("{}")
        with patch.object(photo_pixels, "analyze_photos") as analyzer:
            with self.assertRaisesRegex(ValueError, "differs"):
                pipeline.run(raw, geometry, out, None)
            with self.assertRaisesRegex(ValueError, "differs"):
                self.run_pipeline(out)
            analyzer.assert_not_called()
        self.assertFalse((out / "features.json").exists())

    def test_csv_and_debug_assets_are_opt_in(self):
        out = self.out / "optional"
        self.run_pipeline(out, export_cn_csv=True, debug_images=True)
        self.assertTrue((out / "features_cn.csv").is_file())
        self.assertFalse((out / "features.csv").exists())
        self.assertFalse((out / "features_cn.json").exists())
        self.assertEqual(len(list((out / "processed_images").glob("*.png"))), 11)

    def test_posthoc_chinese_table_does_not_rerun_models_or_change_features(self):
        out = self.out / "table_only"
        self.run_pipeline(out)
        before = {p: p.read_bytes() for p in out.rglob("*") if p.is_file()}
        with patch.object(photo_pixels, "analyze_photos") as analyzer:
            pipeline.export_chinese_table(out, dry_run=True)
            self.assertFalse((out / "features_cn.csv").exists())
            pipeline.export_chinese_table(out)
            analyzer.assert_not_called()
        self.assertTrue((out / "features_cn.csv").exists())
        self.assertTrue(all(p.read_bytes() == content for p, content in before.items()))
        with self.assertRaisesRegex(ValueError, "already exists"):
            pipeline.export_chinese_table(out)

    def test_archived_records_not_external_preparation_are_downstream_dependencies(self):
        root = self.out / "batch/units"
        out = root / "1-test/test-01"
        self.run_pipeline(out)
        self.observations.unlink()
        self.geometry.unlink()
        data = aggregate_features.collect(root, self.root)
        self.assertEqual(data["_meta"]["unit_count"], 1)
        image = out / "processed_images/photo_01_overlay.png"
        image.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Process/image changed"):
            aggregate_features.collect(root, self.root)

    def test_process_json_tampering_rejected_in_aggregation(self):
        root = self.out / "process_tamper/units"
        out = root / "1-test/test-01"
        self.run_pipeline(out)
        (out / "process_data/pixel_summary.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "Process/image changed"):
            aggregate_features.collect(root, self.root)

    def test_unlisted_missing_photo_image_rejected_in_aggregation(self):
        root = self.out / "missing_image/units"
        out = root / "1-test/test-01"
        self.run_pipeline(out)
        image = out / "processed_images/photo_01_overlay.png"
        image.unlink()
        audit_path = out / "features_provenance.json"
        audit = json.loads(audit_path.read_text())
        audit["_meta"]["image_hashes"].pop(image.relative_to(self.root).as_posix())
        audit_path.write_text(json.dumps(audit))
        with self.assertRaisesRegex(ValueError, "Missing processed image"):
            aggregate_features.collect(root, self.root)

    def test_lost_image_is_not_published_as_success(self):
        out = self.out / "image_lost"
        original = photo_pixels.analyze_photos
        def missing(*args, **kwargs):
            result = original(*args, **kwargs)
            (out / "processed_images/photo_01_overlay.png").unlink()
            return result
        with patch.object(photo_pixels, "analyze_photos", side_effect=missing):
            with self.assertRaisesRegex(ValueError, "Missing processed image"):
                self.run_pipeline(out)
        self.assertFalse((out / "features.json").exists())
        self.assertTrue((out / "process_data/run_failure.json").exists())

    def test_successful_photo_requires_both_asset_references(self):
        out = self.out / "missing_asset_ref"
        original = photo_pixels.analyze_photos
        def missing(*args, **kwargs):
            result = original(*args, **kwargs)
            result["photos"][0]["assets"].pop("overlay")
            return result
        with patch.object(photo_pixels, "analyze_photos", side_effect=missing):
            with self.assertRaisesRegex(ValueError, "Missing required photo assets"):
                self.run_pipeline(out)
        self.assertFalse((out / "features.json").exists())

    def test_wrong_field_reference_rejected_in_aggregation(self):
        root = self.out / "bad_reference/units"
        out = root / "1-test/test-01"
        self.run_pipeline(out)
        path = out / "features_provenance.json"
        audit = json.loads(path.read_text())
        audit["field_provenance"]["net_area_m2"]["record"] = "../different/dxf_geometry.json"
        path.write_text(json.dumps(audit))
        with self.assertRaisesRegex(ValueError, "Invalid repository reference"):
            aggregate_features.collect(root, self.root)

    def test_new_output_only_no_input_or_existing_directory(self):
        for out in (self.case / "new", self.out):
            with self.subTest(out=out), self.assertRaises(ValueError): self.run_pipeline(out)

    def test_dry_run_loads_no_model_and_writes_nothing(self):
        out = self.out / "dry"
        with patch.object(photo_pixels, "analyze_photos") as analyzer:
            result = self.run_pipeline(out, dry_run=True)
            analyzer.assert_not_called()
        self.assertEqual(result["status"], "preflight_only")
        self.assertFalse(out.exists())

    def test_unknown_space_type_fails_before_model_or_output_creation(self):
        data = json.loads(self.observations.read_text())
        data["plan"]["space_type"].update(value=None, status="unknown", evidence="Plan is unreadable")
        self.observations.write_text(json.dumps(data))
        for dry_run in (False, True):
            out = self.out / f"missing_type_{dry_run}"
            with patch.object(photo_pixels, "analyze_photos") as analyzer:
                with self.subTest(dry_run=dry_run), self.assertRaisesRegex(ValueError, "primary-use label"):
                    self.run_pipeline(out, dry_run=dry_run)
                analyzer.assert_not_called()
            self.assertFalse(out.exists())

    def test_review_candidate_publishes_label_without_mutating_observation(self):
        data = json.loads(self.observations.read_text())
        data["plan"]["space_type"]["status"] = "needs_review"
        self.observations.write_text(json.dumps(data))
        before = self.observations.read_bytes()
        out = self.out / "review_candidate"
        result = self.run_pipeline(out)
        self.assertTrue(result["contract_passed"])
        features = json.loads((out / "features.json").read_text())
        audit = json.loads((out / "features_provenance.json").read_text())
        self.assertEqual(features["space_type"], data["plan"]["space_type"]["value"])
        self.assertEqual(audit["field_status"]["space_type"], "needs_review")
        self.assertEqual(audit["_meta"]["rule_revision"], load_contracts()[0]["features"]["rule-revision"])
        self.assertEqual(self.observations.read_bytes(), before)

    def test_rerun_recomputes_deterministically_without_overwrite(self):
        a, b = self.out / "a", self.out / "b"
        self.run_pipeline(a); self.run_pipeline(b)
        self.assertEqual((a / "features.json").read_bytes(), (b / "features.json").read_bytes())
        with self.assertRaises(ValueError): self.run_pipeline(a)

    def test_source_mutation_is_not_published(self):
        out = self.out / "changed"
        original = photo_pixels.analyze_photos
        def changing(*args, **kwargs):
            result = original(*args, **kwargs)
            (self.case / "photo_01.jpg").write_bytes(b"changed during run")
            return result
        with patch.object(photo_pixels, "analyze_photos", side_effect=changing), self.assertRaises(ValueError):
            self.run_pipeline(out)
        self.assertFalse((out / "features.json").exists())
        self.assertTrue((out / "process_data/run_failure.json").exists())
        self.assertFalse((out / "process_data/.running").exists())

    def test_preflight_source_mutation_cannot_disagree_with_archived_observation(self):
        original = photo_summary.summarize_files
        def changing(*args, **kwargs):
            result = original(*args, **kwargs)
            data = json.loads(self.observations.read_text())
            data["plan"]["space_type"]["value"] = "会议洽谈"
            self.observations.write_text(json.dumps(data))
            return result
        out = self.out / "preflight_changed"
        with patch.object(photo_summary, "summarize_files", side_effect=changing):
            with self.assertRaisesRegex(ValueError, "Source files changed during preflight"):
                self.run_pipeline(out)
        self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main()
