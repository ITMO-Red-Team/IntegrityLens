"""Замеры Structsim v2 на распакованных Java-архивах (Linux)."""
import argparse
import csv
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from uuid import UUID

from structsim import native
from worker import archives
from worker.core import v2

# Работы, файлов в работе, ориентир по строкам в файле.
CASES = [(2, 2, 50), (4, 2, 50), (8, 2, 50), (4, 1, 50), (4, 4, 50),
         (8, 1, 50), (4, 2, 25), (4, 2, 100), (4, 2, 200),
         (8, 2, 400), (16, 2, 400), (32, 2, 400), (8, 2, 1600),
         (16, 2, 50), (32, 2, 50), (64, 2, 50), (100, 2, 50)]
LARGE_CASES = [(64, 2, 400), (100, 2, 400), (300, 1, 50)]
PAGE_KIB = os.sysconf("SC_PAGE_SIZE") // 1024


def java_source(index, lines):
    # Алгоритмы из corpus.synthetic почти целиком удаляет фильтр шаблонов.
    rng = random.Random(index)
    code = [f"class Work{index} {{"]
    while len(code) + 1 < lines:
        code.append(f"    static int score{len(code)}(int x, int y) {{")
        for _ in range(7):
            k = rng.randint(1, 100)
            code.append("        " + rng.choice([
                f"x += y * {k};", f"y ^= x >>> {k % 32};", f"if (y < {k}) x -= y;",
                f"x = Math.max(y, x - {k});", f"y = (x > y) ? x : y + {k};",
                f"if (x == {k}) return y;", f"y = Integer.rotateLeft(x ^ y, {k});",
            ]))
        code.extend(["        return x + y;", "    }"])
    return "\n".join([*code, "}", ""])


def prepare(root, sources, width):
    files, inputs = {}, []
    for i, source in enumerate(sources):
        fid = str(UUID(int=i + 1))
        path = root / "submissions" / fid / "source.java"
        path.parent.mkdir(parents=True)
        path.write_text(source, encoding="utf-8")
        files[fid] = {"submission_id": i // width, "scope": "target", "lines": len(source.splitlines())}
        inputs.append({"id": fid, "language": "java", "files": [path.name], "scope": "target"})
    job = {"contract": v2.CONTRACT, "runId": str(UUID(int=0)), "revision": 1, "method": "structsim",
           "methodVersion": v2.method_version(), "params": {"minTile": 10, "ignoreTemplates": True},
           "submissions": inputs}
    (root / "job.json").write_text(json.dumps(job), encoding="utf-8")
    return job, files, sum(len(s.encode()) for s in sources)


def group_rss(pgid):
    """Суммарный RSS core и дочерних процессов в отдельной группе, КиБ."""
    pages = 0
    for pid in os.listdir("/proc"):
        if not pid.isdecimal():
            continue
        try:
            if os.getpgid(int(pid)) == pgid:
                pages += int(Path(f"/proc/{pid}/statm").read_text().split()[1])
        except (ProcessLookupError, FileNotFoundError):
            continue  # Процесс успел завершиться между чтениями.
    return pages * PAGE_KIB


def measure(root, job, files):
    with tempfile.TemporaryDirectory() as output:
        command = [sys.executable, "-m", "worker.core.v2", "--input", str(root), "--output", output]
        start = time.perf_counter()
        with subprocess.Popen(command, start_new_session=True) as process:
            peak = 0
            while process.poll() is None:
                peak = max(peak, group_rss(process.pid))
                time.sleep(0.002)
            elapsed = time.perf_counter() - start
            if process.returncode:
                raise subprocess.CalledProcessError(process.returncode, command)
        result = json.loads((Path(output) / "result.json").read_text(encoding="utf-8"))
        v2.validate_result(job, result)
        grouped = archives.similarity(result, files)
        if grouped["errors"] or any(pair["value"] is None for pair in result["pairs"]):
            raise ValueError("Partial comparison")
        return len(result["pairs"]), len(grouped["pairs"]), round(elapsed, 6), peak


def cases(large):
    if large:
        base = Path(__file__).resolve().parents[2] / "research/dataset/assignments"
        paths = sorted(base.glob("a[0-9][0-9]/works/*/Main.java"))
        if len(paths) != 385:
            raise ValueError(f"Expected 385 submissions, got {len(paths)}")
        sources = [p.read_bytes().decode("utf-8") for p in paths]
        for n in (50, 100, 200, 300, 385):
            yield (n, 1, ""), sources[:n]
    for case in (LARGE_CASES if large else CASES):
        count, width, lines = case
        sources = [java_source(i, lines) for i in range(count * width)]
        if len(set(sources)) != count * width:
            raise ValueError("Expected distinct files")
        yield case, sources


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--large", action="store_true", help="run large synthetic and research/dataset cases")
    args = parser.parse_args()
    if sys.platform != "linux" or os.getenv("PYTHONHASHSEED") != "0":
        sys.exit("Run on Linux with PYTHONHASHSEED=0")
    binary = shutil.which(native.find_binary() or "")
    if not binary:
        sys.exit("Build structsim-native first")
    os.environ.update(CORE_THREADS="2", STRUCTSIM_NATIVE=str(Path(binary).resolve()))
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(["archives", "files_each", "target_lines", "total_lines", "total_bytes", "run",
                     "file_pairs", "archive_pairs", "wall_s", "peak_rss_kib"])
    repeats = 3 if args.large else 21
    for case, sources in cases(args.large):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            job, files, size = prepare(root, sources, case[1])
            total = sum(row["lines"] for row in files.values())
            for run in range(repeats + 1):  # 0 — прогрев
                writer.writerow([*case, total, size, run, *measure(root, job, files)])
                sys.stdout.flush()


if __name__ == "__main__":
    main()
