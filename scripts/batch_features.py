#!/usr/bin/env python3
"""Run reviewed 44-field units serially; share one local segmentation model."""
import argparse
import json
import os
from pathlib import Path
import time

from aggregate_features import collect, resolve_ref, write_dataset
from photo_pixels import LocalSegmenter, digest
from run_features import ROOT, check_output_dir, read_json, run, write_json


def height_options(unit):
    """Pass the same reviewed height-region choice to preflight and execution."""
    value = unit.get('height_selection')
    if value is None:
        return {}
    if (not isinstance(value, dict) or set(value) != {'region', 'basis'}
            or not all(isinstance(v, str) and v.strip() for v in value.values())):
        raise ValueError('height_selection requires nonempty region and basis.')
    return {'height_region': value['region'], 'height_basis': value['basis']}


def check_batch_dir(out, jobs, manifest, layout="city"):
    out = Path(out)
    if not out.exists():
        return check_output_dir(out)
    if out.is_symlink() or not out.is_dir() or not out.resolve().is_relative_to(ROOT.resolve() / "output"):
        raise ValueError("Batch output must be a real directory inside output/.")
    allowed = {"units"} if layout == "legacy" else set()
    manifest = Path(manifest).resolve()
    if manifest.parent == out:
        allowed.add(manifest.name)
    for job in jobs:
        unit = job["target"].relative_to(out)
        allowed.update(p.as_posix() for p in unit.parents if p != Path("."))
        allowed.add(unit.as_posix())
        allowed.update(p.relative_to(out).as_posix() for p in job["target"].rglob("*"))
    for path in out.rglob("*"):
        if path.is_symlink() or path.relative_to(out).as_posix() not in allowed:
            raise ValueError("Batch already contains results or units outside this manifest; choose a new batch.")
    return out


def prepare(manifest, out, model_dir, device="cpu", layout="city"):
    if layout not in ("city", "legacy"):
        raise ValueError("Unknown output layout; expected city or legacy.")
    data = read_json(manifest)
    if set(data) != {"schema_version", "units"} or data["schema_version"] != "batch-input-44-1":
        raise ValueError("Expected batch-input-44-1 with units.")
    if not isinstance(data["units"], list) or not data["units"]:
        raise ValueError("Batch must contain reviewed units.")
    out = Path(out)
    if out.is_symlink() or not out.resolve().is_relative_to(ROOT.resolve() / "output"):
        raise ValueError("Batch directory must be inside output/ and not a link.")
    out = out.resolve()
    if layout == "city" and (out.parent != ROOT.resolve() / "output" or out.name == "units"):
        raise ValueError("City output must be output/{city}, without a batch or units wrapper.")
    names, paths, jobs = set(), set(), []
    for unit in data["units"]:
        required = {"case_name", "source_unit", "understanding", "dxf_geometry"}
        if not required <= set(unit) or set(unit) - required - {'height_selection'}:
            raise ValueError("Unexpected batch unit fields.")
        name, source = unit["case_name"], Path(unit["source_unit"])
        if name in names or source in paths:
            raise ValueError("Duplicate batch unit identity/path.")
        if len(source.parts) not in (3, 4) or source.parts[0] != "input" or ".." in source.parts:
            raise ValueError("source_unit must be input/[city/]project/unit.")
        names.add(name)
        paths.add(source)
        understanding = resolve_ref(unit["understanding"], ROOT)
        geometry = resolve_ref(unit["dxf_geometry"], ROOT)
        if layout == "city":
            if len(source.parts) != 4 or source.parts[1] != out.name:
                raise ValueError("City output must match source_unit city for every unit.")
            target = out / Path(*source.parts[2:])
        else:
            target = out / "units" / Path(*source.parts[1:])
        check = run(understanding, geometry, target, model_dir, device=device, dry_run=True,
                    **height_options(unit))
        raw = read_json(understanding)
        if check["case_name"] != name or raw["_meta"]["source_unit"] != unit["source_unit"]:
            raise ValueError("Batch manifest does not match observation identity.")
        jobs.append({**unit, "target": target, "preflight": check})
    return check_batch_dir(out, jobs, manifest, layout), jobs


