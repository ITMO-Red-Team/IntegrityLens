"""Графики для отчёта: ROC, распределения score, recall по открытым работам.

Читает results/scores.csv и results/metrics.json, пишет PNG в results/figures/.
Запуск: python3 research/three/figures.py
"""
import csv
import json
import statistics
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"
FIGURES = RESULTS / "figures"
FIGURES.mkdir(exist_ok=True)


def load_rows():
    rows = []
    with (RESULTS / "scores.csv").open() as fh:
        for row in csv.DictReader(fh):
            if row["score"] == "":
                continue
            row["score"] = float(row["score"])
            rows.append(row)
    return rows


def roc(points):
    """Точки ROC по парам (score, is_ai). Возвращает (fpr, tpr)."""
    positive = sorted((s for s, ai in points if ai), reverse=True)
    negative = sorted((s for s, ai in points if not ai), reverse=True)
    fprs, tprs = [0.0], [0.0]
    for threshold in sorted({s for s, _ in points}, reverse=True):
        tp = sum(1 for s in positive if s >= threshold)
        fp = sum(1 for s in negative if s >= threshold)
        fprs.append(fp / len(negative) if negative else 0.0)
        tprs.append(tp / len(positive) if positive else 0.0)
    fprs.append(1.0)
    tprs.append(1.0)
    return fprs, tprs


def recall_curve(scored_rows):
    """Доля открытых работ (сверху по score) → recall AI.

    При равных score честная выше (как в БТ-1); работы без score в конце."""
    scored = sorted(scored_rows, key=lambda r: (-r["score"], int(r["label"])))
    total_ai = sum(1 for r in scored_rows if r["kind"] == "ai")
    xs, ys, found = [], [], 0
    for i, row in enumerate(scored, start=1):
        if row["kind"] == "ai":
            found += 1
        xs.append(i / len(scored_rows))
        ys.append(found / total_ai)
    return xs, ys


def main():
    rows = load_rows()
    ai = [r for r in rows if r["kind"] == "ai"]
    honest = [r for r in rows if r["kind"] == "honest"]
    plagiarism = [r for r in rows if r["kind"] == "plagiarism"]
    metrics = json.loads((RESULTS / "metrics.json").read_text(encoding="utf-8"))

    plt.rcParams.update({"font.size": 10, "axes.titlesize": 11})

    # 1. ROC: AI vs честные и AI vs все человеческие.
    fig, ax = plt.subplots(figsize=(5.2, 4.2))
    for label, negative in (("AI vs честные", honest), ("AI vs все человеческие", honest + plagiarism)):
        fprs, tprs = roc([(r["score"], r["kind"] == "ai") for r in ai + negative])
        auc = metrics["auc_ai_vs_honest" if label == "AI vs честные" else "auc_ai_vs_all_human"]
        ax.plot(fprs, tprs, label=f"{label}: AUC {auc:.3f}")
    ax.plot([0, 1], [0, 1], "k--", linewidth=0.8, label="случайный")
    ax.set_xlabel("FPR (доля честных с score ≥ порога)")
    ax.set_ylabel("TPR (доля AI с score ≥ порога)")
    ax.set_title("ROC: AI-код против человеческого")
    ax.legend(frameon=False)
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    fig.tight_layout()
    fig.savefig(FIGURES / "roc.png", dpi=150)
    plt.close(fig)

    # 2. Распределения score по классам.
    fig, ax = plt.subplots(figsize=(5.2, 3.6))
    data = [("AI", [r["score"] for r in ai]),
            ("честные", [r["score"] for r in honest]),
            ("списанные", [r["score"] for r in plagiarism])]
    ax.boxplot([d[1] for d in data], tick_labels=[d[0] for d in data], showmeans=True)
    ax.set_ylabel("score (доля помеченных байтов)")
    ax.set_title("Распределение score")
    medians = ", ".join(f"{name} {statistics.median(values):.2f}" for name, values in data)
    ax.text(0.02, 0.02, "медианы: " + medians, transform=ax.transAxes, fontsize=8,
            va="bottom", family="monospace")
    fig.tight_layout()
    fig.savefig(FIGURES / "scores.png", dpi=150)
    plt.close(fig)

    # 3. Recall AI по доле открытых работ + бейзлайны.
    xs, ys = recall_curve(rows)
    fig, ax = plt.subplots(figsize=(5.2, 4.2))
    ax.plot(xs, ys, label="AI-воркер")
    ax.plot([0, 1], [0, 1], "k--", linewidth=0.8, label="случайный порядок")
    n = len(rows)
    ideal_x = len(ai) / n
    ax.plot([0, ideal_x, ideal_x, 1], [0, 0, 1, 1], "g:", linewidth=1.2, label="идеал")
    target = 0.7
    ax.axhline(target, color="gray", linewidth=0.6)
    ax.axvline(metrics["work_fraction_for_70pct_ai"], color="tab:blue", linewidth=0.8,
               linestyle=":", label=f"70% AI при {metrics['work_fraction_for_70pct_ai']:.2f} работ")
    ax.set_xlabel("доля открытых работ (сверху по score)")
    ax.set_ylabel("recall AI")
    ax.set_title("Сколько работ надо открыть, чтобы найти AI")
    ax.legend(frameon=False)
    fig.tight_layout()
    fig.savefig(FIGURES / "recall_curve.png", dpi=150)
    plt.close(fig)

    print("figures:", ", ".join(p.name for p in sorted(FIGURES.glob("*.png"))))


if __name__ == "__main__":
    main()