# SmoothGradients dot-gain LUT calibration — DCP-1610W

LUT v0 (`src/luts/smooth.h`) replaces the single `kSmoothGamma` tone curve in
SmoothGradients mode with a measured 1D piecewise-linear dot-gain inverse,
gated to 600 dpi (other resolutions fall back to gamma). This file records the
bench validation (plan Task 5 / spec Step 4).

## Setup

- Queue `DCP1610W_brlaser`; filter = branch `smooth-dotgain-lut` Task 4 build
  (LUT integration), installed with `sudo tools/install-macos.sh`.
- LUT v0 fit from `measurements/scans/ramp-g14.png` (legacy sheet, gamma 1.40,
  job `DCP1610W_brlaser-930`) via
  `tools/fit_lut.py --layout legacy --gamma 1.40 --emit-header src/luts/smooth.h`.
- Validation sheet: `build/ramp-sheet-v2.pdf` (`tools/make-ramp-sheet2.swift`,
  layout `tools/ramp-sheet-v2.json`): 7 rows × 9 cols, per-row 0%/100% anchors,
  coverage 2%..98% in 2% steps (49 intermediate patches).
- Print: `lp -d DCP1610W_brlaser -o brlaserQuality=SmoothGradients
  -t lut-ramp-v1 build/ramp-sheet-v2.pdf` (job id not retained in CUPS completed
  history at record time). Scan 2026-12-28:
  `./build/scan-page measurements/scans/lut-ramp-v1.png 600` (4960×7013).
- Gate: `python3 tools/fit_lut.py measurements/scans/lut-ramp-v1.png
  --layout v2 --gate`.

## Measured response (LUT v0 print)

Per-row normalized coverage (target% → measured%):

| Row | Patches (target→measured) |
|---|---|
| 0 | 2→1.1 4→5.2 6→7.4 8→12.9 10→11.1 12→14.8 14→16.5 |
| 1 | 16→10.8 18→15.7 20→25.2 22→31.5 24→31.9 26→33.7 28→33.4 |
| 2 | 30→25.6 32→28.9 34→33.0 36→40.2 38→41.5 40→50.6 42→52.1 |
| 3 | 44→43.5 46→48.0 48→50.6 50→56.5 52→55.6 54→57.9 56→60.4 |
| 4 | 58→52.4 60→57.5 62→67.4 64→72.2 66→74.5 68→76.5 70→77.5 |
| 5 | 72→69.5 74→73.3 76→76.3 78→81.4 80→82.4 82→91.1 84→91.8 |
| 6 | 86→84.7 88→88.8 90→91.1 92→94.3 94→94.5 96→97.8 98→98.9 |

Region errors (mean |measured−target|, points): highlights(5–20%) 3.18,
midtones(40–70%) 5.66, shadows(80–90%) 3.76, all(10–90%) 4.53.

## Gate result

| Criterion | Threshold | Result | |
|---|---|---|---|
| MAE(10–90) | ≤ 5.5 pts | 4.53 | PASS |
| err @80% | ≤ 8 pts | 2.44 | PASS |
| err @10% | ≤ 4 pts | 1.10 | PASS |
| kinks (>6-pt adjacent drop in [0.10,0.90]) | 0 | 5 | FAIL |

Overall: FAIL on the kink rule; all three tone criteria PASS.

### Kink analysis

All 5 kinks are cross-row boundaries (drops 7.0–8.7 pts): 28→30, 42→44, 56→58,
70→72, 84→86. (The 6th boundary 14→16 is 5.7 pts, under threshold.) Within-row
ramps are monotonic: the worst within-row drop is 1.8 pts (row 0), far under the
6-pt threshold. The kinks are the printer's **vertical density non-uniformity** —
each row prints at a slightly different toner density, and per-row normalization
aligns each row's 0%/100% anchors but not its whole curve against the next row.
This is a spatial artifact (approach C territory), not a tone-correction error;
a 1D LUT cannot fix it and the spec explicitly defers 2D/spatial correction.

### Tone correction (the LUT's purpose)

Versus the gamma-1.40 baseline (`measurements/presets.md` round 2):

