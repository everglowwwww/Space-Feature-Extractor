"""Synthetic contract tests, not real-case extraction acceptance."""

import copy
import importlib.util
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("contract_test", ROOT / "scripts/validate_contract.py")
contract = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(contract)


class FeatureContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schemas, _ = contract.load_contracts()

    def features(self):
        return copy.deepcopy(self.schemas["features"]["examples"][0])

    def understanding(self):
        return copy.deepcopy(self.schemas["understanding"]["examples"][0])

    def resolved(self):
        data = self.understanding()
        data["height_resolution"] = {
            "value_m": 3.2, "source_type": "photo_estimate",
            "image_inputs": ["photo_01.jpg", "photo_02.jpg"], "height_region": "main",
            "reason": "Median of valid estimates in the same region",
            "fallback_reason": None, "derived_fields_note": None,
        }
        return data

    def defaulted(self):
        data = self.understanding()
        for photo in data["photos"]:
            photo["height_basis"] = None
            photo["observations"]["ceiling_height_m"].update(
                value=None, status="unknown", evidence="Floor and ceiling relationship unreadable")
        data["height_resolution"] = {
            "value_m": 3.0, "source_type": "default_assumption", "image_inputs": [],
            "height_region": None, "reason": "No valid photo height estimates",
            "fallback_reason": "extraction_failed", "derived_fields_note": "基于默认净高计算",
        }
        return data

    def test_contracts_and_examples(self):
        contract.check_contracts()
        self.assertEqual([len(g["ids"]) for g in self.schemas["features"]["groups"]],
                         [2, 9, 3, 10, 3, 2, 3, 8, 4])

    def test_dictionary_metadata_uses_unprefixed_keys(self):
        def check_keys(value):
            if isinstance(value, dict):
                for key, child in value.items():
                    self.assertFalse(key.startswith("x-"), key)
                    check_keys(child)
            elif isinstance(value, list):
                for child in value:
                    check_keys(child)

        for schema in self.schemas.values():
            check_keys(schema)
        expected = {"id", "title", "type", "unit", "source", "method",
                    "aggregation", "display-decimals", "description"}
        for field, spec in self.schemas["features"]["properties"].items():
            self.assertTrue(expected <= spec.keys(), field)

    def test_rules_md_field_ids_match_when_available(self):
        path = ROOT.parents[1] / "文档/技术路线/参考资料/[技术路线]特征提取与汇总规则.md"
        if not path.exists():
            self.skipTest("Standalone Skill checkout does not include the thesis rules")
        approved = re.findall(r"^\| (F\d+) \| `([^`]+)`", path.read_text(), re.M)
        actual = [(spec["id"], key) for key, spec in self.schemas["features"]["properties"].items()]
        self.assertEqual(sorted(approved), sorted(actual))

    def test_semantic_labels_match_local_model_when_available(self):
        path = ROOT.parents[1] / "models/mask2former-swin-tiny-ade-semantic/config.json"
        if not path.exists():
            self.skipTest("Local model is optional for contract validation")
        labels = set(contract.read_json(path)["id2label"].values())
        selected = [label for spec in self.schemas["features"]["properties"].values()
                    for label in spec.get("semantic-labels", [])]
        self.assertEqual(len(selected), 41)
        self.assertEqual(len(set(selected)), 41)
        self.assertTrue(set(selected) <= labels)

    def test_reference_views_do_not_drift(self):
        for filename, expected in contract.reference_views(self.schemas["features"]).items():
            self.assertEqual((ROOT / "references" / filename).read_bytes(), expected, filename)

    def test_exact_44_keys_required_no_metadata_or_removed_fields(self):
        for field in ("num_doors", "num_windows", "schema_version", "_meta"):
            data = self.features()
            data[field] = 0
            with self.subTest(extra=field), self.assertRaises(ValueError):
                contract.validate(data, "features")
        data = self.features()
        del data["privacy_score"]
        with self.assertRaises(ValueError):
            contract.validate(data, "features")

    def test_identifiers(self):
        data = self.features()
        data["case_name"] = "北京-盈科中心-05"
        contract.validate(data, "features")
        for value in (None, "", "北京盈科中心-05", "北京-盈科中心-五"):
            data["case_name"] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                contract.validate(data, "features")

    def test_partial_record_and_default_height(self):
        data = dict.fromkeys(self.features())
        data.update(case_name="示例市-规则演示项目-01", space_type="休闲协作", ceiling_height_m=3.0)
        contract.validate(data, "features", self.defaulted())
        self.assertIsNone(data["volume_m3"])

    def test_zero_seats_and_empty_lights_are_valid(self):
        data = self.features()
        data.update(chair_count=0, sofa_count=0, lighting_type=[], num_visible_lights=0.0)
        contract.validate(data, "features")

    def test_invalid_types_ranges_and_legacy_sentinels(self):
        pairs = [("chair_count", 1.5), ("chair_count", True), ("chair_count", -1),
                 ("sofa_count", 1.5), ("sofa_count", True), ("sofa_count", -1),
                 ("floor_material", ""), ("lighting_type", "吊灯"), ("space_type", "通行过渡"),
                 ("space_type", None),
                 ("ceiling_height_m", None), ("ceiling_height_m", 0),
                 ("openness_score", 1.5), ("color_1_pct", 101), ("cv_brightness", float("nan")),
                 ("cv_contrast", float("inf")), ("length_m", "8")]
        for key, value in pairs:
            data = self.features()
            data[key] = value
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                contract.validate(data, "features")

    def test_material_order_duplicates_and_labels(self):
        for value in ("地毯+木质或木纹", "木质或木纹+木质或木纹", "实木", "木质或木纹+"):
            data = self.features()
            data["floor_material"] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                contract.validate(data, "features")

    def test_lighting_order_and_duplicates(self):
        for value in (["灯带", "吊灯"], ["吊灯", "吊灯"], ["自然光"]):
            data = self.features()
            data["lighting_type"] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                contract.validate(data, "features")

    def test_main_color_pairs_order_and_denominator(self):
        changes = [{"color_2_hex": None}, {"color_2_pct": 50},
                   {"color_1_pct": 70}, {"color_3_hex": "#D9D9D9"},
                   {"color_2_hex": None, "color_2_pct": None}]
        for change in changes:
            data = self.features()
            data.update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                contract.validate(data, "features")
        data = self.features()
        data.update(color_3_hex=None, color_3_pct=None)
        contract.validate(data, "features")
        self.assertEqual(data["color_1_pct"] + data["color_2_pct"], 75)

    def test_derived_fields_and_precision(self):
        for key in ("length_width_ratio", "cv_compactness", "cv_rectangularity",
                    "volume_m3", "height_width_ratio"):
            for value in (None, 0.1234):
                data = self.features()
                data[key] = value
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    contract.validate(data, "features")
        data = self.features()
        data["cv_compactness"] = round(data["cv_compactness"], 4)
        with self.assertRaises(ValueError):
            contract.validate(data, "features")

    def test_missing_dependencies_do_not_produce_fake_derivatives(self):
        for key in ("width_m", "net_area_m2"):
            data = self.features()
            data[key] = None
            with self.subTest(key=key), self.assertRaises(ValueError):
                contract.validate(data, "features")

    def test_fractional_aggregates_are_not_rounded_to_photo_scales(self):
        data = self.features()
        data.update(num_visible_lights=3.5, openness_score=0.625, estimated_illuminance_lux=350.5)
        contract.validate(data, "features")

    def test_raw_photo_scores_and_counts(self):
        for field, value in (("openness_score", 0.625), ("privacy_score", 0.6), ("num_visible_lights", 3.5)):
            data = self.understanding()
            data["photos"][0]["observations"][field]["value"] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                contract.validate(data, "understanding")

    def test_photo_cannot_supply_plan_geometry_or_seats(self):
        for key in ("net_area_m2", "chair_count", "sofa_count", "color_1_pct"):
            data = self.understanding()
            data["photos"][0]["observations"][key] = {"value": 12, "status": "usable", "evidence": "bad source", "limitations": ""}
            with self.subTest(key=key), self.assertRaises(ValueError):
                contract.validate(data, "understanding")

    def test_unknown_and_review_are_not_usable(self):
        data = self.understanding()
        obs = data["photos"][0]["observations"]["num_visible_lights"]
        obs.update(value=None, status="unknown")
        contract.validate(data, "understanding")
        obs.update(value=0, status="unknown")
        with self.assertRaises(ValueError):
            contract.validate(data, "understanding")
        obs.update(value=None, status="usable")
        with self.assertRaises(ValueError):
            contract.validate(data, "understanding")

    def test_other_requires_description(self):
        data = self.understanding()
        obs = data["photos"][0]["observations"]["floor_material"]
        obs["value"] = "其他"
        with self.assertRaises(ValueError):
            contract.validate(data, "understanding")
        obs["other_description"] = "Example identifiable material outside the taxonomy"
        contract.validate(data, "understanding")

    def test_reviewed_space_candidate_requires_source_and_evidence(self):
        data = self.understanding()
        data["plan"]["space_type"]["status"] = "needs_review"
        contract.validate(data, "understanding")
        for mutate in (lambda d: d["plan"].update(purpose_source=None),
                       lambda d: d["plan"].update(image=None),
                       lambda d: d["plan"]["space_type"].update(evidence=" "),
                       lambda d: d["plan"]["space_type"].update(status="unknown")):
            invalid = copy.deepcopy(data)
            mutate(invalid)
            with self.subTest(invalid=invalid["plan"]), self.assertRaises(ValueError):
                contract.validate(invalid, "understanding")

    def test_space_type_other_is_known_use_not_unknown_default(self):
        data = self.understanding()
        obs = data["plan"]["space_type"]
        obs.update(value="其他", status="needs_review")
        with self.assertRaises(ValueError):
            contract.validate(data, "understanding")
        obs["other_description"] = "A reception service counter outside the four primary uses"
        contract.validate(data, "understanding")

    def test_unknown_space_observation_can_be_saved_but_not_finalized(self):
        for status in ("unknown", "needs_review"):
            data = self.resolved()
            data["plan"]["space_type"].update(value=None, status=status, evidence="Plan is unreadable")
            contract.validate(data, "understanding")
            with self.subTest(status=status), self.assertRaisesRegex(ValueError, "primary-use label"):
                contract.validate(self.features(), "features", data)

    def test_final_space_type_matches_selected_observation(self):
        data = self.resolved()
        data["plan"]["space_type"]["status"] = "needs_review"
        contract.validate(self.features(), "features", data)
        features = self.features()
        features["space_type"] = "会议洽谈"
        with self.assertRaisesRegex(ValueError, "space_type: final label"):
            contract.validate(features, "features", data)

    def test_human_confirmed_space_type_needs_a_label_not_a_plan(self):
        data = self.resolved()
        data["plan"].update(image=None, purpose_source="human_confirmed")
        review = data["plan"]["seating_review"]
        review.update(chair_count=None, sofa_count=None,
                      confirmed_partial={"chair_count":None, "sofa_count":None})
        contract.validate(self.features(), "features", data)
        data["plan"]["space_type"].update(value=None, status="unknown")
        with self.assertRaisesRegex(ValueError, "human-confirmed purpose requires"):
            contract.validate(data, "understanding")

    def test_binary_seating_partial_is_not_a_total(self):
        data = self.understanding()
        seats = data["plan"]["seating_review"]
        seats["unresolved_objects"] = [{"object_ref": "seat_01", "possible_types":["chair","sofa"],
                                        "reason": "Chair or non-chair seating not yet established"}]
        with self.assertRaises(ValueError):
            contract.validate(data, "understanding")
        seats["sofa_count"] = None
        with self.assertRaises(ValueError): contract.validate(data, "understanding")
        seats["chair_count"] = None
        contract.validate(data, "understanding")
        self.assertEqual(seats["confirmed_partial"]["chair_count"],12)
        seats["unresolved_objects"] = []
        seats["chair_count"] = 12
        seats["sofa_count"] = seats["confirmed_partial"]["sofa_count"] + 1
        seats["confirmed_partial"]["sofa_count"] = seats["sofa_count"]
        contract.validate(data, "understanding")
        self.assertEqual(seats["chair_count"],12)
        seats["confirmed_partial"]["chair_count"] = 13
        with self.assertRaises(ValueError): contract.validate(data, "understanding")

    def test_separate_bench_observation_category_is_rejected(self):
        data = self.understanding()
        data["plan"]["seating_review"]["unresolved_objects"] = [
            {"object_ref":"long_01", "possible_types":["sofa","bench"],
             "reason":"Obsolete separate category."}]
        with self.assertRaises(ValueError): contract.validate(data, "understanding")

    def test_counts_are_independent_of_area_and_of_each_other(self):
        data = self.features()
        data["chair_count"] = None
        contract.validate(data, "features")
        data["chair_count"] = 0
        data["sofa_count"] = 100
        contract.validate(data, "features")

    def test_obsolete_capacity_fields_and_old_version_are_rejected(self):
        for key in ("total_seats", "seating_density_per_m2"):
            data = self.features()
            data[key] = 10
            with self.assertRaises(ValueError): contract.validate(data, "features")
        data = self.understanding()
        data["_meta"]["schema_version"] = "44-2026-11-26"
        with self.assertRaises(ValueError): contract.validate(data, "understanding")

    def test_normal_height_resolution_and_pairing(self):
        data = self.resolved()
        contract.validate(data, "understanding")
        contract.validate(self.features(), "features", data)
        data["height_resolution"]["value_m"] = 3.0
        with self.assertRaises(ValueError):
            contract.validate(data, "understanding")

    def test_default_height_derives_volume_and_ratio(self):
        data = self.defaulted()
        features = self.features()
        features.update(ceiling_height_m=3.0, volume_m3=120.0, height_width_ratio=0.6)
        contract.validate(features, "features", data)
        self.assertEqual(data["height_resolution"]["derived_fields_note"], "基于默认净高计算")
        features["volume_m3"] = None
        with self.assertRaises(ValueError):
            contract.validate(features, "features", data)

    def test_default_must_not_override_a_usable_estimate(self):
        data = self.understanding()
        data["height_resolution"] = self.defaulted()["height_resolution"]
        with self.assertRaises(ValueError):
            contract.validate(data, "understanding")

    def test_obvious_height_error_can_keep_raw_value_and_fallback(self):
        data = self.defaulted()
        data["photos"][0]["observations"]["ceiling_height_m"].update(
            value=None, status="needs_review", raw_value=-30, evidence="Clearly erroneous sign and magnitude")
        data["height_resolution"]["fallback_reason"] = "obviously_erroneous_or_deviated"
        contract.validate(data, "understanding")

    def test_three_metres_can_be_a_real_photo_estimate(self):
        data = self.resolved()
        for photo in data["photos"]:
            photo["observations"]["ceiling_height_m"]["value"] = 3.0
        data["height_resolution"]["value_m"] = 3.0
        contract.validate(data, "understanding")

    def test_default_not_inserted_as_a_photo_estimate(self):
        data = self.understanding()
        data["photos"][0]["height_basis"]["source_type"] = "default_assumption"
        with self.assertRaises(ValueError):
            contract.validate(data, "understanding")

    def test_height_does_not_pool_different_regions_or_select_cherries(self):
        data = self.resolved()
        data["photos"][1]["height_region"] = "upper"
        with self.assertRaises(ValueError):
            contract.validate(data, "understanding")
        data = self.resolved()
        data["height_resolution"]["image_inputs"] = ["photo_01.jpg"]
        data["height_resolution"]["value_m"] = 3.1
        with self.assertRaises(ValueError):
            contract.validate(data, "understanding")

    def test_references_and_exclusions(self):
        for ref in ("plan.png", "photo_missing.jpg"):
            data = self.resolved()
            data["height_resolution"]["image_inputs"] = [ref]
            with self.subTest(ref=ref), self.assertRaises(ValueError):
                contract.validate(data, "understanding")
        data = self.understanding()
        data["photos"][0]["included"] = False
        with self.assertRaises(ValueError):
            contract.validate(data, "understanding")
        data["photos"][0]["exclusion_reason"] = "Repeated viewpoint"
        data["unit_assessments"]["image_inputs"] = ["photo_02.jpg"]
        contract.validate(data, "understanding")

    def test_duplicate_photos_and_nonportable_paths(self):
        for value in ("/Users/user/photo.jpg", "C:\\photos\\photo.jpg", "../photo.jpg"):
            data = self.understanding()
            data["_meta"]["source_unit"] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                contract.validate(data, "understanding")
        data = self.understanding()
        data["photos"].append(copy.deepcopy(data["photos"][0]))
        with self.assertRaises(ValueError):
            contract.validate(data, "understanding")

    def test_validator_does_not_mutate_records(self):
        data, understanding = self.features(), self.resolved()
        original = copy.deepcopy((data, understanding))
        contract.validate(data, "features", understanding)
        self.assertEqual((data, understanding), original)

    def test_strict_json_and_read_only_cli(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "record.json"
            for invalid in ('{"x":1,"x":2}', '{"x":NaN}', '{"x":Infinity}'):
                path.write_text(invalid)
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    contract.read_json(path)
            path.write_text(json.dumps(self.features(), ensure_ascii=False), encoding="utf-8")
            before = path.read_bytes()
            result = subprocess.run([sys.executable, "-B", str(ROOT / "scripts/validate_contract.py"),
                                     "--kind", "features", "--json", str(path)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(path.read_bytes(), before)
            path.write_text('{"case_name":"legacy"}')
            result = subprocess.run([sys.executable, "-B", str(ROOT / "scripts/validate_contract.py"),
                                     "--json", str(path)], capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
