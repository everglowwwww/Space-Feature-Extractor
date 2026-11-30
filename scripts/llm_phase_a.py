#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Prepare, validate and save 44-field phase-A observations.

Use --import-json for observations produced by the current multimodal agent;
this path does not load connection settings or call a model. Optional remote
generation retains the existing configured transport. All writes require a
new path under output/. DXF fusion and feature aggregation are separate steps.
"""

import argparse
import base64
import json
import mimetypes
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from validate_contract import load_contracts, parse_json, read_json, validate

SKILL_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = SKILL_ROOT / "config" / "deepseek.json"
PROMPT_TEMPLATE = SKILL_ROOT / "references" / "llm_prompt_template.md"

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png"}
LLM_FIELDS = (
    "case_name", "space_type", "chair_count", "sofa_count", "ceiling_height_m", "floor_material",
    "wall_material", "ceiling_material", "color_scheme", "lighting_type",
    "num_visible_lights", "estimated_illuminance_lux", "openness_score", "privacy_score",
)


def load_config(path: Path) -> dict:
    if not path.exists():
        raise ValueError(f"配置文件不存在：{path}；导入当前模型的JSON无需此配置。")
    config = read_json(path)
    for key in ("base_url", "api_key", "model"):
        if not isinstance(config.get(key), str) or not config[key].strip():
            raise ValueError(f"连接配置缺少有效的 {key}")
    return config


def find_case_images(case_dir: Path):
    """Use explicit plan/photo filenames, including uppercase image suffixes."""
    images = sorted(p for p in case_dir.iterdir()
                    if p.is_file() and p.suffix.lower() in IMAGE_SUFFIXES)
    plans = [p for p in images if p.stem.lower() == "plan"]
    photos = [p for p in images if p.stem.lower().startswith("photo_")]
    if len(plans) > 1:
        raise ValueError("发现多个plan图，请先明确唯一对应平面，不自动选择。")
    if not plans and not photos:
        raise ValueError("未找到plan或photo_*图像，不能生成空间观察。")
    for image in plans + photos:
        if not image.resolve().is_relative_to(case_dir.resolve()):
            raise ValueError(f"图像链接超出单元目录：{image.name}")
    return (plans[0] if plans else None), photos


def case_metadata(case_dir: Path, case_name: str, model=None):
    root = SKILL_ROOT.resolve()
    case_dir = case_dir.resolve()
    if not case_dir.is_dir() or not case_dir.is_relative_to(root / "input"):
        raise ValueError("案例目录必须是本Skill的input内已有单元目录。")
    schemas, _ = load_contracts()
    pattern = schemas["features"]["properties"]["case_name"]["pattern"]
    if not re.fullmatch(pattern, case_name):
        raise ValueError("--name须为已核对的城市-项目名称-单元编号，不从目录猜测城市。")
    return {
        "schema_version": schemas["understanding"]["version"],
        "case_name": case_name,
        "source_unit": case_dir.relative_to(root).as_posix(),
        "is_example": False,
        "model": model,
    }


def prepare_prompt(metadata, plan, photos):
    schemas, _ = load_contracts()
    understanding = {k: v for k, v in schemas["understanding"].items() if k != "examples"}
    features = schemas["features"]
    field_rules = {
        "$schema": features["$schema"],
        "$id": features["$id"],
        "type": "object",
        "properties": {name: features["properties"][name] for name in LLM_FIELDS},
    }
    inputs = {"_meta": metadata, "plan_image": plan.name if plan else None,
              "photo_images": [p.name for p in photos]}
    blocks = [PROMPT_TEMPLATE.read_text(encoding="utf-8")]
    for title, value in (("本次身份与图像清单", inputs), ("理解JSON规范", understanding),
                         ("规范引用的字段定义与标签", field_rules)):
        blocks.append(f"## {title}\n\n```json\n"
                      + json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n```")
    return "\n\n".join(blocks)


def encode_image(path: Path) -> str:
    mime = mimetypes.guess_type(str(path))[0] or "image/jpeg"
    data = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{data}"


def build_messages(prompt: str, plan: Path, photos: list, case_name: str, detail: str):
    """Keep the existing text-first transport, with explicit image roles."""
    image_list = []
    if plan is not None:
        image_list.append(f"  - 第1张：完整单元平面图 {plan.name}")
    for ph in photos:
        image_list.append(f"  - 第{len(image_list) + 1}张：现场透视照 {ph.name}")

    text = (
        f"请对共享办公空间案例「{case_name}」进行空间理解分析。\n\n"
        f"本请求附加 {len(image_list)} 张图片，顺序如下；请实际逐张观察。"
        "无法读取时如实记录失败，不编造图像内容：\n"
        + "\n".join(image_list)
        + f"\n\n{prompt}\n\n"
        "平面与局部照片按各自职责分别记录，照片不得补齐平面尺寸或数量。"
        "严格按照上述 JSON Schema 输出，"
        "只输出 JSON 本体，不要输出任何其他文字或解释。"
    )
    content = [{"type": "text", "text": text}]
    if plan is not None:
        content.append({
            "type": "image_url",
            "image_url": {"url": encode_image(plan), "detail": detail},
        })
    for ph in photos:
        content.append({
            "type": "image_url",
            "image_url": {"url": encode_image(ph), "detail": detail},
        })
    return [{"role": "user", "content": content}]


def call_api(cfg: dict, messages: list, stream: bool = False):
    url = cfg["base_url"].rstrip("/") + "/chat/completions"
    headers = {
        "Authorization": f"Bearer {cfg['api_key']}",
        "Content-Type": "application/json",
    }
    body = {
        "model": cfg["model"],
        "messages": messages,
        "temperature": cfg.get("temperature", 0.2),
        "max_tokens": cfg.get("max_tokens", 8192),
        "stream": stream,
    }
    # 推理控制：实验版思维模型默认会消耗大量 token 思考，可关闭以快速得到完整 JSON
    if cfg.get("thinking_disabled"):
        body["thinking"] = {"type": "disabled"}
    if cfg.get("reasoning_effort"):
        body["reasoning_effort"] = cfg["reasoning_effort"]
    if stream:
        return call_api_stream(url, headers, body, cfg.get("timeout_s", 600))
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"),
                                 headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=cfg.get("timeout_s", 600)) as resp:
        return json.loads(resp.read().decode("utf-8"))


def call_api_stream(url, headers, body, timeout):
    """SSE 流式调用，逐块拼接 content，用于长输出的实时观察。"""
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"),
                                 headers=headers, method="POST")
    collected = []
    reasoning = []
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        for raw in resp:
            line = raw.decode("utf-8").strip()
            if not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if payload == "[DONE]":
                break
            try:
                chunk = json.loads(payload)
            except json.JSONDecodeError:
                continue
            delta = chunk.get("choices", [{}])[0].get("delta", {})
            if delta.get("reasoning_content"):
                reasoning.append(delta["reasoning_content"])
            if delta.get("content"):
                collected.append(delta["content"])
                sys.stdout.write(delta["content"])
                sys.stdout.flush()
    sys.stdout.write("\n")
    return {
        "choices": [{
            "message": {
                "content": "".join(collected),
                "reasoning_content": "".join(reasoning),
            }
        }]
    }


def extract_json(text: str) -> dict:
    """Accept one JSON object or one fenced object, never silently repair it."""
    text = text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines[0].lower() not in ("```", "```json") or lines[-1] != "```":
            raise ValueError("JSON代码围栏不完整")
        text = "\n".join(lines[1:-1])
    data = parse_json(text)
    if not isinstance(data, dict):
        raise ValueError("模型回复必须是单个JSON对象")
    return data


def api_call_with_retry(cfg, messages, stream=False):
    retries = cfg.get("max_retries", 3)
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            return call_api(cfg, messages, stream=stream)
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")[:500]
            last_err = f"HTTP {e.code}: {body}"
            # 4xx 客户端错误（除429限流）重试无意义
            if 400 <= e.code < 500 and e.code != 429:
                break
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
            last_err = str(e)
        print(f"[重试 {attempt}/{retries}] {last_err}", file=sys.stderr)
        time.sleep(3 * attempt)
    sys.exit(f"[错误] API 调用失败：{last_err}")


def validate_observations(data, metadata, plan, photos):
    validate(data, "understanding")
    for key in ("schema_version", "case_name", "source_unit", "is_example"):
        if data["_meta"][key] != metadata[key]:
            raise ValueError(f"_meta.{key}与本次已确认输入不一致")
    model = data["_meta"]["model"]
    if isinstance(model, str) and not model.strip():
        raise ValueError("不可确认模型标识时使用null，不用空字符串")
    if metadata["model"] is not None and model not in (None, metadata["model"]):
        raise ValueError("_meta.model与本次配置的模型标识不一致")
    if data["plan"]["image"] != (plan.name if plan else None):
        raise ValueError("plan.image与本次平面图不一致")
    if plan is None:
        seating = data["plan"]["seating_review"]
        if (any(seating[k] is not None or seating["confirmed_partial"][k] is not None
                for k in ("chair_count", "sofa_count")) or seating["unresolved_objects"]):
            raise ValueError("未提供平面图，不能填写椅子／沙发候选、部分计数或平面对象")
    if sorted(p["image"] for p in data["photos"]) != sorted(p.name for p in photos):
        raise ValueError("photos须逐一对应全部输入照片，包含排除记录，不得缺漏或增加")
    if data["height_resolution"] is not None:
        raise ValueError("阶段A只写原始观察，height_resolution须为null；汇总和3m兜底由后续程序完成")
    if data["unit_assessments"]["computed_colors_ref"] is not None:
        raise ValueError("本入口未提供程序主色结果，computed_colors_ref须为null")


def check_output_path(path: Path):
    if path.is_symlink() or path.exists():
        raise ValueError("输出路径已存在，不能覆盖历史结果；请指定新的批次或文件")
    resolved = path.resolve()
    if not resolved.is_relative_to(SKILL_ROOT.resolve() / "output"):
        raise ValueError("输出必须位于本Skill的output内，不能写入input或其他目录")
    if resolved.suffix.lower() != ".json":
        raise ValueError("输出文件须使用.json扩展名")
    return resolved


def save_observations(data, out_path, metadata, plan, photos):
    validate_observations(data, metadata, plan, photos)
    out_path = check_output_path(out_path)
    content = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("x", encoding="utf-8") as stream:
        stream.write(content)
    return out_path


def main(argv=None):
    ap = argparse.ArgumentParser(description="44项规则阶段A：多模态观察与校验保存")
    ap.add_argument("--case-dir", type=Path, help="input内的单元目录")
    ap.add_argument("--name", help="已核对的城市-项目名称-单元编号")
    ap.add_argument("--out", type=Path, help="output内尚不存在的JSON路径；不自动选取或覆盖")
    ap.add_argument("--config", type=Path, default=DEFAULT_CONFIG, help="API 配置文件路径")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--ping", action="store_true", help="仅测试已有连接的文本响应")
    mode.add_argument("--import-json", type=Path, help="导入当前多模态模型的观察JSON；不读取连接配置、不调用模型")
    mode.add_argument("--dry-run", action="store_true", help="打印图像清单及完整提示词，不读配置、不调用模型、不写文件")
    ap.add_argument("--stream", action="store_true", help="流式输出（实时看到模型回复）")
    args = ap.parse_args(argv)
    if args.stream and (args.import_json or args.dry_run or args.ping):
        ap.error("--stream仅用于生成调用")
    try:
        if args.ping:
            cfg = load_config(args.config)
            response = api_call_with_retry(cfg, [{"role": "user", "content": "回复两个字：连通"}])
            print(f"[Ping] {response['choices'][0]['message'].get('content', '')!r}；未验证读图能力")
            return
        if not args.case_dir or not args.name:
            ap.error("需要 --case-dir 和已核对的 --name")
        metadata = case_metadata(args.case_dir, args.name)
        plan, photos = find_case_images(args.case_dir)
        if args.dry_run:
            print("[Dry-run] 仅准备提示词与清单；执行者仍须实际打开全部图像，未完成识别。")
            print(prepare_prompt(metadata, plan, photos))
            return
        if args.out is None:
            ap.error("需要显式指定 --out；建议使用output/_validation内的新批次")
        out_path = check_output_path(args.out)
        if args.import_json:
            data = extract_json(args.import_json.read_text(encoding="utf-8-sig"))
        else:
            cfg = load_config(args.config)
            metadata["model"] = cfg["model"]
            prompt = prepare_prompt(metadata, plan, photos)
            messages = build_messages(prompt, plan, photos, args.name, cfg.get("image_detail", "high"))
            print(f"[请求] 模型 {cfg['model']}；{len(photos)} 张照片；不生成平面几何或像素统计")
            response = api_call_with_retry(cfg, messages, stream=args.stream)
            data = extract_json(response["choices"][0]["message"].get("content") or "")
        out_path = save_observations(data, out_path, metadata, plan, photos)
    except (ValueError, OSError) as exc:
        ap.exit(1, f"[错误] {exc}\n未接受新观察记录；不自动修补数据或覆盖旧文件。\n")
    print(f"[保存] {out_path}")
    print("[范围] 阶段A格式与输入检查通过，不证明观察准确；DXF用dxf_parser.py复核，随后用run_features.py输出44项、来源与复核图；不进入旧阶段B。")


if __name__ == "__main__":
    main()
