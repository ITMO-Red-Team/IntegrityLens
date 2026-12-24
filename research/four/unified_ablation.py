"""Единый сопоставимый бенчмарк эволюции Structsim (v0.1.0 -> v0.3.0).

Запускает ровно 4 конфигурации одного и того же движка:
  1. v0.1.0            : COMBINED, ignoreTemplates=False
  2. v0.1.0+templates  : COMBINED, ignoreTemplates=True
  3. v0.2.0            : final = max(COMBINED, containment), ignoreTemplates=False
  4. v0.3.0            : final = max(COMBINED, containment), ignoreTemplates=True

на трёх наборах в единой системе метрик:
  - ConPlag as-is (911 пар) и template-free (909 пар): ROC-AUC [95% CI], PR-AUC, F1/P/R на test, пропуски;
  - IR-Plag (460 пар, 7 задач, уровни L1-L6): ROC-AUC [95% CI], PR-AUC, БТ-1 по уровням, пропуски;
  - research/dataset (8 заданий, 385 целевых + 50 работ-источников, 287 пар): БТ-1 (официальный и plagiarism-only),
    ROC-AUC по работам и по парам, пропуски.

Запуск (из корня репозитория):
    tools/structsim/.venv/Scripts/python.exe research/four/unified_ablation.py
"""

from __future__ import annotations

import csv
import hashlib
import importlib.util
import json
import math
import os
import random
import tempfile
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from itertools import combinations
from pathlib import Path

from structsim import compare, treesitter

ROOT = Path(__file__).resolve().parents[2]
FOUR = Path(__file__).resolve().parent
DATA = FOUR / "data"
RESULTS = FOUR / "results"
DATASET = ROOT / "research" / "dataset"

BOOT_ROUNDS = 2000
BOOT_SEED = 42
RECALL_BT1 = 0.7
TARGET_BT1 = 0.35


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


template_filter = _load_module("template_filter", ROOT / "worker" / "core" / "template_filter.py")
dataset_metric = _load_module("dataset_metric", DATASET / "src" / "metric.py")


# ---------- Metrics ----------

def roc_auc(labels: list[int], scores: list[float]) -> float:
    """Точный ROC-AUC по рангу (эквивалентен U-статистике Манна-Уитни с учётом связей)."""
    pos = sum(labels)
    neg = len(labels) - pos
    if pos == 0 or neg == 0:
        return float("nan")
    order = sorted(range(len(scores)), key=scores.__getitem__)
    rank_sum = 0.0
    i = 0
    n = len(order)
    while i < n:
        j = i + 1
        while j < n and scores[order[j]] == scores[order[i]]:
            j += 1
        avg_rank = (i + 1 + j) / 2.0
        for k in range(i, j):
            if labels[order[k]] == 1:
                rank_sum += avg_rank
        i = j
    return (rank_sum - pos * (pos + 1) / 2.0) / (pos * neg)


def pr_auc(labels: list[int], scores: list[float]) -> float:
    """Average Precision (ступенчатый PR-AUC)."""
    total_pos = sum(labels)
    if total_pos == 0:
        return float("nan")
    order = sorted(range(len(scores)), key=lambda idx: (-scores[idx], labels[idx]))
    tp = 0
    ap = 0.0
    for k, idx in enumerate(order, 1):
        if labels[idx] == 1:
            tp += 1
            ap += tp / k
    return ap / total_pos


def bootstrap_auc_ci(labels: list[int], scores: list[float], rounds: int = BOOT_ROUNDS) -> tuple[float, float]:
    rng = random.Random(BOOT_SEED)
    n = len(labels)
    vals = []
    for _ in range(rounds):
        idxs = [rng.randrange(n) for _ in range(n)]
        ls = [labels[i] for i in idxs]
        if 0 < sum(ls) < n:
            vals.append(roc_auc(ls, [scores[i] for i in idxs]))
    vals.sort()
    return vals[int(0.025 * len(vals))], vals[int(0.975 * len(vals))]


def best_f1_threshold(labels: list[int], scores: list[float]) -> float:
    best_f1, best_th = -1.0, 0.5
    for th in sorted(set(scores)):
        tp = sum(1 for y, s in zip(labels, scores) if y == 1 and s >= th)
        fp = sum(1 for y, s in zip(labels, scores) if y == 0 and s >= th)
        fn = sum(1 for y, s in zip(labels, scores) if y == 1 and s < th)
        if tp == 0:
            continue
        p = tp / (tp + fp)
        r = tp / (tp + fn)
        f1 = 2 * p * r / (p + r)
        if f1 > best_f1:
            best_f1, best_th = f1, th
    return best_th


