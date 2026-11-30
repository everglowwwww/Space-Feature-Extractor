#!/usr/bin/env python3
"""Collect version-consistent 44-field unit results without imputing missing values."""
import argparse
import csv
import hashlib
import json
from pathlib import Path

from validate_contract import load_contracts, read_json, validate

ROOT = Path(__file__).resolve().parents[1]
VERSION = "features-dataset-44-1"


def unit_feature_files(root):
    return sorted([*Path(root).glob("*/*/features.json"), *Path(root).glob("*/*/*/features.json")])


def source_unit_path(unit_dir, features_root, repo_root=ROOT):
    root, repo_root = Path(features_root).resolve(), Path(repo_root).resolve()
    relative = Path(unit_dir).resolve().relative_to(root)
    # A direct city root omits the city from the relative project/unit path.
    if root.parent == repo_root / "output" and root.name != "units":
        require(len(relative.parts) == 2, "City output must contain project/unit directly.")
        return Path("input") / root.name / relative
    require(len(relative.parts) in (2, 3), "Expected [city/]project/unit output.")
    return Path("input") / relative


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def resolve_ref(value, root):
    path = Path(value)
    require(not path.is_absolute() and ".." not in path.parts, f"Invalid repository reference: {value}")
    resolved = (root / path).resolve()
    require(resolved.is_relative_to(root.resolve()), f"Reference escapes repository: {value}")
    return resolved


def unit_image_files(unit, pixels):
    unit = Path(unit).resolve()
    folder = unit / "processed_images"
    files = {folder / "dxf_review.png"}
    for photo in pixels["photos"]:
        assets = photo["assets"]
        if pixels["execution_ok"] and photo["included"]:
            require(photo["status"] == "processed" and {"analysis_rgb", "overlay"} <= set(assets),
                    f"Missing required photo assets: {photo['image']}")
        for ref in assets.values():
            path = resolve_ref(ref, unit)
            require(path.parent == folder, f"Photo asset leaves processed_images: {ref}")
            files.add(path)
    require(all(path.is_file() for path in files), "Missing processed image referenced by pixel_summary.")
    return sorted(files)


