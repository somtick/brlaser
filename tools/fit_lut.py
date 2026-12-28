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
"""Isotonic dot-gain fit core and CLI for the SmoothGradients LUT.

Pure-Python algorithms (no numpy): pool-adjacent-violators isotonic regression,
monotone piecewise-linear inversion, and a 256-entry LUT builder. The CLI reads
a printed/scanned ramp, normalizes it (per-row anchors for sheet v2, global for
the legacy sheet), fits the isotonic inverse, and emits the committed C++ LUT
header plus diagnostics. PIL is imported lazily (only the CLI needs it).
"""
import argparse
import json
import os
import re
import sys
from typing import Callable, List, Sequence, Tuple


def pava(values: Sequence[float]) -> List[float]:
    """Pool Adjacent Violators: isotonic (non-decreasing) regression.

    Returns a non-decreasing list that minimizes squared error to `values`.
    Adjacent blocks whose means violate the non-decreasing order are pooled to
    their weighted mean until the sequence is monotone.
    """
    blocks: List[List[float]] = []  # each block: [mean, weight]
    for v in values:
        blocks.append([float(v), 1.0])
        while len(blocks) > 1 and blocks[-2][0] > blocks[-1][0]:
            m1, w1 = blocks[-2]
            m2, w2 = blocks[-1]
            blocks.pop()
            blocks.pop()
            blocks.append([(m1 * w1 + m2 * w2) / (w1 + w2), w1 + w2])
    result: List[float] = []
    for mean, weight in blocks:
        result.extend([mean] * int(weight))
    return result


def fit_response(points: Sequence[Tuple[float, float]]) -> List[Tuple[float, float]]:
    """Fit the printer tone response.

    `points` are `(screen_coverage s, measured_darkness m)`. Sorts by `s`, runs
    `pava` on `m`, and returns `(s, m)` sorted and monotone non-decreasing in `m`.
    """
    pts = sorted(points, key=lambda t: t[0])
    s_vals = [p[0] for p in pts]
    m_iso = pava([p[1] for p in pts])
    return list(zip(s_vals, m_iso))


def _interp(points: Sequence[Tuple[float, float]], x: float) -> float:
    """Piecewise-linear interpolation of y at x over `(x, y)` points sorted by x.

    Clamps to the endpoint values outside the measured range (same pattern as
    tools/fit_dotgain.py).
    """
    if not points:
        return 0.0
    if x <= points[0][0]:
        return points[0][1]
    if x >= points[-1][0]:
        return points[-1][1]
    for (xa, ya), (xb, yb) in zip(points, points[1:]):
        if xa <= x <= xb:
            if xb == xa:
                return (ya + yb) / 2.0
            t = (x - xa) / (xb - xa)
            return ya + t * (yb - ya)
    return points[-1][1]


def make_inverse(sm: Sequence[Tuple[float, float]]) -> Callable[[float], float]:
    """Build the inverse of a monotone tone response.

    `sm` is `(s, m)` monotone non-decreasing in `m`. Returns `f(p) -> s` by
    monotone piecewise-linear interpolation of `s` against `m`, clamped to the
    first/last `s` outside the measured `m` range.
    """
    ms = sorted(((m, s) for (s, m) in sm), key=lambda t: t[0])

    def inv(p: float) -> float:
        return _interp(ms, p)

    return inv


def build_lut(inv: Callable[[float], float], n: int = 256) -> List[int]:
    """Build the 8-bit tone-compensation LUT from an inverse response.

    `lut[v] = round(255 * inv(v / 255))`, clamped to 0..255. The endpoints are
    forced: `lut[0] = 0` (pure white) and `lut[n-1] = 255` (pure black, which
    is always printable).
    """
    lut = [0] * n
    for v in range(n):
        s = inv(v / 255.0)
        val = int(round(255.0 * s))
        if val < 0:
            val = 0
        elif val > 255:
            val = 255
        lut[v] = val
    lut[0] = 0
    lut[n - 1] = 255
    return lut


