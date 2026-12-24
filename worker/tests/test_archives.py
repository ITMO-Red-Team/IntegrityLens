import unittest

from worker.archives import similarity


class ArchiveResultsTest(unittest.TestCase):
    def setUp(self):
        self.files = {
            "1": {"submission_id": "b", "scope": "source", "lines": 4},
            "2": {"submission_id": "a", "scope": "target", "lines": 8},
            "3": {"submission_id": "a", "scope": "target", "lines": 10},
        }
        self.result = {"params": {}, "pairs": [
            {"a": "1", "b": "2", "value": 0.3, "details": {}, "fragments": [{"a": [1, 2], "b": [6, 8]}]},
            {"a": "1", "b": "3", "value": 0.7, "details": {}, "fragments": [{"a": [3, 4], "b": [1, 2]}]},
            {"a": "2", "b": "3", "value": 1.0, "details": {}, "fragments": []},
        ]}

    def test_links_every_match_in_archive_order(self):
        pair, = similarity(self.result, self.files)["pairs"]
        self.assertEqual((pair["a"], pair["b"], pair["value"]), ("a", "b", 0.7))
        self.assertEqual(len(pair["fragments"]), 2)
        self.assertEqual(pair["fragments"][0]["a"], {"fileId": "2", "startLine": 6, "endLine": 8})
        self.assertEqual(pair["fragments"][1]["b"], {"fileId": "1", "startLine": 3, "endLine": 4})

    def test_rejects_out_of_bounds_lines(self):
        self.files["1"]["lines"] = 3
        with self.assertRaises(ValueError):
            similarity(self.result, self.files)

    def test_bad_file_invalidates_the_whole_archive(self):
        self.result["pairs"][1].update(value=None, reason={"code": "NOT_PARSED_B"}, fragments=[])
        result = similarity(self.result, self.files)
        self.assertEqual(result["errors"], {"a": "3"})
        pair, = result["pairs"]
        self.assertIsNone(pair["value"])
        self.assertEqual(pair["reason"]["code"], "NOT_PARSED_A")
        self.assertEqual(pair["fragments"], [])
