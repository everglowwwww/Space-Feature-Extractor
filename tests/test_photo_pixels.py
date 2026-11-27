"""Deterministic pixel math and failure tests; model accuracy needs visual review."""

import copy
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import photo_pixels as pixels
from validate_contract import load_contracts


def label_map():
    labels = [label for spec in load_contracts()[0]["features"]["properties"].values()
              for label in spec.get("semantic-labels", [])] + ["curtain", "blind", "person"]
    return dict(enumerate(labels))


class FakeSegmenter:
    def __init__(self, fail=False):
        self.id2label = label_map()
        self.metadata = {"test_only": True}
        self.fail = fail

    def predict(self, rgb):
        if self.fail:
            raise RuntimeError("Synthetic inference failure")
        return np.zeros(rgb.shape[:2], dtype=np.int32)


class PixelTests(unittest.TestCase):
    def test_preprocess_alpha_no_upscale_full_frame(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "image.png"
            image = np.array([[[255, 0, 0, 255], [0, 255, 0, 0], [0, 0, 255, 128]]], dtype=np.uint8)
            Image.fromarray(image).save(path)
            rgb, valid, info = pixels.prepare_image(path)
            self.assertEqual(info["analysis_size"], [3, 1])
            self.assertEqual(int(valid.sum()), 1)
            self.assertEqual(pixels.image_metrics(rgb, valid)["cv_warmth_index"], 100)

    def test_preprocess_orientation_and_resize(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "image.jpg"
            image = Image.new("RGB", (2048, 1024), (25, 50, 75))
            exif = Image.Exif(); exif[274] = 6
            image.save(path, exif=exif)
            _, valid, info = pixels.prepare_image(path)
            self.assertEqual(info["oriented_size"], [1024, 2048])
            self.assertEqual(info["analysis_size"], [512, 1024])
            self.assertTrue(valid.all())

    def test_all_transparent_fails_instead_of_black(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "image.png"
            Image.new("RGBA", (3, 3), (10, 20, 30, 0)).save(path)
            with self.assertRaises(ValueError): pixels.prepare_image(path)

    def test_invalid_icc_is_not_silently_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "image.png"
            Image.new("RGB", (2, 2)).save(path, icc_profile=b"not a color profile")
            with self.assertRaises(OSError): pixels.prepare_image(path)

    def test_hsv_population_std_and_neutral_denominator(self):
        rgb = np.array([[[255, 0, 0], [0, 0, 255], [0, 0, 0], [255, 255, 255]]], dtype=np.uint8)
        result = pixels.image_metrics(rgb, np.ones((1, 4), dtype=bool))
        self.assertEqual(result["cv_brightness"], 191.25)
        self.assertEqual(result["cv_saturation"], 127.5)
        self.assertEqual(result["cv_contrast"], float(np.std([255, 255, 0, 255])))
        self.assertEqual(result["cv_warmth_index"], 0)

    def test_color_resolution_has_no_extra_weight_and_ties_stable(self):
        red = np.full((2, 2, 3), (255, 0, 0), dtype=np.uint8)
        blue = np.full((20, 20, 3), (0, 0, 255), dtype=np.uint8)
        result, details = pixels.pooled_colors([("red", red, np.ones((2, 2), bool)),
                                                ("blue", blue, np.ones((20, 20), bool))])
        self.assertEqual(result["color_1_pct"], 50)
        self.assertEqual(result["color_2_pct"], 50)
        self.assertEqual(result["color_1_hex"], "#0000FF")
        self.assertIsNone(result["color_3_hex"])
        self.assertIsNone(result["color_3_pct"])
        self.assertEqual(details["samples_per_photo"], 4)

    def test_top_three_not_renormalized(self):
        rgb = np.array([[[0,0,0], [255,0,0], [0,255,0], [0,0,255]]], dtype=np.uint8)
        result, details = pixels.pooled_colors([("a", rgb, np.ones((1, 4), bool))])
        self.assertEqual(sum(result[f"color_{i}_pct"] for i in (1,2,3)), 75)
        self.assertEqual(len(details["clusters"]), 4)

    def test_color_determinism_and_photo_order(self):
        rng = np.random.default_rng(5)
        a, b = (rng.integers(0, 256, (80, 80, 3), dtype=np.uint8) for _ in range(2))
        images = [("a", a, np.ones((80, 80), bool)), ("b", b, np.ones((80, 80), bool))]
        self.assertEqual(pixels.pooled_colors(images)[0], pixels.pooled_colors(images[::-1])[0])

    def test_semantic_unmapped_pixels_still_in_denominator(self):
        labels = label_map()
        reverse = {label: key for key, label in labels.items()}
        seg = np.array([[reverse[k] for k in ("wall", "rug", "blind", "curtain")]])
        features, groups = pixels.semantic_metrics(seg, np.ones((1, 4), bool), labels)
        self.assertEqual(features["sem_shell_pct"], 25)
        self.assertEqual(features["sem_floor_pct"], 25)
        self.assertEqual(features["sem_window_door_pct"], 0)
        self.assertEqual(sum(features.values()), 50)
        self.assertEqual(groups.tolist(), [[1, 2, 0, 0]])

    def test_semantic_invalid_mask_shape_class_and_dictionary(self):
        for seg, valid, labels in ((np.array([[999]]), np.ones((1,1), bool), label_map()),
                                    (np.array([[0]]), np.ones((2,2), bool), label_map()),
                                    (np.array([[0.0]]), np.ones((1,1), bool), label_map()),
                                    (np.array([[0]]), np.ones((1,1), bool), {0:"wall"})):
            with self.subTest(seg=seg), self.assertRaises(ValueError): pixels.semantic_metrics(seg, valid, labels)

    def test_semantic_transparency_excluded(self):
        result, grouped = pixels.semantic_metrics(np.array([[0, 999]]), np.array([[True, False]]), label_map())
        self.assertEqual(result["sem_shell_pct"], 100)
        self.assertEqual(grouped[0, 1], 255)

    def analyze(self, fail=False, invalid=False, *, debug_images=False):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        Image.new("RGB", (2, 2), (0, 0, 0)).save(root / "photo_01.png")
        Image.new("RGB", (20, 20), (255, 255, 255)).save(root / "photo_02.png")
        if invalid: (root / "photo_02.png").write_bytes(b"invalid")
        data = {"_meta": {"case_name":"synthetic", "source_unit":"synthetic"},
                "photos": [{"image":f"photo_{i:02d}.png", "included":True, "exclusion_reason":None} for i in (1,2)]}
        return pixels.analyze_photos(data, root, root / "review", None, "cpu", FakeSegmenter(fail),
                                     debug_images=debug_images)

    def test_debug_option_and_positional_segmenter_preserve_all_18_fields(self):
        default = self.analyze()
        debug = self.analyze(debug_images=True)
        self.assertEqual(len(default["features"]), 18)
        self.assertEqual(default["features"], debug["features"])
        self.assertEqual(default["field_provenance"], debug["field_provenance"])
        self.assertEqual(default["parameters"], debug["parameters"])
        self.assertEqual(default["_meta"]["schema_version"], "pixels-44-1")
        for normal, verbose in zip(default["photos"], debug["photos"]):
            self.assertEqual(set(normal["assets"]), {"analysis_rgb", "overlay"})
            self.assertEqual(set(verbose["assets"]), {"analysis_rgb", "overlay", "semantic", "groups", "valid_mask"})
            self.assertEqual(normal["legend"], verbose["legend"])

    def test_missing_font_records_failure_without_changing_pixel_fields(self):
        baseline = self.analyze()
        with patch.dict(os.environ, {"CJK_FONT_PATH": ""}), patch.object(pixels, "CJK_FONT_PATHS", ()):
            result = self.analyze()
        self.assertFalse(result["execution_ok"])
        self.assertEqual(result["features"], baseline["features"])
        self.assertEqual(result["field_provenance"], baseline["field_provenance"])
        issues = [issue for issue in result["review_required"] if issue["code"] == "overlay_failed"]
        self.assertEqual(len(issues), 2)
        for record, issue in zip(result["photos"], issues):
            self.assertIn("CJK_FONT_PATH", record["overlay_error"])
            self.assertIn("No usable Chinese font", issue["reason"])
            self.assertEqual(set(record["assets"]), {"analysis_rgb"})
            self.assertEqual(record["legend"]["entries"][0]["pct"], 100)

    def test_equal_photo_metrics_not_global_pooled_std(self):
        result = self.analyze()
        self.assertEqual(result["features"]["cv_brightness"], 127.5)
        self.assertEqual(result["features"]["cv_contrast"], 0)
        self.assertEqual(result["features"]["sem_shell_pct"], 100)
        self.assertTrue(result["execution_ok"])
        self.assertIn("overlay", result["photos"][0]["assets"])

    def test_segmentation_failure_is_null_not_zero_and_other_fields_continue(self):
        result = self.analyze(fail=True)
        self.assertFalse(result["execution_ok"])
        self.assertTrue(all(result["features"][key] is None for key in pixels.SEMANTIC_FIELDS))
        self.assertEqual(result["features"]["cv_brightness"], 127.5)
        self.assertEqual(result["field_provenance"]["sem_floor_pct"]["valid_photo_count"], 0)

    def test_failed_image_excluded_not_zero_in_average(self):
        result = self.analyze(invalid=True)
        self.assertFalse(result["execution_ok"])
        self.assertEqual(result["features"]["cv_brightness"], 0)
        self.assertEqual(result["field_provenance"]["cv_brightness"]["valid_photo_count"], 1)

    def test_excluded_photos_not_processed_or_model_loaded(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(pixels, "LocalSegmenter") as model:
            data = {"_meta":{"case_name":"synthetic", "source_unit":"synthetic"},
                    "photos":[{"image":"absent.jpg", "included":False, "exclusion_reason":"duplicate"}]}
            result = pixels.analyze_photos(data, Path(tmp), Path(tmp) / "review", None)
            model.assert_not_called()
            self.assertTrue(all(value is None for value in result["features"].values()))

    def test_model_loading_failure_preserves_image_calculations(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(pixels, "LocalSegmenter", side_effect=ValueError("missing weights")):
            root = Path(tmp)
            Image.new("RGB", (2, 2), (70, 70, 70)).save(root / "photo_01.jpg")
            data = {"_meta":{"case_name":"synthetic", "source_unit":"synthetic"},
                    "photos":[{"image":"photo_01.jpg", "included":True, "exclusion_reason":None}]}
            result = pixels.analyze_photos(data, root, root / "review", root / "missing")
            self.assertFalse(result["execution_ok"])
            self.assertIsNone(result["features"]["sem_shell_pct"])
            self.assertEqual(result["features"]["cv_brightness"], 70)
            self.assertEqual(result["review_required"][0]["code"], "segmentation_model_failed")


class AssetTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.labels = label_map()
        self.reverse = {label: index for index, label in self.labels.items()}
        self.rgb = (np.arange(18, dtype=np.uint8) * 13).reshape(2, 3, 3)
        self.valid = np.array([[True, True, True], [True, True, False]])
        self.seg = np.array([[self.reverse[k] for k in ("wall", "rug", "blind")],
                             [self.reverse["curtain"], self.reverse["wall"], 999]], dtype=np.int32)
        self.metrics, self.groups = pixels.semantic_metrics(self.seg, self.valid, self.labels)

    def test_default_only_two_pngs_and_returns_basenames(self):
        files = pixels.save_assets(self.root, 7, self.rgb, self.valid, self.seg, self.groups)
        self.assertEqual(files, {"analysis_rgb": "photo_07_analysis.png", "overlay": "photo_07_overlay.png"})
        self.assertEqual({path.name for path in self.root.iterdir()}, set(files.values()))
        with Image.open(self.root / files["analysis_rgb"]) as image:
            np.testing.assert_array_equal(np.asarray(image), self.rgb)

    def test_debug_only_adds_three_lossless_maps(self):
        normal_dir, debug_dir = self.root / "normal", self.root / "debug"
        normal_dir.mkdir()
        debug_dir.mkdir()
        original_seg, original_groups, original_rgb = self.seg.copy(), self.groups.copy(), self.rgb.copy()
        default = pixels.save_assets(normal_dir, 1, self.rgb, self.valid, self.seg, self.groups)
        debug = pixels.save_assets(debug_dir, 1, self.rgb, self.valid, self.seg, self.groups, debug_images=True)
        self.assertEqual(set(debug), {"analysis_rgb", "overlay", "semantic", "groups", "valid_mask"})
        self.assertEqual({path.name for path in debug_dir.iterdir()}, set(debug.values()))
        for kind, basename in default.items():
            self.assertEqual((normal_dir / basename).read_bytes(), (debug_dir / debug[kind]).read_bytes())
        raw = self.seg.astype(np.uint8)
        raw[~self.valid] = 255
        for kind, expected in (("semantic", raw), ("groups", self.groups),
                               ("valid_mask", self.valid.astype(np.uint8) * 255)):
            with Image.open(debug_dir / debug[kind]) as image:
                np.testing.assert_array_equal(np.asarray(image), expected)
        np.testing.assert_array_equal(self.seg, original_seg)
        np.testing.assert_array_equal(self.groups, original_groups)
        np.testing.assert_array_equal(self.rgb, original_rgb)

    def test_overlay_keeps_canvas_and_blend_outside_bottom_right_legend(self):
        rgb = np.tile(self.rgb, (200, 200, 1))
        valid = np.tile(self.valid, (200, 200))
        groups = np.tile(self.groups, (200, 200))
        image = pixels.overlay_with_legend(rgb, valid, groups, pixels.photo_legend(groups, valid))
        self.assertEqual(image.size, (600, 400))
        expected = rgb.copy()
        expected[valid] = np.rint(0.55 * rgb[valid] + 0.45 * pixels.PALETTE[groups[valid]]).astype(np.uint8)
        changed = np.any(np.asarray(image) != expected, axis=2)
        y, x = np.where(changed)
        self.assertGreater(x.min(), 300)
        self.assertGreater(y.min(), 200)
        self.assertLess(x.max(), 590)
        self.assertLess(y.max(), 390)
        np.testing.assert_array_equal(np.asarray(image)[:200], expected[:200])

    def test_legend_uses_contract_titles_and_this_photo_valid_denominator(self):
        legend = pixels.photo_legend(self.groups, self.valid)
        specs = load_contracts()[0]["features"]["properties"]
        entries = {entry["field"]: entry for entry in legend["entries"]}
        self.assertEqual(legend["source"], "per_photo_valid_pixels")
        self.assertEqual(legend["denominator"], pixels.PARAMETERS["valid_pixels"])
        self.assertEqual(legend["valid_pixel_count"], 5)
        self.assertEqual(legend["excluded_pixel_count"], 1)
        self.assertEqual(set(entries), {"sem_shell_pct", "sem_floor_pct", "unmapped"})
        self.assertEqual(sum(entry["pixel_count"] for entry in entries.values()), 5)
        self.assertEqual(sum(entry["pct"] for entry in entries.values()), 100)
        self.assertEqual(entries["unmapped"]["label"], "\u672a\u6620\u5c04/\u5176\u4ed6")
        self.assertEqual(entries["unmapped"]["pct"], 40)
        for field in ("sem_shell_pct", "sem_floor_pct"):
            entry = entries[field]
            self.assertEqual(entry["label"], specs[field]["title"])
            self.assertEqual(entry["pct"], self.metrics[field])
            short = specs[field]["title"].removesuffix("\u53ef\u89c1\u50cf\u7d20\u5360\u6bd4")
            self.assertEqual(entry["display_text"], f"{short} {self.metrics[field]:.2f}%")
            self.assertEqual(entry["rgb"], pixels.PALETTE[entry["group_id"]].tolist())
        json.dumps(legend)

    def test_all_nine_groups_have_compact_labels_and_unclipped_inset_legend(self):
        ids = [ids[0] for ids in pixels.semantic_groups(self.labels).values()] + [self.reverse["person"]]
        seg = np.tile(np.array([ids], dtype=np.int32), (400, 80))
        valid = np.ones(seg.shape, dtype=bool)
        rgb = np.full((*seg.shape, 3), 160, dtype=np.uint8)
        metrics, groups = pixels.semantic_metrics(seg, valid, self.labels)
        legend = pixels.photo_legend(groups, valid)
        self.assertEqual(len(legend["entries"]), 9)
        for entry in legend["entries"]:
            if entry["field"] != "unmapped":
                self.assertEqual(entry["pct"], metrics[entry["field"]])
        drawn = []
        original_text = ImageDraw.ImageDraw.text

        def track_text(draw, position, text, *args, **kwargs):
            drawn.append((text, draw.textbbox(position, text, font=kwargs["font"]), kwargs["font"].size))
            return original_text(draw, position, text, *args, **kwargs)

        with patch.object(ImageDraw.ImageDraw, "text", new=track_text):
            image = pixels.overlay_with_legend(rgb, valid, groups, legend)
        self.assertEqual(image.size, (720, 400))
        self.assertEqual([text for text, _, _ in drawn], [entry["display_text"] for entry in legend["entries"]])
        previous_bottom = 0
        for _, (left, top, right, bottom), size in drawn:
            self.assertEqual(size, 14)
            self.assertGreaterEqual(left, 30)
            self.assertGreaterEqual(top, previous_bottom)
            self.assertLess(right, 250)
            self.assertLess(bottom, 220)
            previous_bottom = bottom
        panel = np.asarray(image)[170:390, 450:710]
        for entry in legend["entries"]:
            self.assertGreaterEqual(int(np.all(panel == entry["rgb"], axis=2).sum()), 11 * 11)

    def test_portrait_landscape_and_tiny_images_keep_exact_dimensions(self):
        for width, height in ((720, 400), (400, 720), (300, 150), (150, 300), (3, 2), (1, 1)):
            with self.subTest(size=(width, height)):
                groups = np.arange(width * height, dtype=np.uint8).reshape(height, width) % 9
                valid = np.ones(groups.shape, dtype=bool)
                rgb = np.full((height, width, 3), 100, dtype=np.uint8)
                image = pixels.overlay_with_legend(rgb, valid, groups, pixels.photo_legend(groups, valid))
                self.assertEqual(image.size, (width, height))

    def test_legend_sorts_categories_by_share_and_keeps_other_last(self):
        legend = pixels.photo_legend(self.groups, self.valid)
        self.assertEqual(legend["entries"][-1]["field"], "unmapped")
        counts = [entry["pixel_count"] for entry in legend["entries"][:-1]]
        self.assertEqual(counts, sorted(counts, reverse=True))

    def test_nonzero_categories_are_not_dropped_by_threshold(self):
        groups = np.ones((1, 1000), dtype=np.uint8)
        groups[0, 0] = 0
        legend = pixels.photo_legend(groups, np.ones(groups.shape, dtype=bool))
        other = next(entry for entry in legend["entries"] if entry["field"] == "unmapped")
        self.assertEqual(other["pixel_count"], 1)
        self.assertEqual(other["pct"], 0.1)
        self.assertTrue(other["display_text"].endswith("0.10%"))

    def test_photo_records_never_substitute_unit_mean_for_legend(self):
        rgba = np.concatenate((self.rgb, (self.valid.astype(np.uint8) * 255)[..., None]), axis=2)
        Image.fromarray(rgba).save(self.root / "photo_01.png")
        Image.new("RGB", (20, 20), (50, 80, 90)).save(self.root / "photo_02.png")
        data = {"_meta": {"case_name": "synthetic", "source_unit": "synthetic"},
                "photos": [{"image": f"photo_{i:02d}.png", "included": True, "exclusion_reason": None}
                           for i in (1, 2)]}
        segmenter = FakeSegmenter()
        with patch.object(segmenter, "predict", side_effect=[self.seg, np.zeros((20, 20), dtype=np.int32)]):
            result = pixels.analyze_photos(data, self.root, self.root / "review", None, "cpu", segmenter)
        self.assertTrue(result["execution_ok"])
        self.assertEqual(result["features"]["sem_shell_pct"], 70)
        for record, expected in zip(result["photos"], (40, 100)):
            legend = record["legend"]
            shell = next(entry for entry in legend["entries"] if entry["field"] == "sem_shell_pct")
            self.assertEqual(shell["pct"], expected)
            self.assertEqual(shell["pct"], record["semantics"]["sem_shell_pct"])
            self.assertEqual(legend["valid_pixel_count"], record["preprocessing"]["valid_pixel_count"])
            for name in record["assets"].values():
                self.assertEqual(Path(name).name, name)
                self.assertTrue((self.root / "review" / name).is_file())

    def test_no_segmentation_produces_no_misleading_overlay(self):
        files = pixels.save_assets(self.root, 1, self.rgb, self.valid)
        self.assertEqual(set(files), {"analysis_rgb"})
        self.assertEqual(len(list(self.root.iterdir())), 1)

    def test_missing_font_raises_explicitly_before_writing_assets(self):
        with patch.dict(os.environ, {"CJK_FONT_PATH": ""}), patch.object(pixels, "CJK_FONT_PATHS", ()):
            with self.assertRaisesRegex(pixels.CJKFontError, "CJK_FONT_PATH"):
                pixels.save_assets(self.root, 1, self.rgb, self.valid, self.seg, self.groups)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_custom_font_path_is_used_and_validated(self):
        text = "\u672a\u6620\u5c04/\u5176\u4ed6"
        font = pixels.load_cjk_font(18, text)
        custom = self.root / "custom-cjk.ttc"
        custom.write_bytes(Path(font.path).read_bytes())
        with patch.dict(os.environ, {"CJK_FONT_PATH": str(custom)}), patch.object(pixels, "CJK_FONT_PATHS", ()):
            selected = pixels.load_cjk_font(18, text)
            self.assertEqual(Path(selected.path), custom)
            files = pixels.save_assets(self.root, 1, self.rgb, self.valid, self.seg, self.groups)
            self.assertTrue((self.root / files["overlay"]).is_file())

    def test_invalid_custom_font_does_not_silently_use_system_font(self):
        for path in (self.root / "missing.ttf", self.root / "broken.ttf"):
            if path.name == "broken.ttf":
                path.write_bytes(b"not a font")
            with self.subTest(path=path), patch.dict(os.environ, {"CJK_FONT_PATH": str(path)}):
                with self.assertRaisesRegex(pixels.CJKFontError, "CJK_FONT_PATH"):
                    pixels.load_cjk_font(18, "\u4e2d\u6587")

    def test_latin_only_font_is_rejected_instead_of_drawing_missing_glyphs(self):
        latin = ImageFont.load_default(size=18)
        with patch.dict(os.environ, {"CJK_FONT_PATH": "latin.ttf"}), \
                patch.object(pixels.ImageFont, "truetype", return_value=latin):
            with self.assertRaisesRegex(pixels.CJKFontError, "missing glyph"):
                pixels.load_cjk_font(18, "\u4e2d\u6587")


if __name__ == "__main__":
    unittest.main()
