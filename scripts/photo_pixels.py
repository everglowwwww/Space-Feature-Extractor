#!/usr/bin/env python3
"""Versioned, equal-photo pixel features; no geometry or LLM estimates."""

import hashlib
import io
import os
import statistics
from importlib.metadata import version
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageCms, ImageDraw, ImageFont, ImageOps
from sklearn.cluster import KMeans
from threadpoolctl import threadpool_limits

from validate_contract import load_contracts


VERSION = "pixels-44-1"
COLOR_FIELDS = tuple(f"color_{i}_{kind}" for i in (1, 2, 3) for kind in ("hex", "pct"))
SEMANTIC_FIELDS = (
    "sem_shell_pct", "sem_floor_pct", "sem_window_door_pct", "sem_seating_pct",
    "sem_work_surface_pct", "sem_storage_pct", "sem_plant_deco_pct", "sem_lighting_pct",
)
IMAGE_FIELDS = ("cv_brightness", "cv_contrast", "cv_saturation", "cv_warmth_index")
FIELDS = COLOR_FIELDS + SEMANTIC_FIELDS + IMAGE_FIELDS
PARAMETERS = {
    "orientation": "EXIF transpose", "color_profile": "ICC to sRGB; untagged assumed sRGB",
    "resize": "long edge <=1024, no upscale, RGBA Lanczos, full frame",
    "valid_pixels": "fully opaque alpha=255; no artificial padding",
    "max_edge": 1024, "samples_per_photo_max": 4096,
    "sampling": "without replacement; equal min(4096, smallest valid image)",
    "seed": 42, "color_space": "sRGB8 Euclidean", "clusters_max": 8,
    "kmeans": {"n_init": 10, "algorithm": "lloyd", "max_iter": 300, "tol": 0.0001},
    "representative": "rounded RGB centroid; merge equal HEX, count descending then HEX ascending",
    "hsv": "OpenCV RGB2HSV uint8; H=0..179, S/V=0..255",
    "warm": "(H<30 or H>150) and S>30", "cool": "75<H<135 and S>30",
    "contrast": "population std of V within each image, ddof=0",
    "aggregation": "equal valid photo means, except pooled equal-sample colors",
}
PALETTE = np.array([
    [110, 110, 110], [210, 110, 80], [220, 192, 90], [70, 165, 220],
    [140, 95, 190], [70, 175, 165], [180, 145, 90], [75, 165, 85], [235, 210, 60],
], dtype=np.uint8)
ASSET_LAYOUT_VERSION = "photo-overlay-2-inset"
CJK_FONT_PATHS = (
    "C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/msyhbd.ttc",
    "C:/Windows/Fonts/simhei.ttf", "C:/Windows/Fonts/simsun.ttc", "C:/Windows/Fonts/simkai.ttf",
    "/System/Library/Fonts/STHeiti Medium.ttc", "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc", "/System/Library/Fonts/Supplemental/Songti.ttc",
    "/System/Library/Fonts/STHeiti Light.ttc", "/System/Library/Fonts/Supplemental/PingFang.ttc",
    "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc", "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
)


class CJKFontError(RuntimeError):
    """A review image cannot render its Chinese legend faithfully."""


def load_cjk_font(size, text):
    custom = os.environ.get("CJK_FONT_PATH")
    candidates = (custom,) if custom else CJK_FONT_PATHS
    failures = []
    for candidate in candidates:
        path = Path(os.path.expandvars(candidate)).expanduser()
        try:
            font = ImageFont.truetype(str(path), size)
            # FreeType uses the same .notdef bitmap for unsupported code points.
            missing = font.getmask("\u0378")
            missing_signature = (missing.size, bytes(missing))
            for char in sorted(set(text) - set(" \n\t")):
                glyph = font.getmask(char)
                if not glyph.getbbox() or (glyph.size, bytes(glyph)) == missing_signature:
                    raise ValueError(f"missing glyph U+{ord(char):04X}")
            return font
        except (OSError, ValueError) as exc:
            failures.append(f"{path}: {exc}")
    raise CJKFontError("No usable Chinese font for the photo legend. Set CJK_FONT_PATH to a local "
                       "CJK font (.ttf/.otf/.ttc); no font is downloaded. " + "; ".join(failures))


