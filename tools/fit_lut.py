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
"""Isotonic dot-gain fit core for the SmoothGradients LUT.

Pure-Python algorithms (no numpy): pool-adjacent-violators isotonic regression,
monotone piecewise-linear inversion, and a 256-entry LUT builder. The CLI
(scan reading, normalization, header writing, diagnostics) is added in Task 3.
"""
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
