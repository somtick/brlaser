#!/usr/bin/env python3
# This file is part of the brlaser printer driver.
#
# Copyright 2026 brlaser contributors
#
# brlaser is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 2 of the License, or
# (at your option) any later version.
#
# brlaser is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with brlaser.  If not, see <http://www.gnu.org/licenses/>.
"""Unit tests for the isotonic dot-gain fit core (tools/fit_lut.py)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fit_lut import (pava, build_lut, make_inverse, fit_response,
                     best_gamma, isotonic_floor_mae)


class TestPava(unittest.TestCase):
    def test_already_monotone(self):
        self.assertEqual(pava([1.0, 2.0, 3.0]), [1.0, 2.0, 3.0])

    def test_decreasing_pools_to_mean(self):
        self.assertEqual(pava([3.0, 2.0, 1.0]), [2.0, 2.0, 2.0])

    def test_result_is_non_decreasing(self):
        out = pava([5.0, 1.0, 4.0, 2.0, 3.0])
        self.assertTrue(all(b >= a for a, b in zip(out, out[1:])))


class TestBuildLut(unittest.TestCase):
    def test_identity_endpoints_and_length(self):
        lut = build_lut(lambda p: p, 256)
        self.assertEqual(len(lut), 256)
        self.assertEqual(lut[0], 0)
        self.assertEqual(lut[255], 255)

    def test_monotone(self):
        lut = build_lut(lambda p: p, 256)
        self.assertTrue(all(b >= a for a, b in zip(lut, lut[1:])))

    def test_endpoints_forced_even_if_inverse_clamps(self):
        # inverse saturates below 1.0 -> endpoints still forced
        lut = build_lut(lambda p: min(p, 0.9), 256)
        self.assertEqual(lut[0], 0)
        self.assertEqual(lut[255], 255)


class TestInverse(unittest.TestCase):
    def test_inverts_monotone_response(self):
        sm = [(0.0, 0.0), (0.5, 0.6), (1.0, 1.0)]
        inv = make_inverse(sm)
        self.assertAlmostEqual(inv(0.6), 0.5, places=6)
        self.assertAlmostEqual(inv(0.0), 0.0, places=6)

    def test_clamps_outside_range(self):
        sm = [(0.2, 0.2), (0.8, 0.8)]
        inv = make_inverse(sm)
        self.assertEqual(inv(0.0), 0.2)
        self.assertEqual(inv(1.0), 0.8)


class TestFitResponse(unittest.TestCase):
    def test_sorts_by_s_and_isotonizes_m(self):
        # unsorted input with a violation (m dips from 0.6 at s=0.5 to 0.5 at s=1.0)
        pts = [(1.0, 0.5), (0.0, 0.0), (0.5, 0.6)]
        out = fit_response(pts)
        self.assertEqual([s for s, _ in out], [0.0, 0.5, 1.0])
        ms = [m for _, m in out]
        self.assertTrue(all(b >= a for a, b in zip(ms, ms[1:])))
        # the 0.6/0.5 violators pool to their mean 0.55
        self.assertAlmostEqual(out[1][1], 0.55, places=6)
        self.assertAlmostEqual(out[2][1], 0.55, places=6)


class TestDiagnostics(unittest.TestCase):
    def test_best_gamma_recovers_identity(self):
        targets = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9]
        gamma_used = 1.0
        measured = [p ** gamma_used for p in targets]      # m == s == p
        response = [(p ** gamma_used, p ** gamma_used) for p in targets]
        g, mae = best_gamma(targets, measured, gamma_used, response)
        self.assertAlmostEqual(g, 1.0, delta=0.05)
        self.assertLess(mae, 0.02)                          # identity -> near-zero MAE

    def test_isotonic_floor_zero_on_clean_monotone_data(self):
        targets = [0.1, 0.3, 0.5, 0.7, 0.9]
        gamma_used = 1.0
        response = [(p ** gamma_used, p ** gamma_used) for p in targets]
        measured = [p ** gamma_used for p in targets]       # exactly on the response
        floor = isotonic_floor_mae(targets, measured, gamma_used, response)
        self.assertGreaterEqual(floor, 0.0)
        self.assertLess(floor, 1e-9)

    def test_isotonic_floor_detects_violation(self):
        # a dip in measured darkness raises the residual floor above zero
        targets = [0.2, 0.4, 0.6, 0.8]
        gamma_used = 1.0
        response = [(p, p) for p in targets]
        measured = [0.2, 0.4, 0.3, 0.8]                     # 0.6 target dips to 0.3
        floor = isotonic_floor_mae(targets, measured, gamma_used, response)
        self.assertGreater(floor, 0.0)


if __name__ == "__main__":
    unittest.main()
