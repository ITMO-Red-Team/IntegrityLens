"""Сравнение агрегаций сходства пар архивов: максимум по файлам против покрытия меток.

Прогон повторяет конвейер воркера (worker/core): разбор tree-sitter Java,
стирание шаблонных функций (как по умолчанию в проде), меры и тайлы пар
файлов. По одним и тем же парам файлов считаются две агрегации пар архивов:

- `old` — максимум оценки `final` по парам файлов (поведение до issue #88);
- `new` — симметричное покрытие структурных меток, формула из
  `worker.core.v2.archive_coverage` (то же, что считает движок в проде).

Оценка работы в обоих случаях — максимум оценок её пар (как в API).
Результаты в формате `metrics.py` датасета: `--works` и `--pairs`.

Запуск:

    python research/archive-coverage/run.py --dataset <integritylens-java-archives-v1> \
        --out research/archive-coverage/results [--jobs N] [--no-templates]
"""

import argparse
import csv
import hashlib
import json
import os
import sys
import tempfile
import zipfile
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from itertools import combinations
from pathlib import Path

from structsim import compare, tiles
from structsim.model import Program
from structsim.native import ShownTile
from structsim.tiles import Tile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from worker.core import template_filter  # noqa: E402
from worker.core.v2 import archive_coverage  # noqa: E402