def collect(features_root, repo_root=ROOT):
    root, repo_root = Path(features_root).resolve(), Path(repo_root).resolve()
    require(root.is_relative_to(repo_root / "output"), "Feature directory must be inside output/.")
    files = unit_feature_files(root)
    require(files, "No project/unit/features.json files found.")
    prepared = [*root.glob("*/*/process_data"), *root.glob("*/*/*/process_data"),
                *root.glob("*/*/features_provenance.json"), *root.glob("*/*/*/features_provenance.json")]
    require(all((p.parent / "features.json").is_file() for p in prepared),
            "Incomplete unit in this batch; finish every prepared unit before aggregation.")
    schema = load_contracts()[0]["features"]
    units, sources, names, versions = [], [], set(), set()
    for path in files:
        require(path.resolve().is_relative_to(root), f"Feature file escapes batch: {path}")
        record = read_json(path)
        validate(record, "features")
        name = record["case_name"]
        require(name not in names, f"Duplicate case_name: {name}")
        names.add(name)
        audit_path = path.with_name("features_provenance.json")
        audit = read_json(audit_path)
        meta, checks = audit["_meta"], audit["validation"]
        require(meta["case_name"] == name, f"Provenance identity mismatch: {name}")
        source_unit = source_unit_path(path.parent, root, repo_root)
        require(meta["source_unit"] == source_unit.as_posix(), f"Source directory mismatch: {name}")
        require(checks["contract_passed"] is True and checks["pixel_execution_ok"] is True
                and checks["status"] in ("completed", "completed_with_unknowns"), f"Incomplete extraction: {name}")
        missing = [key for key, value in record.items() if value is None]
        require(checks["field_count"] == len(schema["properties"]) and
                checks["populated_count"] == len(record) - len(missing) and
                set(checks["missing_fields"]) == set(missing), f"Audit counts disagree: {name}")
        require(set(audit["field_status"]) == set(record), f"Missing field status: {name}")
        require(meta["feature_version"] == schema["version"] and
                meta["rule_revision"] == schema["rule-revision"], f"Old feature/rule version: {name}")
        versions.add((meta["feature_version"], meta["rule_revision"],
                      meta["code_and_contract_hashes"]["references/feature_dictionary.json"]))
        require(meta["input_hashes"], f"Missing input hashes: {name}")
        for ref, expected in meta["input_hashes"].items():
            require(digest(resolve_ref(ref, repo_root)) == expected, f"Input changed since extraction: {name} / {ref}")
        if meta.get("output_layout"):
            require(meta["output_layout"] == "unit-output-1", "Unknown unit output layout.")
            for key, directory, required in (
                ("process_hashes", "process_data", {"llm_understanding.json", "dxf_review.json", "dxf_geometry.json",
                                                     "photo_summary.json", "pixel_summary.json"}),
                ("image_hashes", "processed_images", {"dxf_review.png"}),
            ):
                records = meta.get(key, {})
                require(records and required <= {Path(ref).name for ref in records},
                        f"Incomplete {directory} manifest: {name}")
                for ref, expected in records.items():
                    target = resolve_ref(ref, repo_root)
                    require(target.parent == path.parent / directory,
                            f"Process/image reference leaves its unit: {name} / {ref}")
                    require(digest(target) == expected, f"Process/image changed: {name} / {ref}")
            pixels = read_json(path.parent / "process_data/pixel_summary.json")
            require(pixels["execution_ok"] is True, f"Incomplete image processing: {name}")
            expected_images = {p.relative_to(repo_root).as_posix() for p in unit_image_files(path.parent, pixels)}
            require(set(meta["image_hashes"]) == expected_images, f"Image manifest differs from photo assets: {name}")
            for details in audit["field_provenance"].values():
                if details.get("record"):
                    target = resolve_ref(details["record"], path.parent)
                    require(target.relative_to(repo_root).as_posix() in meta["process_hashes"],
                            f"Untracked field source: {name}")
        units.append(record)
        sources.append({"case_name": name, "source_unit": meta["source_unit"],
                        "features": {"path": path.relative_to(repo_root).as_posix(), "sha256": digest(path)},
                        "provenance": {"path": audit_path.relative_to(repo_root).as_posix(), "sha256": digest(audit_path)},
                        "field_status": audit["field_status"], "height_resolution": audit["height_resolution"],
                        "missing_fields": missing, "review_required": audit["review_required"]})
    require(len(versions) == 1, "Mixed feature contracts or rule versions in batch.")
    return {"_meta": {"schema_version": VERSION, "feature_version": schema["version"],
                      "rule_revision": schema["rule-revision"], "field_count": len(schema["properties"]),
                      "unit_count": len(units), "path_base": "skill_repository_root",
                      "features_root": root.relative_to(repo_root).as_posix(),
                      "aggregation": "one unit per record; no averaging across units; nulls preserved",
                      "measurement_accuracy_verified": False},
            "units": units, "sources": sources}


def load_dataset(path, repo_root=ROOT):
    data = read_json(path)
    require(data.get("_meta", {}).get("schema_version") == VERSION, "Not a 44-field dataset.")
    root = resolve_ref(data["_meta"]["features_root"], Path(repo_root))
    require(data == collect(root, repo_root), "Dataset differs from current unit results/provenance; re-aggregate into a new batch.")
    return data


def write_dataset(data, out, repo_root=ROOT):
    out = Path(out)
    require(not out.exists() and not out.is_symlink(), "Output already exists; choose a new directory.")
    require(out.resolve().is_relative_to(Path(repo_root).resolve() / "output"), "Output must be inside output/.")
    content = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    out.mkdir(parents=True, exist_ok=False)
    with (out / "features_all.json").open("x", encoding="utf-8") as stream:
        stream.write(content)
    with (out / "features_all.csv").open("x", encoding="utf-8-sig", newline="") as stream:
        fields = list(load_contracts()[0]["features"]["properties"])
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for row in data["units"]:
            writer.writerow({k: json.dumps(v, ensure_ascii=False) if isinstance(v, list) else v for k, v in row.items()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--features-root", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    try:
        data = collect(args.features_root)
        write_dataset(data, args.out)
        print(json.dumps({"units": len(data["units"]), "output": str(args.out / "features_all.json")}, ensure_ascii=False))
    except (ValueError, KeyError, OSError, TypeError) as exc:
        parser.exit(1, f"Aggregation failed: {exc}\n")


if __name__ == "__main__":
    main()
