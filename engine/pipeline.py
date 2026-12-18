"""Reproducible validation -> locked test -> separate all-data demo model."""
from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import asdict, replace
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from .benchmark import run_benchmarks
from .data import ARTIFACTS, ROOT, download, load_dataset, retain_training, split_ratings, to_matrix, write_json
from .evaluation import evaluate, paired_bootstrap
from .models import BiasMF, Config, ItemKNN
from .ranking import rerank
from .store import Store

METHOD_NAMES = {"A": "热门推荐", "B": "普通 ItemKNN", "C": "评分偏置校准 ItemKNN",
                "D": "统一热门惩罚", "E": "个人热门校准", "F": "Bias-MF"}


def select_calibration(candidates, reference_ndcg, tolerance=0.03):
    feasible = [row for row in candidates if row["metrics"]["ndcg@10"] >= reference_ndcg * (1 - tolerance)]
    return min(feasible, key=lambda row: (row["metrics"]["calibration_distance@10"], -row["metrics"]["ndcg@10"], row["weight"]))


def run_pipeline(seed=42, full=False, benchmarks=True, robustness=True, progress=print):
    study = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "_" + uuid.uuid4().hex[:6]
    out = ARTIFACTS / study
    out.mkdir(parents=True, exist_ok=True)
    progress("读取真实数据并冻结实验划分")
    download()
    data = load_dataset()
    store = Store()
    store.import_dataset(data)
    # Use current managed observations, including any user-submitted edits.
    data.ratings = store.read_ratings().astype("int64").reset_index(drop=True)
    digest = hashlib.sha256(data.ratings.to_csv(index=False, lineterminator="\n").encode()).hexdigest()
    split_id = f"ml100k_{digest[:12]}_s{seed}"
    split = split_ratings(data.ratings, seed)
    store.freeze_split(split_id, digest, seed, split)
    split.to_csv(out / "split_snapshot.csv", index=False)
    write_json(out / "data_snapshot.json", {"sha256": digest, "rows": len(data.ratings), "seed": seed,
               "subset_counts": split.subset.value_counts().to_dict(), "protocol": "per-user random 70/15/15, static observed-feedback evaluation"})
    train_frame = split.loc[split.subset == "train"]
    train = to_matrix(train_frame, data.shape)
    valid = split.loc[split.subset == "valid"]
    test = split.loc[split.subset == "test"]
    validation_rows = []

    def record_validation(label, config, metrics, model=None):
        flat = {"trial": label, "config": json.dumps(config, ensure_ascii=False),
                **{key: val for key, val in metrics.items() if key != "groups"}}
        validation_rows.append(flat)
        store.save_run(f"{study}_val_{len(validation_rows):03}", split_id, label, config, metrics,
                       fit_seconds=model.fit_seconds if model is not None else 0)
        pd.DataFrame(validation_rows).to_csv(out / "validation_trials.csv", index=False, encoding="utf-8-sig")

    progress("训练评分习惯校准模型，并只在验证集选择邻域参数")
    grid = [(20, 10.0, 10.0, 0.0), (20, 10.0, 10.0, 1.0), (20, 10.0, 10.0, 3.0),
            (40, 30.0, 10.0, 1.0), (80, 50.0, 20.0, 1.0)]
    if full:
        grid = [(k, s, b, 1.0) for k in [20, 40, 80] for s in [10.0, 30.0, 50.0] for b in [5.0, 10.0, 20.0]]
    best_model, best_metrics = None, None
    for number, (k, shrink, bias_reg, correction_reg) in enumerate(grid):
        config = Config(neighbors=k, shrinkage=shrink, bias_regularization=bias_reg, correction_regularization=correction_reg, seed=seed)
        model = ItemKNN(config).fit(train)
        metrics, _, _ = evaluate(model, valid)
        record_validation("C_parameters", asdict(config), metrics, model)
        progress(f"校准模型验证 {number + 1}/{len(grid)}，NDCG@10={metrics['ndcg@10']:.4f}")
        if best_metrics is None or metrics["ndcg@10"] > best_metrics["ndcg@10"]:
            best_model, best_metrics = model, metrics
    best_config = replace(best_model.config)

    progress("比较普通相似推荐，并选择两种热门优化的权重")
    raw = ItemKNN(replace(best_config, calibrated=False)).fit(train)
    # Fixed structural parameters provide a clean bias-calibration ablation.
    raw_metrics, _, _ = evaluate(raw, valid, reference=best_model)
    record_validation("B_raw_fixed_parameters", asdict(raw.config), raw_metrics, raw)
    beta_trials, gamma_trials = [], []
    for beta in [0.0, 0.1, 0.2, 0.3, 0.5]:
        metrics, _, _ = evaluate(best_model, valid, beta=beta)
        beta_trials.append({"weight": beta, "metrics": metrics})
        record_validation("E_beta", {"beta": beta, "selection_tolerance": 0.03}, metrics)
    for gamma in [0.0, 0.1, 0.2, 0.3]:
        metrics, _, _ = evaluate(best_model, valid, gamma=gamma)
        gamma_trials.append({"weight": gamma, "metrics": metrics})
        record_validation("D_gamma", {"gamma": gamma, "selection_tolerance": 0.03}, metrics)
    beta = select_calibration(beta_trials, best_metrics["ndcg@10"])["weight"]
    gamma = select_calibration(gamma_trials, best_metrics["ndcg@10"])["weight"]

    progress("训练矩阵分解对照模型，记录每轮损失")
    mf_best, mf_best_metrics = None, None
    for dim in [16, 32]:
        mf = BiasMF(replace(best_config, mf_dimensions=dim)).fit(train)
        metrics, _, _ = evaluate(mf, valid, reference=best_model)
        record_validation("F_dimensions", asdict(mf.config), metrics, mf)
        pd.DataFrame(mf.loss_history).to_csv(out / f"mf_validation_dim{dim}_loss.csv", index=False)
        if mf_best_metrics is None or metrics["ndcg@10"] > mf_best_metrics["ndcg@10"]:
            mf_best, mf_best_metrics = mf, metrics

    locked = {"itemknn": asdict(best_config), "beta": beta, "gamma": gamma,
              "mf": asdict(mf_best.config), "selection_rule": "validation calibration minimum with NDCG@10 >= 97% of C; test labels unused",
              "grid": "full27_fixed_correction1" if full else "initial5", "seed": seed}
    write_json(out / "locked_parameters.json", locked)
    progress(f"参数已锁定：beta={beta}，gamma={gamma}；重新训练后评价一次测试集")
    fit_frame = split.loc[split.subset != "test"]
    fit_matrix = to_matrix(fit_frame, data.shape)
    final_c = ItemKNN(replace(best_config)).fit(fit_matrix)
    final_b = ItemKNN(replace(best_config, calibrated=False)).fit(fit_matrix)
    final_f = BiasMF(replace(mf_best.config)).fit(fit_matrix)
    pd.DataFrame(final_f.loss_history).to_csv(out / "mf_final_loss.csv", index=False)
    np.savez_compressed(out / "biasmf_test_model.npz", mean=final_f.mean, bu=final_f.bu, bi=final_f.bi, p=final_f.p, q=final_f.q,
                        config=json.dumps(asdict(final_f.config)))
    final_c.save(out / "itemknn_test_model.npz")
    results, per_users, lists_by_method, test_runs = {}, {}, {}, {}
    for code in METHOD_NAMES:
        model = final_b if code == "B" else final_f if code == "F" else final_c
        scores = np.broadcast_to(final_c.counts.astype(float), fit_matrix.shape) if code == "A" else None
        metrics, frame, lists = evaluate(model, test, beta=beta if code == "E" else 0, gamma=gamma if code == "D" else 0,
                                         scores=scores, reference=final_c)
        if code == "A":
            metrics["rmse"] = metrics["mae"] = None  # popularity counts are not star predictions
        results[code], per_users[code], lists_by_method[code] = metrics, frame, lists
        run_id = f"{study}_test_{code}"
        test_runs[code] = run_id
        store.save_run(run_id, split_id, METHOD_NAMES[code], {**locked, "method": code}, metrics,
                       scope="train+valid", fit_seconds=model.fit_seconds)
        frame.to_csv(out / f"per_user_{code}.csv", index=False, encoding="utf-8-sig")
        progress(f"测试 {code} {METHOD_NAMES[code]}：NDCG@10={metrics['ndcg@10']:.4f}，校准差异={metrics['calibration_distance@10']:.4f}")
    flat_results = [{"method": code, "name": METHOD_NAMES[code], **{k: v for k, v in metrics.items() if k != "groups"}} for code, metrics in results.items()]
    pd.DataFrame(flat_results).to_csv(out / "comparison.csv", index=False, encoding="utf-8-sig")
    write_json(out / "test_results.json", results)
    confidence = {"C_minus_B": paired_bootstrap(per_users["B"], per_users["C"]),
                  "E_minus_C": paired_bootstrap(per_users["C"], per_users["E"]),
                  "E_minus_D": paired_bootstrap(per_users["D"], per_users["E"])}
    write_json(out / "paired_bootstrap.json", confidence)
    # Separate the effect of bias calibration from the added prediction shrinkage.
    ablation_model = ItemKNN(replace(best_config, correction_regularization=0.0)).fit(fit_matrix)
    ablation_metrics, _, _ = evaluate(ablation_model, test, reference=final_c)
    pd.DataFrame([
        {"variant": "B: raw ItemKNN", **{k: v for k, v in results["B"].items() if k != "groups"}},
        {"variant": "bias calibration only", **{k: v for k, v in ablation_metrics.items() if k != "groups"}},
        {"variant": "C: bias + evidence shrinkage", **{k: v for k, v in results["C"].items() if k != "groups"}},
    ]).to_csv(out / "ablation.csv", index=False, encoding="utf-8-sig")

    if robustness:
        progress("验证评分稀疏性和结果稳定性，保持测试集与评价候选范围不变")
        sparse_rows = []
        for fraction in [0.25, 0.5, 1.0]:
            masked = retain_training(fit_frame, fraction, seed)
            model = final_c if fraction == 1 else ItemKNN(replace(best_config)).fit(to_matrix(masked, data.shape))
            for code, weight in [("C", 0.0), ("E", beta)]:
                metrics, _, _ = evaluate(model, test, beta=weight, reference=final_c)
                sparse_rows.append({"method": code, "requested_fraction": fraction, "actual_fraction": len(masked) / len(fit_frame),
                                    "train_observations": len(masked), "density": len(masked) / np.prod(data.shape),
                                    **{k: v for k, v in metrics.items() if k != "groups"}})
        pd.DataFrame(sparse_rows).to_csv(out / "sparsity.csv", index=False, encoding="utf-8-sig")
        stability_rows = []
        for repetition in range(3):
            masked = retain_training(fit_frame, 0.95, seed + 100 + repetition)
            model = ItemKNN(replace(best_config)).fit(to_matrix(masked, data.shape))
            for code, weight in [("C", 0.0), ("E", beta)]:
                _, _, lists = evaluate(model, test, beta=weight, reference=final_c)
                similarities = []
                for u in sorted(set(lists) & set(lists_by_method[code])):
                    old, new = set(lists_by_method[code][u][:10]), set(lists[u][:10])
                    similarities.append(len(old & new) / len(old | new) if old | new else 1.0)
                stability_rows.append({"method": code, "repetition": repetition, "users": len(similarities),
                                       "jaccard@10": float(np.mean(similarities)), "actual_retained": len(masked) / len(fit_frame)})
        pd.DataFrame(stability_rows).to_csv(out / "stability.csv", index=False)

    if benchmarks:
        progress("在相同评分和操作序列下，比较四种评分关系存储结构")
        benchmark = run_benchmarks(data)
        benchmark.to_csv(out / "structure_benchmark.csv", index=False, encoding="utf-8-sig")
        for name in ("structure_summary.csv", "benchmark_environment.json"):
            (out / name).write_bytes((ARTIFACTS / name).read_bytes())
        from .db_benchmark import database_benchmark
        write_json(out / "database_benchmark.json", database_benchmark(data.ratings))

    progress("训练独立的全量数据演示模型；该模型不冒用测试集指标")
    serving = ItemKNN(replace(best_config)).fit(to_matrix(data.ratings, data.shape))
    serving_path = out / "serving_model.npz"
    serving.save(serving_path)
    serving_id = f"{study}_serving"
    store.save_run(serving_id, split_id, "个人热门校准演示模型", {**locked, "data_sha256": digest},
                   {"note": "Trained on all managed observations for demo only; no held-out test metric belongs to this model."},
                   scope="all-data-demo", fit_seconds=serving.fit_seconds, artifact_path=serving_path.relative_to(ROOT))
    store.save_model_relations(serving_id, serving)
    max_error, explained = 0.0, 0
    for u in range(data.shape[0]):
        rows = rerank(serving.predict_user(u), serving.ratings[u] > 0, serving.counts, serving.bins, serving.profiles[u], k=20, beta=beta)
        for row in rows:
            exp = serving.explain(u, row["movie_id"] - 1)
            max_error = max(max_error, exp["reconstruction_error"], abs(exp["raw_prediction"] - row["raw_prediction"]))
            explained += 1
            # Full contributions remain reconstructible from the model; store a compact trace.
            row["baseline"] = exp["baseline"]
            row["fallback"] = exp["fallback"]
            row["neighbor_count"] = exp["neighbor_count"]
            row["top_contributions"] = exp["contributions"][:3]
            row["other_contribution_sum"] = sum(x["contribution"] for x in exp["contributions"][3:])
        store.save_recommendations(serving_id, u, rows)
    write_json(out / "explanation_audit.json", {"recommendations_checked": explained, "max_reconstruction_error": max_error,
                                               "tolerance": 1e-5, "passed": max_error < 1e-5})
    store.export_postgres_ddl(ROOT / "sql" / "postgresql_schema.sql")
    manifest = {"study_id": study, "output_dir": str(out.relative_to(ROOT)), "model_path": str(serving_path.relative_to(ROOT)),
                "serving_run_id": serving_id, "test_run_ids": test_runs, "parameters": locked,
                "clean_data_sha256": digest, "database_backend": store.engine.dialect.name, "created_at": datetime.now(timezone.utc).isoformat()}
    from .ease import build
    manifest["ranking_model"] = build(store, manifest)
    from .peers import publish
    publish(store, manifest)
    write_json(out / "manifest.json", manifest)
    # Latest pointer is published only after all requested stages succeeded.
    temporary = ARTIFACTS / "latest.part.json"
    write_json(temporary, manifest)
    temporary.replace(ARTIFACTS / "latest.json")
    progress(f"初版实验完成，结果目录：{out}")
    return manifest