def photo_legend(groups, valid):
    """Use the exact per-photo group map and denominator from semantic_metrics."""
    count = int(valid.sum())
    if groups.shape != valid.shape or not count:
        raise ValueError("Invalid legend group map or valid-pixel mask.")
    if not np.isin(groups[valid], np.arange(len(PALETTE))).all():
        raise ValueError("Legend includes unknown semantic groups.")
    specs = load_contracts()[0]["features"]["properties"]
    entries = []
    for index, field in enumerate(("unmapped",) + SEMANTIC_FIELDS):
        members = int(((groups == index) & valid).sum())
        if not members:
            continue
        label = "\u672a\u6620\u5c04/\u5176\u4ed6" if index == 0 else specs[field]["title"]
        decimals = 2 if index == 0 else specs[field]["display-decimals"]
        pct = members / count * 100
        short_label = label.removesuffix("\u53ef\u89c1\u50cf\u7d20\u5360\u6bd4")
        entries.append({"group_id": index, "field": field, "label": label,
                        "rgb": PALETTE[index].tolist(), "pixel_count": members, "pct": pct,
                        "display_text": f"{short_label} {pct:.{decimals}f}%"})
    entries.sort(key=lambda entry: (entry["field"] == "unmapped", -entry["pixel_count"], entry["group_id"]))
    excluded = int(valid.size - count)
    return {"layout_version": ASSET_LAYOUT_VERSION, "source": "per_photo_valid_pixels",
            "denominator": PARAMETERS["valid_pixels"], "valid_pixel_count": count,
            "excluded_pixel_count": excluded, "entries": entries,
            "header_lines": ["\u672c\u5f20\u7167\u7247\u8bed\u4e49\u5206\u5272",
                             f"\u5206\u6bcd\uff1a\u672c\u56fe\u6709\u6548\u50cf\u7d20 {count}",
                             f"alpha=255\uff1b\u6392\u9664 {excluded} \u50cf\u7d20"]}


