"""Печатает строки таблицы Markdown и строит графики по CSV из structsim_archives."""
import csv
import sys
from collections import defaultdict
from math import ceil
from pathlib import Path

import matplotlib.pyplot as plt


def percentiles(values):
    ordered = sorted(values)
    return [ordered[ceil(len(ordered) * p / 100) - 1] for p in (50, 90, 95)]


def summarize(path):
    groups = defaultdict(list)
    with path.open(newline="", encoding="utf-8") as file:
        for row in csv.DictReader(file):
            count, width, total = (int(row[k]) for k in ("archives", "files_each", "total_lines"))
            groups[count, width, total // (count * width)].append(row)
    for case, rows in groups.items():
        if sorted(int(r["run"]) for r in rows) != list(range(22)):
            raise ValueError(f"{case}: expected warm-up and 21 runs")
        runs = [r for r in rows if int(r["run"])]
        times = percentiles(float(r["wall_s"]) for r in runs)
        memory = percentiles(int(r["peak_rss_kib"]) / 1024 for r in runs)
        yield case, (times, memory)


def plot(data, output):
    # Первые три строки показывают рост числа работ, последняя — рост длины файлов.
    cases = [(8, 2, 402), (16, 2, 402), (32, 2, 402), (8, 2, 1602)]
    labels = [f"{n} × {lines}" for n, _, lines in cases]
    plt.rcParams.update({"svg.fonttype": "none", "svg.hashsalt": "structsim", "font.size": 11})
    fig, axes = plt.subplots(1, 2, figsize=(11, 4), sharey=True)
    fig.subplots_adjust(left=.14, right=.98, top=.76, bottom=.08, wspace=.10)
    fig.text(.025, .91, "Работ × строк в файле  ·  по два файла в работе", color="#334155")
    for metric, (ax, title) in enumerate(zip(axes, ["Время, с", "Пиковый RSS, МиБ"])):
        ax.set_title(title, loc="left", weight="bold", color="#152d45")
        for index, shift, color, label in [(0, -.18, "#176886", "p50"), (2, .18, "#bd541d", "p95")]:
            values = [data[case][metric][index] for case in cases]
            bars = ax.barh([i + shift for i in range(len(cases))], values, .32, color=color, label=label)
            ax.bar_label(bars, labels=[f"{v:.2f}".replace(".", ",") for v in values], padding=4, fontsize=10)
        ax.set_yticks(range(len(labels)), labels)
        ax.set_ylim(len(labels) - .5, -.5)
        ax.set_xlim(0, max(values) * 1.28)
        ax.set_xticks([])
        ax.tick_params(length=0, pad=10)
        ax.spines[:].set_visible(False)
        ax.axhline(2.5, color="#cbd5e1", lw=1)
    axes[1].legend(loc="lower right", bbox_to_anchor=(1, 1.1), ncols=2, frameon=False)
    fig.savefig(output, metadata={"Date": None} if output.suffix == ".svg" else None)
    if output.suffix == ".svg":
        lines = output.read_text(encoding="utf-8").splitlines()
        output.write_text("".join(line.rstrip() + "\n" for line in lines), encoding="utf-8")


if __name__ == "__main__":
    data = dict(summarize(Path(sys.argv[1])))
    plot(data, Path(sys.argv[2]))
    for case, (times, memory) in sorted(data.items()):
        fields = [*map(str, case), *(f"{v:.3f}" for v in times), *(f"{v:.2f}" for v in memory)]
        print("| " + " | ".join(fields).replace(".", ",") + " |")
