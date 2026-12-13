from __future__ import annotations

import unittest

from tools.math_utils import square_number


class TestMathUtils(unittest.TestCase):
    def test_square_number(self):
        self.assertEqual(square_number(4), 16)
        self.assertEqual(square_number(-3), 9)
        self.assertEqual(square_number(0), 0)
        self.assertAlmostEqual(square_number(2.5), 6.25)


if __name__ == "__main__":
    unittest.main()
