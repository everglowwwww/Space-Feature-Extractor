#!/usr/bin/env python3
"""Validate the 44-field contracts without running or modifying extraction."""

import argparse
import csv
import io
import json
import math
import statistics
from pathlib import Path, PurePosixPath, PureWindowsPath

from jsonschema import Draft202012Validator
from referencing import Registry, Resource


ROOT = Path(__file__).resolve().parents[1]
REFERENCES = ROOT / "references"
FILES = {"features": "feature_dictionary.json", "understanding": "llm_understanding.schema.json"}


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def _invalid_constant(value):
    raise ValueError(f"Non-finite JSON number: {value}")


def parse_json(text):
    return json.loads(text, object_pairs_hook=_unique_object,
                      parse_constant=_invalid_constant)


def read_json(path):
    return parse_json(Path(path).read_text(encoding="utf-8-sig"))


def load_contracts():
    schemas = {kind: read_json(REFERENCES / filename) for kind, filename in FILES.items()}
    registry = Registry()
    for schema in schemas.values():
        Draft202012Validator.check_schema(schema)
        registry = registry.with_resource(schema["$id"], Resource.from_contents(schema))
    return schemas, registry


def _finite_errors(value, path="$"):
    if isinstance(value, float) and not math.isfinite(value):
        yield f"{path}: non-finite number"
    elif isinstance(value, dict):
        for key, child in value.items():
            yield from _finite_errors(child, f"{path}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _finite_errors(child, f"{path}[{index}]")


def _schema_errors(data, kind, schemas, registry):
    errors = list(_finite_errors(data))
    validator = Draft202012Validator(schemas[kind], registry=registry)
    for error in validator.iter_errors(data):
        path = ".".join(map(str, error.absolute_path)) or "$"
        errors.append(f"{path}: {error.message}")
    return errors


def _labels_errors(field, value, spec):
    if value is None:
        return []
    labels = spec.get("labels")
    if labels:
        actual = value.split("+")
    elif field == "lighting_type":
        labels, actual = spec["items"]["enum"], value
    else:
        return []
    canonical = [label for label in labels if label in actual]
    return [] if actual == canonical else [f"{field}: use allowed labels once, in dictionary order"]


def _close(actual, expected):
    # Arithmetic tolerance only; this is not a measurement-accuracy guarantee.
    return math.isclose(actual, expected, rel_tol=1e-9, abs_tol=1e-10)


def _feature_errors(data, schema):
    errors = []
    fields = schema["properties"]
    for field, spec in fields.items():
        errors.extend(_labels_errors(field, data[field], spec))
    if data["length_m"] is not None and data["width_m"] is not None:
        if data["width_m"] > data["length_m"]:
            errors.append("width_m: must not exceed length_m")

    formulas = {
        "length_width_ratio": lambda a, b: a / b,
        "cv_compactness": lambda a, p: 4 * math.pi * a / p**2,
        "cv_rectangularity": lambda a, length, width: a / (length * width),
        "volume_m3": lambda area, height: area * height,
        "height_width_ratio": lambda height, width: height / width,
    }
    for field, formula in formulas.items():
        operands = [data[name] for name in fields[field]["depends-on"]]
        actual = data[field]
        if any(value is None for value in operands):
            # Reviewed PNG may yield scale-free shape values; its provenance
            # must be verified by the future geometry adapter, not invented here.
            if actual is not None and "reviewed_PNG_fallback" not in fields[field]["source"]:
                errors.append(f"{field}: missing prerequisite; expected null")
        else:
            try:
                expected = formula(*operands)
                if actual is None or not _close(actual, expected):
                    errors.append(f"{field}: expected unrounded formula result {expected!r}")
            except (OverflowError, ZeroDivisionError):
                errors.append(f"{field}: invalid or overflowing operands")

    for field in ("cv_convexity", "enclosure_ratio", "furniture_density"):
        if data[field] is not None and any(data[d] is None for d in fields[field]["depends-on"]):
            if "reviewed_PNG_fallback" not in fields[field]["source"]:
                errors.append(f"{field}: missing prerequisite; expected null")
    colors, shares, gap = [], [], False
    for index in (1, 2, 3):
        color, share = data[f"color_{index}_hex"], data[f"color_{index}_pct"]
        if (color is None) != (share is None):
            errors.append(f"color_{index}: HEX and percentage must be null together")
        if color is None:
            gap = True
        elif gap:
            errors.append(f"color_{index}: missing earlier rank")
        if color is not None:
            colors.append(color)
        if share is not None:
            shares.append(share)
    if len(colors) != len(set(colors)):
        errors.append("colors: do not pad missing clusters with repeated HEX values")
    if shares != sorted(shares, reverse=True) or sum(shares) > 100 + 1e-9:
        errors.append("colors: percentages must be descending, total <= 100")
    semantic = [data[key] for key, spec in fields.items() if "semantic-labels" in spec]
    if all(value is not None for value in semantic) and sum(semantic) > 100 + 1e-9:
        errors.append("semantics: exclusive groups with the same valid images cannot sum above 100")
    return errors


def _relative_path(value):
    return (bool(value) and not PurePosixPath(value).is_absolute()
            and not PureWindowsPath(value).drive and "\\" not in value
            and ".." not in PurePosixPath(value).parts)


def _understanding_errors(data, schema):
    errors = []
    fields = schema["properties"]
    paths = [data["_meta"]["source_unit"]]
    if data["plan"]["image"] is not None:
        paths.append(data["plan"]["image"])
    photo_index = {}
    for photo in data["photos"]:
        image = photo["image"]
        paths.append(image)
        if image in photo_index:
            errors.append(f"photos: duplicate image {image}")
        photo_index[image] = photo
        for field, obs in photo["observations"].items():
            errors.extend(f"{image}: {e}" for e in _labels_errors(field, obs["value"], fields[field]))
            value = obs["value"]
            if isinstance(value, (str, list)) and "其他" in value:
                if not (obs.get("other_description") or "").strip():
                    errors.append(f"{image}/{field}: other_description is required for 其他")
        height = photo["observations"]["ceiling_height_m"]
        if height["status"] == "usable" and (photo["height_basis"] is None or photo["height_region"] is None):
            errors.append(f"{image}: usable height requires references and height_region")
    assessment = data["unit_assessments"]
    if assessment["computed_colors_ref"] is not None:
        paths.append(assessment["computed_colors_ref"])
    for path in paths:
        if not _relative_path(path):
            errors.append(f"{path!r}: use a relative POSIX path without parent traversal")
    refs = assessment["image_inputs"]
    for ref in refs:
        if ref not in photo_index or not photo_index[ref]["included"]:
            errors.append(f"unit_assessments: unknown or excluded image {ref}")
    if assessment["color_scheme"]["status"] == "usable" and not refs:
        errors.append("color_scheme: usable assessment needs photo references")

    plan = data["plan"]
    if plan["space_type"]["value"] is not None:
        if plan["purpose_source"] is None or (plan["purpose_source"] == "plan" and plan["image"] is None):
            errors.append("space_type: selected label requires a plan or human-confirmed purpose")
    elif plan["purpose_source"] == "human_confirmed":
        errors.append("space_type: human-confirmed purpose requires a selected label")
    if plan["space_type"]["value"] == "其他" and not (plan["space_type"].get("other_description") or "").strip():
        errors.append("space_type: 其他 requires the actual known purpose")
    seating = plan["seating_review"]
    for role in ("chair", "sofa"):
        field = f"{role}_count"
        total, partial = seating[field], seating["confirmed_partial"][field]
        unresolved = any(role in item["possible_types"] for item in seating["unresolved_objects"])
        if plan["image"] is None and (total is not None or partial is not None or seating["unresolved_objects"]):
            errors.append(f"seating_review/{field}: no planar observations without a plan")
        if total is not None and unresolved:
            errors.append(f"seating_review/{field}: affected category still has unresolved objects")
        if total is not None and partial is not None and partial > total:
            errors.append(f"seating_review/{field}: confirmed partial exceeds candidate total")
    object_refs = [item["object_ref"] for item in seating["unresolved_objects"]]
    if len(object_refs) != len(set(object_refs)):
        errors.append("seating_review: duplicate unresolved object reference")

    resolution = data["height_resolution"]
    if resolution is not None:
        usable = {name: p for name, p in photo_index.items() if p["included"] and p["observations"]["ceiling_height_m"]["status"] == "usable"}
        if resolution["source_type"] == "default_assumption":
            if usable:
                errors.append("height_resolution: do not replace usable height estimates with a default; review erroneous observations first")
        else:
            selected = resolution["image_inputs"]
            expected_names = {name for name, p in usable.items() if p["height_region"] == resolution["height_region"]}
            if set(selected) != expected_names or not selected:
                errors.append("height_resolution: use all valid estimates in the selected near-equal-height region")
            else:
                expected = statistics.median(usable[name]["observations"]["ceiling_height_m"]["value"] for name in selected)
                if not _close(resolution["value_m"], expected):
                    errors.append(f"height_resolution: median should be {expected!r}")
    return errors


def require_space_type(data):
    """Require a selected primary use; uncertainty remains in the observation."""
    observation = data["plan"]["space_type"]
    if observation["value"] is None:
        raise ValueError("space_type: a primary-use label is required before final extraction; "
                         "have the multimodal model classify the readable complete plan or supply "
                         "a human-confirmed purpose. Do not default to other. "
                         f"Observation: {observation['evidence']}")
    return observation["value"]


def validate(data, kind, understanding=None):
    """Raise ValueError on format or checkable consistency errors; never mutate."""
    schemas, registry = load_contracts()
    errors = _schema_errors(data, kind, schemas, registry)
    if not errors:
        errors = (_feature_errors(data, schemas["features"]) if kind == "features"
                  else _understanding_errors(data, schemas["features"]))
    if errors:
        raise ValueError("\n".join(errors))
    if understanding is not None:
        if kind != "features":
            raise ValueError("An understanding record can only accompany features")
        validate(understanding, "understanding")
        if data["case_name"] != understanding["_meta"]["case_name"]:
            raise ValueError("case_name: feature and understanding records differ")
        if data["space_type"] != require_space_type(understanding):
            raise ValueError("space_type: final label must match the selected plan or human-confirmed purpose")
        resolution = understanding["height_resolution"]
        if resolution is None or not _close(data["ceiling_height_m"], resolution["value_m"]):
            raise ValueError("ceiling_height_m: requires a matching resolved height record")


def check_contracts():
    schemas, _ = load_contracts()
    schema = schemas["features"]
    properties = schema["properties"]
    expected_ids = [f"F{i:02d}" for i in range(1, 45)]
    ids = [spec["id"] for spec in properties.values()]
    grouped = [fid for group in schema["groups"] for fid in group["ids"]]
    if ids != expected_ids or sorted(grouped) != expected_ids or schema["required"] != list(properties):
        raise ValueError("Dictionary must contain F01-F44 exactly once, in order, all required")
    labels = [label for spec in properties.values() for label in spec.get("semantic-labels", [])]
    if len(labels) != len(set(labels)):
        raise ValueError("Semantic groups overlap")
    for field, spec in properties.items():
        for dep in spec.get("depends-on", []):
            if dep not in properties:
                raise ValueError(f"{field}: unknown prerequisite {dep}")
    for kind, document in schemas.items():
        if document["version"] != schema["version"]:
            raise ValueError("Contract versions differ")
        if document["rule-revision"] != schema["rule-revision"]:
            raise ValueError("Contract rule revisions differ")
        for example in document["examples"]:
            validate(example, kind)
    return schemas


def reference_views(schema):
    """Generate the existing human-readable views from the single dictionary."""
    fields = schema["properties"]
    headings = ["编号", "field", "中文名", "类型", "单位", "来源", "处理方式", "汇总方式", "允许标签", "公式", "显示小数位", "说明"]
    rows = []
    for key, spec in fields.items():
        types = spec["type"] if isinstance(spec["type"], list) else [spec["type"]]
        labels = spec.get("labels", spec.get("enum", spec.get("items", {}).get("enum", [])))
        rows.append([spec["id"], key, spec["title"], "/".join(types), spec["unit"], "+".join(spec["source"]), spec["method"], spec["aggregation"], "、".join(str(v) for v in labels if v is not None), spec.get("formula", ""), spec["display-decimals"], spec["description"]])
    csv_file = io.StringIO(newline="")
    writer = csv.writer(csv_file, lineterminator="\n")
    writer.writerow(headings)
    writer.writerows(rows)
    state = ("新版单元入口run_features.py已接通；实案验收与限制见[完整提取与验收](44项完整提取与验收.md)。"
             if schema.get("implementation-status") == "single_unit_pipeline_supported"
             else "格式规范已落库；实现进度以Skill入口为准，不以字典存在作为实案通过证明。")
    lines = ["# 特征字段总表（44项）", "",
             f"结构版本：`{schema['version']}`；规则修订：`{schema['rule-revision']}`。本表由[字段字典](feature_dictionary.json)自动生成；只编辑JSON，再运行`python scripts/validate_contract.py --sync-views`同步CSV与本表。", "",
             f"**状态：{state}**", "",
             "- 每个单元一份`features.json`，恰好44个键；允许未知的字段为`null`，不是0、-1或空字符串。",
             "- F01必须核实；F10必须选一个主要用途，待复核候选保留值和状态；F15正常提取优先，仅失败或明显异常时最终3m兜底，来源另记。",
             "- 本表为人工视图；完整共用规则、评分锚点、语义标签、依赖量、显示精度和待测试参数保存在字典中。",
             "- [理解JSON规范](llm_understanding.schema.json)保存平面与逐图依据；两份规范各自的`examples`均为虚构演示，不是实际输出。", ""]
    by_id = {row[0]: row for row in rows}
    for group in schema["groups"]:
        lines += [f"## {group['name']}（{len(group['ids'])}项）", "", "| 编号 | 字段 | 含义 | 类型／单位 | 来源与工具 | 标签／公式／汇总 | 处理规则 |", "| --- | --- | --- | --- | --- | --- | --- |"]
        for fid in group["ids"]:
            row = by_id[fid]
            detail = "；".join(value for value in [row[8], row[9], row[7]] if value)
            cells = [row[0], f"`{row[1]}`", row[2], f"{row[3]}；{row[4]}", f"{row[5]}；{row[6]}", detail, row[11]]
            lines.append("| " + " | ".join(cell.replace("|", "\\|").replace("\n", "<br />") for cell in cells) + " |")
        lines.append("")
    lines += ["## 最终JSON示例", "", "以下为虚构的完整单元记录，只演示格式与数值关系；不代表已读取或分析任何真实案例。", "", "```json", json.dumps(schema["examples"][0], ensure_ascii=False, indent=2, allow_nan=False), "```", ""]
    return {"feature_dictionary.csv": ("\ufeff" + csv_file.getvalue()).encode("utf-8"), "特征字段总表.md": "\n".join(lines).encode("utf-8")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kind", choices=FILES, default="features")
    parser.add_argument("--json", type=Path)
    parser.add_argument("--understanding", type=Path, help="Optional matching resolved understanding JSON")
    parser.add_argument("--check", action="store_true", help="Check contracts and embedded synthetic examples")
    parser.add_argument("--sync-views", action="store_true", help="Regenerate existing reference CSV/MD only")
    parser.add_argument("--check-views", action="store_true", help="Fail if reference CSV/MD drifted")
    args = parser.parse_args()
    if not any((args.json, args.check, args.sync_views, args.check_views)):
        parser.error("Choose --json, --check, --sync-views or --check-views")
    if args.understanding and (not args.json or args.kind != "features"):
        parser.error("--understanding requires --json and --kind features")
    try:
        schemas = check_contracts()
        if args.sync_views or args.check_views:
            for filename, content in reference_views(schemas["features"]).items():
                path = REFERENCES / filename
                if args.sync_views:
                    path.write_bytes(content)
                elif not path.exists() or path.read_bytes() != content:
                    raise ValueError(f"Reference view drift: {filename}; run --sync-views")
        if args.json:
            record = read_json(args.understanding) if args.understanding else None
            validate(read_json(args.json), args.kind, understanding=record)
        print("PASS: contract/format consistency only; no extraction or accuracy verification.")
    except (ValueError, OSError) as exc:
        parser.exit(1, f"FAIL: {exc}\n")


if __name__ == "__main__":
    main()
