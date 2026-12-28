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
import contextlib
import io
import os
import re
import sys
import tempfile
import unittest

from PIL import Image, ImageDraw

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fit_lut import (pava, build_lut, make_inverse, fit_response,
                     best_gamma, isotonic_floor_mae)


def _write_header(lut, **meta):
    from fit_lut import write_lut_header
    return write_lut_header(lut, **meta)  # returns the header text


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


class TestHeaderWriter(unittest.TestCase):
    def test_deterministic_and_well_formed(self):
        lut = list(range(256))
        a = _write_header(lut, scan="x.png", job="j", transform="gamma 1.40",
                          scan_date="2026-12-28")
        b = _write_header(lut, scan="x.png", job="j", transform="gamma 1.40",
                          scan_date="2026-12-28")
        self.assertEqual(a, b)                       # deterministic bytes
        self.assertIn("kSmoothToneLut[256]", a)
        self.assertIn("LUTS_SMOOTH_H", a)
        self.assertIn("do not edit", a)
        # Exactly 256 integer values in the LUT array body (the plan's
        # count(",")==255 proxy is wrong: the GPL prose carries commas).
        body = a.split("kSmoothToneLut[256] = {", 1)[1].split("}", 1)[0]
        self.assertEqual(len(re.findall(r"\d+", body)), 256)


class TestSyntheticV2Normalization(unittest.TestCase):
    def _render_synthetic(self, layout, scale=2):
        w = int(layout["page_w_pt"] * scale)
        h = int(layout["page_h_pt"] * scale)
        img = Image.new("L", (w, h), 255)  # white A4
        draw = ImageDraw.Draw(img)
        cw = layout["cell_w_pt"]; ch = layout["cell_h_pt"]
        mx = layout["margin_x_pt"]; mt = layout["margin_top_pt"]
        pinset = layout["patch_inset_x_pt"]; pw = layout["patch_w_pt"]
        poff = layout["patch_offset_y_pt"]; ph = layout["patch_h_pt"]
        for r, row in enumerate(layout["row_coverage_pct"]):
            for c, pct in enumerate(row):
                px = mx + c * cw + pinset
                py = mt + r * ch + poff
                gray = int(round(255 * (1 - pct / 100.0)))
                x0 = int(round(px * scale)); y0 = int(round(py * scale))
                x1 = int(round((px + pw) * scale)); y1 = int(round((py + ph) * scale))
                draw.rectangle([x0, y0, x1, y1], fill=gray)
        return img

    def test_recovers_known_coverages(self):
        from fit_lut import load_v2_layout, measure_table
        layout = load_v2_layout()
        img = self._render_synthetic(layout)
        table = measure_table(img, layout)
        # 7 rows x 9 cols = 63 patches; per-row normalization must recover every
        # target (anchors and intermediates) within 2 coverage points.
        self.assertEqual(len(table), 63)
        for (t, m) in table:
            self.assertLess(abs(m - t), 0.02, "target %.3f measured %.3f" % (t, m))


class TestSyntheticFit(unittest.TestCase):
    def test_lut_inverts_known_nonlinear_response(self):
        # A response m = s**0.7 (a stand-in printer curve); the fitted LUT should
        # invert it: build_lut(make_inverse(fit_response(pts))) is monotone with
        # pure endpoints.
        from fit_lut import fit_response, make_inverse, build_lut
        pts = [(i / 20.0, (i / 20.0) ** 0.7) for i in range(21)]
        inv = make_inverse(fit_response(pts))
        lut = build_lut(inv, 256)
        self.assertEqual(lut[0], 0)
        self.assertEqual(lut[255], 255)
        self.assertTrue(all(b >= a for a, b in zip(lut, lut[1:])))


# --- CLI-level test helpers (synthetic v2 scans) ---------------------------

