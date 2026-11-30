#!/usr/bin/env python3
"""Bridge shell clustering outputs to traceable, explicitly draft model parameters.

Standard library only. Does not rerun clustering or change its inputs.
See references/原型参数导出与阶段二衔接.md for the contract and CLI.
"""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import statistics
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
FIELDS = {
    "net_area_m2": "净使用面积(㎡)",
    "ceiling_height_m": "层高(m)",
    "length_width_ratio": "长宽比",
    "height_width_ratio": "高宽比",
    "enclosure_ratio": "围合度",
}
ROUNDING_TOLERANCE = 0.0011  # both CSVs were rounded to 3 decimal places


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_json(path):
    def reject(value):
        raise ValueError(f"Non-finite JSON value: {value}")
    return json.loads(path.read_text(encoding="utf-8-sig"), parse_constant=reject)


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def file_ref(path, root):
    path, root = path.resolve(), root.resolve()
    return {"path": path.relative_to(root).as_posix() if path.is_relative_to(root)
            else str(path), "sha256": sha256(path)}


def column(row, english, chinese):
    require(english in row or chinese in row, f"Missing column: {english} / {chinese}")
    if english in row and chinese in row:
        require(row[english] == row[chinese], f"Conflicting aliases: {english}")
    return row.get(english, row.get(chinese))


def number(value, field):
    require(not isinstance(value, bool), f"Invalid {field}: boolean")
    result = float(value)
    require(math.isfinite(result), f"Non-finite {field}: {value}")
    require(0 <= result <= 1 if field == "enclosure_ratio" else result > 0,
            f"Invalid physical value {field}: {value}")
    return result


def metrics(row, csv_headers=False):
    return {f: number(column(row, f, cn) if csv_headers else row[f], f)
            for f, cn in FIELDS.items()}


def cluster_id(value):
    value = str(value)
    require(value.isdigit() and str(int(value)) == value, f"Invalid cluster ID: {value}")
    return int(value)


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        require(reader.fieldnames and len(set(reader.fieldnames)) == len(reader.fieldnames),
                f"Missing/duplicate headers: {path}")
        rows = list(reader)
    require(rows and all(None not in r and None not in r.values() for r in rows),
            f"Empty or malformed CSV: {path}")
    return rows


def load_data(cluster_dir, features_root, repo_root=ROOT):
    summary = read_json(cluster_dir / "cluster_summary.json")
    require(summary.get("mode") == "shell", "Only shell mode can produce shell parameters")
    prototypes = {}
    for row in read_csv(cluster_dir / "prototypes.csv"):
        cid = cluster_id(column(row, "cluster_id", "原型"))
        require(cid not in prototypes, f"Duplicate prototype: {cid}")
        prototypes[cid] = metrics(row, True)
    assignments = {}
    for row in read_csv(cluster_dir / "cluster_assignments.csv"):
        label = column(row, "case_name", "单元")
        require(label.strip() and label not in assignments, f"Duplicate/empty unit: {label}")
        cid = cluster_id(column(row, "cluster_id", "簇"))
        kmeans = row.get("聚类(kmeans)", row.get("kmeans", str(cid)))
        require(cluster_id(kmeans) == cid, f"Conflicting KMeans label: {label}")
        assignments[label] = {"cluster_id": cid, "metrics": metrics(row, True)}
    require(summary.get("n_samples") == len(assignments), "Summary sample count mismatch")
    require(summary.get("k") == len(prototypes), "Summary cluster count mismatch")
    require(set(prototypes) == {a["cluster_id"] for a in assignments.values()},
            "Prototype and assignment cluster IDs differ")
    sil = summary.get("silhouette")
    require(isinstance(sil, (int, float)) and math.isfinite(sil) and -1 <= sil <= 1,
            "Invalid silhouette")

    if "dataset" in summary:
        from aggregate_features import load_dataset, resolve_ref
        dataset_path = resolve_ref(summary["dataset"]["path"], repo_root)
        require(sha256(dataset_path) == summary["dataset"]["sha256"], "Dataset changed since clustering")
        dataset = load_dataset(dataset_path, repo_root)
        require(resolve_ref(dataset["_meta"]["features_root"], repo_root) == features_root.resolve(),
                "Wrong features-root for this clustering dataset")
        require(set(summary["included_units"]) == set(assignments), "Included units differ from assignments")
        require(summary["input_units"] == len(dataset["units"]), "Dataset sample count mismatch")
        excluded = [r["case_name"] for r in summary["excluded_units"]]
        all_units = {r["case_name"] for r in dataset["units"]}
        require(len(excluded) == len(set(excluded)) and not set(excluded) & set(assignments)
                and set(excluded) | set(assignments) == all_units, "Invalid excluded/included partition")

    # Full case names take precedence; check legacy alias ambiguity only on use.
    feature_index, legacy_index = {}, {}
    from aggregate_features import unit_feature_files
    for path in unit_feature_files(features_root):
        data = read_json(path)
        label = data.get("case_name")
        if label not in (None, ""):
            require(label not in feature_index or feature_index[label][0] == path,
                    f"Ambiguous feature label: {label}")
            feature_index[label] = (path, data)
        alias = f"{path.parent.parent.name} {path.parent.name}"
        legacy_index.setdefault(alias, []).append((path, data))
    for label, assignment in assignments.items():
        matches = [feature_index[label]] if label in feature_index else legacy_index.get(label, [])
        require(matches, f"No features.json for unit: {label}")
        require(len(matches) == 1, f"Ambiguous feature label: {label}")
        path, data = matches[0]
        values = metrics(data)
        for f in FIELDS:
            require(abs(values[f] - assignment["metrics"][f]) <= ROUNDING_TOLERANCE,
                    f"Stale assignment vs features.json: {label} / {f}")
        assignment.update(path=path, features=data, values=values)
    for cid, centroid in prototypes.items():
        members = [a for a in assignments.values() if a["cluster_id"] == cid]
        for f in FIELDS:
            mean = statistics.fmean(a["values"][f] for a in members)
            require(abs(mean - centroid[f]) <= ROUNDING_TOLERANCE,
                    f"Centroid/member mean mismatch: cluster {cid} / {f}")
    return summary, prototypes, assignments


