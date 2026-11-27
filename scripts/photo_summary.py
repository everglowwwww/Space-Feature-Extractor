#!/usr/bin/env python3
"""Aggregate reviewed photo observations; never overwrite phase-A evidence.

This is a 12-field intermediate result, not the final 44-field features file.
Pixel color, semantic segmentation and image metrics are separate modules.
"""

import argparse
import copy
import hashlib
import json
import statistics
from pathlib import Path

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

from llm_phase_a import (case_metadata, check_output_path, find_case_images,
                         validate_observations)
from validate_contract import load_contracts, read_json, validate


ROOT = Path(__file__).resolve().parents[1]
VERSION = "photo-44-2"
FIELDS = (
    "ceiling_height_m", "volume_m3", "height_width_ratio", "floor_material",
    "wall_material", "ceiling_material", "color_scheme", "lighting_type",
    "num_visible_lights", "estimated_illuminance_lux", "openness_score", "privacy_score",
)
MATERIALS = ("floor_material", "wall_material", "ceiling_material")
MEANS = ("num_visible_lights", "openness_score", "privacy_score")
HEIGHT = "ceiling_height_m"
DEFAULT_NOTE = "基于默认净高计算"


def usable_photos(data, field):
    included, excluded = [], []
    for photo in data["photos"]:
        obs = photo["observations"][field]
        if photo["included"] and obs["status"] == "usable":
            included.append(photo)
        else:
            excluded.append({"image": photo["image"], "status": obs["status"],
                             "reason": obs["evidence"] if photo["included"]
                             else photo["exclusion_reason"]})
    return included, excluded


def resolve_height(data, region=None, basis=None, fallback_reason=None):
    """Select a region, not a preferred photo; preserve every raw estimate."""
    if (region is not None or fallback_reason is not None) and not (basis or "").strip():
        raise ValueError("Explicit height selection/fallback reason requires --height-basis.")
    if basis is not None and region is None and fallback_reason is None:
        raise ValueError("Height basis requires a region or an explicit fallback reason.")
    if region is not None and fallback_reason is not None:
        raise ValueError("Cannot select a height region and request a fallback together.")
    if fallback_reason not in (None, "extraction_failed", "obviously_erroneous_or_deviated"):
        raise ValueError("Unknown height fallback reason.")
    photos, excluded = usable_photos(data, HEIGHT)
    regions = {}
    for photo in photos:
        regions.setdefault(photo["height_region"], []).append(photo)
    summaries = {key: {"image_inputs": [p["image"] for p in group],
                       "values_m": [p["observations"][HEIGHT]["value"] for p in group],
                       "median_m": statistics.median(p["observations"][HEIGHT]["value"] for p in group)}
                 for key, group in sorted(regions.items())}
    if fallback_reason is not None and photos:
        raise ValueError("Usable photo heights exist; review erroneous observations before fallback.")
    if region is not None and region not in regions:
        raise ValueError("Selected height region has no usable estimates; do not override other valid regions.")
    if not photos:
        return {
            "value_m": 3.0, "source_type": "default_assumption", "image_inputs": [],
            "height_region": None, "reason": basis or "没有有效净高观察；仅在单元汇总时使用3.0m假设，原始观察保留。",
            "fallback_reason": fallback_reason or "extraction_failed", "derived_fields_note": DEFAULT_NOTE,
        }, summaries, excluded
    if region is None and len(regions) > 1:
        return None, summaries, excluded
    selected = region or next(iter(regions))
    summary = summaries[selected]
    for other, group in regions.items():
        if other != selected:
            excluded.extend({"image": p["image"], "status": "usable",
                             "reason": f"不同高度区域：{other}；未与{selected}混合。"} for p in group)
    return {
        "value_m": summary["median_m"], "source_type": "photo_estimate",
        "image_inputs": summary["image_inputs"], "height_region": selected,
        "reason": basis or "同一近似等高区域的全部有效照片估计取中位数。",
        "fallback_reason": None, "derived_fields_note": None,
    }, summaries, excluded


