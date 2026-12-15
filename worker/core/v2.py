"""Файловый контракт Structsim для снимка ревизии задания.

Парные оценки считаются по файлам, а агрегируются по архивам: значение пары
архивов — покрытие структурных меток обоих архивов совпавшими фрагментами.
Формула описана в [контракте воркера](../../../docs/contracts.md).
"""

import argparse
import hashlib
import json
import math
import sys
import tempfile
import time
from itertools import combinations
from pathlib import Path
from uuid import UUID

from . import template_filter
from .contract import InvalidInput, validate_schema
from .engine import Stopwatch, merged_params, sources_of
from .mock import _find_fragments

CONTRACT = "integritylens.core/3"
MOCK_VERSION = "structsim-mock/2"
IDENTITY = ("contract", "runId", "revision", "method", "methodVersion")


def method_version():
    from .structsim import METHOD_VERSION
    return f"{METHOD_VERSION}+core3+templates-{template_filter.version()}"


def _targets(job):
    return {s["id"] for s in job["submissions"] if s["scope"] == "target"}


def _expected_pairs(job):
    targets = _targets(job)
    return [(a, b) for a, b in combinations(sorted(s["id"] for s in job["submissions"]), 2)
            if a in targets or b in targets]


def _groups(job):
    """Файл → архив. Файлы одной работы разделяют её UUID, а не UUID файла."""
    return {s["id"]: s["archive"] for s in job["submissions"]}


def _target_archives(job):
    return {_groups(job)[sid] for sid in _targets(job)}


def _expected_archive_pairs(job):
    groups = _groups(job)
    targets = _target_archives(job)
    return [(a, b) for a, b in combinations(sorted(set(groups.values())), 2)
            if a in targets or b in targets]


def validate_job(job):
    validate_schema("job-v2", job)
    ids = [s["id"] for s in job["submissions"]]
    archives = [s["archive"] for s in job["submissions"]]
    if len(set(ids)) != len(ids) or any(str(UUID(sid)) != sid for sid in ids) \
            or any(str(UUID(aid)) != aid for aid in archives) or not _targets(job):
        raise InvalidInput()


def _failed_archives(job, result):
    """Архивы, у которых хотя бы один файл не разобрался."""
    groups = _groups(job)
    failed = set()
    for pair in result["pairs"]:
        if pair["value"] is not None:
            continue
        code = pair["reason"]["code"]
        if code not in ("NOT_PARSED_A", "NOT_PARSED_B", "NOT_PARSED_BOTH"):
            raise ValueError("Unexpected comparison failure")
        if code != "NOT_PARSED_B":
            failed.add(groups[pair["a"]])
        if code != "NOT_PARSED_A":
            failed.add(groups[pair["b"]])
    return failed


def validate_result(job, result):
    validate_schema("result-v2", result)
    if any(job[key] != result[key] for key in IDENTITY):
        raise ValueError("Result identity mismatch")
    pairs = [(p["a"], p["b"]) for p in result["pairs"]]
    if sorted(pairs) != _expected_pairs(job):
        raise ValueError("Result pair membership or coverage mismatch")
    for pair in result["pairs"]:
        if pair["value"] is None:
            if "reason" not in pair or pair["fragments"]:
                raise ValueError("A failed pair requires a reason and empty fragments")
        elif "reason" in pair or not math.isfinite(pair["value"]):
            raise ValueError("Invalid successful pair")
        if any(not math.isfinite(value) for value in pair["details"].values()):
            raise ValueError("Non-finite details")
        for fragment in pair["fragments"]:
            if fragment["a"][0] > fragment["a"][1] or fragment["b"][0] > fragment["b"][1]:
                raise ValueError("Reversed fragment")
    failed = _failed_archives(job, result)
    expected = {(a, b) for a, b in _expected_archive_pairs(job)
                if a not in failed and b not in failed}
    archive_pairs = {(p["a"], p["b"]) for p in result["archives"]}
    if archive_pairs != expected:
        raise ValueError("Archive pair membership or coverage mismatch")
    for pair in result["archives"]:
        if not math.isfinite(pair["value"]) \
                or any(not math.isfinite(value) for value in pair["details"].values()):
            raise ValueError("Non-finite archive score")


def _merge(intervals):
    """Длина объединения полуоткрытых интервалов меток: пересечения — один раз."""
    total = 0
    start = end = None
    for first, last in sorted(intervals):
        if start is None:
            start, end = first, last
        elif first <= end:
            end = max(end, last)
        else:
            total += end - start
            start, end = first, last
    if start is not None:
        total += end - start
    return total


def archive_coverage(programs, shown_by_pair, groups, expected_pairs):
    """Симметричное покрытие меток по парам архивов.

    Для пары архивов (A, B): доля структурных меток обоих архивов, попавших
    в совпадающие фрагменты, — `(покрыто_A + покрыто_B) / (меток_A + меток_B)`.
    Метка файла, покрытая тайлами из разных пар, учитывается один раз.
    Пустой результат (в архивах нет меток) даёт 0.
    """
    covered = {}
    for (a, b), shown in shown_by_pair.items():
        left, right = groups[a], groups[b]
        if left == right:
            continue
        key = (left, right) if left < right else (right, left)
        book = covered.setdefault(key, {})
        for tile in shown:
            for fid, start in ((a, tile.tile.start_a), (b, tile.tile.start_b)):
                book.setdefault(fid, []).append((start, start + tile.tile.length))
    result = {}
    for a, b in expected_pairs:
        book = covered.get((a, b), {})
        covered_a = sum(_merge(pieces) for fid, pieces in book.items() if groups[fid] == a)
        covered_b = sum(_merge(pieces) for fid, pieces in book.items() if groups[fid] == b)
        labels_a = sum(len(program.labels) for fid, program in programs.items() if groups[fid] == a)
        labels_b = sum(len(program.labels) for fid, program in programs.items() if groups[fid] == b)
        total = labels_a + labels_b
        result[a, b] = {"value": (covered_a + covered_b) / total if total else 0.0,
                        "details": {"coveredA": covered_a, "coveredB": covered_b,
                                    "labelsA": labels_a, "labelsB": labels_b}}
    return result


