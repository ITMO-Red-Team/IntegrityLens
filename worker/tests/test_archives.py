import unittest

from worker.archives import ai_score, similarity


class ArchiveResultsTest(unittest.TestCase):
    def setUp(self):
        self.files = {
            "1": {"submission_id": "b", "scope": "source", "lines": 4},
            "2": {"submission_id": "a", "scope": "target", "lines": 8},
            "3": {"submission_id": "a", "scope": "target", "lines": 10},
        }
        self.result = {"params": {}, "archives": [{"a": "a", "b": "b", "value": 0.4, "details": {"coveredA": 3}}],
                       "pairs": [
            {"a": "1", "b": "2", "value": 1.0, "details": {}, "fragments": [{"a": [1, 2], "b": [6, 8]}]},
            {"a": "1", "b": "3", "value": 0.7, "details": {}, "fragments": [{"a": [3, 4], "b": [1, 2]}]},
            {"a": "2", "b": "3", "value": 1.0, "details": {}, "fragments": []},
        ]}

    def test_value_comes_from_archive_coverage_not_max_file(self):
        # Пара файлов даёт 1.0, но покрытие архива ниже: берётся покрытие.
        pair, = similarity(self.result, self.files)["pairs"]
        self.assertEqual((pair["a"], pair["b"], pair["value"]), ("a", "b", 0.4))
        self.assertEqual(pair["details"], {"coveredA": 3})
        self.assertEqual(len(pair["fragments"]), 2)
        self.assertEqual(pair["fragments"][0]["a"], {"fileId": "2", "startLine": 6, "endLine": 8})
        self.assertEqual(pair["fragments"][1]["b"], {"fileId": "1", "startLine": 3, "endLine": 4})

    def test_links_every_match_in_archive_order(self):
        # Совпадения из разных пар файлов сохраняются для подсветки, пересечения не режутся.
        pair, = similarity(self.result, self.files)["pairs"]
        files_a = [fragment["a"] for fragment in pair["fragments"]]
        files_b = [fragment["b"] for fragment in pair["fragments"]]
        self.assertEqual(files_a, [{"fileId": "2", "startLine": 6, "endLine": 8},
                                   {"fileId": "3", "startLine": 1, "endLine": 2}])
        self.assertEqual(files_b, [{"fileId": "1", "startLine": 1, "endLine": 2},
                                   {"fileId": "1", "startLine": 3, "endLine": 4}])

    def test_no_matches_give_zero_and_empty_fragments(self):
        self.result["archives"] = [{"a": "a", "b": "b", "value": 0.0, "details": {}}]
        self.result["pairs"] = [{"a": "2", "b": "3", "value": 1.0, "details": {}, "fragments": []}]
        pair, = similarity(self.result, self.files)["pairs"]
        self.assertEqual(pair["value"], 0.0)
        self.assertEqual(pair["fragments"], [])

    def test_missing_archive_score_is_rejected(self):
        self.result["archives"] = []
        with self.assertRaises(ValueError):
            similarity(self.result, self.files)

    def test_rejects_out_of_bounds_lines(self):
        self.files["1"]["lines"] = 3
        with self.assertRaises(ValueError):
            similarity(self.result, self.files)

    def test_bad_file_invalidates_the_whole_archive(self):
        self.result["pairs"][1].update(value=None, reason={"code": "NOT_PARSED_B"}, fragments=[])
        self.result["archives"] = []
        result = similarity(self.result, self.files)
        self.assertEqual(result["errors"], {"a": "3"})
        pair, = result["pairs"]
        self.assertIsNone(pair["value"])
        self.assertEqual(pair["reason"]["code"], "NOT_PARSED_A")
        self.assertEqual(pair["fragments"], [])

    def test_ai_weights_files_by_size_and_discards_partial_scores(self):
        sources = {"1": b"abc", "2": b"d"}
        files = [{"submissionId": "1", "status": "ok", "score": 1,
                  "suspicious": [{"startIndex": 0, "endIndex": 3, "confidence": 0.9}]},
                 {"submissionId": "2", "status": "ok", "score": 0, "suspicious": []}]
        self.assertEqual(ai_score({"files": files}, sources), (
            0.75, [{"fileId": "1", "startByte": 0, "endByte": 3, "confidence": 0.9}], None, None))
        files[1].update(status="failed", reason={"code": "NOT_PARSED"})
        self.assertEqual(ai_score({"files": files}, sources), (None, [], "NOT_PARSED", "2"))


if __name__ == "__main__":
    unittest.main()