def best_gamma(targets: Sequence[float], measured: Sequence[float],
               gamma_used: float, response: Sequence[Tuple[float, float]]
               ) -> Tuple[float, float]:
    """Grid-search the best replacement gamma (mirrors tools/fit_dotgain.py).

    For a candidate `g`, the predicted darkness at target `p` is the isotonic
    `response` interpolated at screen coverage `p**g`; `g` minimizes the squared
    error over `0.80..2.00` step `0.01`. Returns `(best_g, mae_10_90)` where
    `mae_10_90` is the mean `|measured - target|` over targets in `[0.10, 0.90]`
    (the current print's baseline error).
    """
    mid = [(p, m) for p, m in zip(targets, measured) if 0.10 <= p <= 0.90]
    mae_10_90 = (sum(abs(m - p) for p, m in mid) / len(mid)) if mid else 0.0
    best_g = gamma_used
    best_err = None
    g = 0.80
    while g <= 2.0001:
        err = 0.0
        for p in targets:
            pred = _interp(response, p ** g)
            err += (pred - p) ** 2
        if best_err is None or err < best_err:
            best_err = err
            best_g = g
        g += 0.01
    return (best_g, mae_10_90)


def isotonic_floor_mae(targets: Sequence[float], measured: Sequence[float],
                       gamma_used: float,
                       response: Sequence[Tuple[float, float]]) -> float:
    """Residual noise / spatial-bias floor for any monotone tone correction.

    Mean `|m_i - interp_response(s_i)|` over targets in `[0.10, 0.90]`, where
    `s_i = p_i ** gamma_used` and `response` is the isotonic fit. This is the
    best a monotone LUT (including the fitted one) can do on this scan: the
    non-monotone residual that no tone curve can remove.
    """
    err = 0.0
    n = 0
    for p, m in zip(targets, measured):
        if 0.10 <= p <= 0.90:
            pred = _interp(response, p ** gamma_used)
            err += abs(m - pred)
            n += 1
    return (err / n) if n else 0.0


# --- Layouts ----------------------------------------------------------------

def _layout_path(name):
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), name)


def load_v2_layout(path=None):
    """Read tools/ramp-sheet-v2.json (the single source of truth for sheet v2)."""
    if path is None:
        path = _layout_path("ramp-sheet-v2.json")
    with open(path) as f:
        j = json.load(f)
    return {
        "kind": "v2",
        "page_w_pt": j["page_w_pt"], "page_h_pt": j["page_h_pt"],
        "margin_x_pt": j["margin_x_pt"], "margin_top_pt": j["margin_top_pt"],
        "cols": j["cols"], "rows": j["rows"],
        "cell_w_pt": j["cell_w_pt"], "cell_h_pt": j["cell_h_pt"],
        "patch_inset_x_pt": j["patch_inset_x_pt"],
        "patch_w_pt": j["patch_w_pt"],
        "patch_offset_y_pt": j["patch_offset_y_pt"],
        "patch_h_pt": j["patch_h_pt"],
        "sample_inset_x_pt": j["sample_inset_x_pt"],
        "sample_inset_y_pt": j["sample_inset_y_pt"],
        "row_coverage_pct": j["row_coverage_pct"],
        "anchor_mode": "per_row",
    }


