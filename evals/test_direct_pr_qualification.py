"""Regression checks for the isolated direct-worker qualification fixture."""

import unittest

from evals.direct_pr_qualification_fixture import total


class TotalTest(unittest.TestCase):
    def test_total_includes_every_value(self):
        self.assertEqual(total([2, 3, 5]), 10)

    def test_empty_total_is_zero(self):
        self.assertEqual(total([]), 0)


if __name__ == "__main__":
    unittest.main()
