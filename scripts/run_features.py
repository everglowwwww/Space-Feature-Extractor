#!/usr/bin/env python3
"""Reproducible 44-field single-unit extraction from reviewed phase-A/DXF inputs."""

import argparse
import copy
import csv
import hashlib
import json
import os
import platform
from importlib.metadata import version
from pathlib import Path

import photo_pixels
import photo_summary
from aggregate_features import unit_image_files
from validate_contract import load_contracts, read_json, require_space_type, validate


ROOT = Path(__file__).resolve().parents[1]
VERSION = "features-44-6"
OUTPUT_LAYOUT = "unit-output-1"
PREPARED_FILES = {"llm_understanding.json", "dxf_review.json", "dxf_geometry.json"}


def check_output_dir(path, *, prepared_inputs=None):
    path = Path(path)
    if path.is_symlink():
        raise ValueError("Output directory already exists; choose a new batch, never overwrite.")
    path = path.resolve()
    if not path.is_relative_to(ROOT.resolve() / "output"):
        raise ValueError("New result directory must be inside this Skill's output/.")
    if path.exists():
        if prepared_inputs is None or not path.is_dir() or {p.name for p in path.iterdir()} != {"process_data"}:
            raise ValueError("Output directory already exists; only an unprocessed process_data/ directory may continue.")
        process = path / "process_data"
        if process.is_symlink() or not process.is_dir():
            raise ValueError("process_data must be a real directory, not a link.")
        for item in process.iterdir():
            if item.is_symlink() or not item.is_file() or item.name not in PREPARED_FILES:
                raise ValueError("Unit already contains results or unexpected files; choose a new batch.")
            if item.name in prepared_inputs and item.resolve() != Path(prepared_inputs[item.name]).resolve():
                raise ValueError(f"Prepared file differs from the supplied input: {item.name}")
    return path


def assemble(data, geometry, photos, pixels):
    specs = load_contracts()[0]["features"]["properties"]
    features = dict.fromkeys(specs)
    status, provenance, issues = {}, {}, []
    seen = {"case_name", "space_type"}
    features["case_name"] = data["_meta"]["case_name"]
    status["case_name"] = "confirmed_identifier"
    provenance["case_name"] = {"source_unit": data["_meta"]["source_unit"],
                               "record": "process_data/llm_understanding.json"}
    space = data["plan"]["space_type"]
    features["space_type"] = require_space_type(data)
    status["space_type"] = space["status"]
    provenance["space_type"] = {"method": "plan_or_confirmed_purpose", "image": data["plan"]["image"],
                                "purpose_source": data["plan"]["purpose_source"], "observation": space,
                                "record": "process_data/llm_understanding.json"}
    if space["status"] == "needs_review":
        issues.append({"code": "space_type_needs_review", "fields": ["space_type"],
                       "selected_value": features["space_type"], "reason": space["evidence"]})
    for name, result, expected in (("dxf_geometry", geometry, set(specs) - seen - set(photo_summary.FIELDS) - set(photo_pixels.FIELDS)),
                                   ("photo_summary", photos, set(photo_summary.FIELDS)),
                                   ("pixel_summary", pixels, set(photo_pixels.FIELDS))):
        if set(result["features"]) != expected or seen & set(result["features"]):
            raise ValueError(f"Unexpected or overlapping fields in {name}.")
        if name != "dxf_geometry" and any(result["_meta"][k] != data["_meta"][k] for k in ("case_name", "source_unit")):
            raise ValueError(f"Wrong unit in {name}.")
        seen.update(result["features"])
        features.update(result["features"])
        status.update(result["field_status"])
        for field in result["features"]:
            provenance[field] = {"module": name, "details": result.get("field_provenance", {}).get(field),
                                 "record": f"process_data/{name}.json"}
        issues.extend(result["review_required"])
    if seen != set(specs):
        raise ValueError("Not all 44 fields are connected.")
    for field in ("chair_count", "sofa_count"):
        candidate = data["plan"]["seating_review"][field]
        reviewed = features[field]
        provenance[field]["png_review"] = data["plan"]["seating_review"]
        if candidate is not None and reviewed is not None and candidate != reviewed:
            features[field] = None
            status[field] = "needs_review"
            issues.append({"code": "plan_dxf_furniture_count_conflict", "fields": [field],
                           "png_candidate": candidate, "dxf_reviewed": reviewed,
                           "reason": "Complete-PNG and reviewed DXF object counts disagree; review this category only."})
    resolved = copy.deepcopy(data)
    resolved["height_resolution"] = photos["height_resolution"]
    validate(features, "features", resolved)
    return features, {"field_status": {key: status[key] for key in specs},
                      "field_provenance": {key: provenance[key] for key in specs},
                      "height_resolution": photos["height_resolution"], "review_required": issues}


def write_json(path, data):
    content = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    with Path(path).open("x", encoding="utf-8") as stream:
        stream.write(content)