def _real(job, input_dir):
    from .structsim import DEFAULT_PARAMS, NO_LABELS, compare_sources

    if job["methodVersion"] != method_version():
        raise InvalidInput()
    params = merged_params(job, DEFAULT_PARAMS)
    if not isinstance(params["ignoreTemplates"], bool):
        raise InvalidInput()
    groups = _groups(job)
    sources = sources_of(job, input_dir)
    watch = Stopwatch()
    if params["ignoreTemplates"]:
        with tempfile.TemporaryDirectory(prefix="core-") as folder:
            stripped = template_filter.strip_all(sources, Path(folder))
            programs, scored, failed, shown = compare_sources(sources_of(job, folder), params, watch,
                                                              _targets(job), groups)
        for (a, b), pair in scored.items():
            pair["fragments"] = [
                {"a": first, "b": second} for fragment in pair["fragments"]
                for first, second in template_filter.split_fragment(fragment["a"], fragment["b"],
                                                                    stripped[a], stripped[b])
            ]
    else:
        programs, scored, failed, shown = compare_sources(sources, params, watch, _targets(job), groups)
    # A valid declaration without executable code contributes no matches
    empty = {sid for sid, reason in failed.items() if reason == NO_LABELS}
    if empty:
        failed = {sid: reason for sid, reason in failed.items() if sid not in empty}
        for a, b in _expected_pairs(job):
            if a in empty or b in empty:
                scored[a, b] = {"value": 0.0, "details": {}, "fragments": []}
    archives = archive_coverage(programs, shown, groups, _expected_archive_pairs(job))
    return params, scored, failed, archives


def _mock(job, input_dir):
    if job["methodVersion"] != MOCK_VERSION:
        raise InvalidInput()
    params = {"mockScenario": "success", "delaySeconds": 0, **job["params"]}
    scenario = params["mockScenario"]
    if scenario == "invalid_input":
        raise InvalidInput()
    if scenario == "tool_error":
        raise RuntimeError("Mock tool error")
    time.sleep(float(params["delaySeconds"]))
    sources = {sid: path.read_bytes() for sid, path in sources_of(job, input_dir).items()}
    failed = {min(_targets(job)): "Mock parse failure"} if scenario == "partial" else {}
    hashes = {sid: hashlib.sha256(data).hexdigest() for sid, data in sources.items()}
    scored = {}
    for a, b in _expected_pairs(job):
        if a in failed or b in failed:
            continue
        seed = ":".join([MOCK_VERSION, *sorted((hashes[a], hashes[b]))])
        value = round(int(hashlib.sha256(seed.encode()).hexdigest()[:8], 16) / 0xFFFFFFFF, 4)
        scored[a, b] = {"value": value, "details": {}, "fragments": _find_fragments(sources[a], sources[b])}
    groups = _groups(job)
    best = {}
    for (a, b), pair in scored.items():
        left, right = groups[a], groups[b]
        if left == right:
            continue
        key = (left, right) if left < right else (right, left)
        best.setdefault(key, []).append(pair["value"])
    archives = {key: {"value": max(values), "details": {}} for key, values in best.items()}
    for a, b in _expected_archive_pairs(job):
        archives.setdefault((a, b), {"value": 0.0, "details": {}})
    return params, scored, failed, archives


def run(input_dir, output_dir):
    try:
        job = json.loads((input_dir / "job.json").read_text(encoding="utf-8"))
        validate_job(job)
    except (OSError, ValueError) as error:
        raise InvalidInput() from error
    analyze = _mock if "mockScenario" in job["params"] else _real
    params, scored, failed, archives = analyze(job, input_dir)
    groups = _groups(job)
    failed_archives = {groups[sid] for sid in failed}
    pairs = []
    for a, b in _expected_pairs(job):
        a_failed, b_failed = a in failed, b in failed
        if a_failed or b_failed:
            if a_failed and b_failed:
                code = "NOT_PARSED_BOTH"
            else:
                code = "NOT_PARSED_A" if a_failed else "NOT_PARSED_B"
            pair = {"value": None, "details": {}, "fragments": [], "reason": {"code": code}}
        else:
            pair = scored[a, b]
        pairs.append({"a": a, "b": b, **pair})
    result = {**{key: job[key] for key in IDENTITY}, "params": params, "pairs": pairs,
              "archives": [{"a": a, "b": b, **archives[a, b]} for a, b in _expected_archive_pairs(job)
                           if a not in failed_archives and b not in failed_archives]}
    validate_result(job, result)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "result.json").write_text(json.dumps(result, allow_nan=False), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        run(args.input, args.output)
    except InvalidInput:
        return 2
    except Exception as error:
        print(f"Structsim failed: {type(error).__name__}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())