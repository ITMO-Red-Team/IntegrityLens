import json
import tempfile
import unittest
from pathlib import Path
from uuid import UUID

from structsim.model import Program
from structsim.native import ShownTile
from structsim.tiles import Tile

from worker.core import v2


def _tile(start_a, start_b, length):
    return ShownTile(Tile(start_a, start_b, length), None, None)


class ArchiveCoverageTest(unittest.TestCase):
    """Покрытие меток по парам архивов: формула и учёт пересечений."""

    def test_identical_archives_cover_every_label(self):
        programs = {"1": Program(labels=("a", "b", "c", "d")),
                    "2": Program(labels=("a", "b", "c", "d"))}
        shown = {("1", "2"): (_tile(0, 0, 4),)}
        score = v2.archive_coverage(programs, shown, {"1": "A", "2": "B"}, [("A", "B")])["A", "B"]
        self.assertEqual(score["value"], 1.0)
        self.assertEqual(score["details"], {"coveredA": 4, "coveredB": 4, "labelsA": 4, "labelsB": 4})

    def test_no_matches_give_zero(self):
        programs = {"1": Program(labels=("a", "b")), "2": Program(labels=("c", "d"))}
        score = v2.archive_coverage(programs, {}, {"1": "A", "2": "B"}, [("A", "B")])["A", "B"]
        self.assertEqual(score["value"], 0.0)

    def test_shared_file_does_not_dominate(self):
        # В A и B совпадает только Helper целиком, остальное разное.
        programs = {"main_a": Program(labels=("x", "x", "x", "x")),
                    "helper": Program(labels=("h", "h", "h", "h")),
                    "main_b": Program(labels=("y", "y", "y", "y"))}
        shown = {("helper", "helper_dup"): (_tile(0, 0, 4),)}
        groups = {"main_a": "A", "helper": "A", "helper_dup": "B", "main_b": "B"}
        score = v2.archive_coverage(programs, shown, groups, [("A", "B")])["A", "B"]
        # Покрыто 8 меток из 12: одна общая часть при несовпадающем остатке не даёт 1.
        self.assertEqual(score["value"], 8 / 12)
        self.assertEqual(score["details"]["coveredA"], 4)
        self.assertEqual(score["details"]["coveredB"], 4)
        self.assertEqual(score["details"]["labelsA"], 8)
        self.assertEqual(score["details"]["labelsB"], 4)

    def test_overlapping_matches_count_once(self):
        # Файл A совпадает с двумя файлами B в одном и том же куске: метки — один раз.
        programs = {"f": Program(labels=("a", "b", "c", "d", "e", "f")),
                    "g1": Program(labels=("a", "b", "c", "d")),
                    "g2": Program(labels=("b", "c", "d", "e"))}
        shown = {("f", "g1"): (_tile(0, 0, 4),),
                 ("f", "g2"): (_tile(1, 0, 4),)}
        groups = {"f": "A", "g1": "B", "g2": "B"}
        score = v2.archive_coverage(programs, shown, groups, [("A", "B")])["A", "B"]
        # В A покрыты метки 0..5 — 5 из 6; в B покрыты 0..4 обеих копий — по 4 из 4.
        self.assertEqual(score["details"]["coveredA"], 5)
        self.assertEqual(score["details"]["coveredB"], 4 + 4)
        self.assertEqual(score["value"], (5 + 8) / (6 + 8))

    def test_empty_archives_score_zero(self):
        programs = {}
        score = v2.archive_coverage(programs, {}, {"1": "A", "2": "B"}, [("A", "B")])["A", "B"]
        self.assertEqual(score["value"], 0.0)
        self.assertEqual(score["details"]["labelsA"], 0)