def git_info(root):
    def git(*args):
        p = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
        return p.stdout.strip() if p.returncode == 0 else None
    return {"repository": "https://github.com/everglowwwww/Space-Feature-Extractor",
            "commit": git("rev-parse", "HEAD"),
            "tracked_worktree_dirty": bool(git("status", "--porcelain", "--untracked-files=no")),
            "note": "Commit is context only; artifact hashes identify actual local inputs."}


def build_packages(cluster_dir, features_root, repo_root, selected=None):
    summary, centroids, assignments = load_data(cluster_dir, features_root, repo_root)
    selected = sorted(centroids) if selected is None else sorted(set(selected))
    require(selected and set(selected) <= set(centroids), "Unknown/empty cluster selection")
    all_values = [a["values"] for a in assignments.values()]
    scales = {f: statistics.pstdev(v[f] for v in all_values) or 1.0 for f in FIELDS}
    provenance = git_info(repo_root)
    sources = [file_ref(cluster_dir / name, repo_root) for name in
               ("prototypes.csv", "cluster_assignments.csv", "cluster_summary.json")]
    packages = []
    for cid in selected:
        center = centroids[cid]
        members = {k: a for k, a in assignments.items() if a["cluster_id"] == cid}
        stats = {f: {"mean": statistics.fmean(a["values"][f] for a in members.values()),
                     "min": min(a["values"][f] for a in members.values()),
                     "max": max(a["values"][f] for a in members.values()),
                     "std_population": statistics.pstdev(a["values"][f] for a in members.values())}
                 for f in FIELDS}
        def distance(label):
            return math.sqrt(sum(((members[label]["values"][f] - stats[f]["mean"])
                                  / scales[f]) ** 2 for f in FIELDS))
        representative = min(members, key=lambda k: (distance(k), k))
        area, ratio = center["net_area_m2"], center["length_width_ratio"]
        width = math.sqrt(area / ratio)
        length = area / width
        height = center["ceiling_height_m"]
        perimeter = 2 * (length + width)
        open_length = perimeter * (1 - center["enclosure_ratio"])
        geometry = {
            "unit": "m", "coordinate_frame": "right-handed; origin SW inner corner; +X east, +Y north, +Z up; floor Z=0",
            "shape": "rectangle", "outline_xy_m": [[0, 0], [length, 0], [length, width], [0, width], [0, 0]],
            "length_m": length, "width_m": width, "clear_height_m": height,
            "target_area_m2": area, "target_enclosure": center["enclosure_ratio"],
            "open_boundary_total_length_m": open_length,
            "wall_thickness_m": None, "openings": None, "fixed_structures": None,
        }
        records = []
        for path, value in geometry.items():
            records.append({"parameter_path": "geometry." + path,
                            "target_value": {"clear_height_m": height, "target_area_m2": area,
                                             "target_enclosure": center["enclosure_ratio"]}.get(path),
                            "adopted_value": value,
                            "unit": "m2" if path == "target_area_m2" else "ratio" if path == "target_enclosure"
                                    else "m" if path.endswith("_m") else None,
                            "basis": "pending_design" if value is None else
                                     "cluster_target_candidate" if path in ("clear_height_m", "target_area_m2", "target_enclosure")
                                     else "rectangle_assumption_or_derivation",
                            "source_ref": "source.cluster_centroid + assumptions",
                            "status": "pending" if value is None else "proposed",
                            "tolerance": None})
        references = []
        for label, a in sorted(members.items()):
            from aggregate_features import source_unit_path
            input_dir = repo_root / source_unit_path(a["path"].parent, features_root, repo_root)
            refs = {"case_name": label, "features": file_ref(a["path"], repo_root),
                    "materials": [file_ref(p, repo_root) for p in sorted(input_dir.iterdir())
                                  if p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".dxf")]
                    if input_dir.is_dir() else []}
            audit_path = a["path"].with_name("features_provenance.json")
            if "dataset" in summary:
                audit = read_json(audit_path)
                refs["provenance"] = file_ref(audit_path, repo_root)
                refs["quality"] = {"selected_field_status": {f: audit["field_status"][f] for f in FIELDS},
                                   "height_resolution": audit["height_resolution"],
                                   "missing_fields": audit["validation"]["missing_fields"],
                                   "review_required": audit["review_required"],
                                   "measurement_accuracy_verified": False}
            references.append(refs)
        warnings = ["Rectangle is a design simplification, not recovery of a real plan.",
                    "Member feature accuracy/scale has not been independently remeasured.",
                    "A mean height/width ratio need not equal ratio of adopted mean-based dimensions."]
        if len(members) == 1:
            warnings.append("Singleton cluster: candidate only; typological stability is unestablished.")
        if "dataset" in summary:
            warnings.append("Current 44-field integration batch; height estimates and unresolved member reviews are retained in references.members[].quality.")
        package = {
            "schema_version": "1.0-draft", "prototype_id": f"shell-{cid:02d}",
            "name": f"shell 聚类 {cid} 候选原型", "status": "draft", "ready_for_stage2": False,
            "source": {**provenance, "mode": "shell", "cluster_id": cid,
                       "sample_count": len(members), "member_ids": sorted(members),
                       "cluster_centroid": center, "member_statistics": stats,
                       "analysis_summary": summary, "cluster_artifacts": sources,
                       "exporter": file_ref(Path(__file__), repo_root)},
            "geometry": geometry,
            "style": {"materials": None, "lighting": None, "status": "pending_design",
                      "note": "Read member features as evidence; image indicators are not physical settings."},
            "references": {"path_base": "skill_repository_root", "representative_candidate": representative,
                           "selection": "nearest to unrounded member mean in 5-field Euclidean space; population scaling over all input units; ties by case_name",
                           "standardization_scale": scales,
                           "standardized_distance": distance(representative),
                           "representative_status": "candidate_not_human_confirmed", "members": references},
            "parameter_records": records,
            "assumptions": ["Rectangle explicitly requested via --shape rectangle.",
                            "width=sqrt(area/aspect); length=area/width; clear height=centroid height.",
                            "open boundary total=2*(length+width)*(1-enclosure); positions remain unassigned.",
                            "Glass remains enclosed; the open boundary is not the window area.",
                            "No furniture, material, lighting or fixed-structure design has been adopted."],
            "validation": {"input_consistency": "passed", "rounding_tolerance": ROUNDING_TOLERANCE,
                           "area_m2": length * width, "length_width_ratio": length / width,
                           "derived_height_width_ratio": height / width,
                           "height_width_ratio_delta": height / width - center["height_width_ratio"],
                           "model_ready": False, "warnings": warnings,
                           "pending_decisions": ["typology_and_members", "representative_case", "shape_and_dimensions",
                                                 "opening_positions_and_sizes", "wall_thickness", "fixed_structures",
                                                 "materials_and_lighting", "tolerances"]},
        }
        packages.append(package)
    return packages


