# brlaser DCP-1610W fork — development roadmap

Recorded 2026-12-28, after landing the SmoothGradients dot-gain LUT. These are
candidate next steps grouped by direction — a menu, not a commitment.

**Current state:** SmoothGradients uses a calibrated 600-dpi dot-gain LUT
(`src/luts/smooth.h`, **LUT v1** — re-fit from the clean v2 scan; bench MAE
2.68 vs v0's 4.53), committed to `master`; the printer is live with it. The
`fork` remote last saw the pre-v1 state — re-push to sync. TextSharp, Graphics,
Image, Diagram and HighContrast are unchanged. Bench record:
`measurements/lut.md`.

## 1. Polish the landed LUT (quick, low-risk)

### 1a. LUT v1 re-fit — ✓ DONE 2026-12-28
Adopted: re-fit from the clean v2 scan smoothed the plateau steps (max adjacent
step 20→10, the five flagged mid-range plateaus → +0..+2) and a same-day
confirmation print cut MAE(10–90) 4.53→2.68, err@80% 2.44→0.53, err@10%
1.10→0.24. Committed as `src/luts/smooth.h` (e78ab2b); see `measurements/lut.md`.
- Re-fit from the clean `measurements/scans/lut-ramp-v1.png` (v2 sheet: per-row
  anchors, 2% steps, unbiased) using **LUT v0 as the transform**, instead of the
  legacy `ramp-g14` scan (5% steps, biased global top-left/bottom-right anchors).
- Goal: smooth the plateau steps LUT v0 carries — PAVA pooling of the legacy
  scan's non-monotonicities — which can faintly band gradients at ~19/39/62/82/96%
  coverage; and use finer, unbiased data for the inverse.
- Reference: design Step 4.6 / plan Task 5 Step 7.
- Offline command (no printer needed for the fit itself):
  `python3 tools/fit_lut.py measurements/scans/lut-ramp-v1.png --layout v2 --transform-lut src/luts/smooth.h --emit-header <candidate>`
- Open decisions:
  (a) re-fit only, **or** also change `make_inverse` to interpolate `s` linearly
  across a plateau's `m`-range instead of stepping (review Minor 1) — the re-fit
  alone may still leave steps if the v2 data has non-monotonicity;
  (b) validate with a fresh confirmation print (v1 is otherwise "unvalidated on
  paper" per the plan) or trust the offline re-fit + gate on the existing scan;
  (c) adoption criteria / when to overwrite `src/luts/smooth.h`.

### 1b. Deferred review minors — ✓ DONE 2026-12-28 (commit 0bbae58)
All seven addressed test-first; full suite green; the v1 gate now reads
**PASS** (within-row kink rule, cross-row jumps demoted to informational
spatial). What was fixed:
- `tools/fit_lut.py --gate` exits 0 even on `GATE: FAIL` — should exit 1 (a CI
  wrapper would misread PASS).
- `isotonic_floor_mae` still prints "(expected fresh-print MAE)" — relabel to
  "monotone-correction residual on this scan" (the Checkpoint ruling reinterpreted it).
- `test_halftone.cc` "LUT differs from gamma at midtones" passes by a 2-ink-cell
  margin (cells 94,96 inside [93,97)) — deterministic but fragile; use exact counts.
- `--emit-header` defaults `scan_date` to file mtime — a hidden determinism input;
  require `--scan-date` for reproducible regeneration.
- Degenerate scans fail silently (row anchor span ≤ 0 → 0.0; empty crop → 255.0);
  `fit_dotgain.py` had an "invalid scan" guard the new tool dropped.
- `tools/__pycache__/` left untracked by ctest's `test_fit_lut` run — add to
  `.gitignore` or set `PYTHONDONTWRITEBYTECODE=1`.
- `--gate` kink rule conflates cross-row spatial jumps with tone kinks; the landed
  scan FAILs it by design (see `measurements/lut.md`). Scope the rule to within-row
  or annotate the cross-row cases.

## 2. Extend dot-gain correction to other modes (approach B)
- Image (blue noise / Atkinson) and Diagram (blue noise / clustered) modes still
  print with **uncorrected** dot gain (README Limitations). The fit machinery is
  reusable, but each screen has its own dot-gain signature and needs its own ramp
  + LUT; Diagram runs HQ1200, so it needs a 1200-dpi measurement.
- Effort: ~5–6 printer rounds (print/scan/fit per mode). Value: photos/diagrams.

## 3. Chase the residual spatial error (approach C)
- After the LUT, the remaining error is **spatial** density non-uniformity:
  ~8–10 pts left-vs-right, plus row-to-row vertical variation (the 5 cross-row
  kinks in `measurements/lut.md`). A 1D LUT cannot fix this.
- Cheap first step (diagnostic, no driver change): print the same sheet through
  the Brother queue vs. brlaser, and/or scan one print twice — to determine whether
  the variation is **printer**-side or **scanner**-side. Only if printer-side is a
  2D/position map worth the complexity and overfit risk.

## 4. New printer capabilities (a pivot from the LUT)
- **Toner/status monitor** — Brother's is x86-only (Rosetta). Probe PJL `INQUIRE`
  / SNMP for toner level + page count → a native arm64 status tool. Fills the
  README's "no toner/status monitoring" gap; best daily-use addition.
- **Manual duplex helper** — no auto-duplex unit; split a job into odd/even passes
  and prompt for the flip.
- **Scan automation** — grow `tools/scan-page.m` (ImageCaptureCore) into a CLI
  scan→PDF/OCR pipeline, scheduled scans, scan-to-folder.

## 5. Housekeeping
- Plan workspace `.superpowers/sdd/2026-12-28-smooth-dotgain-lut/` (ledger, briefs,
  before/after images) is git-ignored scratch — delete when no longer needed.
- Stray upstream `master` *tag* (`c5a7013`) shadows the branch name for some git
  commands (it broke a push and a count). It's upstream's; left in place. Use
  `refs/heads/master` explicitly when scripting.

## 6. Upstream contribution (parked — not pursuing)
- The fork is 28 commits ahead of upstream `Owl-Maintain/brlaser` master
  (`edf2770`, unchanged since 2026-09-27) — a clean fast-forward, no rebase needed.
- If ever contributing: upstream CI (`.github/workflows/build.yml`) is the gate —
  builds with **clang++ AND gcc++** on **Linux + macOS**, runs `make check`, and on
  macOS runs `cupstestppd` on every generated PPD. No CONTRIBUTING.md/PR template;
  conventions are model-scoped PRs ("Add DCP-L2530DW support").
- Two known blockers in the fork's tests vs. that CI: (1) `tools/test_fit_lut.py`
  imports PIL at top level and CI installs no PIL; (2) `test_ppd` references
  `ppd/br1610.ppd`, which is only generated under `INSTALL_PPD` (auto-ON Apple,
  OFF Linux). Both are small fixes. Parked per partner decision 2026-12-28.