def overlay_with_legend(rgb, valid, groups, legend):
    lines = [entry["display_text"] for entry in legend["entries"]]
    font = load_cjk_font(14, "".join(lines))
    boxes = [font.getbbox(line) for line in lines]
    padding, swatch, gap = 10, 13, 7
    row_height = max(22, *(box[3] - box[1] + 6 for box in boxes))
    panel_width = 2 * padding + swatch + gap + max(box[2] - box[0] for box in boxes)
    panel_height = 2 * padding + row_height * len(lines)
    height, width = valid.shape
    overlay = rgb.copy()
    overlay[valid] = np.rint(0.55 * rgb[valid] + 0.45 * PALETTE[groups[valid]]).astype(np.uint8)
    canvas = Image.fromarray(overlay).convert("RGBA")
    panel = Image.new("RGBA", (panel_width, panel_height))
    draw = ImageDraw.Draw(panel)
    draw.rounded_rectangle((0, 0, panel_width - 1, panel_height - 1), radius=6, fill=(25, 25, 25, 175))
    for i, (line, box) in enumerate(zip(lines, boxes)):
        x = padding
        y = padding + i * row_height
        entry = legend["entries"][i]
        top = y + (row_height - swatch) // 2
        draw.rectangle((x, top, x + swatch - 1, top + swatch - 1),
                       fill=tuple(entry["rgb"]) + (255,), outline=(255, 255, 255, 255))
        x += swatch + gap
        draw.text((x - box[0], y + (row_height - box[3] + box[1]) // 2 - box[1]),
                  line, font=font, fill=(255, 255, 255, 255))
    # Fit only the legend when unusually small inputs cannot hold the normal panel.
    margin = min(10, min(width, height) // 32)
    panel.thumbnail((width - 2 * margin, height - 2 * margin), Image.Resampling.LANCZOS)
    canvas.alpha_composite(panel, (width - margin - panel.width, height - margin - panel.height))
    return canvas.convert("RGB")


def digest(path):
    hasher = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def prepare_image(path):
    with Image.open(path) as original:
        original_size = list(original.size)
        oriented = ImageOps.exif_transpose(original)
        profile = oriented.info.get("icc_profile")
        alpha = oriented.convert("RGBA").getchannel("A")
        if profile:
            source = ImageCms.ImageCmsProfile(io.BytesIO(profile))
            color_input = oriented if oriented.mode in ("RGB", "CMYK", "LAB") else oriented.convert("RGB")
            rgb = ImageCms.profileToProfile(color_input, source, ImageCms.createProfile("sRGB"), outputMode="RGB")
        else:
            rgb = oriented.convert("RGB")
        rgba = rgb.convert("RGBA")
        rgba.putalpha(alpha)
        rgba.thumbnail((PARAMETERS["max_edge"], PARAMETERS["max_edge"]), Image.Resampling.LANCZOS)
        pixels = np.asarray(rgba)
        valid = pixels[:, :, 3] == 255
        if not valid.any():
            raise ValueError("Image has no fully opaque valid pixels.")
        rgb_array = pixels[:, :, :3].copy()
        rgb_array[~valid] = 0
        return rgb_array, valid, {
            "original_size": original_size, "oriented_size": list(oriented.size),
            "analysis_size": list(rgba.size), "valid_pixel_count": int(valid.sum()),
            "excluded_pixel_count": int(valid.size - valid.sum()),
            "icc_profile": "converted_to_sRGB" if profile else "untagged_assumed_sRGB",
        }


def image_metrics(rgb, valid):
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)[valid].astype(np.float64)
    if not len(hsv):
        raise ValueError("No valid image pixels.")
    h, s, v = hsv.T
    warm = ((h < 30) | (h > 150)) & (s > 30)
    cool = ((h > 75) & (h < 135)) & (s > 30)
    return dict(zip(IMAGE_FIELDS, (float(v.mean()), float(v.std(ddof=0)),
                                  float(s.mean()), float((warm.mean() - cool.mean()) * 100))))


def pooled_colors(images):
    """images: ordered (name, RGB, valid-mask) tuples; input resolution has no vote."""
    features = dict.fromkeys(COLOR_FIELDS)
    if not images:
        return features, {"valid_photo_count": 0, "clusters": []}
    count = min(PARAMETERS["samples_per_photo_max"], *(int(mask.sum()) for _, _, mask in images))
    if count < 1:
        raise ValueError("No valid color samples.")
    samples = []
    for name, rgb, valid in sorted(images, key=lambda item: item[0]):
        seed = PARAMETERS["seed"] + int.from_bytes(hashlib.sha256(name.encode("utf-8")).digest()[:4], "big")
        rng = np.random.default_rng(seed)
        pixels = rgb[valid]
        samples.append(pixels[rng.choice(len(pixels), count, replace=False)])
    pooled = np.concatenate(samples).astype(np.float64)
    clusters = min(PARAMETERS["clusters_max"], len(np.unique(pooled, axis=0)))
    with threadpool_limits(limits=1):
        model = KMeans(n_clusters=clusters, random_state=PARAMETERS["seed"], **PARAMETERS["kmeans"])
        labels = model.fit_predict(pooled)
    merged = {}
    for index, center in enumerate(model.cluster_centers_):
        members = int((labels == index).sum())
        if not members:
            continue
        hex_value = "#" + "".join(f"{int(x):02X}" for x in np.rint(center))
        merged[hex_value] = merged.get(hex_value, 0) + members
    ranked = [{"hex": color, "samples": size, "pct": size / len(pooled) * 100}
              for color, size in sorted(merged.items(), key=lambda item: (-item[1], item[0]))]
    for i, cluster in enumerate(ranked[:3], 1):
        features[f"color_{i}_hex"] = cluster["hex"]
        features[f"color_{i}_pct"] = cluster["pct"]
    return features, {"valid_photo_count": len(images), "image_inputs": [p[0] for p in images],
                      "samples_per_photo": count, "sample_count": len(pooled), "clusters": ranked,
                      "denominator": "all pooled samples, including clusters outside top three"}


def semantic_groups(id2label):
    specs = load_contracts()[0]["features"]["properties"]
    reverse = {label: int(index) for index, label in id2label.items()}
    groups = {}
    for field in SEMANTIC_FIELDS:
        labels = specs[field]["semantic-labels"]
        missing = set(labels) - reverse.keys()
        if missing:
            raise ValueError(f"Model cannot implement {field}: missing {sorted(missing)}")
        groups[field] = [reverse[label] for label in labels]
    ids = [index for values in groups.values() for index in values]
    if len(ids) != len(set(ids)):
        raise ValueError("Semantic groups overlap.")
    return groups


def semantic_metrics(seg, valid, id2label):
    if seg.shape != valid.shape or not np.issubdtype(seg.dtype, np.integer) or not valid.any():
        raise ValueError("Invalid semantic map/mask dimensions or dtype.")
    if not set(np.unique(seg[valid])).issubset({int(i) for i in id2label}):
        raise ValueError("Semantic map includes unknown class IDs.")
    groups = semantic_groups(id2label)
    grouped = np.zeros(seg.shape, dtype=np.uint8)
    features = {}
    for index, (field, ids) in enumerate(groups.items(), 1):
        selected = np.isin(seg, ids) & valid
        features[field] = int(selected.sum()) / int(valid.sum()) * 100
        grouped[selected] = index
    grouped[~valid] = 255
    return features, grouped


class LocalSegmenter:
    """Load one complete local checkpoint; never download or use random missing weights."""

    def __init__(self, model_dir, device="cpu"):
        import torch
        from transformers import AutoImageProcessor, Mask2FormerForUniversalSegmentation

        model_dir = Path(model_dir).resolve()
        if not model_dir.is_dir():
            raise ValueError("A complete local model directory is required.")
        torch.set_num_threads(4)
        torch.manual_seed(42)
        self.processor = AutoImageProcessor.from_pretrained(str(model_dir), use_fast=False, local_files_only=True)
        self.model, loading = Mask2FormerForUniversalSegmentation.from_pretrained(
            str(model_dir), local_files_only=True, output_loading_info=True)
        if any(loading.get(key) for key in ("missing_keys", "unexpected_keys", "mismatched_keys", "error_msgs")):
            raise ValueError(f"Checkpoint loading is incomplete: {loading}")
        self.model.to(device).eval()
        self.device = device
        self.id2label = self.model.config.id2label
        if any(not 0 <= int(index) < 255 for index in self.id2label):
            raise ValueError("Semantic PNG format requires class IDs 0..254; 255 is reserved for excluded pixels.")
        self.groups = semantic_groups(self.id2label)
        files = [p for p in model_dir.iterdir() if p.is_file() and p.suffix in (".json", ".bin", ".safetensors")]
        self.metadata = {
            "model_directory_name": model_dir.name, "device": device,
            "torch_threads": 4, "loading_info": loading,
            "files_sha256": {p.name: digest(p) for p in sorted(files)},
            "id2label": self.id2label, "group_ids": self.groups,
            "processor": self.processor.to_dict(),
        }

    def predict(self, rgb):
        import torch

        inputs = self.processor(images=Image.fromarray(rgb), return_tensors="pt")
        with torch.inference_mode():
            outputs = self.model(**{key: value.to(self.device) for key, value in inputs.items()})
        seg = self.processor.post_process_semantic_segmentation(outputs, target_sizes=[rgb.shape[:2]])[0]
        return seg.cpu().numpy().astype(np.int32)


def save_assets(out, index, rgb, valid, seg=None, groups=None, debug_images=False):
    out = Path(out)
    prefix = f"photo_{index:02d}"
    images = {"analysis_rgb": Image.fromarray(rgb)}
    if seg is not None:
        images["overlay"] = overlay_with_legend(rgb, valid, groups, photo_legend(groups, valid))
        if debug_images:
            raw = seg.astype(np.uint8)
            raw[~valid] = 255
            images.update(semantic=Image.fromarray(raw), groups=Image.fromarray(groups))
    if debug_images:
        images["valid_mask"] = Image.fromarray(valid.astype(np.uint8) * 255)
    files = {kind: f"{prefix}_{'analysis' if kind == 'analysis_rgb' else kind}.png" for kind in images}
    for kind, image in images.items():
        image.save(out / files[kind])
    return files


def analyze_photos(data, case_dir, out, model_dir, device="cpu", segmenter=None, *, debug_images=False):
    """Caller validates unit inventory and reserves a new output directory first."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    features, provenance = dict.fromkeys(FIELDS), {}
    records, prepared, issues = [], [], []
    model_error = None
    if any(p["included"] for p in data["photos"]) and segmenter is None:
        try:
            segmenter = LocalSegmenter(model_dir, device)
        except (ImportError, OSError, ValueError, RuntimeError) as exc:
            model_error = f"{type(exc).__name__}: {exc}"
            issues.append({"code": "segmentation_model_failed", "fields": list(SEMANTIC_FIELDS), "reason": model_error})
    for i, photo in enumerate(sorted(data["photos"], key=lambda item: item["image"]), 1):
        record = {"image": photo["image"], "included": photo["included"], "status": "excluded",
                  "reason": photo["exclusion_reason"], "metrics": None, "semantics": None, "assets": {}}
        records.append(record)
        if not photo["included"]:
            continue
        path = Path(case_dir) / photo["image"]
        try:
            rgb, valid, prep = prepare_image(path)
            record.update({"status": "processed", "sha256": digest(path), "preprocessing": prep,
                           "metrics": image_metrics(rgb, valid)})
            prepared.append((photo["image"], rgb, valid))
        except (OSError, ValueError, ImageCms.PyCMSError) as exc:
            record.update(status="failed", reason=f"{type(exc).__name__}: {exc}")
            issues.append({"code": "image_failed", "image": photo["image"], "fields": list(FIELDS), "reason": record["reason"]})
            continue
        seg, groups = None, None
        try:
            if segmenter is None:
                raise ValueError(model_error or "No segmentation model available.")
            seg = segmenter.predict(rgb)
            semantics, groups = semantic_metrics(seg, valid, segmenter.id2label)
            record["semantics"] = semantics
        except (OSError, ValueError, RuntimeError) as exc:
            seg, groups = None, None
            record["segmentation_error"] = f"{type(exc).__name__}: {exc}"
            issues.append({"code": "segmentation_failed", "image": photo["image"],
                           "fields": list(SEMANTIC_FIELDS), "reason": record["segmentation_error"]})
        if groups is not None:
            record["legend"] = photo_legend(groups, valid)
        try:
            record["assets"] = save_assets(out, i, rgb, valid, seg, groups, debug_images=debug_images)
        except CJKFontError as exc:
            record["assets"] = save_assets(out, i, rgb, valid, debug_images=debug_images)
            record["overlay_error"] = str(exc)
            issues.append({"code": "overlay_failed", "image": photo["image"],
                           "fields": [], "reason": str(exc)})
    try:
        color_features, colors = pooled_colors(prepared)
        features.update(color_features)
    except (ValueError, RuntimeError) as exc:
        colors = {"valid_photo_count": 0, "clusters": [], "error": str(exc)}
        issues.append({"code": "colors_failed", "fields": list(COLOR_FIELDS), "reason": str(exc)})
    for field in COLOR_FIELDS:
        provenance[field] = {"method": "pooled_equal_sample_cluster", **colors}
    for group, keys in (("metrics", IMAGE_FIELDS), ("semantics", SEMANTIC_FIELDS)):
        valid_records = [r for r in records if r[group] is not None]
        for key in keys:
            if valid_records:
                features[key] = statistics.mean(r[group][key] for r in valid_records)
            provenance[key] = {"method": "per_photo_mean", "valid_photo_count": len(valid_records),
                               "image_inputs": [r["image"] for r in valid_records]}
    for key, value in features.items():
        if value is None:
            issues.append({"code": "no_valid_pixel_result", "fields": [key],
                           "reason": "No usable result, or fewer than three distinct color clusters; not replaced by zero."})
    return {
        "_meta": {"schema_version": VERSION, "feature_version": load_contracts()[0]["features"]["version"],
                  "case_name": data["_meta"]["case_name"], "source_unit": data["_meta"]["source_unit"],
                  "packages": {p: version(p) for p in ("numpy", "Pillow", "opencv-python-headless", "scikit-learn")}},
        "parameters": PARAMETERS, "features": features, "field_provenance": provenance,
        "field_status": {key: "computed" if value is not None else "unavailable" for key, value in features.items()},
        "photos": records, "model": segmenter.metadata if segmenter else None,
        "group_legend": {str(i): {"field": key, "rgb": PALETTE[i].tolist()}
                         for i, key in enumerate(("unmapped",) + SEMANTIC_FIELDS)},
        "invalid_pixel_id": 255, "review_required": issues,
        "execution_ok": not any(i["code"].endswith("failed") for i in issues),
    }