def write_packages(packages, out):
    require(not out.exists(), f"Output already exists; choose a new output directory: {out}")
    # Serialize all before creating anything: malformed values cannot leave half a package.
    serialized = [(p, json.dumps(p, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
                  for p in packages]
    out.mkdir(parents=True)
    index = {"schema_version": "1.0-draft", "status": "draft", "prototypes": []}
    for package, content in serialized:
        path = out / package["prototype_id"] / "prototype_parameters.json"
        path.parent.mkdir()
        path.write_text(content, encoding="utf-8")
        index["prototypes"].append({"prototype_id": package["prototype_id"],
                                    "path": path.relative_to(out).as_posix(), "sha256": sha256(path),
                                    "sample_count": package["source"]["sample_count"],
                                    "ready_for_stage2": False})
    (out / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return index


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cluster-dir", type=Path, default=ROOT / "output/cluster/shell")
    parser.add_argument("--features-root", type=Path, default=ROOT / "output")
    parser.add_argument("--repo-root", type=Path, default=ROOT)
    parser.add_argument("--out", type=Path, default=ROOT / "output/prototypes_shell")
    parser.add_argument("--shape", choices=["rectangle"], required=True,
                        help="Explicitly adopt a draft rectangular simplification")
    parser.add_argument("--cluster", type=int, action="append", help="Repeat to select; default all")
    parser.add_argument("--validate-only", action="store_true", help="Check inputs; do not write files")
    args = parser.parse_args()
    try:
        packages = build_packages(args.cluster_dir.resolve(), args.features_root.resolve(),
                                  args.repo_root.resolve(), args.cluster)
        if not args.validate_only:
            write_packages(packages, args.out.resolve())
        print(json.dumps({"validated_samples": sum(p["source"]["sample_count"] for p in packages),
                          "prototype_count": len(packages), "status": "draft",
                          "output": None if args.validate_only else str(args.out.resolve())}, ensure_ascii=False))
    except (ValueError, KeyError, OSError, TypeError) as exc:
        parser.exit(2, f"Export failed: {exc}\n")


if __name__ == "__main__":
    main()