def _render_v2_scan(layout, flat_intermediates=False, scale=2):
    """Render a synthetic v2 ramp scan. Row anchors (first/last col) are always
    correct; intermediates are correct unless flat_intermediates (then all 50%
    gray, which fails the gate on MAE without being degenerate)."""
    w = int(layout["page_w_pt"] * scale)
    h = int(layout["page_h_pt"] * scale)
    img = Image.new("L", (w, h), 255)
    draw = ImageDraw.Draw(img)
    cw = layout["cell_w_pt"]; ch = layout["cell_h_pt"]
    mx = layout["margin_x_pt"]; mt = layout["margin_top_pt"]
    pinset = layout["patch_inset_x_pt"]; pw = layout["patch_w_pt"]
    poff = layout["patch_offset_y_pt"]; ph = layout["patch_h_pt"]
    for r, row in enumerate(layout["row_coverage_pct"]):
        last = len(row) - 1
        for c, pct in enumerate(row):
            anchor = (c == 0 or c == last)
            gray = 128 if (flat_intermediates and not anchor) \
                else int(round(255 * (1 - pct / 100.0)))
            px = mx + c * cw + pinset
            py = mt + r * ch + poff
            x0 = int(round(px * scale)); y0 = int(round(py * scale))
            x1 = int(round((px + pw) * scale)); y1 = int(round((py + ph) * scale))
            draw.rectangle([x0, y0, x1, y1], fill=gray)
    return img


def _write_scan(layout, flat_intermediates=False):
    fd, path = tempfile.mkstemp(suffix=".png")
    os.close(fd)
    _render_v2_scan(layout, flat_intermediates=flat_intermediates).save(path)
    return path


class TestGateCheckRowAware(unittest.TestCase):
    """Minor 7: the kink gate is within-row (tone); cross-row jumps are spatial."""

    def test_within_row_drop_is_a_kink(self):
        from fit_lut import gate_check
        passed, det = gate_check([(0.2, 0.5), (0.4, 0.1)], row_size=2)
        self.assertTrue(det["kinks"])
        self.assertFalse(passed)

    def test_cross_row_jump_is_spatial_not_kink(self):
        from fit_lut import gate_check
        table = [(0.2, 0.2), (0.4, 0.4), (0.6, 0.1), (0.8, 0.2)]
        passed, det = gate_check(table, row_size=2)
        self.assertEqual(det["kinks"], [])
        self.assertTrue(det["spatial"])

    def test_legacy_sorted_adjacent_when_no_row_size(self):
        from fit_lut import gate_check
        passed, det = gate_check([(0.2, 0.5), (0.4, 0.1)])
        self.assertTrue(det["kinks"])
        self.assertEqual(det["spatial"], [])


class TestDegenerateScanGuard(unittest.TestCase):
    """Minor 4: a collapsed-anchor (flat/blank) scan must error, not fit garbage."""

    def test_flat_scan_raises(self):
        from fit_lut import load_v2_layout, measure_table
        layout = load_v2_layout()
        img = Image.new("L", (int(layout["page_w_pt"] * 2),
                              int(layout["page_h_pt"] * 2)), 200)
        with self.assertRaises(ValueError):
            measure_table(img, layout)


class TestScanDateRequired(unittest.TestCase):
    """Minor 6: --emit-header must be given an explicit --scan-date."""

    def test_emit_header_without_scan_date_errors(self):
        from fit_lut import main
        fd, tmp = tempfile.mkstemp(suffix=".h")
        os.close(fd); os.unlink(tmp)
        with self.assertRaises(SystemExit):
            main(["no-such-scan.png", "--layout", "v2", "--gamma", "1.0",
                  "--emit-header", tmp])


class TestGateExitCode(unittest.TestCase):
    """Minor 1: --gate must return non-zero on FAIL (CI wrappers read the code)."""

    def _run_gate(self, flat):
        from fit_lut import load_v2_layout, main
        layout = load_v2_layout()
        scan = _write_scan(layout, flat_intermediates=flat)
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                return main([scan, "--layout", "v2", "--gate"])
        finally:
            os.unlink(scan)

    def test_failing_scan_returns_1(self):
        self.assertEqual(self._run_gate(flat=True), 1)

    def test_clean_scan_returns_0(self):
        self.assertEqual(self._run_gate(flat=False), 0)


class TestFloorLabel(unittest.TestCase):
    """Minor 2: the floor diagnostic is a residual, not a fresh-print prediction."""

    def test_label_relabelled(self):
        from fit_lut import load_v2_layout, main
        layout = load_v2_layout()
        scan = _write_scan(layout, flat_intermediates=False)
        fd, tmp = tempfile.mkstemp(suffix=".h")
        os.close(fd)
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                main([scan, "--layout", "v2", "--gamma", "1.0",
                      "--emit-header", tmp, "--scan-date", "2026-12-28"])
            out = buf.getvalue()
        finally:
            os.unlink(scan)
            if os.path.exists(tmp):
                os.unlink(tmp)
        self.assertIn("monotone-correction residual", out)
        self.assertNotIn("expected fresh-print MAE", out)


if __name__ == "__main__":
    unittest.main()
