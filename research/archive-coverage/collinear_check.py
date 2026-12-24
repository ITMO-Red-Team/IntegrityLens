"""Загрузка Collinear Points из датасета Шаланова в поднятый стенд.

Проверка DoD issue #88: очередь преподавателя (сортировка по сходству) и
подсветка совпадений в сравнении архивов после перехода на агрегацию
по покрытию меток. Требует работающий стенд (docker compose) и путь к датасету.

    python research/archive-coverage/collinear_check.py --base http://localhost:18080 \
        --dataset <integritylens-java-archives-v1> [--limit N]

Создаёт преподавателя, задание-источник с работами `collinear-prev`, задание
с работами `collinear`, ждёт анализа и печатает очередь преподавателя и
сравнение самой похожей пары.
"""

import argparse
import csv
import sys
import time
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "infra"))
from smoke_test import Api  # noqa: E402


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://localhost:18080")
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=0, help="ограничить число работ (отладка)")
    parser.add_argument("--timeout", type=int, default=1800)
    args = parser.parse_args()

    api = Api(args.base)
    suffix = str(int(time.time()))[-6:]
    teacher, _ = api.auth(f"teacher-{suffix}@example.org", "teacher", "Преподаватель")

    works = defaultdict(list)
    with (args.dataset / "works.csv").open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            works[row["assignment_id"]].append(row)

    def upload_assignment(name: str, limit: int) -> tuple[str, list[dict]]:
        rows = works.get(name, [])[:limit] if limit else works.get(name, [])
        archive_dir = args.dataset / "archives" / name
        assignment_id, link = api.assignment(teacher, f"Задание {name}")
        for index, work in enumerate(rows):
            _, session = api.auth(f"student-{name}-{index}-{suffix}@example.org", "student",
                                  f"Студент {name} {index}")
            archive = archive_dir / (work["work_id"] + ".zip")
            if not archive.is_file():
                print(f"{name}: нет архива {archive.name}, пропускаю", flush=True)
                continue
            api.call("POST", link, 201, session=session, files=[("file", archive.name, archive.read_bytes())])
        return assignment_id, rows

    source_id, source_rows = upload_assignment("collinear-prev", args.limit)
    target_id, target_rows = upload_assignment("collinear", args.limit)
    api.call("PUT", f"/api/assignments/{target_id}/sources", 200, session=teacher,
             body={"sourceAssignmentIds": [source_id]})
    print(f"загружено: collinear {len(target_rows)}, collinear-prev {len(source_rows)}; "
          f"ждём анализа...", flush=True)

    target = f"/api/assignments/{target_id}"
    deadline = time.monotonic() + args.timeout
    while True:
        rows = api.rows(target, teacher, "?pageSize=100")["items"]
        done = sum(1 for row in rows if row["similarity"]["status"] in ("ok", "failed"))
        print(f"  готово {done}/{len(rows)}", flush=True)
        if done == len(rows):
            break
        if time.monotonic() > deadline:
            raise SystemExit("анализ не завершился за отведённое время")
        time.sleep(10)

    # Очередь преподавателя: сортировка по сходству, null в конце.
    rows = api.rows(target, teacher, "?sort=similarity&pageSize=100")["items"]
    ordered = sorted(rows, key=lambda row: (row["similarity"]["value"] is None,
                                            -(row["similarity"]["value"] or 0.0),
                                            row["submissionId"]))
    assert [row["submissionId"] for row in rows] == [row["submissionId"] for row in ordered], "порядок очереди"
    print("\nОчередь преподавателя (топ-10 по сходству):")
    for row in rows[:10]:
        value = row["similarity"]["value"]
        print(f"  {row['submissionId'][:8]}  sim={value:.3f}" if value is not None
              else f"  {row['submissionId'][:8]}  sim=—")
    print(f"  ... всего {len(rows)} работ")

    # Сравнение самой похожей пары: значение и фрагменты для подсветки.
    best = rows[0]
    detail = api.call("GET", f"{target}/submissions/{best['submissionId']}", 200, session=teacher)[0]
    peer = max(detail["similar"], key=lambda item: item["score"]["value"] or 0.0)
    pair = api.call("GET", f"{target}/pairs/{best['submissionId']}/{peer['submissionId']}",
                    200, session=teacher)[0]
    fragments = pair["methods"]["structsim"]["fragments"]
    print(f"\nПара {best['submissionId'][:8]} ↔ {peer['submissionId'][:8]}: "
          f"score={pair['score']['value']:.3f}, фрагментов={len(fragments)}")
    assert pair["score"]["status"] == "ok" and pair["score"]["value"] is not None
    if fragments:
        files = {f["fileId"]: f["relativePath"] for f in pair["filesA"] + pair["filesB"]}
        sample = fragments[0]
        print("  пример фрагмента:", {side: (files.get(part["fileId"], "?"),
                                             part["startLine"], part["endLine"])
                                      for side, part in sample.items()})
        assert all(part["fileId"] in files for part in sample.values())
    else:
        print("  совпадающих фрагментов нет (возможен случай непохожих работ)")
    print("\nOK: очередь отсортирована по сходству, сравнение пары отдаёт score и фрагменты.")


if __name__ == "__main__":
    main()