def write_chinese_csv(features, out):
    specs = load_contracts()[0]["features"]["properties"]
    with (out / "features_cn.csv").open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["编号", "字段名", "中文含义", "值", "单位"])
        for key, value in features.items():
            spec = specs[key]
            decimals = spec.get("display-decimals")
            display = "待补／待复核" if value is None else (
                f"{value:.{decimals}f}" if isinstance(value, (float, int)) and decimals is not None
                else json.dumps(value, ensure_ascii=False) if isinstance(value, list) else value)
            writer.writerow([spec["id"], key, spec["title"], display, spec["unit"]])


def export_chinese_table(out, *, dry_run=False):
    out = Path(out).resolve()
    if not out.is_relative_to(ROOT.resolve() / "output"):
        raise ValueError("Table export must use a unit inside output/.")
    target = out / "features_cn.csv"
    if target.exists() or target.is_symlink():
        raise ValueError("Chinese table already exists; never overwrite.")
    features = read_json(out / "features.json")
    validate(features, "features")
    if not dry_run:
        write_chinese_csv(features, out)
    return {"status": "preflight_only" if dry_run else "table_exported", "output": str(target)}


def source_paths(data, understanding, geometry):
    case = ROOT / data["_meta"]["source_unit"]
    return ([Path(understanding), Path(geometry), case / "unit.dxf"]
            + ([case / data["plan"]["image"]] if data["plan"]["image"] else [])
            + [case / p["image"] for p in data["photos"]])


def snapshot(paths):
    return {p.resolve().relative_to(ROOT.resolve()).as_posix(): photo_pixels.digest(p) for p in paths}


def run(understanding, geometry_path, out, model_dir, *, device="cpu", dry_run=False,
        height_region=None, height_basis=None, fallback_reason=None, segmenter=None,
        export_cn_csv=False, debug_images=False):
    understanding, geometry_path = Path(understanding).resolve(), Path(geometry_path).resolve()
    prepared_inputs = {"llm_understanding.json": understanding, "dxf_geometry.json": geometry_path}
    out = check_output_dir(out, prepared_inputs=prepared_inputs)
    process = out / "process_data"
    images = out / "processed_images"
    # Bind the parsed observation and every subsequent calculation to this snapshot.
    observation_bytes = understanding.read_bytes()
    data = json.loads(observation_bytes)
    review_path = process / "dxf_review.json"
    paths = source_paths(data, understanding, geometry_path)
    if review_path.exists():
        paths.append(review_path)
    before = snapshot(paths)
    if before[understanding.relative_to(ROOT.resolve()).as_posix()] != hashlib.sha256(observation_bytes).hexdigest():
        raise ValueError("Source files changed before extraction; choose a stable input snapshot.")
    # Validate source inventory and recompute reviewed geometry before loading weights.
    photos = photo_summary.summarize_files(understanding, geometry_path, height_region=height_region,
                                           height_basis=height_basis, fallback_reason=fallback_reason)
    require_space_type(data)
    case = ROOT / data["_meta"]["source_unit"]
    geometry, _ = photo_summary.load_reviewed_geometry(geometry_path, case)
    if review_path.exists() and read_json(review_path) != geometry["review"]:
        raise ValueError("dxf_review.json differs from the review used to calculate the geometry.")
    if snapshot(paths) != before:
        raise ValueError("Source files changed during preflight; do not publish mixed-version features.")
    preflight = {"case_name": data["_meta"]["case_name"], "input_hashes": before,
                 "height_resolution": photos["height_resolution"], "output": str(out)}
    if dry_run:
        return {"status": "preflight_only", **preflight}
    existed = out.exists()
    check_output_dir(out, prepared_inputs=prepared_inputs)
    out.mkdir(parents=True, exist_ok=existed)
    process.mkdir(exist_ok=True)
    lock = process / ".running"
    with lock.open("x", encoding="ascii") as stream:
        stream.write(str(os.getpid()))
    try:
        # New units prepare these files in place. External/historical inputs are
        # imported once without moving or rewriting their original records.
        local_understanding = process / "llm_understanding.json"
        local_geometry = process / "dxf_geometry.json"
        imported = {}
        if understanding != local_understanding:
            with local_understanding.open("xb") as stream:
                stream.write(observation_bytes)
            imported["understanding"] = photo_summary.file_record(understanding)
        if geometry_path != local_geometry:
            write_json(local_geometry, geometry)
            imported["geometry"] = photo_summary.file_record(geometry_path)
        if not review_path.exists():
            write_json(review_path, geometry["review"])
        photos["_meta"]["inputs"]["understanding"] = photo_summary.file_record(local_understanding)
        photos["_meta"]["inputs"]["geometry"]["record"] = photo_summary.file_record(local_geometry)
        local_inputs = source_paths(data, local_understanding, local_geometry) + [review_path]
        local_before = snapshot(local_inputs)
        write_json(process / "photo_summary.json", photos)
        pixels = photo_pixels.analyze_photos(data, case, images, model_dir, device, segmenter,
                                            debug_images=debug_images)
        for photo in pixels["photos"]:
            photo["assets"] = {key: f"processed_images/{value}" for key, value in photo["assets"].items()}
        pixels["_meta"]["assets_path_base"] = "unit_output_directory"
        write_json(process / "pixel_summary.json", pixels)
        from dxf_geometry import preview_bytes
        with (images / "dxf_review.png").open("xb") as stream:
            stream.write(preview_bytes(geometry))
        if snapshot(paths) != before or snapshot(local_inputs) != local_before:
            raise ValueError("Source files changed during extraction; do not publish mixed-version features.")
        features, audit = assemble(data, geometry, photos, pixels)
        sources = [ROOT / "scripts" / f for f in ("run_features.py", "aggregate_features.py", "photo_pixels.py", "photo_summary.py",
                                                  "dxf_geometry.py", "dxf_review_plot.py", "llm_phase_a.py", "validate_contract.py")]
        sources += [ROOT / "references" / f for f in ("feature_dictionary.json", "llm_understanding.schema.json",
                                                      "llm_prompt_template.md")]
        audit["_meta"] = {
            "schema_version": VERSION, "feature_version": load_contracts()[0]["features"]["version"],
            "rule_revision": load_contracts()[0]["features"]["rule-revision"],
            "case_name": data["_meta"]["case_name"], "source_unit": data["_meta"]["source_unit"],
            "input_hashes": local_before, "code_and_contract_hashes": snapshot(sources),
            "output_layout": OUTPUT_LAYOUT, "record_path_base": "unit_output_directory",
            "process_hashes": snapshot(sorted(process.glob("*.json"))),
            "image_hashes": snapshot(unit_image_files(out, pixels)),
            "imported_sources": imported,
            "output_options": {"export_cn_csv": export_cn_csv, "debug_images": debug_images},
            "python": platform.python_version(),
            "packages": {p: version(p) for p in ("numpy", "Pillow", "opencv-python-headless", "scikit-learn",
                                                  "torch", "transformers", "ezdxf", "shapely", "jsonschema")},
            "raw_understanding": local_understanding.relative_to(ROOT.resolve()).as_posix(),
        }
        missing = [key for key, value in features.items() if value is None]
        audit["validation"] = {
            "contract_passed": True, "field_count": len(features), "populated_count": len(features) - len(missing),
            "missing_fields": missing, "pixel_execution_ok": pixels["execution_ok"],
            "status": "completed_with_unknowns" if missing else "completed",
            "measurement_accuracy_verified": False,
            "note": "Schema/formula validation and model execution are not independent measurement validation.",
        }
        if not pixels["execution_ok"]:
            audit["validation"]["status"] = "partial_execution"
        write_json(out / "features_provenance.json", audit)
        if export_cn_csv:
            write_chinese_csv(features, out)
        # Final JSON is the last data product, not a marker for reviewed accuracy.
        write_json(out / "features.json", features)
        return {"output": str(out / "features.json"), **audit["validation"]}
    except Exception as exc:
        write_json(process / "run_failure.json", {"error": f"{type(exc).__name__}: {exc}", **preflight})
        raise
    finally:
        lock.unlink()


