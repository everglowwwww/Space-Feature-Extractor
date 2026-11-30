#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
空间聚类 —— 从各空间单元的特征数据提取"典型原型"（可复用、mode 可插拔）。

用途：把 30 个空间单元按指定特征子集聚类，输出典型原型（簇心/代表）+ 归属 + 可视化 + CSV。
聚类结果沉淀在 skill 中，本脚本=唯一实现，无需每次重写。

复用方式（一个脚本，靠 --mode 切不同研究目的）：
  --mode shell     # 空间原型（壳子，5 物理围护字段）→ VR 构建的壳子原型
  --mode function  # 空间功能类型（语义功能要素占比）→ 功能混合度
  --mode style     # 视觉陈设风格（色彩/材质/光/感知；含文本字段自动 One-Hot）→ 陈设方案

用法：
  python scripts/cluster_spaces.py --mode shell     # 壳子（默认 k=3）
  python scripts/cluster_spaces.py --mode function  # 功能类型（自动定 k）
  python scripts/cluster_spaces.py --mode style     # 风格
  python scripts/cluster_spaces.py --mode <m> --k 4 # 指定 k
  python scripts/cluster_spaces.py --mode <m> --out output/cluster
"""
import os, sys, json, csv, argparse
import copy
from pathlib import Path
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INPUT = os.path.join(ROOT, "input")
OUTPUT = os.path.join(ROOT, "output")

# ---------------------------------------------------------------------------
# 各聚类模式的特征子集（数值字段 + 分类字段）。加新聚类只需在此扩展。
# ---------------------------------------------------------------------------
MODES = {
    "shell": {
        "desc": "空间原型聚类（壳子：物理围护参数）",
        "num_fields": ["net_area_m2", "ceiling_height_m",
                       "length_width_ratio", "height_width_ratio", "enclosure_ratio"],
        "cat_fields": [],
        "default_k": 3,  # 经轮廓系数+可解释性确认
        "field_cn": {"net_area_m2": "净使用面积(㎡)", "ceiling_height_m": "层高(m)",
                     "length_width_ratio": "长宽比", "height_width_ratio": "高宽比",
                     "enclosure_ratio": "围合度"},
    },
    "function": {
        "desc": "空间功能类型聚类（空间构成：功能要素占比）",
        "num_fields": ["sem_seating_pct", "sem_work_surface_pct", "sem_storage_pct",
                       "sem_plant_deco_pct", "sem_lighting_pct", "sem_window_door_pct",
                       "furniture_density"],
        "cat_fields": [],
        "field_cn": {"sem_seating_pct": "座椅占比%", "sem_work_surface_pct": "台面占比%",
                     "sem_storage_pct": "储物占比%", "sem_plant_deco_pct": "植物占比%",
                     "sem_lighting_pct": "照明占比%", "sem_window_door_pct": "门窗占比%",
                     "furniture_density": "家具密度"},
    },
    "style": {
        "desc": "视觉陈设风格聚类（色彩/材质/光/感知，含文本One-Hot）",
        "num_fields": ["color_temperature_K", "estimated_illuminance_lux", "daylight_factor",
                       "openness_score", "privacy_score", "estimated_RT60_s",
                       "furniture_density", "sofa_count", "chair_count",
                       "cv_brightness", "cv_contrast", "cv_color_temperature_K",
                       "cv_warmth_index", "cv_saturation", "cv_depth_cue"],
        "cat_fields": ["color_scheme", "floor_material", "wall_material",
                       "ceiling_material", "lighting_type"],
        "field_cn": {"color_temperature_K": "色温(K)", "estimated_illuminance_lux": "照度(lux)",
                     "daylight_factor": "采光系数", "openness_score": "开阔感",
                     "privacy_score": "私密性", "estimated_RT60_s": "混响RT60(s)",
                     "furniture_density": "家具密度", "sofa_count": "沙发数量",
                     "chair_count": "椅子数量", "cv_brightness": "画面亮度",
                     "cv_contrast": "对比度", "cv_color_temperature_K": "色温CV(K)",
                     "cv_warmth_index": "冷暖指数", "cv_saturation": "饱和度",
                     "cv_depth_cue": "纵深感"},
    },
    "furnishing": {
        "desc": "陈设配置聚类（密度 / 形态复杂度——论文实验自变量）",
        "num_fields": ["furniture_density", "sofa_count", "chair_count",
                       "sem_seating_pct", "sem_work_surface_pct", "sem_storage_pct",
                       "sem_plant_deco_pct", "sem_lighting_pct",
                       "color_1_pct", "color_2_pct", "color_3_pct"],
        "cat_fields": [],
        "field_cn": {"furniture_density": "家具密度", "sofa_count": "沙发数量",
                     "chair_count": "椅子数量", "sem_seating_pct": "座椅占比%",
                     "sem_work_surface_pct": "台面占比%", "sem_storage_pct": "储物占比%",
                     "sem_plant_deco_pct": "植物占比%", "sem_lighting_pct": "照明占比%",
                     "color_1_pct": "主色1占比%", "color_2_pct": "主色2占比%",
                     "color_3_pct": "主色3占比%"},
    },
}

# Preserve the explicit legacy output-tree interface; never relabel old capacity
# values as new object counts. Current datasets always use MODES above.
LEGACY_MODES = copy.deepcopy(MODES)
for _config in LEGACY_MODES.values():
    _old_keys = {"chair_count": "total_seats", "sofa_count": "seating_density_per_m2"}
    _config["num_fields"] = [_old_keys.get(f, f) for f in _config["num_fields"]]
    _config["field_cn"] = {_old_keys.get(f, f): "总座位数" if f == "chair_count" else
                           "座位密度" if f == "sofa_count" else label
                           for f, label in _config["field_cn"].items()}


def discover_units():
    units = []
    for proj in sorted(os.listdir(INPUT)):
        pp = os.path.join(INPUT, proj)
        if not os.path.isdir(pp):
            continue
        if not proj[:1].isdigit() and "-" not in proj[:2]:
            continue
        for u in sorted(os.listdir(pp)):
            if os.path.isdir(os.path.join(pp, u)) and os.path.isfile(os.path.join(pp, u, "plan.png")):
                units.append((proj, u))
    return units


def load_features(proj, unit):
    with open(os.path.join(OUTPUT, proj, unit, "features.json"), encoding="utf-8") as f:
        return json.load(f)


def build_matrix(units, mode):
    """抽取该 mode 特征：返回 (X_num ndarray, num_names, cat_df, labels)。cat_df 可为 None。"""
    cfg = LEGACY_MODES[mode]
    import pandas as pd
    X_num, labels, cat_rows = [], [], []
    for proj, unit in units:
        feats = load_features(proj, unit)
        labels.append(f"{proj} {unit}")
        X_num.append([float(feats[f]) if feats.get(f) is not None else np.nan
                      for f in cfg["num_fields"]])
        cat_rows.append({c: (feats.get(c) or "") for c in cfg["cat_fields"]})
    num_names = [cfg["field_cn"].get(f, f) for f in cfg["num_fields"]]
    cat_df = pd.DataFrame(cat_rows, index=labels) if cfg["cat_fields"] else None
    return np.array(X_num, dtype=float), num_names, cat_df, labels


def encode_matrix(X_num, cat_df, num_names):
    """数值标准化 + 分类 One-Hot，返回 (Xenc, enc_names, num_scaler, cat_dot)。"""
    from sklearn.preprocessing import StandardScaler
    num_scaler = StandardScaler()
    Xs_num = num_scaler.fit_transform(X_num)
    if cat_df is not None and len(cat_df.columns):
        import pandas as pd
        onehot = pd.get_dummies(cat_df, prefix_sep="__")
        Xenc = np.hstack([Xs_num, onehot.values.astype(float)])
        def _nm(x):
            s = str(x)
            return s.replace("__", "(", 1) + ")" if "__" in s else s
        enc_names = num_names + [_nm(c) for c in onehot.columns]
        return Xenc, enc_names, num_scaler, cat_df
    return Xs_num, num_names, num_scaler, None


def build_dataset_matrix(dataset, mode, missing="error"):
    """Use only explicit current-batch records; do not read the legacy output tree."""
    import pandas as pd
    from validate_contract import load_contracts
    cfg = MODES[mode]
    fields = cfg["num_fields"] + cfg["cat_fields"]
    removed = set(fields) - set(load_contracts()[0]["features"]["properties"])
    if removed:
        raise ValueError(f"Mode {mode} still uses removed fields; not supported for 44-field data: {sorted(removed)}")
    if missing not in ("error", "exclude"):
        raise ValueError("Unknown missing-value policy.")
    included, excluded = [], []
    audit = {s["case_name"]: s for s in dataset["sources"]}
    for row in dataset["units"]:
        bad = [f for f in fields if row[f] is None or
               (audit[row["case_name"]]["field_status"][f] == "needs_review" and f != "space_type")]
        if bad:
            excluded.append({"case_name": row["case_name"], "fields": bad,
                             "reason": "missing_or_unreviewed_selected_fields"})
        else:
            included.append(row)
    if excluded and missing == "error":
        raise ValueError("Selected clustering fields are incomplete; review or explicitly use --missing exclude: " +
                         json.dumps(excluded, ensure_ascii=False))
    if len(included) < 3:
        raise ValueError("At least three eligible units are required for clustering and silhouette evaluation.")
    labels = [r["case_name"] for r in included]
    values = np.array([[r[f] for f in cfg["num_fields"]] for r in included], dtype=float)
    if not np.isfinite(values).all():
        raise ValueError("Clustering requires finite numeric values; no silent imputation.")
    cats = pd.DataFrame([{f: json.dumps(r[f], ensure_ascii=False) if isinstance(r[f], list) else r[f]
                          for f in cfg["cat_fields"]} for r in included], index=labels) if cfg["cat_fields"] else None
    return values, [cfg["field_cn"].get(f, f) for f in cfg["num_fields"]], cats, labels, excluded


def kmeans_best_k(X, k_max=5):
    from sklearn.cluster import KMeans
    from sklearn.metrics import silhouette_score
    best_k, best_s, scores = None, -float("inf"), []
    n = len(X)
    distinct = len(np.unique(X, axis=0))
    for k in range(2, min(k_max, n - 1, distinct) + 1):
        km = KMeans(n_clusters=k, n_init=20, random_state=42).fit(X)
        if not 1 < len(set(km.labels_)) < n:
            continue
        s = silhouette_score(X, km.labels_)
        scores.append((k, s))
        if s > best_s:
            best_k, best_s = k, s
    if best_k is None:
        raise ValueError("Insufficient distinct samples for a valid silhouette evaluation.")
    return best_k, scores


def run_cluster(Xenc, labels, enc_names, num_names, cat_df, num_scaler, mode,
                fixed_k=None, out_dir=None, analysis_context=None):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from sklearn.cluster import KMeans, AgglomerativeClustering
    from sklearn.decomposition import PCA
    from sklearn.metrics import silhouette_score
    from scipy.cluster.hierarchy import linkage, dendrogram
    from collections import Counter
    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "PingFang SC",
                                     "Heiti SC", "STHeiti", "Noto Sans CJK SC",
                                     "WenQuanYi Zen Hei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False

    cfg = MODES[mode] if analysis_context is not None else LEGACY_MODES[mode]
    if np.isnan(Xenc).any():
        Xenc = np.nan_to_num(Xenc, nan=np.nanmean(Xenc, axis=0))
    Xs = np.nan_to_num(Xenc, nan=np.nanmean(Xenc, axis=0)) if np.isnan(Xenc).any() else Xenc
    n = len(Xs)
    if not np.isfinite(Xs).all() or n < 3:
        raise ValueError("Need at least three samples and finite selected fields.")
    automatic_k, scores = kmeans_best_k(Xs)
    best_k = fixed_k if fixed_k is not None else automatic_k
    if not 2 <= best_k < n or best_k > len(np.unique(Xs, axis=0)):
        raise ValueError("k must be >=2, <n_samples, and <=distinct samples.")
    km = KMeans(n_clusters=best_k, n_init=20, random_state=42).fit(Xs)
    if len(set(km.labels_)) != best_k:
        raise ValueError("KMeans did not produce the requested number of populated clusters.")
    sil = float(silhouette_score(Xs, km.labels_))
    ward = AgglomerativeClustering(n_clusters=best_k, linkage="ward").fit(Xs)
    Z = linkage(Xs, method="ward")
    os.makedirs(out_dir, exist_ok=analysis_context is None)

    print("=" * 70)
    print(f"空间聚类 [{mode}] {cfg['desc']}")
    print(f"  样本 {n} | 数值字段 {len(num_names)} 个" +
          (f" + 分类字段 {len(cfg['cat_fields'])} 个(One-Hot)" if cfg["cat_fields"] else ""))
    print(f"  采用 k = {best_k} | 轮廓系数 = {sil:.3f} | k 扫描: " +
          ", ".join(f"k{k}={s:.3f}" for k, s in scores if s is not None))
    print("=" * 70)

    # 簇心（数值部分反标准化回真实单位）
    num_cols = len(num_names)
    cen_num = num_scaler.inverse_transform(km.cluster_centers_[:, :num_cols])
    orig_num = num_scaler.inverse_transform(Xenc[:, :num_cols])   # 每单元原始数值
    print("\n[典型原型簇心（数值-真实单位）]")
    print(f"  {'簇':<3} " + "  ".join(f"{nm:>9}" for nm in num_names))
    for i, c in enumerate(cen_num):
        print(f"  {i:<3} " + "  ".join(f"{v:>9.2f}" for v in c))

    # 分类：每簇最常见类别
    cat_modes = {}
    if cat_df is not None and len(cat_df.columns):
        from collections import Counter
        for cl in range(best_k):
            members = cat_df[km.labels_ == cl]
            cat_modes[cl] = {}
            for col in cat_df.columns:
                vals = members[col].tolist()
                if vals:
                    cat_modes[cl][col] = Counter(vals).most_common(1)[0][0]
        print("\n[典型原型分类-各簇最常见类别]")
        for cl in range(best_k):
            print(f"  簇{cl}: " + " | ".join(f"{col}={cat_modes[cl].get(col,'')}" for col in cat_df.columns))

    size = Counter(km.labels_)
    singleton = {c for c, s_ in size.items() if s_ == 1}
    anomalies = [lbl for i, lbl in enumerate(labels) if km.labels_[i] in singleton]
    if anomalies:
        print("\n[异常/特殊标注] 单例簇单元:")
        for a in anomalies:
            print("   -", a)

    # --- 可视化：PCA 散点 / 簇心数值雷达 / k 轮廓 / 树状 ---
    pca = PCA(n_components=2).fit(Xs)
    pca_pts = pca.transform(Xs)
    pca_ctr = pca.transform(km.cluster_centers_)
    plt.figure(figsize=(7, 6))
    sc = plt.scatter(pca_pts[:, 0], pca_pts[:, 1], c=km.labels_, cmap="tab10", s=60)
    plt.scatter(pca_ctr[:, 0], pca_ctr[:, 1], marker="x", s=180, c="red", label="centroid")
    plt.title(f"{cfg['desc']} PCA (k={best_k})")
    plt.colorbar(sc, label="cluster"); plt.legend()
    plt.savefig(os.path.join(out_dir, "pca_scatter.png"), dpi=120, bbox_inches="tight"); plt.close()

    if num_cols >= 3:
        ang = np.linspace(0, 2 * np.pi, num_cols, endpoint=False).tolist()
        ang += ang[:1]
        fig = plt.figure(figsize=(6, 6)); ax = fig.add_subplot(111, projection="polar")
        for i, c in enumerate(km.cluster_centers_[:, :num_cols]):
            vals = c.tolist(); vals += vals[:1]
            ax.plot(ang, vals, label=f"原型{i}"); ax.fill(ang, vals, alpha=0.1)
        ax.set_xticks(ang[:-1]); ax.set_xticklabels(num_names)
        ax.set_title(f"原型标准分轮廓 (z-score; k={best_k})"); ax.legend(loc="lower right")
        plt.savefig(os.path.join(out_dir, "centroid_radar.png"), dpi=120, bbox_inches="tight"); plt.close()

    if scores:
        ks = [k for k, _ in scores if _ is not None]; ss = [s_ for _, s_ in scores if s_ is not None]
        plt.figure(figsize=(6, 4)); plt.plot(ks, ss, "o-")
        plt.axvline(best_k, color="r", ls="--"); plt.title("轮廓系数 vs k")
        plt.xlabel("k"); plt.ylabel("silhouette")
        plt.savefig(os.path.join(out_dir, "silhouette_vs_k.png"), dpi=120, bbox_inches="tight"); plt.close()

    plt.figure(figsize=(10, 5))
    dendrogram(Z, labels=[l.split()[-1] for l in labels], leaf_rotation=90, leaf_font_size=6)
    plt.title(f"层次聚类树状图 (Ward) k={best_k}")
    plt.tight_layout()
    plt.savefig(os.path.join(out_dir, "dendrogram.png"), dpi=120, bbox_inches="tight"); plt.close()

    # --- CSV ---
    csv_path = os.path.join(out_dir, "cluster_assignments.csv")
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["单元", "簇"] + num_names + ["聚类(kmeans)", "聚类(ward)", "备注"])
        for i, lbl in enumerate(labels):
            note = "异常(单例)" if km.labels_[i] in singleton else ""
            w.writerow([lbl, km.labels_[i]] + [round(v, 3) for v in orig_num[i]] +
                       [km.labels_[i], ward.labels_[i], note])
    proto_path = os.path.join(out_dir, "prototypes.csv")
    with open(proto_path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["原型"] + num_names)
        for i, c in enumerate(cen_num):
            w.writerow([i] + [round(v, 3) for v in c])

    # summary（供汇报脚本读取权威 k / 轮廓系数）
    import json as _json
    with open(os.path.join(out_dir, "cluster_summary.json"), "w", encoding="utf-8") as f:
        summary = {"mode": mode, "k": best_k, "silhouette": sil, "n_samples": n,
                   "num_fields": cfg["num_fields"], "cat_fields": cfg["cat_fields"],
                   "k_selection": "explicit_or_legacy_default" if fixed_k is not None else "silhouette_scan",
                   "k_scores": [{"k": k, "silhouette": float(s)} for k, s in scores],
                   "random_state": 42, "n_init": 20,
                   "scaler_mean": num_scaler.mean_.tolist(), "scaler_scale": num_scaler.scale_.tolist(),
                   "singleton_units": anomalies}
        if analysis_context is not None:
            summary.update(analysis_context)
        _json.dump(summary, f, ensure_ascii=False, indent=2, allow_nan=False)

    if analysis_context is not None:
        result = {"mode": mode, "k": best_k, "n_samples": n,
                  "assignments": [{"case_name": label, "cluster_id": int(km.labels_[i]),
                                   "ward_cluster_id": int(ward.labels_[i]),
                                   "selected_features": dict(zip(cfg["num_fields"], orig_num[i].tolist()))}
                                  for i, label in enumerate(labels)],
                  "centroids": [{"cluster_id": i, "features": dict(zip(cfg["num_fields"], center.tolist()))}
                                for i, center in enumerate(cen_num)],
                  "excluded_units": analysis_context["excluded_units"]}
        with open(os.path.join(out_dir, "cluster_results.json"), "x", encoding="utf-8") as stream:
            _json.dump(result, stream, ensure_ascii=False, indent=2, allow_nan=False)

    return dict(best_k=best_k, silhouette=sil, anomalies=anomalies,
                centroids=cen_num.tolist(), out_dir=out_dir)

def main():
    ap = argparse.ArgumentParser(description="空间聚类（壳子/功能/风格，可复用）")
    ap.add_argument("--mode", choices=list(MODES.keys()), default="shell")
    ap.add_argument("--k", type=int, default=None, help="指定聚类数（缺省用轮廓系数/模式默认）")
    ap.add_argument("--out", default=os.path.join(OUTPUT, "cluster"), help="输出目录")
    ap.add_argument("--dataset", type=Path, help="新版features_all.json；显式隔离，不扫描历史结果")
    ap.add_argument("--missing", choices=["error", "exclude"], default="error",
                    help="新版所选字段缺失时默认拒绝；exclude明确排除并记录，不填补")
    args = ap.parse_args()

    if args.dataset:
        from aggregate_features import digest, load_dataset
        try:
            data = load_dataset(args.dataset)
            X_num, num_names, cat_df, labels, excluded = build_dataset_matrix(data, args.mode, args.missing)
            Xenc, enc_names, scaler, cats = encode_matrix(X_num, cat_df, num_names)
            out = Path(args.out)
            out = out if out.name == args.mode else out / args.mode
            if out.exists() or out.is_symlink() or not out.resolve().is_relative_to(Path(OUTPUT).resolve()):
                raise ValueError("New clustering output must be an unused directory inside output/.")
            dataset_path = args.dataset.resolve()
            context = {"dataset_schema_version": data["_meta"]["schema_version"],
                       "feature_version": data["_meta"]["feature_version"],
                       "rule_revision": data["_meta"]["rule_revision"],
                       "dataset": {"path": dataset_path.relative_to(ROOT).as_posix(), "sha256": digest(dataset_path)},
                       "cluster_script_sha256": digest(Path(__file__)),
                       "input_units": len(data["units"]), "missing_policy": args.missing,
                       "excluded_units": excluded, "included_units": labels,
                       "purpose": "candidate_analysis_not_formal_typology_validation"}
            run_cluster(Xenc, labels, enc_names, num_names, cats, scaler, args.mode,
                        fixed_k=args.k, out_dir=str(out), analysis_context=context)
            print(f"\n输出: {out}; 参与{len(labels)}个，排除{len(excluded)}个。")
        except (ValueError, KeyError, OSError, TypeError) as exc:
            ap.exit(1, f"Clustering failed: {exc}\n")
        return

    units = discover_units()
    if not units:
        print("未找到空间单元"); return
    X_num, num_names, cat_df, labels = build_matrix(units, args.mode)
    Xenc, enc_names, num_scaler, cat_df2 = encode_matrix(X_num, cat_df, num_names)
    fixed_k = args.k if args.k is not None else MODES[args.mode].get("default_k")
    out_dir = args.out if args.out.endswith(args.mode) else os.path.join(args.out, args.mode)
    run_cluster(Xenc, labels, enc_names, num_names, cat_df2, num_scaler, args.mode,
                fixed_k=fixed_k, out_dir=out_dir)
    print(f"\n输出: {out_dir}")


if __name__ == "__main__":
    main()
