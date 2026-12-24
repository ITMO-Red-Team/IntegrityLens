"""Оценка AI-воркера на размеченном датасете research/dataset.

Этапы: подготовка входа движка (job.json + копии исходников), запуск образа
integritylens-worker-ai через Docker, разбор результата и расчёт метрик
(ROC-AUC, доля ложных срабатываний, доля работ для выявления 70% AI-примеров).

Запуск (из корня репозитория, образ уже собран):

    python3 research/three/run.py [--image integritylens-worker-ai:0.1.1]

Метрики по каждой работе считаются по score движка (доля помеченных байтов).
Для классификации используются только метки kind=ai (положительный класс) и
kind=honest (отрицательный); списанные работы — отдельной строкой в отчёте.
"""
import argparse
import csv
import json
import math
import os
import shutil
import statistics
import subprocess
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATASET = ROOT / "research" / "dataset"
HERE = Path(__file__).resolve().parent
WORK = HERE / "work"
INPUT = WORK / "input"
OUTPUT = WORK / "output"

METHOD_VERSION = "aicode-0.1.1+gigacheck-9fabe1503f+int2"
THRESHOLD = 0.05  # параметр прогона движка (порог confidence спанов)


def load_labels():
    rows = {}
    with (DATASET / "labels.csv").open() as fh:
        for row in csv.DictReader(fh):
            rows[row["work_id"]] = row
    return rows


def prepare(rows):
    """Скопировать исходники работ восьми заданий и собрать job.json."""
    if INPUT.exists():
        shutil.rmtree(INPUT)
    files = []
    for row in rows.values():
        if row["assignment_id"] in ("a05-prev", "a07-prev"):
            continue  # задания-источники в метрику не входят
        work_id = row["work_id"]
        source = DATASET / "assignments" / row["assignment_id"] / "works" / work_id / "Main.java"
        target = INPUT / "submissions" / work_id / "Main.java"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        files.append({"submissionId": work_id, "path": f"input/submissions/{work_id}/Main.java"})
    job = {"contract": "integritylens.ai/1", "runId": str(uuid.uuid4()),
           "methodVersion": METHOD_VERSION, "params": {"threshold": THRESHOLD},
           "inputFiles": files}
    (INPUT / "job.json").write_text(json.dumps(job, indent=2), encoding="utf-8")
    return job


def run_engine(image, local=False, model_dir=None):
    OUTPUT.mkdir(parents=True, exist_ok=True)
    if local:
        python = ROOT / "tools" / "aicode" / ".venv" / "bin" / "python"
        venv_bin = str(python.parent)
        env = dict(os.environ, PYTHONPATH=str(ROOT), AICODE_THREADS="16",
                   PATH=f"{venv_bin}:{os.environ.get('PATH', '')}")
        if model_dir:
            env["AICODE_MODEL_DIR"] = str(model_dir)
        subprocess.run([str(python), "-m", "worker.ai", "run",
                        "--input", str(INPUT), "--output", str(OUTPUT)],
                       check=True, env=env)
    else:
        subprocess.run(
            ["docker", "run", "--rm", "--init", "--memory=6g",
             "-e", "AICODE_THREADS=16",
             "-v", f"{WORK}:/work",
             image, "run", "--input", "/work/input", "--output", "/work/output"],
            check=True,
        )
    return json.loads((OUTPUT / "result.json").read_text(encoding="utf-8"))


def roc_auc(scores, labels):
    """ROC-AUC по Манну—Уитни: доля пар (ai, human) с score(ai) > score(human)
    плюс половина ничьих. Пусть и медленно, но без зависимостей."""
    positive = sorted(score for score, label in zip(scores, labels) if label)
    negative = sorted(score for score, label in zip(scores, labels) if not label)
    if not positive or not negative:
        return float("nan")
    ties = 0
    better = 0
    for p in positive:
        for n in negative:
            if p > n:
                better += 1
            elif p == n:
                ties += 1
    return (better + 0.5 * ties) / (len(positive) * len(negative))


def auc_ci(scores, labels, seed=1, resamples=2000):
    """Бутстрап 95% CI для AUC: выборки с возвратом по обеим классам."""
    import random

    rng = random.Random(seed)
    positive = [s for s, l in zip(scores, labels) if l]
    negative = [s for s, l in zip(scores, labels) if not l]
    if not positive or not negative:
        return (float("nan"), float("nan"))
    values = []
    for _ in range(resamples):
        p = [rng.choice(positive) for _ in positive]
        n = [rng.choice(negative) for _ in negative]
        values.append(roc_auc(p + n, [True] * len(p) + [False] * len(n)))
    values.sort()
    lo = values[int(0.025 * len(values))]
    hi = values[int(0.975 * len(values)) - 1]
    return (lo, hi)


def work_fraction_for_recall(rows, recall=0.7):
    """Доля работ (сверху по score), которые надо открыть, чтобы найти `recall`
    AI-работ. При равных score честные считаются открытыми раньше, как в метрике
    БТ-1; пустой score — работа в конце списка."""
    scored = [row for row in rows if row["score"] is not None]
    unscored = [row for row in rows if row["score"] is None]
    scored.sort(key=lambda r: (-r["score"], int(r["label"])))
    ordered = scored + unscored  # пустой score — работа в конце списка
    total_ai = sum(1 for r in rows if r["kind"] == "ai")
    need = math.ceil(total_ai * recall)
    opened = found = 0
    for row in ordered:
        opened += 1
        if row["kind"] == "ai":
            found += 1
            if found >= need:
                return opened / len(rows), opened, found
    return float("nan"), opened, found