def main(argv=None):
    parser = argparse.ArgumentParser(description="44-field extraction: reviewed observations + DXF -> features and audit")
    parser.add_argument("--understanding", type=Path)
    parser.add_argument("--dxf-geometry", type=Path)
    parser.add_argument("--out", required=True, type=Path,
                        help="New unit directory or one containing only prepared process_data/ inputs; never overwrite results")
    parser.add_argument("--model-dir", type=Path, default=Path(os.environ.get(
        "M2F_MODEL_DIR", ROOT.parents[1] / "models/mask2former-swin-tiny-ade-semantic")))
    parser.add_argument("--device", choices=["cpu", "mps", "cuda"], default="cpu")
    parser.add_argument("--height-region")
    parser.add_argument("--height-basis")
    parser.add_argument("--height-fallback-reason", choices=["extraction_failed", "obviously_erroneous_or_deviated"])
    parser.add_argument("--dry-run", action="store_true", help="Check inputs only; no model, no files, no manifest updates")
    parser.add_argument("--export-cn-csv", action="store_true",
                        help="Export one Chinese table; with only --out, read existing features without inference")
    parser.add_argument("--debug-images", action="store_true", help="Also save raw semantic/group maps and valid masks")
    args = parser.parse_args(argv)
    try:
        if args.understanding is None and args.dxf_geometry is None and args.export_cn_csv:
            if args.debug_images or args.height_region or args.height_basis or args.height_fallback_reason:
                raise ValueError("Table-only export cannot change extraction or image options.")
            result = export_chinese_table(args.out, dry_run=args.dry_run)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.understanding is None or args.dxf_geometry is None:
            raise ValueError("Extraction requires both --understanding and --dxf-geometry.")
        result = run(args.understanding, args.dxf_geometry, args.out, args.model_dir, device=args.device,
                     dry_run=args.dry_run, height_region=args.height_region, height_basis=args.height_basis,
                     fallback_reason=args.height_fallback_reason, export_cn_csv=args.export_cn_csv,
                     debug_images=args.debug_images)
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        return 2 if result["status"] == "partial_execution" else 0
    except (ValueError, OSError, RuntimeError) as exc:
        parser.exit(1, f"[Error] {exc}\nOriginal inputs and historical outputs were not overwritten.\n")


if __name__ == "__main__":
    raise SystemExit(main())