def execute(manifest, out, model_dir, device="cpu", dry_run=False, *, export_cn_csv=False, debug_images=False,
            layout="city"):
    manifest = Path(manifest).resolve()
    if not manifest.is_relative_to(ROOT.resolve() / "output"):
        raise ValueError("Batch manifest must be inside output/.")
    manifest_hash = digest(manifest)
    out, jobs = prepare(manifest, out, model_dir, device, layout)
    if dry_run:
        return {"status": "preflight_only", "unit_count": len(jobs), "output": str(out)}
    existed = out.exists()
    check_batch_dir(out, jobs, manifest, layout)
    out.mkdir(parents=True, exist_ok=existed)
    lock = out / ".running"
    with lock.open("x", encoding="ascii") as stream:
        stream.write(str(os.getpid()))
    started = time.monotonic()
    summary = {"schema_version": "batch-44-1", "manifest": str(manifest.relative_to(ROOT.resolve())),
               "manifest_sha256": manifest_hash, "device": device, "requested_units": len(jobs),
               "output_layout": layout, "units": []}
    try:
        # Real model; loaded once, no cached/fake masks in this entry point.
        model = LocalSegmenter(model_dir, device)
        for job in jobs:
            stamp = time.monotonic()
            print(f"Processing {job['case_name']}", flush=True)
            record = {"case_name": job["case_name"], "source_unit": job["source_unit"]}
            try:
                result = run(ROOT / job["understanding"], ROOT / job["dxf_geometry"],
                             job["target"], model_dir, device=device, segmenter=model,
                             export_cn_csv=export_cn_csv, debug_images=debug_images,
                             **height_options(job))
                record.update(result)
            except Exception as exc:
                record.update(status="failed", error=f"{type(exc).__name__}: {exc}")
            record["elapsed_seconds"] = time.monotonic() - stamp
            summary["units"].append(record)
            print(json.dumps(record, ensure_ascii=False), flush=True)
        if digest(manifest) != manifest_hash:
            raise ValueError("Batch manifest changed during execution.")
        failed = [r for r in summary["units"] if r["status"] not in ("completed", "completed_with_unknowns")]
        summary["completed_units"] = len(jobs) - len(failed)
        summary["status"] = "partial_execution" if failed else "completed"
        if not failed:
            data = collect(out if layout == "city" else out / "units")
            write_dataset(data, out / "dataset")
            summary["dataset"] = str((out / "dataset/features_all.json").relative_to(ROOT.resolve()))
    except Exception as exc:
        summary.update(status="failed", error=f"{type(exc).__name__}: {exc}")
    summary["elapsed_seconds"] = time.monotonic() - started
    try:
        write_json(out / "batch_summary.json", summary)
    finally:
        lock.unlink()
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--layout", choices=["city", "legacy"], default="city",
                        help="Default: output/{city}/project/unit; legacy: batch/units/[city/]project/unit")
    parser.add_argument("--model-dir", type=Path, default=Path(os.environ.get(
        "M2F_MODEL_DIR", ROOT.parents[1] / "models/mask2former-swin-tiny-ade-semantic")))
    parser.add_argument("--device", choices=["cpu", "mps", "cuda"], default="cpu")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--export-cn-csv", action="store_true")
    parser.add_argument("--debug-images", action="store_true")
    args = parser.parse_args()
    try:
        result = execute(args.manifest, args.out, args.model_dir, args.device, args.dry_run,
                         export_cn_csv=args.export_cn_csv, debug_images=args.debug_images, layout=args.layout)
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        return 0 if result["status"] in ("preflight_only", "completed") else 2
    except (ValueError, KeyError, TypeError, OSError) as exc:
        parser.exit(1, f"Batch failed: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
