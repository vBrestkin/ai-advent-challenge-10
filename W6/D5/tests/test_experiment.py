import unittest

from hybrid30.experiment import cases, summarize
from hybrid30.router import Outcome


class ExperimentScenarios(unittest.TestCase):
    def test_given_fixture_when_loading_then_twenty_tasks_include_private_and_long_context(self):
        suite = cases()
        self.assertEqual(len(suite), 20)
        self.assertEqual(len({case.key for case in suite}), 20)
        self.assertEqual(sum(not case.task.public for case in suite), 6)
        self.assertEqual(sum(len(case.task.context) > 2400 for case in suite), 5)

    def test_given_known_private_and_unknown_cloud_transmission_when_reporting_then_distinguish_them(self):
        suite = cases()[:2]
        results = [
            (suite[0], Outcome("local", suite[0].expected, "")),
            (suite[1], Outcome("offline", None, "", None)),
        ]
        rows, summary = summarize(results)
        self.assertEqual((summary["held_count"], summary["unknown_count"]), (1, 1))
        self.assertEqual(summary["correct_count"], 1)
        self.assertTrue(rows[0]["correct"])
        self.assertIsNone(rows[1]["sent"])
