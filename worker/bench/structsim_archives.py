"""Замеры Structsim v2 на распакованных Java-архивах (Linux)."""
import csv
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from uuid import UUID

from worker import archives
from worker.bench.corpus import synthetic
from worker.core import v2

# Работы, файлов в работе, ориентир по строкам в файле.
CASES = [(2, 2, 50), (4, 2, 50), (8, 2, 50), (4, 1, 50), (4, 4, 50),
         (8, 1, 50), (4, 2, 25), (4, 2, 100), (4, 2, 200)]


def prepare(root, count, width, lines):
    # Генератор включает count в seed. Берём префиксы одного корпуса.
    sources = synthetic(16, lines, seed=1)[:count * width]
    if len(set(sources)) != count * width:
        raise ValueError("Expected distinct files")
    files, inputs = {}, []
    for i, source in enumerate(sources):
        fid = str(UUID(int=i + 1))
        path = root / "submissions" / fid / "source.java"
        path.parent.mkdir(parents=True)
        path.write_text(source, encoding="utf-8")
        files[fid] = {"submission_id": i // width, "scope": "target", "lines": len(source.splitlines())}
        inputs.append({"id": fid, "language": "java", "files": [path.name], "scope": "target"})
    job = {"contract": v2.CONTRACT, "runId": str(UUID(int=0)), "revision": 1, "method": "structsim",
           "methodVersion": v2.method_version(), "params": {"minTile": 10, "ignoreTemplates": False},
           "submissions": inputs}
    (root / "job.json").write_text(json.dumps(job), encoding="utf-8")
    return job, files, sum(len(s.encode()) for s in sources)


def measure(root, job, files):
    with tempfile.TemporaryDirectory() as output:
        command = [sys.executable, "-m", "worker.core.v2", "--input", str(root), "--output", output]
        start = time.perf_counter()
        with subprocess.Popen(command) as process:
            _, status, usage = os.wait4(process.pid, 0)
            process.returncode = os.waitstatus_to_exitcode(status)
            elapsed = time.perf_counter() - start
            if process.returncode:
                raise subprocess.CalledProcessError(process.returncode, command)
        result = json.loads((Path(output) / "result.json").read_text(encoding="utf-8"))
        v2.validate_result(job, result)
        grouped = archives.similarity(result, files)
        if grouped["errors"] or any(pair["value"] is None for pair in result["pairs"]):
            raise ValueError("Partial comparison")
        return len(result["pairs"]), len(grouped["pairs"]), round(elapsed, 6), usage.ru_maxrss


def main():
    if sys.platform != "linux" or os.getenv("PYTHONHASHSEED") != "0":
        sys.exit("Run on Linux with PYTHONHASHSEED=0")
    os.environ.update(CORE_THREADS="2", STRUCTSIM_NATIVE="off")
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(["archives", "files_each", "target_lines", "total_lines", "total_bytes", "run",
                     "file_pairs", "archive_pairs", "wall_s", "peak_rss_kib"])
    for case in CASES:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            job, files, size = prepare(root, *case)
            total = sum(row["lines"] for row in files.values())
            for run in range(4):  # 0 — прогрев
                writer.writerow([*case, total, size, run, *measure(root, job, files)])
                sys.stdout.flush()


if __name__ == "__main__":
    main()