def aggregate(data, geometry=None, *, height_region=None, height_basis=None, fallback_reason=None):
    """Pure aggregation. Disk/source binding is enforced by summarize_files."""
    validate(data, "understanding")
    if data["height_resolution"] is not None:
        raise ValueError("Use raw phase-A observations with height_resolution=null, not a previous aggregate.")
    schemas, registry = load_contracts()
    specs = schemas["features"]["properties"]
    geometry = dict(geometry) if geometry is not None else {}
    if not set(geometry) <= {"net_area_m2", "width_m"}:
        raise ValueError("Photo derivatives consume only reviewed net_area_m2 and width_m.")
    for key, value in geometry.items():
        Draft202012Validator(specs[key]).validate(value)
    json.dumps(geometry, allow_nan=False)
    features = dict.fromkeys(FIELDS)
    provenance, issues = {}, []

    def issue(code, fields, reason):
        issues.append({"code": code, "fields": fields, "reason": reason})

    for field in MATERIALS + ("lighting_type",) + MEANS + ("estimated_illuminance_lux",):
        photos, excluded = usable_photos(data, field)
        values = [p["observations"][field]["value"] for p in photos]
        if values:
            if field in MATERIALS:
                present = {label for value in values for label in value.split("+")}
                value = "+".join(label for label in specs[field]["labels"] if label in present)
            elif field == "lighting_type":
                present = {label for labels in values for label in labels}
                value = [label for label in specs[field]["items"]["enum"] if label in present]
            elif field in MEANS:
                value = statistics.mean(values)
            else:
                value = statistics.median(values)
            features[field] = value
        else:
            issue("no_usable_observation", [field], "无有效照片观察，不以0或空列表替代未知。")
        provenance[field] = {
            "method": specs[field]["aggregation"], "valid_photo_count": len(photos),
            "image_inputs": [p["image"] for p in photos], "excluded": excluded,
        }
        if field == "estimated_illuminance_lux":
            provenance[field].update({
                "source_type": "llm_subjective_estimate",
                "measurement_verified": False,
                "scope": "visible_activity_surfaces_only",
                "observations": [{"image": p["image"], "observation": copy.deepcopy(p["observations"][field])}
                                 for p in photos],
                "note": "主观照度粗估的照片中位数，非实测、未经光度校准，不代表全空间平均照度。",
            })

    assessment = data["unit_assessments"]
    color = assessment["color_scheme"]
    if color["status"] == "usable":
        features["color_scheme"] = color["value"]
    else:
        issue("color_scheme_unresolved", ["color_scheme"], color["evidence"])
    provenance["color_scheme"] = {
        "method": "collection_assessment", "valid_photo_count": len(assessment["image_inputs"])
        if color["status"] == "usable" else 0,
        "image_inputs": assessment["image_inputs"], "status": color["status"],
        "computed_colors_ref": assessment["computed_colors_ref"],
    }

    resolution, regions, excluded = resolve_height(data, height_region, height_basis, fallback_reason)
    if resolution is None:
        issue("multiple_height_regions", [HEIGHT, "volume_m3", "height_width_ratio"],
              "存在多个有效高度区域；需确认代表区域与适用范围，不跨区域取中位数或用3m覆盖。")
    else:
        features[HEIGHT] = resolution["value_m"]
        checked = copy.deepcopy(data)
        checked["height_resolution"] = resolution
        validate(checked, "understanding")
    provenance[HEIGHT] = {
        "method": "median_then_conditional_fallback",
        "valid_photo_count": len(resolution["image_inputs"]) if resolution else 0,
        "image_inputs": resolution["image_inputs"] if resolution else [], "excluded": excluded,
    }
    for field, dependency in (("volume_m3", "net_area_m2"), ("height_width_ratio", "width_m")):
        operand = geometry.get(dependency)
        if resolution is not None and operand is not None:
            features[field] = operand * resolution["value_m"] if field == "volume_m3" else resolution["value_m"] / operand
        else:
            issue("missing_prerequisite", [field], f"缺少已确认的{dependency}或最终净高，仅暂停受影响派生项。")
        provenance[field] = {
            "method": specs[field]["formula"], "geometry_input": {dependency: operand},
            "height_source": resolution["source_type"] if resolution else None,
            "note": resolution["derived_fields_note"] if resolution and features[field] is not None else None,
            "scope": "按选定区域代表净高估计，不是复杂多高度空间的实测体积或比例。",
        }
    for field, value in features.items():
        if field == HEIGHT and value is None:
            continue  # Partial output only; final 44-field schema still requires height.
        Draft202012Validator(specs[field], registry=registry).validate(value)
    status = {key: "aggregated" if value is not None else "needs_review" for key, value in features.items()}
    if features["estimated_illuminance_lux"] is not None:
        status["estimated_illuminance_lux"] = "subjective_estimate"
    for key in ("volume_m3", "height_width_ratio"):
        if features[key] is not None:
            status[key] = "derived"
    if resolution and resolution["source_type"] == "default_assumption":
        status[HEIGHT] = "default_assumption"
    result = {
        "_meta": {"schema_version": VERSION, "feature_version": schemas["features"]["version"],
                  "rule_revision": schemas["features"]["rule-revision"],
                  "case_name": data["_meta"]["case_name"], "source_unit": data["_meta"]["source_unit"],
                  "is_example": data["_meta"]["is_example"], "scope": "photo_observations_and_height_derivatives_only"},
        "features": features, "field_status": status, "field_provenance": provenance,
        "height_resolution": resolution, "height_regions": regions, "review_required": issues,
    }
    json.dumps(result, allow_nan=False)
    return result