- shadow error @80%: **+15.6 → +2.44** pts (crush gone)
- highlight error @10%: **−8.1 → +1.10** pts (washout gone)
- shadows region (80–90%): ~11 → 3.76 pts
- MAE(10–90): **7.53 → 4.53** pts

## Decision

The gate fails on the kink rule, but all 5 kinks are cross-row spatial artifacts
(vertical density non-uniformity) outside the 1D LUT's scope and explicitly
deferred (spec non-goals → approach C). All three in-scope tone criteria PASS
with margin and the within-row ramps are monotonic. The partner ruled to land
the LUT as a tone-correction success (2026-12-28), documenting the row-boundary
kinks as a known spatial limitation.

Landed: `src/luts/smooth.h` (LUT v0), filter integration (600-dpi gate + gamma
fallback), this record, README updates.

## Follow-ups

- **Approach C (2D / position dot-gain correction):** start with the cheap
  printer-vs-scanner test to determine whether the left–right (~8–10 pts) and
  vertical (row-boundary) density non-uniformity is printer- or scanner-side,
  before fitting any 2D map.
- **Gate refinement:** make `fit_lut.py --gate` distinguish within-row (tone)
  kinks from cross-row (spatial) jumps so a future gate does not conflate them.
- **Scope:** this printer/paper/toner, 600 dpi, SmoothGradients 12×12
  clustered-dot screen. Re-fit with `tools/fit_lut.py` if any of those change.

## LUT v1 re-fit + confirmation print (2026-12-28)

Follow-up after v0 landed (final-review Minor 1: plateau steps can band smooth
gradients). Re-fit from the clean v2 scan and validate with a confirmation print.

**Re-fit.** `tools/fit_lut.py measurements/scans/lut-ramp-v1.png --layout v2
--transform-lut <v0>` — recovers screen coverage through LUT v0 and fits the
isotonic inverse from the unbiased, per-row-anchored 2%-step data (v0 was fit
from the biased legacy 5%-step ramp-g14 scan).

**Plateau smoothing (offline array comparison).** v0's five mid-range plateau
steps collapse in v1:

| adjacent step | v0 | v1 |
|---|---|---|
| v47→48 (~19%) | +11 | +0 |
| v98→99 (~39%) | +14 | +0 |
| v156→157 (~62%) | +15 | +1 |
| v208→209 (~82%) | +16 | +1 |
| v244→246 (~96%) | +11/+20 | +2 |
| max step | 20 | 10 |

Both monotone with pure endpoints. v1 differs from v0 by mean |6.33| (max 27 at
v248) and carries a cluster of moderate +7..+10 steps at v249-255 (~98-100%
coverage — near-solid, banding not visible there).

**Confirmation print.** Printed the v2 sheet through `DCP1610W_brlaser` with v1
installed (`-t lut-v1-confirm`), scanned `lut-v1-confirm.png` (600 dpi, same day
as the v0 round). Gate:

| metric | v0 | v1 | threshold |
|---|---|---|---|
| MAE(10-90) | 4.53 | 2.68 | <=5.5 |
| err@80% | 2.44 | 0.53 | <=8 |
| err@10% | 1.10 | 0.24 | <=4 |
| kinks | 5 | 3 | 0 (spatial, out of scope) |

Regions: highlights 3.18->1.43, midtones 5.66->2.67, shadows 3.76->2.61. The
gate line still reads FAIL on kinks — the same cross-row spatial artifact ruled
out of scope for v0 (Minor 3) — but v1 improved every tone metric substantially
on a same-day print.

**Decision.** Adopted v1 (partner Option 1: confirmation print, adopt if the
MAE-decided gate is clean). v1 is smoother on plateaus and far more accurate on
tone; the kink FAIL is the known out-of-scope spatial item. `src/luts/smooth.h`
is now LUT v1.

**Provenance.** The committed header's "Transform: LUT smooth.h" refers to LUT
v0 (the smooth.h before this commit; v0 is in git at ccd82fc), and "Source scan:
lut-ramp-v1.png" is the v0 print this re-fit inverted. Validation print job:
`lut-v1-confirm` (2026-12-28).