def legacy_layout():
    """Mirror the old 3x7 global-anchor ramp (tools/make-ramp-sheet.swift)."""
    page_w, page_h = 595.0, 842.0
    margin_x, margin_top = 28.0, 34.0
    cols, rows = 3, 7
    cell_w = (page_w - 2 * margin_x) / cols
    cell_h = 108.0
    label_h = 14.0
    patch_inset_x = 10.0
    patch_w = cell_w - 2 * patch_inset_x
    patch_h = 82.0
    row_coverage_pct = [[(r * cols + c) * 5 for c in range(cols)]
                        for r in range(rows)]
    return {
        "kind": "legacy",
        "page_w_pt": page_w, "page_h_pt": page_h,
        "margin_x_pt": margin_x, "margin_top_pt": margin_top,
        "cols": cols, "rows": rows,
        "cell_w_pt": cell_w, "cell_h_pt": cell_h,
        "patch_inset_x_pt": patch_inset_x, "patch_w_pt": patch_w,
        "patch_offset_y_pt": label_h, "patch_h_pt": patch_h,
        "sample_inset_x_pt": 30.0, "sample_inset_y_pt": 22.0,
        "row_coverage_pct": row_coverage_pct,
        "anchor_mode": "global",
    }


def load_layout(name):
    if name == "v2":
        return load_v2_layout()
    if name == "legacy":
        return legacy_layout()
    raise ValueError("unknown layout: %s" % name)


# --- Measurement ------------------------------------------------------------

def _patch_mean(img, sx, sy, layout, r, c):
    """Mean gray of the central sample area of patch (row r, col c)."""
    cellx = layout["margin_x_pt"] + c * layout["cell_w_pt"]
    celltop = layout["margin_top_pt"] + r * layout["cell_h_pt"]
    px = cellx + layout["patch_inset_x_pt"]
    py = celltop + layout["patch_offset_y_pt"]
    x0 = px + layout["sample_inset_x_pt"]
    x1 = px + layout["patch_w_pt"] - layout["sample_inset_x_pt"]
    y0 = py + layout["sample_inset_y_pt"]
    y1 = py + layout["patch_h_pt"] - layout["sample_inset_y_pt"]
    ix0 = int(round(x0 * sx)); ix1 = int(round(x1 * sx))
    iy0 = int(round(y0 * sy)); iy1 = int(round(y1 * sy))
    crop = img.crop((ix0, iy0, ix1, iy1))
    data = crop.tobytes()
    if not data:
        raise ValueError(
            "empty sample crop for patch (r=%d, c=%d): scan too small or blank"
            % (r, c))
    return sum(data) / len(data)


def measure_table(img, layout):
    """Measure a scanned ramp -> list of (target_coverage, measured_coverage).

    Targets/measured are fractions in [0,1]. Sheet v2 normalizes each row against
    its own 0%/100% anchors; the legacy sheet uses global anchors (patch 0 white,
    last patch black). Returns every patch (anchors and intermediates), row-major.
    """
    if img.mode != "L":
        img = img.convert("L")
    w, h = img.size
    sx = w / layout["page_w_pt"]
    sy = h / layout["page_h_pt"]
    rows = layout["row_coverage_pct"]
    means = [[_patch_mean(img, sx, sy, layout, r, c) for c in range(len(row))]
             for r, row in enumerate(rows)]
    results = []
    if layout["anchor_mode"] == "per_row":
        for r, row in enumerate(rows):
            rw = means[r][0]; rb = means[r][-1]; span = rw - rb
            if span <= 0:
                raise ValueError(
                    "row %d anchors collapsed (white=%.1f, black=%.1f): "
                    "degenerate/blank scan" % (r, rw, rb))
            for c, pct in enumerate(row):
                m = (rw - means[r][c]) / span
                results.append((pct / 100.0, max(0.0, min(1.0, m))))
    else:
        rw = means[0][0]; rb = means[-1][-1]; span = rw - rb
        if span <= 0:
            raise ValueError(
                "global anchors collapsed (white=%.1f, black=%.1f): "
                "degenerate/blank scan" % (rw, rb))
        for r, row in enumerate(rows):
            for c, pct in enumerate(row):
                m = (rw - means[r][c]) / span
                results.append((pct / 100.0, max(0.0, min(1.0, m))))
    return results


# --- Header writing ---------------------------------------------------------