def file_record(path):
    path = Path(path).resolve()
    return {"path": path.relative_to(ROOT.resolve()).as_posix(),
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def load_reviewed_geometry(path, case_dir):
    # Recompute from the hash-bound review so edited/stale intermediate values
    # cannot silently supply another unit's area or width.
    from dxf_geometry import VERSION as DXF_VERSION, analyze
    record = read_json(path)
    if (not isinstance(record, dict) or not isinstance(record.get("_meta"), dict)
            or record["_meta"].get("schema_version") != DXF_VERSION):
        raise ValueError("Expected current reviewed dxf_geometry.json, not legacy geometry.")
    dxf_path = (case_dir / "unit.dxf").resolve()
    if not dxf_path.is_relative_to(case_dir.resolve()):
        raise ValueError("DXF link leaves the source unit.")
    source = file_record(dxf_path)
    if record["_meta"].get("source_dxf") != source["path"] or record["_meta"].get("dxf_sha256") != source["sha256"]:
        raise ValueError("DXF geometry belongs to a different or changed source unit.")
    expected = analyze(dxf_path, record.get("review"))
    for key in ("features", "field_status", "_meta"):
        if record.get(key) != expected[key]:
            raise ValueError(f"DXF {key} does not match recomputation from its review.")
    return expected, {
        "record": file_record(path), "source_dxf": source,
        "schema_version": DXF_VERSION,
    }


def load_geometry(path, case_dir):
    expected, reference = load_reviewed_geometry(path, case_dir)
    return {key: expected["features"][key] for key in ("net_area_m2", "width_m")}, reference


def summarize_files(understanding_path, geometry_path=None, **options):
    root = ROOT.resolve()
    understanding_path = Path(understanding_path).resolve()
    if not understanding_path.is_relative_to(root / "output"):
        raise ValueError("Observations must be an imported record inside output/.")
    data = read_json(understanding_path)
    validate(data, "understanding")
    if data["_meta"]["is_example"]:
        raise ValueError("Format examples are not real case observations.")
    case_dir = root / data["_meta"]["source_unit"]
    metadata = case_metadata(case_dir, data["_meta"]["case_name"])
    plan, photos = find_case_images(case_dir)
    validate_observations(data, metadata, plan, photos)
    inventory = {p.name: file_record(p) for p in ([plan] if plan else []) + photos}
    seen = {}
    for photo in data["photos"]:
        if photo["included"]:
            digest = inventory[photo["image"]]["sha256"]
            if digest in seen:
                raise ValueError(f"Duplicate included photo bytes: {seen[digest]}, {photo['image']}; exclude a duplicate with a reason.")
            seen[digest] = photo["image"]
    geometry, geometry_ref = None, None
    if geometry_path is not None:
        geometry_path = Path(geometry_path).resolve()
        if not geometry_path.is_relative_to(root / "output"):
            raise ValueError("Geometry record must be inside output/.")
        geometry, geometry_ref = load_geometry(geometry_path, case_dir)
    result = aggregate(data, geometry, **options)
    result["_meta"]["inputs"] = {
        "understanding": file_record(understanding_path), "images": inventory,
        "geometry": geometry_ref,
        "binding_note": "当前文件哈希快照；阶段A记录未含生成时图像哈希，不据此证明历史观察与当前图像版本一致。",
    }
    return result


def save_summary(result, path):
    target = check_output_path(Path(path))
    content = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("x", encoding="utf-8") as stream:
        stream.write(content)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Aggregate photo observations and height derivatives; not final features")
    parser.add_argument("--understanding", required=True, type=Path)
    parser.add_argument("--dxf-geometry", type=Path, help="Optional current reviewed DXF record for area/width")
    parser.add_argument("--out", type=Path, help="New photo_summary.json under output/")
    parser.add_argument("--height-region", help="Explicitly selected representative region when several exist")
    parser.add_argument("--height-basis", help="Reason and scope for explicit region/fallback review")
    parser.add_argument("--height-fallback-reason", choices=["extraction_failed", "obviously_erroneous_or_deviated"])
    parser.add_argument("--dry-run", action="store_true", help="Validate and print without saving")
    args = parser.parse_args(argv)
    try:
        if not args.dry_run:
            if args.out is None:
                raise ValueError("Specify --out or --dry-run; existing outputs are never replaced.")
            check_output_path(args.out)
        result = summarize_files(args.understanding, args.dxf_geometry,
                                 height_region=args.height_region, height_basis=args.height_basis,
                                 fallback_reason=args.height_fallback_reason)
        if not args.dry_run:
            save_summary(result, args.out)
        print(json.dumps({"output": str(args.out) if not args.dry_run else None,
                          "features": result["features"], "height_resolution": result["height_resolution"],
                          "review_required": result["review_required"]}, ensure_ascii=False, indent=2, allow_nan=False))
    except (ValueError, OSError, ValidationError) as exc:
        parser.exit(1, f"[Error] {exc}\nNo existing observations or results were modified.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