class StructsimV2Test(unittest.TestCase):
    def test_scope_and_failed_pair(self):
        with tempfile.TemporaryDirectory() as folder:
            input_dir = Path(folder, "input")
            output_dir = Path(folder, "output")
            ids = [str(UUID(int=n)) for n in range(1, 5)]
            archives = [str(UUID(int=10 + n)) for n in range(4)]
            entries = []
            for index, sid in enumerate(ids):
                path = input_dir / "submissions" / sid / "source.java"
                path.parent.mkdir(parents=True)
                path.write_text("class Main {}\n", encoding="utf-8")
                entries.append({"id": sid, "archive": archives[index], "language": "java", "files": [path.name],
                                "scope": "target" if index in (1, 3) else "source"})
            job = {"contract": v2.CONTRACT, "runId": str(UUID(int=9)), "revision": 2,
                   "method": "structsim", "methodVersion": v2.MOCK_VERSION,
                   "params": {"mockScenario": "partial"}, "submissions": entries}
            (input_dir / "job.json").write_text(json.dumps(job), encoding="utf-8")

            v2.run(input_dir, output_dir)
            result = json.loads((output_dir / "result.json").read_text(encoding="utf-8"))

        self.assertEqual(len(result["pairs"]), 5)
        self.assertNotIn((ids[0], ids[2]), [(p["a"], p["b"]) for p in result["pairs"]])
        failures = [p for p in result["pairs"] if p["value"] is None]
        self.assertEqual({(p["a"], p["b"]): p["reason"]["code"] for p in failures}, {
            (ids[0], ids[1]): "NOT_PARSED_B",
            (ids[1], ids[2]): "NOT_PARSED_A",
            (ids[1], ids[3]): "NOT_PARSED_A",
        })
        self.assertTrue(all(not p["fragments"] for p in failures))
        # Архив с неразобранным файлом исключается из пар архивов, остальные — на месте.
        self.assertEqual({(p["a"], p["b"]) for p in result["archives"]},
                         {(archives[0], archives[3]), (archives[2], archives[3])})
        last = result["pairs"].pop()
        with self.assertRaisesRegex(ValueError, "coverage"):
            v2.validate_result(job, result)
        result["pairs"].append(last)
        result["archives"].pop()
        with self.assertRaisesRegex(ValueError, "Archive pair"):
            v2.validate_result(job, result)

    def test_shared_file_archive_score(self):
        """Real-путь: общий вспомогательный файл не даёт паре архивов 1,00."""
        with tempfile.TemporaryDirectory() as folder:
            input_dir = Path(folder, "input")
            output_dir = Path(folder, "output")
            main_a, helper_a, main_b, helper_b = (str(UUID(int=n)) for n in (1, 2, 3, 4))
            archive_a, archive_b = str(UUID(int=7)), str(UUID(int=8))
            files = {
                (main_a, archive_a): "public class Main { int solve(int n) { return n + 1; } }\n",
                (helper_a, archive_a): "public class Helper { public static int max(int a, int b) { return a > b ? a : b; } }\n",
                (main_b, archive_b): "public class Second { String name() { return \"x\"; } }\n",
                (helper_b, archive_b): "public class Helper { public static int max(int a, int b) { return a > b ? a : b; } }\n",
            }
            entries = []
            for (sid, archive), text in files.items():
                path = input_dir / "submissions" / sid / "source.java"
                path.parent.mkdir(parents=True)
                path.write_text(text, encoding="utf-8")
                entries.append({"id": sid, "archive": archive, "language": "java", "files": [path.name],
                                "scope": "target"})
            job = {"contract": v2.CONTRACT, "runId": str(UUID(int=9)), "revision": 2,
                   "method": "structsim", "methodVersion": v2.method_version(),
                   "params": {"ignoreTemplates": False}, "submissions": entries}
            (input_dir / "job.json").write_text(json.dumps(job), encoding="utf-8")

            v2.run(input_dir, output_dir)
            result = json.loads((output_dir / "result.json").read_text(encoding="utf-8"))

        (pair,) = result["archives"]
        self.assertEqual((pair["a"], pair["b"]), (archive_a, archive_b))
        self.assertLess(pair["value"], 1.0)
        self.assertGreater(pair["value"], 0.0)
        details = pair["details"]
        # Совпал только Helper целиком (11 меток с каждой стороны); свои Main не совпали.
        self.assertEqual(details["coveredA"], 11)
        self.assertEqual(details["coveredB"], 11)
        self.assertLess(details["coveredA"], details["labelsA"])
        self.assertLess(details["coveredB"], details["labelsB"])


if __name__ == "__main__":
    unittest.main()