_GPL_LINES = [
    "// This file is part of the brlaser printer driver.",
    "//",
    "// Copyright 2026 brlaser contributors",
    "//",
    "// brlaser is free software: you can redistribute it and/or modify",
    "// it under the terms of the GNU General Public License as published by",
    "// the Free Software Foundation, either version 2 of the License, or",
    "// (at your option) any later version.",
    "//",
    "// brlaser is distributed in the hope that it will be useful,",
    "// but WITHOUT ANY WARRANTY; without even the implied warranty of",
    "// MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the",
    "// GNU General Public License for more details.",
    "//",
    "// You should have received a copy of the GNU General Public License",
    "// along with brlaser.  If not, see <http://www.gnu.org/licenses/>.",
]


def write_lut_header(lut, *, scan, job, transform, scan_date):
    """Return the committed C++ LUT header text (deterministic bytes)."""
    if len(lut) != 256:
        raise ValueError("LUT must have 256 entries, got %d" % len(lut))
    L = list(_GPL_LINES)
    L.append("// Generated by tools/fit_lut.py; do not edit.")
    L.append("//")
    L.append("// SmoothGradients dot-gain tone-compensation LUT (256 entries, 8-bit).")
    L.append("// Maps input gray v (0=white..255=black) to the screen coverage used by")
    L.append("// the 45-degree clustered-dot screen, inverting the measured dot gain.")
    L.append("// Scope: this printer/paper/toner, 600 dpi raster, SmoothGradients")
    L.append("// 12x12 clustered-dot screen. Re-fit with tools/fit_lut.py if the")
    L.append("// printer, paper, toner, or screen changes.")
    L.append("//")
    L.append("// Source scan : %s" % scan)
    L.append("// CUPS job    : %s" % job)
    L.append("// Transform   : %s" % transform)
    L.append("// Scan date   : %s" % scan_date)
    L.append("")
    L.append("#ifndef LUTS_SMOOTH_H")
    L.append("#define LUTS_SMOOTH_H")
    L.append("")
    L.append("#include <stdint.h>")
    L.append("")
    L.append("static const uint8_t kSmoothToneLut[256] = {")
    for i in range(0, 256, 12):
        chunk = lut[i:i + 12]
        row = ", ".join("%3d" % v for v in chunk)
        comma = "," if i + 12 < 256 else ""
        L.append("  " + row + comma)
    L.append("};")
    L.append("")
    L.append("#endif  // LUTS_SMOOTH_H")
    L.append("")
    return "\n".join(L)


def load_lut_from_header(path):
    """Parse kSmoothToneLut[256] from a generated header -> list of 256 ints."""
    with open(path) as f:
        text = f.read()
    m = re.search(r"kSmoothToneLut\[256\]\s*=\s*\{(.*?)\}", text, re.S)
    if not m:
        raise ValueError("kSmoothToneLut[256] not found in %s" % path)
    vals = [int(x) for x in re.findall(r"\d+", m.group(1))]
    if len(vals) != 256:
        raise ValueError("expected 256 LUT values in %s, got %d" % (path, len(vals)))
    return vals


# --- Gate -------------------------------------------------------------------

