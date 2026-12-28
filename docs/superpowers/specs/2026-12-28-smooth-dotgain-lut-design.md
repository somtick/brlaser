# SmoothGradients dot-gain LUT — design

Date: 2026-12-28
Status: approved in conversation 2026-12-28 (user: "go"; Q3 = gate LUT to 600 dpi, gamma fallback at other resolutions)

## Why

- Round 2 calibration of the SmoothGradients preset
  (`measurements/presets.md`, commit 76f36a6) hit the ceiling of what a single
  gamma can do: `kSmoothGamma = 1.40` gives `mean_abs_error_10_90 = 7.53`
  points, and the fit is flat over 1.3–1.5 because the residual is dominated
  by two things no gamma can invert:
  - **Shadow compression**: 80% target prints at 95.6% (+15.6 pts), 85% at
    97.3% (+12.3 pts).
  - **Highlight washout**: 10% target prints at 1.9% (−8.1 pts), 15% at 3.5%
    (−11.5 pts).
- The current measurement is itself biased: `tools/fit_dotgain.py`
  normalizes darkness against patch 0 (0%, **top-left**) and patch 20 (100%,
  **bottom-right**), while the printer/scan has ~8–10 pts of left-vs-right
  density variation. The measured curve is visibly non-monotonic as a result
  (75% reads 81.4%, lighter than 70%'s 82.0%; 30% lighter than 25%).
- `README.md` (Limitations) names "a calibrated LUT is a possible follow-up".
- The partner chose approach A (1D tone LUT, SmoothGradients first) on
  2026-12-28 after reviewing the trade-offs.

## Goal

Replace the single gamma in SmoothGradients mode with a measured 1D
piecewise-linear tone-compensation LUT: for requested coverage `p`, the screen
receives `s = LUT(p)` such that the printed density measures ≈ `p`.

- Fix shadow compression and highlight washout (the two worst regions).
- Validation gate on a fresh ramp print: `MAE(10–90) ≤ 5.5` pts (from 7.53),
  80% patch error ≤ 8 pts (from +15.6), 10% patch error ≤ 4 pts (from −8.1).
- Keep the sheet/fit/header pattern general so per-mode LUTs (approach B:
  Image/Diagram/Graphics) can reuse it later.

Expected visible result: gradients keep tonal steps down to ~90–95% instead of
crushing to solid; faint 5–15% content (watermarks, light backgrounds) becomes
visible instead of printing white; gradient banding becomes more even. Text
modes unaffected.

## Non-goals

- **2D / spatial (left–right) correction.** Deferred. The 8–10 pt variation
  may be partly the scanner, not the printer; a position map fitted to a
  scanner artifact would make real prints worse. A cheap printer-vs-scanner
  test is an optional side experiment (Step 4), not a gate.
- LUTs for other halftone modes (approach B). Follow-up once A proves the
  pipeline.
- No changes to TextSharp/HighContrast/Graphics/Image/Diagram behavior, PPD
  options, PJL, or the job/line/block encoders.
- No runtime auto-calibration; the LUT is a committed, measured artifact.
- No color, duplex, status reporting, or scanning changes.

## Constraints

- macOS 27.4 arm64; C++11 (`CMAKE_CXX_STANDARD 11`); cmake; tests via ctest.
- Generated-header pattern already exists: `tools/gen_screens.cc` produces
  committed `src/screens/*.h` (EXCLUDE_FROM_ALL tool). The LUT header follows
  the same committed-artifact pattern.
- Fit tooling is Python + PIL (`tools/fit_dotgain.py` precedent); sheet
  generation is Swift + CoreGraphics (`tools/make-ramp-sheet.swift` precedent).
- Printer must be powered on/awake for bench rounds; it was unreachable from
  this Mac as of 2026-12-26. Scans are operator-assisted:
  `./build/scan-page <out> 600` (ImageCaptureCore, `tools/scan-page.m`).
- Install needs the user's sudo password (`sudo tools/install-macos.sh`).
- GPL-2.0-or-later; no Brother code copied.
- The LUT is valid for this printer/paper/toner, 600 dpi raster, and the 45°
  clustered-dot screen at 12×12 — document that in the header and README.

## Approaches considered

1. **A — 1D tone LUT, SmoothGradients first (chosen).** One bench round; fixes
   the two worst regions; the anchored sheet + isotonic fit + generated header
   carry directly to B. Trades off: left–right unevenness remains; only one
   mode benefits.
2. **B — per-mode 1D LUTs (all screened modes).** More complete (blue noise,
   Atkinson, clustered, and the 1200 dpi Diagram screen each have their own
   dot-gain signature), but 5–6 print/scan/fit rounds. Follow-up.
3. **C — 2D tone × position LUT.** Also kills the left–right variation, but
   cannot distinguish printer from scanner artifacts yet; high overfit risk.
   Deferred behind the Step 4 side test.

## Design

### Step 0 — preview diagnostic on existing data (no printer needed)

`measurements/scans/ramp-g14.png` (round-2 scan, printed at gamma 1.40) is
still on disk. Before any bench time, implement the isotonic fit (Step 2) and
run it on `ramp-g14.png` with `gamma_used = 1.40`.

The preview is a **diagnostic report + partner go/no-go checkpoint**, not an
automated MAE threshold. (A naive "predicted MAE" is degenerate: the fitted
inverse composed with the measured response is ~0 error in-sample, so it would
never stop; raw `|m − p|` is ~7.5 by construction, so it would always stop.
Neither measures the LUT's potential.) Step 0 reports instead:

- The isotonic-fitted inverse vs. the best single-gamma curve, as a deviation
  curve across coverage (where and by how much the LUT would differ from gamma).
- A **leave-one-out cross-validated predicted print MAE** on `ramp-g14` — the
  only non-degenerate estimate of fresh-print error obtainable from the
  existing data.
- The shadow (75–95%) and highlight (5–20%) structure the inverse captures
  that a gamma cannot.

Caveat to report: `ramp-g14` was printed on the old sheet (5% steps, biased
top-left/bottom-right anchors), so the preview inherits the ~8–10 pt
left–right bias and the visible non-monotonicity; it is indicative, not
final. The real gate is the Step 4 fresh print.

**Checkpoint**: the partner decides go/no-go from this report. If the inverse
is essentially gamma-shaped (deviation < ~2 pts everywhere) — i.e. gamma is
near-optimal and a LUT adds little — stop and reconsider before spending bench
time. If it shows real shadow/highlight structure (as the round-2 numbers
suggest: +15.6 / −8.1), proceed.

### Step 1 — anchored ramp sheet v2

New generator `tools/make-ramp-sheet2.swift` (new file; the old one stays for
reproducing earlier rounds). Requirements, layout details left to the builder:

- Finer steps: 2.5% (41 patches) or 2% (51 patches) coverage 0–100%.
- **Per-row anchors**: every row carries its own 0% and 100% anchor patches
  (e.g. anchors as the first/last patch of each row, or repeated every few
  patches), so normalization is local to the row — this kills the
  top-left/bottom-right anchor bias.
- Patches ≥ 40 pt in each dimension (≥ ~330 px per side at 600 dpi, enough
  for center sampling); center-sampled measurement (existing inset pattern).
- ≤ 2 A4 pages; 6 pt labels as today.
- The fit tool must know the layout: share the constants (a small header or a
  documented JSON/const block the Python tool mirrors).

### Step 2 — fit tool + generated header

New `tools/fit_lut.py` (new file; `fit_dotgain.py` stays for history):

- Input: scan PNG, sheet layout, and **the tone transform the driver applied
  when printing the scan** — either a `gamma_used` value (read from
  `src/tuning.h` as today, or passed explicitly for older gamma scans) or a
  prior LUT header (for re-fitting a scan made with an LUT installed). The
  transform recovers the screen coverage `s_i` behind each measured darkness
  `m_i`. The Step 4 gate does **not** need this (it measures `|measured −
  target|` directly); only re-fits do.
- Per-row normalization: `coverage = (row_white − patch) / (row_white − row_black)`
  using that row's anchors.
- Build the measured response: points `(s_i, m_i)` with screen coverage
  `s_i = p_i^gamma_used`; enforce monotonicity of `m` with isotonic regression
  (PAVA) before inverting.
- Invert: monotone piecewise-linear `response⁻¹` over target grid `p ∈ [0,1]`
  (0.01 steps); clamp unreachable targets (response saturated below the
  maximum printable coverage) to the saturation point and report them as
  warnings — those are physically unrecoverable zones.
- Output:
  - `src/luts/smooth.h` — committed generated header, 256 × `uint8` direct LUT
    (`kSmoothToneLut[v] = round(255 · response⁻¹(v/255))`), with a comment
    block recording the generator, scan, job id, the transform used, and the
    scan date (deterministic bytes: stamp the scan date, not the fit time).
    (Direct 256-entry array chosen over control points for O(1) use and
    consistency with the screens pattern; builder may keep a control-point
    copy in the same header for readability.)
  - A report on stdout: per-region errors (highlights 5–15%, midtones 40–70%,
    shadows 80–90%) and saturation warnings. (An in-sample "predicted MAE" is
    ~0 by construction and is reported only as a sanity check, never as a
    gate.)
- Deterministic: same scan + same transform → identical header bytes.

### Step 3 — filter integration

- **Scope-gate the LUT to 600 dpi** (its validated range). The PPD's
  SmoothGradients choice (`brlaser.drv.in:108`) does not pin `HWResolution`,
  so SmoothGradients + HQ1200 is reachable; the 600-fitted LUT must not be
  silently applied to 1200 dpi data (the 12×12 tile is half the physical
  pitch there — different lpi, different dot gain). At any resolution other
  than 600, smooth mode falls back to `kSmoothGamma` (1.40), preserving the
  fork's current behavior at HQ1200 (no regression).
  - This is localized: `options_from_header` (`src/main.cc:136`) already
    receives the full `cups_page_header2_t`, and `header.HWResolution[0]` is
    already read at `src/main.cc:111`. Add a `bool` (e.g. `smooth_lut`) to
    `halftone_options`, set it in `options_from_header` from
    `header.HWResolution[0] == 600`, and branch in the `row_converter`
    constructor. ~5 lines across `main.cc`, `halftone.h`, `halftone.cc`.
- `src/halftone.cc`, `row_converter` constructor: for
  `halftone_mode::smooth_gradients` **with the LUT enabled**, build `lut_`
  from `kSmoothToneLut` (copy/resample) instead of the gamma formula; all
  other modes and non-600 dpi smooth keep the gamma formula unchanged.
  `convert_cluster` untouched.
- `tuning::kSmoothGamma` stays in `src/tuning.h` as provenance (the gamma the
  LUT was fitted against) and as the runtime fallback at non-600 dpi. No
  runtime escape hatch beyond the resolution gate — if the Step 4 gate fails,
  revert the commit.

### Step 4 — bench validation (printer required, operator-assisted)

Bootstrap (resolved after builder check — this is **one** bench round, as
approach A intended): the LUT that is gated and committed is **LUT v0, fit in
Step 0 from the existing `ramp-g14` scan**. The Step 4 print is made *with
LUT v0 installed*, and the gate measures that real print directly. (An
in-sample "predicted MAE" from the fit report is ~0 by construction and is
never used as a gate.)

1. Build with LUT v0 integrated, `ctest` green, `sudo tools/install-macos.sh`.
2. Generate sheet v2, print via `lp -d DCP1610W_brlaser -o
   brlaserQuality=SmoothGradients` (600 dpi), scan →
   `measurements/scans/lut-ramp-v1.png`.
3. **Gate = direct measurement of this LUT-corrected print**: normalize each
   patch against its own row's anchors, compare measured coverage to target.
   - MAE(10–90) ≤ 5.5 pts; 80% patch error ≤ 8 pts; 10% patch error ≤ 4 pts;
     no non-monotonic kinks beyond measurement noise.
4. Record the round in `measurements/lut.md` (job ids, tables, decision) in
   the same format as `presets.md`.
5. Gate passes → commit **the same LUT v0 header that produced this print**,
   plus README/measurements. Gate fails → record findings, `git revert` the
   LUT integration, keep the sheet/fit tooling, report to the partner.
6. Optional, explicitly-labeled follow-up (not part of the gate): re-fit from
   the clean `lut-ramp-v1.png` scan (transform = LUT v0) → LUT v1, using the
   unbiased fine-step data. Committing v1 needs the partner's explicit OK and
   ideally a confirmation print, since v1 would otherwise be unvalidated on
   paper.
7. Optional side experiment (only if the printer is conveniently awake):
   print the same sheet once through the Brother queue and/or scan the fork
   sheet twice, to estimate the printer-vs-scanner split of the 8–10 pt
   left–right variation — feeds the future C decision. Not a gate.

### Docs

- `README.md`: SmoothGradients bullet (LUT instead of gamma 1.40, expected
  improvement, 600 dpi scope), Calibration section (new tool + sheet),
  Limitations (shadow/highlight improved; left–right spatial variation still
  present; LUT scope).
- `measurements/lut.md`: round log.

## My calls (partner, check these)

Resolved after the builder check:

- **Gate/bootstrap (builder Q1)**: the gate is on a real LUT-corrected print
  (Step 4), measured directly as `|measured − target|` — never the fit
  report's in-sample "predicted MAE" (~0 by construction). One bench round:
  LUT v0 is fit in Step 0 from the existing `ramp-g14` scan, installed, and
  the Step 4 print is gated and committed as-is. Re-fitting from the clean
  sheet-v2 scan is a labeled, partner-gated follow-up, not the committed path.
- **Step 0 metric (builder Q2)**: replaced the degenerate "predicted MAE ≥
  6.5 → stop" with a diagnostic report (inverse-vs-gamma deviation, LOO-CV
  predicted MAE, shadow/highlight structure) and an explicit partner go/no-go
  checkpoint.
- **HQ1200 scope (builder Q3)**: gate the LUT to 600 dpi; fall back to
  `kSmoothGamma` at other resolutions (no regression at HQ1200). Localized
  (~5 lines); `options_from_header` already has `header.HWResolution[0]`.
  *This is the one item I want the partner to confirm* (alternative: pin
  SmoothGradients to 600 dpi in the PPD, which removes the combination).
- Runtime: the generated LUT replaces gamma for smooth mode at 600 dpi; no
  escape hatch beyond the resolution gate (revert via git if the gate fails).
- New files throughout (`make-ramp-sheet2.swift`, `fit_lut.py`,
  `src/luts/smooth.h`); existing tools untouched for reproducibility.
- The Python fit tool writes the C++ header directly (Python is already the
  fit dependency; no new C++ generator tool).
- Gate numbers above (MAE ≤ 5.5, 80% ≤ 8, 10% ≤ 4) are proposals; the
  partner can adjust.

## What's left to the builder

- Exact sheet v2 layout satisfying the Step 1 requirements (grid, anchor
  placement, page split) and how the Python tool consumes the layout.
- Isotonic details: PAVA on ≤ 51 points, handling flat saturated regions and
  the clamp/report policy at the unreachable zone.
- Rewriting the existing `"smooth gradients gamma lightens midtones"` test in
  `test/test_halftone.cc` (smooth mode no longer uses gamma at 600 dpi) and
  the `options.gamma` field's fate for smooth mode.
- Whether to include an optional preview plot (skip if it adds noise).
- Test tolerances for the halftone LUT assertions.
