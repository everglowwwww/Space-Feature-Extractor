"""Photo aggregation and source-binding tests; not image-recognition accuracy."""

import copy
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import ezdxf

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import dxf_geometry as geo
import llm_phase_a as phase_a
import photo_summary as summary
from validate_contract import load_contracts, validate


class PhotoAggregationTests(unittest.TestCase):
    def setUp(self):
        self.schemas, _ = load_contracts()
        self.data = copy.deepcopy(self.schemas["understanding"]["examples"][0])
        self.geometry = {"net_area_m2": 40.0, "width_m": 5.0}

    def set_value(self, index, field, value, status="usable"):
        self.data["photos"][index]["observations"][field].update(
            value=value, status=status, evidence="Synthetic test evidence.")

    def result(self, **options):
        return summary.aggregate(self.data, self.geometry, **options)

    def no_heights(self):
        for index, photo in enumerate(self.data["photos"]):
            self.set_value(index, "ceiling_height_m", None, "unknown")
            photo["height_basis"] = None

    def test_exact_subset_and_original_evidence_unchanged(self):
        original = copy.deepcopy(self.data)
        result = self.result()
        self.assertEqual(set(result["features"]), set(summary.FIELDS))
        self.assertEqual(len(result["features"]), 12)
        self.assertEqual(self.data, original)
        self.assertIsNone(self.data["height_resolution"])
        self.assertNotIn("total_seats", result["features"])
        self.assertNotIn("color_1_hex", result["features"])

    def test_median_height_and_unrounded_derivatives(self):
        self.set_value(0, "ceiling_height_m", 3.1)
        self.set_value(1, "ceiling_height_m", 3.3)
        result = self.result()
        self.assertEqual(result["features"]["ceiling_height_m"], 3.2)
        self.assertEqual(result["features"]["volume_m3"], 128.0)
        self.assertEqual(result["features"]["height_width_ratio"], 0.64)
        self.assertEqual(result["height_resolution"]["source_type"], "photo_estimate")

    def test_failed_photo_is_not_three_metres_in_median(self):
        self.set_value(0, "ceiling_height_m", 3.4)
        self.set_value(1, "ceiling_height_m", None, "unknown")
        result = self.result()
        self.assertEqual(result["features"]["ceiling_height_m"], 3.4)
        self.assertEqual(result["field_provenance"]["ceiling_height_m"]["valid_photo_count"], 1)

    def test_default_only_when_no_usable_height_and_still_derives(self):
        self.no_heights()
        result = self.result()
        self.assertEqual(result["features"]["ceiling_height_m"], 3.0)
        self.assertEqual(result["features"]["volume_m3"], 120.0)
        self.assertEqual(result["features"]["height_width_ratio"], 0.6)
        self.assertEqual(result["height_resolution"]["image_inputs"], [])
        self.assertEqual(result["height_resolution"]["fallback_reason"], "extraction_failed")
        for field in ("volume_m3", "height_width_ratio"):
            self.assertEqual(result["field_provenance"][field]["note"], summary.DEFAULT_NOTE)

    def test_reviewed_error_fallback_preserves_raw_answer(self):
        self.no_heights()
        obs = self.data["photos"][0]["observations"]["ceiling_height_m"]
        obs.update(status="needs_review", raw_value=30, evidence="Reviewed decimal-place error.")
        before = copy.deepcopy(self.data)
        result = self.result(fallback_reason="obviously_erroneous_or_deviated", height_basis="Reviewed 30m estimate is erroneous.")
        self.assertEqual(result["features"]["volume_m3"], 120)
        self.assertEqual(result["height_resolution"]["fallback_reason"], "obviously_erroneous_or_deviated")
        self.assertEqual(self.data, before)

    def test_explicit_fallback_cannot_replace_usable_height(self):
        with self.assertRaises(ValueError):
            self.result(fallback_reason="extraction_failed", height_basis="Request fallback.")

    def test_height_is_not_rejected_just_for_differing_from_three(self):
        for index in range(2):
            self.set_value(index, "ceiling_height_m", 5.6)
        self.assertEqual(self.result()["features"]["ceiling_height_m"], 5.6)

    def test_three_metres_with_evidence_remains_photo_estimate(self):
        for index in range(2):
            self.set_value(index, "ceiling_height_m", 3.0)
        result = self.result()
        self.assertEqual(result["height_resolution"]["source_type"], "photo_estimate")
        self.assertIsNone(result["field_provenance"]["volume_m3"]["note"])

    def test_multiple_regions_do_not_pool_or_default(self):
        self.data["photos"][1]["height_region"] = "upper"
        result = self.result()
        self.assertIsNone(result["height_resolution"])
        self.assertIsNone(result["features"]["ceiling_height_m"])
        self.assertIsNone(result["features"]["volume_m3"])
        self.assertIsNotNone(result["features"]["floor_material"])
        self.assertEqual(set(result["height_regions"]), {"main", "upper"})
        self.assertIn("multiple_height_regions", [i["code"] for i in result["review_required"]])

    def test_explicit_region_retains_other_region_evidence(self):
        self.data["photos"][1]["height_region"] = "upper"
        result = self.result(height_region="main", height_basis="Main region chosen as representative, not measured volume.")
        self.assertEqual(result["features"]["ceiling_height_m"], 3.1)
        self.assertEqual(len(result["height_regions"]), 2)
        self.assertEqual(result["height_resolution"]["image_inputs"], ["photo_01.jpg"])
        self.assertEqual(result["field_provenance"]["ceiling_height_m"]["excluded"][0]["image"], "photo_02.jpg")

    def test_height_options_need_valid_region_reason_and_basis(self):
        for options in ({"height_region": "main"}, {"height_region": "absent", "height_basis": "Review"},
                        {"height_basis": "Unused"}, {"fallback_reason": "made_up", "height_basis": "Review"},
                        {"fallback_reason": "extraction_failed"}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.result(**options)

    def test_each_missing_geometry_operand_blocks_only_own_derivative(self):
        self.geometry["net_area_m2"] = None
        result = self.result()
        self.assertIsNone(result["features"]["volume_m3"])
        self.assertIsNotNone(result["features"]["height_width_ratio"])
        self.geometry = {"net_area_m2": 40, "width_m": None}
        result = self.result()
        self.assertIsNotNone(result["features"]["volume_m3"])
        self.assertIsNone(result["features"]["height_width_ratio"])
        result = summary.aggregate(self.data)
        self.assertIsNotNone(result["features"]["ceiling_height_m"])
        self.assertIsNone(result["features"]["volume_m3"])

    def test_geometry_cannot_take_photo_plan_defaults_or_invalid_values(self):
        from jsonschema.exceptions import ValidationError
        for geometry in ({"width_m": 0}, {"net_area_m2": -1}, {"width_m": True},
                         {"width_m": "5"}, {"net_area_m2": float("inf")}, {"total_seats": 18}):
            with self.subTest(geometry=geometry), self.assertRaises((ValueError, ValidationError)):
                summary.aggregate(self.data, geometry)

    def test_material_union_is_ordered_not_vote_or_area_weighted(self):
        self.set_value(0, "floor_material", "地毯")
        self.set_value(1, "floor_material", "木质或木纹+地毯")
        self.assertEqual(self.result()["features"]["floor_material"], "木质或木纹+地毯")

    def test_other_material_description_remains_in_original_observation(self):
        self.set_value(0, "wall_material", "其他")
        self.data["photos"][0]["observations"]["wall_material"]["other_description"] = "Synthetic visible finish."
        result = self.result()
        self.assertIn("其他", result["features"]["wall_material"])
        self.assertEqual(self.data["photos"][0]["observations"]["wall_material"]["other_description"], "Synthetic visible finish.")

    def test_lighting_union_order_and_null_vs_empty(self):
        self.set_value(0, "lighting_type", ["灯带"])
        self.set_value(1, "lighting_type", ["吊灯", "灯带"])
        self.assertEqual(self.result()["features"]["lighting_type"], ["吊灯", "灯带"])
        self.set_value(0, "lighting_type", [])
        self.set_value(1, "lighting_type", None, "unknown")
        self.assertEqual(self.result()["features"]["lighting_type"], [])
        self.set_value(0, "lighting_type", None, "unknown")
        self.assertIsNone(self.result()["features"]["lighting_type"])

    def test_light_count_mean_and_scores_not_summed_or_quantized(self):
        self.set_value(0, "num_visible_lights", 3)
        self.set_value(1, "num_visible_lights", 4)
        self.set_value(0, "openness_score", .5)
        self.set_value(1, "openness_score", .75)
        self.set_value(0, "privacy_score", .25)
        self.set_value(1, "privacy_score", .25)
        result = self.result()["features"]
        self.assertEqual(result["num_visible_lights"], 3.5)
        self.assertEqual(result["openness_score"], .625)
        self.assertEqual(result["privacy_score"], .25)

    def test_illuminance_median_not_mean_or_default(self):
        third = copy.deepcopy(self.data["photos"][0]); third["image"] = "photo_03.jpg"
        self.data["photos"].append(third)
        for index, value in enumerate((200, 350, 900)):
            self.set_value(index, "estimated_illuminance_lux", value)
        self.assertEqual(self.result()["features"]["estimated_illuminance_lux"], 350)
        for index in range(3):
            self.set_value(index, "estimated_illuminance_lux", None, "unknown")
        self.assertIsNone(self.result()["features"]["estimated_illuminance_lux"])

    def test_subjective_illuminance_does_not_require_lamp_count_or_exposure(self):
        for index, value in enumerate((300, 350)):
            self.set_value(index, "num_visible_lights", None, "unknown")
            self.set_value(index, "estimated_illuminance_lux", value)
            obs = self.data["photos"][index]["observations"]["estimated_illuminance_lux"]
            obs["evidence"] = "Synthetic visible task surface and light distribution; subjective estimate."
            obs["limitations"] = "Exposure and reflectance unknown; uncalibrated subjective estimate, not a measurement."
        before = copy.deepcopy(self.data)
        result = self.result()
        self.assertIsNone(result["features"]["num_visible_lights"])
        self.assertEqual(result["features"]["estimated_illuminance_lux"], 325)
        self.assertEqual(result["field_status"]["estimated_illuminance_lux"], "subjective_estimate")
        provenance = result["field_provenance"]["estimated_illuminance_lux"]
        self.assertEqual(provenance["source_type"], "llm_subjective_estimate")
        self.assertFalse(provenance["measurement_verified"])
        self.assertEqual(provenance["valid_photo_count"], 2)
        self.assertEqual(provenance["observations"][0]["observation"], before["photos"][0]["observations"]["estimated_illuminance_lux"])
        self.assertEqual(self.data, before)
        provenance["observations"][0]["observation"]["value"] = -1
        self.assertEqual(self.data, before)

    def test_illuminance_excludes_unknown_and_pending_without_zero_fill(self):
        for status, value in (("unknown", None), ("needs_review", 900)):
            self.set_value(0, "estimated_illuminance_lux", 350)
            self.set_value(1, "estimated_illuminance_lux", value, status)
            result = self.result()
            with self.subTest(status=status):
                self.assertEqual(result["features"]["estimated_illuminance_lux"], 350)
                provenance = result["field_provenance"]["estimated_illuminance_lux"]
                self.assertEqual(provenance["valid_photo_count"], 1)
                self.assertEqual(len(provenance["observations"]), 1)
                self.assertEqual(provenance["excluded"][0]["status"], status)

    def test_field_specific_valid_counts_zero_and_review_exclusions(self):
        self.set_value(0, "num_visible_lights", 0)
        self.set_value(1, "num_visible_lights", 20, "needs_review")
        result = self.result()
        self.assertEqual(result["features"]["num_visible_lights"], 0)
        self.assertEqual(result["field_provenance"]["num_visible_lights"]["valid_photo_count"], 1)
        self.assertEqual(result["field_provenance"]["openness_score"]["valid_photo_count"], 2)

    def test_excluded_photo_is_excluded_from_all_photo_aggregates(self):
        self.data["photos"][1].update(included=False, exclusion_reason="Repeated viewpoint.")
        self.data["unit_assessments"]["image_inputs"] = ["photo_01.jpg"]
        result = self.result()
        for key in ("floor_material", "lighting_type", "openness_score", "ceiling_height_m"):
            self.assertEqual(result["field_provenance"][key]["valid_photo_count"], 1)
            self.assertEqual(result["field_provenance"][key]["excluded"][0]["reason"], "Repeated viewpoint.")

    def test_color_scheme_uses_collection_label_not_photos_or_pixel_invention(self):
        obs = self.data["unit_assessments"]["color_scheme"]
        obs.update(value="冷暖混合", status="usable")
        self.assertEqual(self.result()["features"]["color_scheme"], "冷暖混合")
        obs.update(value="冷暖混合", status="needs_review")
        self.assertIsNone(self.result()["features"]["color_scheme"])

    def test_prior_resolution_and_invalid_labels_are_rejected(self):
        self.data["height_resolution"] = self.result()["height_resolution"]
        with self.assertRaises(ValueError): self.result()
        self.data["height_resolution"] = None
        self.set_value(0, "floor_material", "实木")
        with self.assertRaises(ValueError): self.result()

    def test_empty_photos_only_default_height(self):
        self.data["photos"] = []
        self.data["unit_assessments"]["image_inputs"] = []
        self.data["unit_assessments"]["color_scheme"].update(value=None, status="unknown")
        result = self.result()
        self.assertEqual(result["features"]["ceiling_height_m"], 3.0)
        self.assertEqual(result["features"]["volume_m3"], 120.0)
        self.assertIsNone(result["features"]["lighting_type"])

    def test_partial_results_can_pair_with_final_contract_without_mutation(self):
        result = self.result()
        features = copy.deepcopy(self.schemas["features"]["examples"][0])
        features.update(result["features"])
        observations = copy.deepcopy(self.data)
        observations["height_resolution"] = result["height_resolution"]
        validate(features, "features", observations)


class PhotoFileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.case = self.root / "input/1-test/test-01"; self.case.mkdir(parents=True)
        self.out = self.root / "output/validation"; self.out.mkdir(parents=True)
        schemas, _ = load_contracts()
        self.data = copy.deepcopy(schemas["understanding"]["examples"][0])
        self.data["_meta"].update(is_example=False, source_unit="input/1-test/test-01")
        for name in ("plan.png", "photo_01.jpg", "photo_02.jpg"):
            (self.case / name).write_bytes(name.encode())
        self.observations = self.out / "llm_understanding.json"
        self.write_observations()
        for module, name in ((summary, "ROOT"), (phase_a, "SKILL_ROOT"), (geo, "ROOT")):
            patcher = patch.object(module, name, self.root); patcher.start(); self.addCleanup(patcher.stop)

    def write_observations(self):
        self.observations.write_text(json.dumps(self.data, ensure_ascii=False))

    def geometry_record(self):
        doc = ezdxf.new(); doc.units = 6
        msp = doc.modelspace()
        msp.add_lwpolyline([(0,0),(8,0),(8,5),(0,5)], close=True, dxfattribs={"layer":"boundary"})
        path = self.case / "unit.dxf"; doc.saveas(path)
        draft = geo.analyze(path)
        review = draft["review_template"]
        review["unit"] = {"insunits":6, "basis":"Synthetic metre drawing."}
        review["layers"]["boundary"].update(role="boundary", confirmed=True, basis="Known boundary.")
        candidates = geo.analyze(path, review)["boundary_candidates"]
        review["boundary"] = {"candidate_id":candidates[0]["id"],
                              "fixed_exclusions_complete":True, "basis":"Complete net face."}
        result = geo.analyze(path, review)
        target = self.out / "dxf_geometry.json"
        geo.save_result(result, target)
        return target

    def test_bind_same_unit_dxf_and_all_photo_hashes(self):
        geometry = self.geometry_record()
        before = self.observations.read_bytes()
        result = summary.summarize_files(self.observations, geometry)
        self.assertEqual(result["features"]["volume_m3"], 128)
        self.assertEqual(len(result["_meta"]["inputs"]["images"]), 3)
        self.assertEqual(result["_meta"]["inputs"]["understanding"]["sha256"], hashlib.sha256(before).hexdigest())
        self.assertEqual(self.observations.read_bytes(), before)

    def test_missing_photo_and_stale_inventory_are_rejected(self):
        (self.case / "photo_02.jpg").unlink()
        with self.assertRaises(ValueError): summary.summarize_files(self.observations)

    def test_duplicate_bytes_must_be_explicitly_excluded(self):
        (self.case / "photo_02.jpg").write_bytes((self.case / "photo_01.jpg").read_bytes())
        with self.assertRaises(ValueError): summary.summarize_files(self.observations)
        self.data["photos"][1].update(included=False, exclusion_reason="Identical image.")
        self.data["unit_assessments"]["image_inputs"] = ["photo_01.jpg"]
        self.write_observations()
        result = summary.summarize_files(self.observations)
        self.assertEqual(result["field_provenance"]["ceiling_height_m"]["valid_photo_count"], 1)

    def test_example_cannot_be_reported_as_real_observations(self):
        self.data["_meta"]["is_example"] = True; self.write_observations()
        with self.assertRaises(ValueError): summary.summarize_files(self.observations)

    def test_wrong_unit_and_tampered_geometry_rejected(self):
        path = self.geometry_record(); original = json.loads(path.read_text())
        for mutation in ("source_dxf", "width_m", "dxf_sha256", "schema_version"):
            record = copy.deepcopy(original)
            if mutation == "width_m": record["features"][mutation] = 6
            else: record["_meta"][mutation] = "wrong"
            path.write_text(json.dumps(record))
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                summary.summarize_files(self.observations, path)

    def test_modified_dxf_rejected(self):
        path = self.geometry_record()
        with (self.case / "unit.dxf").open("a") as stream: stream.write("\n")
        with self.assertRaises(ValueError): summary.summarize_files(self.observations, path)

    def test_save_never_overwrites_input_or_existing_outputs(self):
        result = summary.summarize_files(self.observations)
        target = self.out / "photo_summary.json"
        summary.save_summary(result, target)
        before = target.read_bytes()
        with self.assertRaises(ValueError): summary.save_summary(result, target)
        with self.assertRaises(ValueError): summary.save_summary(result, self.case / "new.json")
        self.assertEqual(before, target.read_bytes())

    def test_dry_run_does_not_save_and_repeated_runs_are_identical(self):
        target = self.out / "dry.json"
        with patch("builtins.print"):
            self.assertEqual(summary.main(["--understanding", str(self.observations), "--out", str(target), "--dry-run"]), 0)
        self.assertFalse(target.exists())
        self.assertEqual(summary.summarize_files(self.observations), summary.summarize_files(self.observations))

    def test_symlink_outside_unit_rejected(self):
        photo = self.case / "photo_01.jpg"; photo.unlink()
        other = self.root / "outside.jpg"; other.write_bytes(b"outside")
        photo.symlink_to(other)
        with self.assertRaises(ValueError): summary.summarize_files(self.observations)


if __name__ == "__main__":
    unittest.main()