def gate_check(table, row_size=None):
    """Apply the Task 5 gate to a measured (target, measured) table.

    Thresholds (spec Step 4): MAE(10-90) <= 5.5 pts; |err@80%| <= 8 pts;
    |err@10%| <= 4 pts; no within-row measured drop > 6 pts within [0.10, 0.90].

    The kink rule tests TONE monotonicity. When row_size is given (v2 per-row
    anchored sheets), kinks are computed WITHIN each row, and cross-row density
    jumps are reported separately as informational "spatial" — they are a
    printer spatial non-uniformity outside the 1D LUT's scope (see
    measurements/lut.md), so they do not fail the gate. When row_size is None
    (legacy global-anchor sheet), kinks use the sorted table as before and
    "spatial" is empty. Returns (passed, details).
    """
    pts = sorted((t, m) for (t, m) in table if 0.10 <= t <= 0.90)
    if not pts:
        return False, {"mae": 999.0, "err80": 999.0, "err10": 999.0,
                       "kinks": [], "spatial": []}
    mae = sum(abs(m - t) for t, m in pts) / len(pts) * 100.0

    def err_at(target):
        best = min(table, key=lambda tm: abs(tm[0] - target))
        return abs(best[1] - target) * 100.0

    err80 = err_at(0.80)
    err10 = err_at(0.10)

    kinks, spatial = [], []
    if row_size:
        rows = [table[i:i + row_size] for i in range(0, len(table), row_size)]
        for row in rows:
            rin = sorted((t, m) for (t, m) in row if 0.10 <= t <= 0.90)
            for (t0, m0), (t1, m1) in zip(rin, rin[1:]):
                if m0 - m1 > 0.06:
                    kinks.append((t0, t1))
        for ra, rb in zip(rows, rows[1:]):
            ain = [(t, m) for (t, m) in ra if 0.10 <= t <= 0.90]
            b_in = [(t, m) for (t, m) in rb if 0.10 <= t <= 0.90]
            if ain and b_in:
                last = max(ain)    # highest-target in-range patch of row ra
                first = min(b_in)  # lowest-target in-range patch of row rb
                if last[1] - first[1] > 0.06:
                    spatial.append((last[0], first[0]))
    else:
        kinks = [(t0, t1) for (t0, m0), (t1, m1) in zip(pts, pts[1:])
                 if m0 - m1 > 0.06]

    passed = mae <= 5.5 and err80 <= 8.0 and err10 <= 4.0 and not kinks
    return passed, {"mae": mae, "err80": err80, "err10": err10,
                    "kinks": kinks, "spatial": spatial}


def _region_errors(table):
    """Mean absolute error (points) per coverage region."""
    def region(lo, hi):
        sel = [(t, m) for (t, m) in table if lo <= t <= hi]
        if not sel:
            return 0.0
        return sum(abs(m - t) for t, m in sel) / len(sel) * 100.0
    return [
        ("highlights(5-20%)", region(0.05, 0.20)),
        ("midtones(40-70%)", region(0.40, 0.70)),
        ("shadows(80-90%)", region(0.80, 0.90)),
        ("all(10-90%)", region(0.10, 0.90)),
    ]


# --- CLI --------------------------------------------------------------------