def prf_at(labels: list[int], scores: list[float], th: float) -> tuple[float, float, float]:
    tp = sum(1 for y, s in zip(labels, scores) if y == 1 and s >= th)
    fp = sum(1 for y, s in zip(labels, scores) if y == 0 and s >= th)
    fn = sum(1 for y, s in zip(labels, scores) if y == 1 and s < th)
    p = tp / (tp + fp) if (tp + fp) else 0.0
    r = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = 2 * p * r / (p + r) if (p + r) else 0.0
    return f1, p, r


# ---------- Parallel compare worker ----------

_PROGS_GLOBAL: dict[str, object] = {}


def _init_worker(progs: dict[str, object]) -> None:
    global _PROGS_GLOBAL
    _PROGS_GLOBAL = progs


def _score_chunk(chunk: list[tuple[str, str]]) -> list[tuple[str, str, float, float]]:
    out = []
    progs = _PROGS_GLOBAL
    for a, b in chunk:
        pa, pb = progs[a], progs[b]
        if pa is None or pb is None:
            out.append((a, b, 0.0, 0.0))
        elif not pa.labels or not pb.labels:
            out.append((a, b, 0.0, 0.0))
        else:
            m = compare.explain(pa, pb)
            out.append((a, b, m["combined"], m["final"]))
    return out


def parse_files(paths: dict[str, Path], ignore_templates: bool) -> tuple[dict[str, object], set[str], set[str]]:
    """Разобрать все файлы с кешированием по SHA-256.

    Возвращает: (progs, not_parsed, empty_after_strip).
    """
    idx = template_filter.default_index() if ignore_templates else None
    cache: dict[bytes, tuple[object | None, bool, bool]] = {}
    progs: dict[str, object] = {}
    not_parsed: set[str] = set()
    empty_after_strip: set[str] = set()

    with tempfile.TemporaryDirectory(prefix="ss-ablation-") as tmp:
        tmp_dir = Path(tmp)
        for key, path in paths.items():
            raw = path.read_bytes()
            digest = hashlib.sha256(raw).digest()
            if digest not in cache:
                src = template_filter.strip(raw, idx)[0] if idx is not None else raw
                tmp_file = tmp_dir / f"{digest.hex()[:16]}.java"
                tmp_file.write_bytes(src)
                prog = treesitter.java_program(tmp_file)
                if prog is None:
                    cache[digest] = (None, True, False)
                elif not prog.labels:
                    cache[digest] = (prog, False, True)
                else:
                    cache[digest] = (prog, False, False)
            prog, failed, is_empty = cache[digest]
            if failed:
                not_parsed.add(key)
            else:
                progs[key] = prog
                if is_empty:
                    empty_after_strip.add(key)
    return progs, not_parsed, empty_after_strip


def score_pairs_parallel(
    progs: dict[str, object],
    pairs: list[tuple[str, str]],
    workers: int,
) -> dict[tuple[str, str], tuple[float, float]]:
    if not pairs:
        return {}
    chunk_size = max(1, math.ceil(len(pairs) / (workers * 4)))
    chunks = [pairs[i : i + chunk_size] for i in range(0, len(pairs), chunk_size)]
    res: dict[tuple[str, str], tuple[float, float]] = {}
    if workers <= 1 or len(chunks) == 1:
        _init_worker(progs)
        for ch in chunks:
            for a, b, comb, fin in _score_chunk(ch):
                res[(a, b)] = (comb, fin)
    else:
        with ProcessPoolExecutor(max_workers=workers, initializer=_init_worker, initargs=(progs,)) as pool:
            for batch in pool.map(_score_chunk, chunks):
                for a, b, comb, fin in batch:
                    res[(a, b)] = (comb, fin)
    return res


# ---------- 1. ConPlag ----------

