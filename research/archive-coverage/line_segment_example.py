"""Пример из issue #88 на реальных работах Collinear Points.

Две работы (00a1a2f7, edc51ec4) из датасета Шаланова: одинаковый
LineSegment.java, разные Brute/FastCollinearPoints. Старая агрегация —
максимум по парам файлов — даёт 1.00 из-за общего вспомогательного файла;
покрытие меток по всему архиву — заметно ниже.

    python research/archive-coverage/line_segment_example.py --dataset <integritylens-java-archives-v1>
"""

import argparse
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from worker.core import template_filter  # noqa: E402
from worker.core.v2 import archive_coverage  # noqa: E402
from structsim import compare, tiles, treesitter  # noqa: E402
from structsim.model import Program  # noqa: E402
from structsim.native import ShownTile  # noqa: E402
from structsim.tiles import Tile  # noqa: E402

A = "00a1a2f7-4522-4537-8fda-b3d372d9b1d8"
B = "edc51ec4-c0ab-4e42-8bdc-6fe378114a78"


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=Path, required=True)
    args = parser.parse_args()

    root = args.dataset / "archives" / "collinear"
    index = template_filter.default_index()
    programs = {}
    with zipfile.ZipFile(root / f"{A}.zip") as za, zipfile.ZipFile(root / f"{B}.zip") as zb:
        for work, zipped in ((A, za), (B, zb)):
            for name in zipped.namelist():
                if not name.endswith(".java"):
                    continue
                source = zipped.read(name)
                with tempfile.NamedTemporaryFile(suffix=".java", delete=False) as handle:
                    handle.write(source)
                    path = Path(handle.name)
                clean, _ = template_filter.strip(source, index)
                path.write_bytes(clean)
                program = treesitter.java_program(path)
                path.unlink()
                if program is not None and program.labels:
                    programs[f"{work}:{name}"] = Program(labels=program.labels, blocks=program.blocks)

    shown = {}
    scores = {}
    for first in (key for key in programs if key.startswith(A)):
        for second in (key for key in programs if key.startswith(B)):
            measures = compare.explain(programs[first], programs[second])
            found = tiles.tiles_of(programs[first], programs[second])
            scores[first, second] = measures["final"]
            if found:
                shown[first, second] = tuple(
                    ShownTile(Tile(tile.start_a, tile.start_b, tile.length), None, None)
                    for tile in found)

    groups = {key: key.split(":", 1)[0] for key in programs}
    coverage = archive_coverage(programs, shown, groups, [(A, B)])[A, B]
    best = max(scores, key=scores.get)
    print(f"работы: {A[:8]}… и {B[:8]}… (общий LineSegment.java)")
    print(f"старая агрегация (максимум по файлам): {max(scores.values()):.4f}"
          f"  — лучшая пара {best[0].split(':')[1]} ↔ {best[1].split(':')[1]}")
    print(f"новая агрегация (покрытие меток):      {coverage['value']:.4f}")
    print(f"  покрыто: A={coverage['details']['coveredA']}/{coverage['details']['labelsA']}, "
          f"B={coverage['details']['coveredB']}/{coverage['details']['labelsB']}")


if __name__ == "__main__":
    main()