def main(argv=None):
    p = argparse.ArgumentParser(
        description="Fit a SmoothGradients dot-gain LUT from a ramp scan.")
    p.add_argument("scan", help="scanned ramp PNG")
    p.add_argument("--layout", choices=["legacy", "v2"], required=True,
                   help="ramp sheet layout")
    p.add_argument("--gamma", type=float, default=None,
                   help="gamma the scan was printed with (gamma prints)")
    p.add_argument("--transform-lut", default=None,
                   help="path to a LUT header the scan was printed with")
    p.add_argument("--emit-header", default=None,
                   help="write the fitted LUT header to this path")
    p.add_argument("--gate", action="store_true",
                   help="apply the Task 5 gate thresholds and print PASS/FAIL")
    p.add_argument("--job", default="unknown", help="CUPS job id (provenance)")
    p.add_argument("--scan-date", default=None,
                   help="scan date for provenance (default: scan file mtime date)")
    args = p.parse_args(argv)

    rc = 0
    if args.emit_header and args.scan_date is None:
        p.error("--emit-header requires --scan-date (explicit, reproducible "
                "provenance; file mtime is not stable across copies)")

    from PIL import Image  # lazy: the fit core does not need PIL

    layout = load_layout(args.layout)
    img = Image.open(args.scan)
    table = measure_table(img, layout)
    targets = [t for (t, m) in table]
    measured = [m for (t, m) in table]

    print("layout=%s  patches=%d" % (layout["kind"], len(table)))
    print("target  measured   (coverage %)")
    for t, m in table:
        print("%5.1f%%  %6.1f%%" % (t * 100, m * 100))
    print("region errors (mean |measured-target|, points):")
    for name, val in _region_errors(table):
        print("  %-18s %.2f" % (name, val))

    if args.gate:
        row_size = layout["cols"] if layout.get("anchor_mode") == "per_row" else None
        passed, det = gate_check(table, row_size)
        print("GATE: MAE(10-90)=%.2f (<=5.5)  err@80%%=%.2f (<=8)  "
              "err@10%%=%.2f (<=4)  within-row kinks=%d" %
              (det["mae"], det["err80"], det["err10"], len(det["kinks"])))
        if det["spatial"]:
            print("GATE: spatial (informational; cross-row density variance, "
                  "not gated): %d jump(s)" % len(det["spatial"]))
        print("GATE: %s" % ("PASS" if passed else "FAIL"))
        if not passed:
            rc = 1

    if args.emit_header:
        if (args.gamma is None) == (args.transform_lut is None):
            p.error("--emit-header needs exactly one of --gamma / --transform-lut")

        if args.gamma is not None:
            transform_desc = "gamma %.2f" % args.gamma
            pts = [(t ** args.gamma, m) for (t, m) in table]
            gamma_used = args.gamma
        else:
            prior = load_lut_from_header(args.transform_lut)
            transform_desc = "LUT %s" % os.path.basename(args.transform_lut)
            pts = [(prior[int(round(t * 255))] / 255.0, m) for (t, m) in table]
            gamma_used = None

        response = fit_response(pts)
        inv = make_inverse(response)
        lut = build_lut(inv, 256)

        if gamma_used is not None:
            bg, bmae = best_gamma(targets, measured, gamma_used, response)
            floor = isotonic_floor_mae(targets, measured, gamma_used, response)
            print("fit diagnostics:")
            print("  best_gamma=%.2f  best_gamma_mae(10-90)=%.2f points"
                  % (bg, bmae * 100))
            print("  isotonic_floor_mae(10-90)=%.2f points  "
                  "(monotone-correction residual on this scan)" % (floor * 100))
            dev_hl, dev_sh = [], []
            for i in range(1, 100):
                pv = i / 100.0
                dev = abs(inv(pv) - pv ** gamma_used) * 100.0
                if 0.05 <= pv <= 0.20:
                    dev_hl.append(dev)
                if 0.75 <= pv <= 0.95:
                    dev_sh.append(dev)
            print("  LUT-vs-gamma dev (pts): highlights(5-20%%) mean=%.2f max=%.2f"
                  % ((sum(dev_hl) / len(dev_hl)) if dev_hl else 0.0,
                     (max(dev_hl) if dev_hl else 0.0)))
            print("  LUT-vs-gamma dev (pts): shadows(75-95%%) mean=%.2f max=%.2f"
                  % ((sum(dev_sh) / len(dev_sh)) if dev_sh else 0.0,
                     (max(dev_sh) if dev_sh else 0.0)))
        else:
            print("fit diagnostics: (gamma diagnostics skipped for LUT transform)")

        if response:
            m_max = response[-1][1]
            sat = [t for (t, m) in table if t > 0.0 and t > m_max]
            if sat:
                print("  saturation: targets above measured max coverage %.1f%% "
                      "clamped: %s" % (m_max * 100,
                      ", ".join("%.0f%%" % (t * 100) for t in sat)))

        scan_date = args.scan_date  # required with --emit-header (checked above)
        header = write_lut_header(lut, scan=args.scan, job=args.job,
                                  transform=transform_desc, scan_date=scan_date)
        outdir = os.path.dirname(os.path.abspath(args.emit_header))
        if outdir:
            os.makedirs(outdir, exist_ok=True)
        with open(args.emit_header, "w") as f:
            f.write(header)
        print("wrote %s" % args.emit_header)

    return rc


if __name__ == "__main__":
    sys.exit(main())