def read(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def archive_read(archives: dict[str, Path], key: str) -> bytes:
    work, name = key.split(":", 1)
    with zipfile.ZipFile(archives[work]) as zipped:
        return zipped.read(name)


def parse_one(args: tuple) -> tuple[str, Program | None, str]:
    """Файл задания → (ключ, программа, статус).

    Ключ — `{work}:{путь}`. Статус: `ok`, `empty` (код разобрался, но меток
    нет — как в воркере, такая работа не ошибка) или `error` (не разобрался).
    """
    key, source, strip, index = args
    with tempfile.NamedTemporaryFile(suffix=".java", delete=False) as handle:
        handle.write(source)
        path = Path(handle.name)
    try:
        if strip:
            clean, _ = template_filter.strip(source, index)
            path.write_bytes(clean)
        from structsim import treesitter

        program = treesitter.java_program(path)
    except Exception:
        return key, None, "error"
    finally:
        path.unlink()
    if program is None or not program.labels:
        return key, None, "empty"
    # Позиции для оценки не нужны; без них программы легче передавать процессам.
    return key, Program(labels=program.labels, blocks=program.blocks), "ok"


def compare_chunk(task: tuple) -> list[tuple]:
    """Пара файлов → (a, b, final, тайлы). Вызывается в дочерних процессах."""
    programs, pairs, min_tile = task
    results = []
    for a, b in pairs:
        first, second = programs[a], programs[b]
        measures = compare.explain(first, second)
        found = tiles.tiles_of(first, second, min_tile)
        results.append((a, b, measures["final"],
                        [(tile.start_a, tile.start_b, tile.length) for tile in found]))
    return results


def write_scores(out: Path, works: dict[str, dict[str, float | None]],
                 pairs: dict[str, dict[tuple, float]], tag: str) -> None:
    with (out / f"works-{tag}.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["assignment_id", "work_id", "score"])
        for assignment in sorted(works):
            for work in sorted(works[assignment]):
                value = works[assignment][work]
                writer.writerow([assignment, work, "" if value is None else f"{value:.6f}"])
    with (out / f"pairs-{tag}.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["assignment_id", "work_a", "work_b", "score"])
        for assignment in sorted(pairs):
            for a, b in sorted(pairs[assignment]):
                writer.writerow([assignment, a, b, f"{pairs[assignment][a, b]:.6f}"])


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=Path(__file__).parent / "results")
    parser.add_argument("--jobs", type=int, default=max(1, os.cpu_count() - 2))
    parser.add_argument("--no-templates", action="store_true",
                        help="не стирать шаблонные функции (в проде стираются по умолчанию)")
    parser.add_argument("--only", default=None, help="только одно задание (для отладки)")
    args = parser.parse_args()

    dataset = args.dataset
    assignments = {row["assignment_id"]: row for row in read(dataset / "assignments.csv")}
    works_rows = read(dataset / "works.csv")
    archive_dir = dataset / "archives"

    min_tile = tiles.MIN_TILE_LENGTH
    strip = not args.no_templates
    out = args.out
    out.mkdir(parents=True, exist_ok=True)

    old_by_assignment: dict[str, dict[tuple, dict]] = {}
    new_by_assignment: dict[str, dict[tuple, dict]] = {}
    groups_by_assignment: dict[str, dict[str, str]] = {}
    failed_by_assignment: dict[str, set[str]] = {}
    target_by_assignment: dict[str, set[str]] = {}

    for assignment, row in sorted(assignments.items()):
        if row["split"] == "source" or (args.only and assignment != args.only):
            continue
        prev = assignment + "-prev"
        target_works = {w["work_id"] for w in works_rows if w["assignment_id"] == assignment}
        source_works = {w["work_id"] for w in works_rows if w["assignment_id"] == prev} \
            if prev in assignments else set()
        archives = {work: archive_dir / assignment / (work + ".zip") for work in target_works}
        archives.update({work: archive_dir / prev / (work + ".zip") for work in source_works})
        existing = {work: path for work, path in archives.items() if path.is_file()}
        missing = (target_works | source_works) - set(existing)
        if missing:
            print(f"{assignment}: нет архивов {len(missing)} работ, пропускаю", flush=True)
            continue

        # Файлы задания: ключ → sha256; точные копии разбираются один раз.
        by_digest: dict[bytes, list[str]] = defaultdict(list)
        for work, path in existing.items():
            with zipfile.ZipFile(path) as zipped:
                for name in zipped.namelist():
                    if name.endswith(".java"):
                        digest = hashlib.sha256(zipped.read(name)).digest()
                        by_digest[digest].append(f"{work}:{name}")
        index = template_filter.default_index() if strip else None
        tasks = [(keys[0], archive_read(existing, keys[0]), strip, index)
                 for keys in by_digest.values()]

        print(f"{assignment}: файлов {sum(map(len, by_digest.values()))}, "
              f"уникальных {len(by_digest)}...", flush=True)
        parsed: dict[str, tuple[Program | None, str]] = {}
        with ThreadPoolExecutor(args.jobs) as pool:
            for key, program, status in pool.map(parse_one, tasks):
                parsed[key] = (program, status)

        file_programs: dict[str, Program] = {}
        failed_archives: set[str] = set()
        for digest, keys in by_digest.items():
            program, status = parsed[keys[0]]
            for key in keys:
                if status == "error":
                    failed_archives.add(key.split(":", 1)[0])
                elif program is not None:
                    file_programs[key] = program

        groups = {key: key.split(":", 1)[0] for key in file_programs}
        target_files = {key for key in groups if groups[key] in target_works}
        ids = sorted(file_programs)
        file_pairs = [(a, b) for a, b in combinations(ids, 2)
                      if a in target_files or b in target_files]
        # Пары архивов — по всем архивам задания, включая полностью пустые.
        expected = [(a, b) for a, b in combinations(sorted(existing), 2)
                    if a in target_works or b in target_works]
        print(f"{assignment}: пар файлов {len(file_pairs)}, пар архивов {len(expected)}, "
              f"не разобрано архивов {len(failed_archives)}", flush=True)

        old_scores: dict[tuple, float] = {}
        shown_by_pair: dict[tuple, tuple] = {}
        chunk = 40_000
        tasks = [(file_programs, file_pairs[i:i + chunk], min_tile)
                 for i in range(0, len(file_pairs), chunk)]
        with ProcessPoolExecutor(args.jobs) as pool:
            for results in pool.map(compare_chunk, tasks):
                for a, b, final, found in results:
                    old_scores[(a, b)] = final
                    if found:
                        shown_by_pair[(a, b)] = tuple(
                            ShownTile(Tile(start_a, start_b, length), None, None)
                            for start_a, start_b, length in found)

        best: dict[tuple, float] = {}
        for (a, b), value in old_scores.items():
            left, right = groups[a], groups[b]
            if left == right:
                continue
            key = (left, right) if left < right else (right, left)
            best[key] = max(best.get(key, 0.0), value)
        # Пара архивов без совпавших пар файлов (например, пустая работа) — 0.
        for a, b in expected:
            best.setdefault((a, b), 0.0)
        old_by_assignment[assignment] = {key: {"value": value, "details": {}}
                                         for key, value in best.items()}
        new_by_assignment[assignment] = archive_coverage(file_programs, shown_by_pair,
                                                         groups, expected)
        groups_by_assignment[assignment] = groups
        failed_by_assignment[assignment] = failed_archives
        target_by_assignment[assignment] = target_works

    def best_work(scores: dict[str, float | None], work: str, value: float) -> dict[str, float | None]:
        """Оценка работы — максимум по её парам; работы-источники не оцениваются."""
        if work in scores:
            scores[work] = max(scores[work] or 0.0, value)
        return scores

    old_works: dict[str, dict[str, float | None]] = {}
    new_works: dict[str, dict[str, float | None]] = {}
    old_pairs: dict[str, dict[tuple, float]] = {}
    new_pairs: dict[str, dict[tuple, float]] = {}
    for assignment in old_by_assignment:
        failed = failed_by_assignment[assignment]
        target_works = target_by_assignment[assignment]
        old_pairs[assignment] = {}
        new_pairs[assignment] = {}
        for work in target_works:
            old_works.setdefault(assignment, {})[work] = None
            new_works.setdefault(assignment, {})[work] = None
        for a, b in sorted(old_by_assignment[assignment]):
            value = old_by_assignment[assignment][a, b]["value"]
            old_pairs[assignment][a, b] = value
            if a in failed or b in failed:
                continue
            best_work(old_works[assignment], a, value)
            best_work(old_works[assignment], b, value)
        for a, b in sorted(new_by_assignment[assignment]):
            value = new_by_assignment[assignment][a, b]["value"]
            new_pairs[assignment][a, b] = value
            if a in failed or b in failed:
                continue
            best_work(new_works[assignment], a, value)
            best_work(new_works[assignment], b, value)
        old_pairs[assignment] = {key: value for key, value in old_pairs[assignment].items()
                                 if key[0] not in failed and key[1] not in failed}
        new_pairs[assignment] = {key: value for key, value in new_pairs[assignment].items()
                                 if key[0] not in failed and key[1] not in failed}

    write_scores(out, old_works, old_pairs, "old")
    write_scores(out, new_works, new_pairs, "new")

    summary = {
        "dataset": str(dataset),
        "stripTemplates": strip,
        "minTile": min_tile,
        "assignments": {
            assignment: {
                "archives": len(groups_by_assignment[assignment]
                                and set(groups_by_assignment[assignment].values())),
                "files": len(groups_by_assignment[assignment]),
                "failedArchives": len(failed_by_assignment[assignment]),
                "archivePairs": len(old_by_assignment[assignment]),
            }
            for assignment in old_by_assignment},
    }
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                                      encoding="utf-8")
    print("готово: works-old.csv, pairs-old.csv, works-new.csv, pairs-new.csv, summary.json")


if __name__ == "__main__":
    main()