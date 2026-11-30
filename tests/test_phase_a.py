"""Synthetic phase-A interface tests; no model calls or real-case inference."""

import copy
import io
import json
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from jsonschema import Draft202012Validator
from referencing import Registry, Resource


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import llm_phase_a as phase_a


class PhaseATests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.case = self.root / "input/1-test/test-01"
        self.case.mkdir(parents=True)
        for name in ("plan.png", "photo_01.jpg", "photo_02.jpg"):
            (self.case / name).write_bytes(b"synthetic image transport fixture")
        root_patch = patch.object(phase_a, "SKILL_ROOT", self.root)
        root_patch.start()
        self.addCleanup(root_patch.stop)
        self.name = "示例市-接口测试-01"
        self.meta = phase_a.case_metadata(self.case, self.name)
        self.plan, self.photos = phase_a.find_case_images(self.case)
        schemas, _ = phase_a.load_contracts()
        self.data = copy.deepcopy(schemas["understanding"]["examples"][0])
        self.data["_meta"] = copy.deepcopy(self.meta)
        self.out = self.root / "output/_validation/test/llm_understanding.json"

    def validate(self, data):
        phase_a.validate_observations(data, self.meta, self.plan, self.photos)

    def arguments(self):
        return ["--case-dir", str(self.case), "--name", self.name, "--out", str(self.out)]

    def test_save_keeps_observations_and_source_files(self):
        before = {p.name: p.read_bytes() for p in self.case.iterdir()}
        original = copy.deepcopy(self.data)
        phase_a.save_observations(self.data, self.out, self.meta, self.plan, self.photos)
        self.assertEqual(phase_a.read_json(self.out), original)
        self.assertEqual(self.data, original)
        self.assertEqual({p.name: p.read_bytes() for p in self.case.iterdir()}, before)

    def test_import_needs_no_configuration_or_model_call(self):
        draft = self.root / "draft.json"
        draft.write_text(json.dumps(self.data, ensure_ascii=False), encoding="utf-8")
        with patch.object(phase_a, "load_config") as config, \
                patch.object(phase_a, "api_call_with_retry") as api, redirect_stdout(io.StringIO()):
            phase_a.main(self.arguments() + ["--import-json", str(draft)])
        config.assert_not_called()
        api.assert_not_called()
        self.assertEqual(phase_a.read_json(self.out), self.data)

    def test_dry_run_is_read_only_and_needs_no_connection(self):
        output = io.StringIO()
        with patch.object(phase_a, "load_config") as config, \
                patch.object(phase_a, "api_call_with_retry") as api, redirect_stdout(output):
            phase_a.main(self.arguments() + ["--dry-run"])
        config.assert_not_called()
        api.assert_not_called()
        self.assertFalse((self.root / "output").exists())
        self.assertIn(self.name, output.getvalue())
        self.assertIn("photo_02.jpg", output.getvalue())

    def test_prompt_references_resolve_and_use_dictionary_labels(self):
        prompt = phase_a.prepare_prompt(self.meta, self.plan, self.photos)
        blocks = [json.loads(block) for block in re.findall(r"```json\n(.*?)\n```", prompt, re.S)]
        identity, understanding, fields = blocks
        registry = Registry().with_resource(fields["$id"], Resource.from_contents(fields))
        Draft202012Validator(understanding, registry=registry).validate(self.data)
        schemas, _ = phase_a.load_contracts()
        for field in phase_a.LLM_FIELDS:
            self.assertEqual(fields["properties"][field], schemas["features"]["properties"][field])
        self.assertEqual(identity["_meta"], self.meta)
        self.assertNotIn("examples", understanding)
        self.assertNotIn("length_m", fields["properties"])

    def test_transport_attaches_each_image_once_in_list_order(self):
        messages = phase_a.build_messages("test rules", self.plan, self.photos, self.name, "high")
        content = messages[0]["content"]
        self.assertEqual(len(content), 4)
        self.assertEqual(content[0]["type"], "text")
        self.assertEqual([item["image_url"]["url"] for item in content[1:]],
                         [phase_a.encode_image(p) for p in [self.plan] + self.photos])

    def test_configured_generation_validates_before_saving(self):
        data = copy.deepcopy(self.data)
        data["_meta"]["model"] = "test-vision-model"
        response = {"choices": [{"message": {"content": json.dumps(data)}}]}
        with patch.object(phase_a, "load_config", return_value={"model": "test-vision-model"}), \
                patch.object(phase_a, "api_call_with_retry", return_value=response) as api, \
                redirect_stdout(io.StringIO()):
            phase_a.main(self.arguments())
        api.assert_called_once()
        self.assertEqual(phase_a.read_json(self.out), data)

    def test_bad_model_response_cannot_create_output_or_input_logs(self):
        response = {"choices": [{"message": {"content": '{"bad": 1, "bad": 2}'}}]}
        before = set(self.case.iterdir())
        with patch.object(phase_a, "load_config", return_value={"model": "test-model"}), \
                patch.object(phase_a, "api_call_with_retry", return_value=response), \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()), \
                self.assertRaises(SystemExit) as raised:
            phase_a.main(self.arguments())
        self.assertEqual(raised.exception.code, 1)
        self.assertFalse(self.out.exists())
        self.assertEqual(set(self.case.iterdir()), before)

    def test_existing_output_stops_before_network_or_config(self):
        self.out.parent.mkdir(parents=True)
        self.out.write_bytes(b"keep historical result")
        with patch.object(phase_a, "load_config") as config, \
                patch.object(phase_a, "api_call_with_retry") as api, \
                redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            phase_a.main(self.arguments())
        config.assert_not_called()
        api.assert_not_called()
        self.assertEqual(self.out.read_bytes(), b"keep historical result")

    def test_rejects_wrong_identity_version_and_example_flag(self):
        for key, value in (("case_name", "其他市-其他项目-02"), ("source_unit", "input/other/02"),
                           ("schema_version", "old"), ("is_example", True)):
            data = copy.deepcopy(self.data)
            data["_meta"][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.validate(data)

    def test_all_photos_required_even_when_excluded(self):
        data = copy.deepcopy(self.data)
        data["photos"][1].update(included=False, exclusion_reason="Duplicate view")
        data["unit_assessments"]["image_inputs"] = ["photo_01.jpg"]
        self.validate(data)
        data["photos"].pop()
        with self.assertRaisesRegex(ValueError, "photos"):
            self.validate(data)

    def test_rejects_wrong_plan_extra_photo_and_duplicate(self):
        changes = [lambda d: d["plan"].update(image="other.png"),
                   lambda d: d["photos"].append(copy.deepcopy(d["photos"][0])),
                   lambda d: d["photos"][1].update(image="photo_extra.jpg")]
        for change in changes:
            data = copy.deepcopy(self.data)
            change(data)
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.validate(data)

    def test_unknown_height_is_preserved_without_inserting_default(self):
        data = copy.deepcopy(self.data)
        for photo in data["photos"]:
            photo["height_basis"] = None
            photo["height_region"] = None
            photo["observations"]["ceiling_height_m"].update(
                value=None, status="unknown", evidence="Height relation cannot be read")
        phase_a.save_observations(data, self.out, self.meta, self.plan, self.photos)
        saved = phase_a.read_json(self.out)
        self.assertIsNone(saved["height_resolution"])
        self.assertTrue(all(p["observations"]["ceiling_height_m"]["value"] is None
                            for p in saved["photos"]))

    def test_rejects_early_height_resolution_and_invented_color_ref(self):
        data = copy.deepcopy(self.data)
        data["height_resolution"] = {
            "value_m": 3.2, "source_type": "photo_estimate",
            "image_inputs": ["photo_01.jpg", "photo_02.jpg"], "height_region": "main",
            "reason": "Synthetic median", "fallback_reason": None, "derived_fields_note": None,
        }
        with self.assertRaisesRegex(ValueError, "height_resolution"):
            self.validate(data)
        data = copy.deepcopy(self.data)
        data["unit_assessments"]["computed_colors_ref"] = "invented/colors.json"
        with self.assertRaisesRegex(ValueError, "computed_colors_ref"):
            self.validate(data)

    def test_partial_material_does_not_discard_valid_observations(self):
        data = copy.deepcopy(self.data)
        data["photos"][0]["observations"]["wall_material"].update(value=None, status="unknown")
        self.validate(data)
        self.assertTrue(data["photos"][0]["included"])
        self.assertIsNotNone(data["photos"][0]["observations"]["ceiling_height_m"]["value"])

    def test_rejects_old_format_removed_fields_and_bad_labels(self):
        bad = [lambda d: d.update(空间绝对尺度={"ceiling_height_m": 3}),
               lambda d: d["photos"][0]["observations"].update(chair_count=12),
               lambda d: d["plan"]["space_type"].update(value="通行过渡"),
               lambda d: d["photos"][0]["observations"]["openness_score"].update(value=0.6)]
        for change in bad:
            data = copy.deepcopy(self.data)
            change(data)
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.validate(data)

    def test_strict_json_parser(self):
        for text in ('{"value": 1, "value": 2}', '{"value": NaN}', '{"value": Infinity}',
                     '{"value": 1e999}', '[]', '{} {}', 'prefix {} suffix', '```json\n{}'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                data = phase_a.extract_json(text)
                self.validate(data)
        self.assertEqual(phase_a.extract_json('```json\n{"value": null}\n```'), {"value": None})

    def test_output_cannot_escape_or_target_input(self):
        for out in (self.case / "result.json", self.root / "outside.json", self.out.with_suffix(".txt")):
            with self.subTest(path=out), self.assertRaises(ValueError):
                phase_a.save_observations(self.data, out, self.meta, self.plan, self.photos)
        (self.root / "output").mkdir()
        (self.root / "output/linked").symlink_to(self.case, target_is_directory=True)
        with self.assertRaises(ValueError):
            phase_a.save_observations(self.data, self.root / "output/linked/new.json",
                                      self.meta, self.plan, self.photos)

    def test_image_discovery_includes_uppercase_and_rejects_ambiguity(self):
        (self.case / "photo_03.JPEG").write_bytes(b"fixture")
        _, photos = phase_a.find_case_images(self.case)
        self.assertEqual(len(photos), 3)
        (self.case / "plan.jpg").write_bytes(b"fixture")
        with self.assertRaises(ValueError):
            phase_a.find_case_images(self.case)

    def test_missing_all_images_and_external_links_rejected(self):
        other = self.root / "empty"
        other.mkdir()
        with self.assertRaises(ValueError):
            phase_a.find_case_images(other)
        (self.root / "secret.jpg").write_bytes(b"not a case image")
        (self.case / "photo_03.jpg").symlink_to(self.root / "secret.jpg")
        with self.assertRaises(ValueError):
            phase_a.find_case_images(self.case)

    def test_photos_only_cannot_supply_partial_plan_seats(self):
        data = copy.deepcopy(self.data)
        data["plan"]["image"] = None
        data["plan"]["space_type"].update(value=None, status="unknown")
        data["plan"]["purpose_source"] = None
        review = data["plan"]["seating_review"]
        review.update(chair_count=None, sofa_count=None)
        with self.assertRaisesRegex(ValueError, "no planar|未提供平面图"):
            phase_a.validate_observations(data, self.meta, None, self.photos)
        review["confirmed_partial"] = {"chair_count":None, "sofa_count":None}
        phase_a.validate_observations(data, self.meta, None, self.photos)

    def test_model_identifier_is_not_invented_or_empty(self):
        for model in ("", "   "):
            data = copy.deepcopy(self.data)
            data["_meta"]["model"] = model
            with self.subTest(model=model), self.assertRaises(ValueError):
                self.validate(data)
        data = copy.deepcopy(self.data)
        data["_meta"]["model"] = "invented-model"
        expected = dict(self.meta, model="configured-model")
        with self.assertRaises(ValueError):
            phase_a.validate_observations(data, expected, self.plan, self.photos)

    def test_case_name_and_input_root_must_be_explicit(self):
        with self.assertRaises(ValueError):
            phase_a.case_metadata(self.case, "北京盈科中心-05")
        with self.assertRaises(ValueError):
            phase_a.case_metadata(self.root, self.name)


if __name__ == "__main__":
    unittest.main()