def eval_conplag(workers: int) -> list[dict]:
    root = DATA / "conplag" / "versions"
    split_map = {
        line.strip(): name
        for name in ("train", "test")
        for line in (root / f"{name}_pairs.csv").read_text(encoding="utf-8").split()
    }
    rows_out = []
    for version_num, vname in ((1, "as-is"), (2, "template-free")):
        paths: dict[str, Path] = {}
        meta_pairs = []
        with (root / "labels.csv").open(encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                pair_dir = root / f"version_{version_num}" / f"{row['sub1']}_{row['sub2']}"
                keys = []
                for sub in (row["sub1"], row["sub2"]):
                    p = pair_dir / f"{sub}.java"
                    k = f"{vname}:{row['sub1']}_{row['sub2']}:{sub}"
                    paths[k] = p
                    keys.append(k)
                meta_pairs.append({
                    "a": keys[0],
                    "b": keys[1],
                    "label": int(row["verdict"]),
                    "split": split_map[f"{row['sub1']}_{row['sub2']}"],
                })

        for ignore_tpl in (False, True):
            t0 = time.perf_counter()
            progs, not_parsed, empty_set = parse_files(paths, ignore_templates=ignore_tpl)
            valid_pairs = [(m["a"], m["b"]) for m in meta_pairs if m["a"] not in not_parsed and m["b"] not in not_parsed]
            scored = score_pairs_parallel(progs, valid_pairs, workers)
            elapsed = time.perf_counter() - t0
            skipped = len(meta_pairs) - len(valid_pairs)

            for score_idx, cfg_name in (
                (0, "v0.1.0+templates" if ignore_tpl else "v0.1.0"),
                (1, "v0.3.0" if ignore_tpl else "v0.2.0"),
            ):
                all_y, all_s = [], []
                tr_y, tr_s, te_y, te_s = [], [], [], []
                for m in meta_pairs:
                    if (m["a"], m["b"]) not in scored:
                        continue
                    val = scored[(m["a"], m["b"])][score_idx]
                    all_y.append(m["label"])
                    all_s.append(val)
                    if m["split"] == "train":
                        tr_y.append(m["label"])
                        tr_s.append(val)
                    else:
                        te_y.append(m["label"])
                        te_s.append(val)
                auc = roc_auc(all_y, all_s)
                ci_lo, ci_hi = bootstrap_auc_ci(all_y, all_s)
                ap = pr_auc(all_y, all_s)
                th = best_f1_threshold(tr_y, tr_s)
                f1, p, r = prf_at(te_y, te_s, th)
                test_auc = roc_auc(te_y, te_s)
                zero_plag = sum(1 for y, s in zip(all_y, all_s) if y == 1 and s == 0.0) / max(1, sum(all_y))
                rows_out.append({
                    "dataset": f"conplag_{vname}",
                    "config": cfg_name,
                    "ignore_templates": ignore_tpl,
                    "metric_kind": "final" if score_idx == 1 else "combined",
                    "pairs_total": len(meta_pairs),
                    "pairs_scored": len(all_y),
                    "pairs_skipped": skipped,
                    "empty_files": len(empty_set),
                    "roc_auc": round(auc, 4),
                    "ci_low": round(ci_lo, 4),
                    "ci_high": round(ci_hi, 4),
                    "pr_auc": round(ap, 4),
                    "test_auc": round(test_auc, 4),
                    "test_f1": round(f1, 4),
                    "test_precision": round(p, 4),
                    "test_recall": round(r, 4),
                    "threshold_train": round(th, 4),
                    "zero_plag_share": round(zero_plag, 4),
                    "elapsed_s": round(elapsed, 2),
                })
                print(
                    f"[ConPlag {vname:13}] {cfg_name:16} AUC={auc:.4f} [{ci_lo:.4f};{ci_hi:.4f}] "
                    f"PR={ap:.4f} F1(test)={f1:.4f} skip={skipped}",
                    flush=True,
                )
    return rows_out


# ---------- 2. IR-Plag ----------

def eval_irplag(workers: int) -> tuple[list[dict], list[dict]]:
    root = DATA / "irplag" / "IR-Plag-Dataset"
    paths: dict[str, Path] = {}
    meta_pairs = []
    for case in sorted(root.glob("case-*")):
        (orig,) = case.glob("original/*.java")
        ok = f"{case.name}:original"
        paths[ok] = orig
        for path in sorted(case.glob("non-plagiarized/*/*.java")):
            k = f"{case.name}:non:{path.parent.name}"
            paths[k] = path
            meta_pairs.append({"case": case.name, "a": ok, "b": k, "label": 0, "level": "non"})
        for path in sorted(case.glob("plagiarized/L*/*/*.java")):
            lvl = path.parts[-3]
            k = f"{case.name}:{lvl}:{path.parent.name}"
            paths[k] = path
            meta_pairs.append({"case": case.name, "a": ok, "b": k, "label": 1, "level": lvl})

    overall_rows, level_rows = [], []
    for ignore_tpl in (False, True):
        progs, not_parsed, empty_set = parse_files(paths, ignore_templates=ignore_tpl)
        valid_pairs = [(m["a"], m["b"]) for m in meta_pairs if m["a"] not in not_parsed and m["b"] not in not_parsed]
        scored = score_pairs_parallel(progs, valid_pairs, workers)
        skipped = len(meta_pairs) - len(valid_pairs)

        for score_idx, cfg_name in (
            (0, "v0.1.0+templates" if ignore_tpl else "v0.1.0"),
            (1, "v0.3.0" if ignore_tpl else "v0.2.0"),
        ):
            all_y, all_s = [], []
            by_case_non: dict[str, list[tuple[float | None, int]]] = defaultdict(list)
            by_level_case_pos: dict[tuple[str, str], list[tuple[float | None, int]]] = defaultdict(list)
            non_scores = []
            lvl_scores: dict[str, list[float]] = defaultdict(list)
            lvl_counts: dict[str, int] = defaultdict(int)
            lvl_skips: dict[str, int] = defaultdict(int)

            for m in meta_pairs:
                sc = scored[(m["a"], m["b"])][score_idx] if (m["a"], m["b"]) in scored else None
                if m["label"] == 0:
                    by_case_non[m["case"]].append((sc, 0))
                    if sc is not None:
                        non_scores.append(sc)
                        all_y.append(0)
                        all_s.append(sc)
                else:
                    lvl = m["level"]
                    lvl_counts[lvl] += 1
                    by_level_case_pos[(lvl, m["case"])].append((sc, 1))
                    if sc is None:
                        lvl_skips[lvl] += 1
                    else:
                        lvl_scores[lvl].append(sc)
                        all_y.append(1)
                        all_s.append(sc)

            auc = roc_auc(all_y, all_s)
            ci_lo, ci_hi = bootstrap_auc_ci(all_y, all_s)
            ap = pr_auc(all_y, all_s)
            # Overall BT-1 across 7 cases (all plag vs non)
            bt1_cases = []
            for case_name in sorted(by_case_non):
                items = list(by_case_non[case_name])
                for lvl in ("L1", "L2", "L3", "L4", "L5", "L6"):
                    items.extend(by_level_case_pos[(lvl, case_name)])
                bt1_cases.append(dataset_metric.effort(items))
            bt1_all = sum(bt1_cases) / len(bt1_cases)

            overall_rows.append({
                "dataset": "irplag",
                "config": cfg_name,
                "ignore_templates": ignore_tpl,
                "metric_kind": "final" if score_idx == 1 else "combined",
                "pairs_total": len(meta_pairs),
                "pairs_scored": len(all_y),
                "pairs_skipped": skipped,
                "empty_files": len(empty_set),
                "roc_auc": round(auc, 4),
                "ci_low": round(ci_lo, 4),
                "ci_high": round(ci_hi, 4),
                "pr_auc": round(ap, 4),
                "bt1_mean": round(bt1_all, 4),
            })
            print(
                f"[IR-Plag all     ] {cfg_name:16} AUC={auc:.4f} [{ci_lo:.4f};{ci_hi:.4f}] "
                f"PR={ap:.4f} BT1={bt1_all:.4f} skip={skipped}",
                flush=True,
            )

            for lvl in ("L1", "L2", "L3", "L4", "L5", "L6"):
                ly = [1] * len(lvl_scores[lvl]) + [0] * len(non_scores)
                ls = lvl_scores[lvl] + non_scores
                l_auc = roc_auc(ly, ls)
                l_lo, l_hi = bootstrap_auc_ci(ly, ls)
                # BT-1 per level: average over 7 cases of effort(non_case + lvl_case)
                l_bt1_list = []
                for case_name in sorted(by_case_non):
                    pos_items = by_level_case_pos[(lvl, case_name)]
                    if pos_items:
                        l_bt1_list.append(dataset_metric.effort(by_case_non[case_name] + pos_items))
                l_bt1 = sum(l_bt1_list) / len(l_bt1_list)
                level_rows.append({
                    "config": cfg_name,
                    "level": lvl,
                    "pos_examples": lvl_counts[lvl],
                    "neg_examples": len(non_scores),
                    "skipped": lvl_skips[lvl],
                    "roc_auc": round(l_auc, 4),
                    "ci_low": round(l_lo, 4),
                    "ci_high": round(l_hi, 4),
                    "bt1_mean": round(l_bt1, 4),
                    "mean_score_pos": round(sum(lvl_scores[lvl]) / len(lvl_scores[lvl]), 4),
                    "mean_score_neg": round(sum(non_scores) / len(non_scores), 4),
                })
    return overall_rows, level_rows


# ---------- 3. research/dataset (BT-1 + ROC-AUC) ----------

def eval_dataset(workers: int) -> tuple[list[dict], list[dict]]:
    assignments = {}
    with (DATASET / "assignments.csv").open(encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            assignments[row["assignment_id"]] = row

    labels_by_asg: dict[str, dict[str, dict]] = defaultdict(dict)
    with (DATASET / "labels.csv").open(encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            labels_by_asg[row["assignment_id"]][row["work_id"]] = row

    labeled_pairs_by_asg: dict[str, list[dict]] = defaultdict(list)
    with (DATASET / "pairs.csv").open(encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            labeled_pairs_by_asg[row["assignment_id"]].append(row)

    target_asgs = sorted(aid for aid, meta in assignments.items() if meta["split"] != "source")

    # Collect all paths and all needed comparison pairs
    paths: dict[str, Path] = {}
    asg_pairs: dict[str, list[tuple[str, str]]] = {}
    all_pairs_set: set[tuple[str, str]] = set()

    for aid in target_asgs:
        src_aid = assignments[aid]["source_assignment_id"].strip()
        target_ids = sorted(labels_by_asg[aid].keys())
        source_ids = sorted(labels_by_asg[src_aid].keys()) if src_aid else []
        for wid in target_ids:
            paths[f"{aid}:{wid}"] = DATASET / "assignments" / aid / "works" / wid / "Main.java"
        for wid in source_ids:
            paths[f"{src_aid}:{wid}"] = DATASET / "assignments" / src_aid / "works" / wid / "Main.java"

        pairs = []
        for a, b in combinations(target_ids, 2):
            k = (f"{aid}:{a}", f"{aid}:{b}")
            pairs.append(k)
            all_pairs_set.add(k)
        for a in target_ids:
            for b in source_ids:
                k = (f"{aid}:{a}", f"{src_aid}:{b}")
                pairs.append(k)
                all_pairs_set.add(k)
        asg_pairs[aid] = pairs

    summary_rows, per_asg_rows = [], []

    for ignore_tpl in (False, True):
        t0 = time.perf_counter()
        progs, not_parsed, empty_set = parse_files(paths, ignore_templates=ignore_tpl)
        valid_pairs = [(a, b) for a, b in sorted(all_pairs_set) if a not in not_parsed and b not in not_parsed]
        scored = score_pairs_parallel(progs, valid_pairs, workers)
        elapsed = time.perf_counter() - t0

        for score_idx, cfg_name in (
            (0, "v0.1.0+templates" if ignore_tpl else "v0.1.0"),
            (1, "v0.3.0" if ignore_tpl else "v0.2.0"),
        ):
            bt1_official_list = []
            bt1_plag_only_list = []
            work_y_plag, work_s_plag = [], []
            pair_y, pair_s = [], []
            pair_skipped = 0

            for aid in target_asgs:
                target_ids = sorted(labels_by_asg[aid].keys())
                best_for: dict[str, float | None] = {wid: None for wid in target_ids}
                for ka, kb in asg_pairs[aid]:
                    if (ka, kb) not in scored:
                        continue
                    val = scored[(ka, kb)][score_idx]
                    for k in (ka, kb):
                        k_aid, k_wid = k.split(":", 1)
                        if k_aid == aid:
                            prev = best_for[k_wid]
                            if prev is None or val > prev:
                                best_for[k_wid] = val

                # Official BT-1 (plagiarism + AI = 1, honest = 0)
                items_all = [(best_for[w], int(labels_by_asg[aid][w]["label"])) for w in target_ids]
                bt1_all = dataset_metric.effort(items_all)
                bt1_official_list.append(bt1_all)

                # Plagiarism-only BT-1 (plagiarism = 1, honest = 0; AI excluded)
                items_plag = [
                    (best_for[w], 1 if labels_by_asg[aid][w]["kind"] == "plagiarism" else 0)
                    for w in target_ids
                    if labels_by_asg[aid][w]["kind"] in ("honest", "plagiarism")
                ]
                bt1_plag = dataset_metric.effort(items_plag)
                bt1_plag_only_list.append(bt1_plag)

                for sc, lbl in items_plag:
                    if sc is not None:
                        work_y_plag.append(lbl)
                        work_s_plag.append(sc)

                # Pair-level ROC-AUC on pairs.csv
                src_aid = assignments[aid]["source_assignment_id"].strip()
                for prow in labeled_pairs_by_asg[aid]:
                    wa, wb = prow["work_a"], prow["work_b"]
                    ka = f"{aid}:{wa}" if wa in labels_by_asg[aid] else f"{src_aid}:{wa}"
                    kb = f"{aid}:{wb}" if wb in labels_by_asg[aid] else f"{src_aid}:{wb}"
                    sc = scored.get((ka, kb), scored.get((kb, ka)))
                    if sc is None:
                        pair_skipped += 1
                    else:
                        pair_y.append(int(prow["label"]))
                        pair_s.append(sc[score_idx])

                per_asg_rows.append({
                    "config": cfg_name,
                    "assignment_id": aid,
                    "split": assignments[aid]["split"],
                    "works": len(target_ids),
                    "bt1_official": round(bt1_all, 4),
                    "bt1_plag_only": round(bt1_plag, 4),
                    "meets_target": bt1_all <= TARGET_BT1,
                })

            mean_bt1_all = sum(bt1_official_list) / len(bt1_official_list)
            mean_bt1_plag = sum(bt1_plag_only_list) / len(bt1_plag_only_list)
            w_auc = roc_auc(work_y_plag, work_s_plag)
            w_lo, w_hi = bootstrap_auc_ci(work_y_plag, work_s_plag)
            p_auc = roc_auc(pair_y, pair_s)
            p_lo, p_hi = bootstrap_auc_ci(pair_y, pair_s)

            summary_rows.append({
                "dataset": "research_dataset",
                "config": cfg_name,
                "ignore_templates": ignore_tpl,
                "metric_kind": "final" if score_idx == 1 else "combined",
                "works_total": 385,
                "not_parsed_files": len(not_parsed),
                "empty_files": len(empty_set),
                "bt1_official_mean": round(mean_bt1_all, 4),
                "bt1_plag_only_mean": round(mean_bt1_plag, 4),
                "assignments_meeting_target": sum(v <= TARGET_BT1 for v in bt1_official_list),
                "work_roc_auc_plag": round(w_auc, 4),
                "work_ci_low": round(w_lo, 4),
                "work_ci_high": round(w_hi, 4),
                "pair_roc_auc": round(p_auc, 4),
                "pair_ci_low": round(p_lo, 4),
                "pair_ci_high": round(p_hi, 4),
                "pairs_scored": len(pair_y),
                "pairs_skipped": pair_skipped,
                "elapsed_s": round(elapsed, 2),
            })
            print(
                f"[Dataset 385w    ] {cfg_name:16} BT1(all)={mean_bt1_all:.4f} BT1(plag)={mean_bt1_plag:.4f} "
                f"AUC(work)={w_auc:.4f} AUC(pair)={p_auc:.4f} not_parsed={len(not_parsed)}",
                flush=True,
            )
    return summary_rows, per_asg_rows


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    RESULTS.mkdir(parents=True, exist_ok=True)
    workers = max(1, min(12, (os.cpu_count() or 4) - 2))
    print(f"Running unified ablation with {workers} worker processes...", flush=True)
    t0 = time.perf_counter()

    ir_all, ir_levels = eval_irplag(workers)
    cp_rows = eval_conplag(workers)
    ds_rows, ds_asg = eval_dataset(workers)

    write_csv(RESULTS / "ablation_irplag.csv", ir_all)
    write_csv(RESULTS / "ablation_irplag_levels.csv", ir_levels)
    write_csv(RESULTS / "ablation_conplag.csv", cp_rows)
    write_csv(RESULTS / "ablation_dataset.csv", ds_rows)
    write_csv(RESULTS / "ablation_dataset_assignments.csv", ds_asg)

    summary = {
        "workers": workers,
        "total_elapsed_s": round(time.perf_counter() - t0, 2),
        "conplag": cp_rows,
        "irplag": ir_all,
        "dataset": ds_rows,
    }
    (RESULTS / "ablation_summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print(f"DONE in {summary['total_elapsed_s']}s. Saved to {RESULTS}", flush=True)


if __name__ == "__main__":
    main()