def per_assignment_fraction(scored_rows, recall=0.7):
    """Та же метрика по каждому заданию отдельно (как БТ-1), затем среднее."""
    by_assignment = {}
    for row in scored_rows:
        by_assignment.setdefault(row["assignment_id"], []).append(row)
    fractions = []
    for assignment in sorted(by_assignment):
        rows = by_assignment[assignment]
        if not any(r["kind"] == "ai" for r in rows):
            continue
        fraction, _, _ = work_fraction_for_recall(rows, recall)
        fractions.append(fraction)
    return fractions, statistics.mean(fractions)


def random_baseline_fraction(rows, recall=0.7):
    """Случайный порядок: ожидаемая доля работ до k-й AI-работы.

    Для случайной перестановки позиция k-й из n положительных в популяции
    размера N имеет ожидание k·(N+1)/(n+1); доля — это ожидание, делённое на N."""
    total_ai = sum(1 for r in rows if r["kind"] == "ai")
    need = math.ceil(total_ai * recall)
    return need * (len(rows) + 1) / (total_ai + 1) / len(rows)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--image", default="integritylens-worker-ai:0.1.1")
    parser.add_argument("--skip-engine", action="store_true",
                        help="не запускать движок, использовать готовый result.json")
    parser.add_argument("--local", action="store_true",
                        help="запустить движок локально через venv aicode (без Docker)")
    parser.add_argument("--model-dir",
                        default=str(ROOT / "tools" / "aicode" / "artifacts" / "gigacheck-int2"))
    args = parser.parse_args()

    rows = load_labels()
    prepare(rows)
    if args.skip_engine:
        result = json.loads((OUTPUT / "result.json").read_text(encoding="utf-8"))
    else:
        result = run_engine(args.image, local=args.local, model_dir=args.model_dir)
    assert result["methodVersion"] == METHOD_VERSION, result["methodVersion"]

    by_id = {}
    for file in result["files"]:
        by_id[file["submissionId"]] = file
    failed = [sid for sid, file in by_id.items() if file["status"] != "ok"]
    if failed:
        print(f"не обработано: {len(failed)} работ", file=sys.stderr)
        for sid in failed:
            print(" ", sid, by_id[sid].get("reason", {}).get("code"), file=sys.stderr)

    scored_rows = []
    with (HERE / "results" / "scores.csv").open("w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["assignment_id", "work_id", "label", "kind", "score", "spans"])
        for row in rows.values():
            if row["assignment_id"] in ("a05-prev", "a07-prev"):
                continue
            file = by_id.get(row["work_id"])
            score = file["score"] if file and file["status"] == "ok" else None
            spans = len(file["suspicious"]) if file and file["status"] == "ok" else 0
            scored_rows.append({**row, "score": score, "spans": spans})
            writer.writerow([row["assignment_id"], row["work_id"], row["label"],
                             row["kind"], "" if score is None else f"{score:.6f}", spans])

    ai = [r for r in scored_rows if r["kind"] == "ai"]
    honest = [r for r in scored_rows if r["kind"] == "honest"]
    all_human = [r for r in scored_rows if r["kind"] in ("honest", "plagiarism")]

    def auc(positive, negative):
        scores = [r["score"] or 0.0 for r in positive + negative]
        labels = [r["kind"] == "ai" for r in positive + negative]
        return roc_auc(scores, labels)

    def auc_ci_for(positive, negative):
        scores = [r["score"] or 0.0 for r in positive + negative]
        labels = [r["kind"] == "ai" for r in positive + negative]
        return auc_ci(scores, labels)

    auc_honest = auc(ai, honest)
    auc_all_human = auc(ai, all_human)
    ci_honest = auc_ci_for(ai, honest)
    ci_all_human = auc_ci_for(ai, all_human)

    def fpr(negative, threshold):
        flagged = sum(1 for r in negative if (r["score"] or 0.0) >= threshold)
        return flagged / len(negative)

    # Операционная точка: порог score, при котором открывается ~70% AI-работ.
    scores_ai = sorted((r["score"] or 0.0) for r in ai)
    recall_target = -(-len(ai) * 7 // 10)
    cut = scores_ai[-recall_target]

    fraction, opened, found = work_fraction_for_recall(scored_rows)
    per_assignment, per_assignment_mean = per_assignment_fraction(scored_rows)
    metrics = {
        "n_ai": len(ai), "n_honest": len(honest), "n_plagiarism": len(all_human) - len(honest),
        "n_total": len(scored_rows),
        "auc_ai_vs_honest": round(auc_honest, 4),
        "auc_ai_vs_honest_ci": [round(v, 4) for v in ci_honest],
        "auc_ai_vs_all_human": round(auc_all_human, 4),
        "auc_ai_vs_all_human_ci": [round(v, 4) for v in ci_all_human],
        "fpr_score_gt_0": round(fpr(honest, 1e-9), 4),
        "fpr_score_ge_0_05": round(fpr(honest, 0.05), 4),
        "fpr_at_70pct_recall_cut": round(fpr(honest, cut), 4),
        "recall_cut_score": round(cut, 6),
        "work_fraction_for_70pct_ai": round(fraction, 4),
        "works_opened": opened, "ai_found": found,
        "random_baseline_70pct": round(random_baseline_fraction(scored_rows), 4),
        "per_assignment_70pct": [round(f, 4) for f in per_assignment],
        "per_assignment_70pct_mean": round(per_assignment_mean, 4),
    }
    with (HERE / "results" / "metrics.json").open("w", encoding="utf-8") as fh:
        json.dump(metrics, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    print(json.dumps(metrics, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()