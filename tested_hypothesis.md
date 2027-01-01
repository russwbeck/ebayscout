# Tested Hypotheses — the consolidated record

*This file is the single place where strategic hypotheses go once they have
been tested — confirmed, refuted, or bounded — so the strategy docs
(`AUTOMATION_VISION.md`, `AUTOMATION_ROADMAP.md`) stay about the future and
this file holds the verdicts. Newest sections last. Byte-identical across
buttonmatcher and ebayscout.*

---

# Part I — unguided detection (white/blue on matching backgrounds + Layer-1 radius trust)

*Session 2026-07-04. Method throughout: run the REAL detector functions
(`count_circles_unguided` / `detect_buttons` in `detect.py`) on real lot photos
and grade against human/Gemini truth — never a mental model (AUTOMATION_VISION
§7). Nine lot photos were tested live and committed as fixtures
(`tests/fixtures/lots/`); Layer-1 claims are graded on 329 pooled images from
Logger_3–7. Companion docs: `AUTOMATION_VISION.md` (strategy), `log_analysis.md`
(the running data-analysis log this extends).*

---

## 0. TL;DR

The user's ask — "detect buttons that match their background (white-on-white
**and** blue-on-blue)" — resolves into **two layers**, and the data says which
is the real bottleneck:

- **Layer 2 (color-blind recovery):** a **rim-support union pass** cleanly
  recovers white-on-white buttons the color mask can't see, with zero false
  positives on 5 varied backgrounds — **but only when the radius estimate is
  good.** Ready in scope, not yet shipped (depends on Layer 1).
- **Layer 1 (radius/scale, foundational):** every failure — white-on-white
  misses, blue-on-blue, banded buttons, coins — traces to a **collapsed radius
  estimate** (`ni_scale_path == sweep_fallback`). This is the real bottleneck to
  unguided automation. The **trust gate for it already exists and is correct**
  (`scale_first`); there is **no cheap telemetry rescue** for the broken 65%.

**Shippable now:** the founding fixture battery (done, this session) + the
already-committed gate fix, validated fresh by `/crawl200`. **Not yet:** the
rim-union pass (needs Layer-1 radius first) and any `sweep_fallback` radius fix
(genuinely hard; needs the CV work, not a patch).

---

## 1. The 9 test lots and what each proved

| fixture | truth | unguided | gate | scale_path | verdict |
|---|---|---|---|---|---|
| `pure_blue_23` | 23 | **23** | auto | scale_first | ✓ clean control |
| `wood_pale_on_dark_14` | 14 | **14** | auto | scale_first | ✓ pale-on-**dark** is NOT the disease (mask handles it) |
| `granite_glare_13` | 13 | 11 | suggest | sweep_fallback | white-on-white (+glare) |
| `mixed_bluewhite_15` | 15 | 12 | suggest | scale_second_chance | white-on-white ×3 |
| `mixed_colors_shapes_22` | 22 | 19 | **auto** | scale_first | scale_first ceiling: 2 squares + faint white undetectable |
| `banded_quad_4` | 4 | 8 | suggest | sweep_fallback | banded fragmentation (over-count) |
| `banded_single_coin_1` | 1 | 2 | suggest | sweep_fallback | banded single + coin distractor |
| `navy_blueonblue_35` | 35 | 5 | suggest | sweep_fallback | blue-on-blue (mask saturation) |

(Counts are the deterministic snapshot on the committed 800px PNGs; the
regression test locks them.)

---

## 2. Layer 2 — the rim-support union pass (color-blind recovery)

**Disease (confirmed by rendering the masks):** on a white/pale background the
HSV mask goes `blue_only` and is *structurally blind* to white buttons — they
appear only as their text specks. The existing "bright variant" satfallback
(`V>bg+60 & S<80`) is **useless for white-on-white** (measured 0.000 coverage):
a white button is the *same brightness* as white paper. The only signal a
white-on-white button has is its **circular rim + edge-dense printed interior**.

**Discriminator evolution (each step forced by a lot that broke the previous):**
1. *Interior edge-density vs a border reference* (today's `_white_rescue_pass`):
   fails because the border reference is inflated by any textured edge
   (granite/placemat), and because sparse-print pale buttons (the "Sit!" button)
   have interior edge density (0.05) indistinguishable from background.
2. *`min` across the 4 border strips* — more robust than "sides only", but still
   an edge-density test, so still fails sparse-print buttons.
3. **Rim support** (fraction of the circle's circumference backed by a real
   gradient) — **works for blue AND pale/sparse buttons alike**, because every
   genuine button has a complete rim while glare/texture does not.

**Result (union of {color-mask circles} ∪ {rim circles with rim_support ≥ 0.40}):**

| lot | base (unguided) | union | truth | false positives |
|---|---|---|---|---|
| mixed_bluewhite_15 | 12 | **15** | 15 | 0 |
| granite_glare_13 | 11 | **13** | 13 | 0 |
| pure_blue_23 | 23 | 23 | 23 | 0 (adds nothing when already right) |
| wood_pale_on_dark_14 | 14 | 14 | 14 | 0 |
| mixed_colors_shapes_22 | 19 | 20 | 22 | 0 (misses 2 squares + 1 faint) |

**Confirmed:** the union pass fixes white-on-white and is *safe* — 0 false
positives on granite, wood, and a clean blue grid. Strict Hough (param2=30) at
the button radius never nucleated a junk circle on any textured background
tested, so the rim-support gate hasn't even had to reject junk yet.

**Refuted / boundaries found:**
- It **depends on a good radius** (see Layer 1). On `navy_35`, `coin_1`,
  `banded_4` the base `r_est` is garbage, and the rim pass — seeded from that
  same radius — inherits the failure (navy 5→13, still far from 35).
- **Dedup bug:** on banded buttons the rim pass finds the true outer circle but
  *stacks* it on the color-mask fragments instead of absorbing them (center-
  distance dedup misses contained fragments). Fix rule: *a base circle fully
  contained in a larger rim circle is an interior feature — absorb it.*
- **Not a fix for:** squares (Hough finds only circles), size outliers (a button
  half the neighbors' size falls outside the radius band), and **coins/round
  clutter** (a coin has a strong rim; the rim gate would accept it — untested at
  a correct radius, but a known latent false-positive).

**Status:** correct in scope, **not shipped** — blocked on Layer 1 (radius) and
owing the contained-fragment dedup fix. Prototype: `scratchpad/union_eval.py`.

---

## 3. Layer 1 — radius/scale is the real bottleneck (the data)

Graded on **329 pooled images** (Logger_3–7, truth = typed or Gemini count).

### 3.1 The trust signal is `scale_path`, not `scale_conf`

| set | n | exact | ±1 |
|---|---|---|---|
| `gate=auto` AND `scale_path=scale_first` | 46 | **96%** | 100% |
| `gate=auto` but not scale_first | 24 | 67% | — |
| `gate=suggest` + scale_first | 56 | 45% | — |
| `sweep_fallback` (any gate) | 215 | 32% | 59% |

- `scale_first` **alone** is only 68% exact — a 20-image sample earlier showed
  100% and **lied** (exactly the "confidence is not truth" warning,
  AUTOMATION_VISION §7). The trustworthy set is `auto AND scale_first`.
- `scale_conf` buckets do **not** separate cleanly (0.85–1.0 bucket is 44%
  exact) because `sweep_fallback` computes its own inflated confidence. Use the
  **path**, not the score.

### 3.2 No cheap rescue for broken lots

When `scale_first` fails, can a count-free signal substitute? **No.** Median
|error| vs truth: `ni_selected`=0, `det_dt_peaks_total`=**7**,
`det_mask_blobs_raw`=**21** (a single button reads as 36 dt-peaks from its text
holes). The `dt_peaks` "count-free estimate" the vision doc hoped for does not
work as a count. `sweep_fallback` lots need real radius CV or the Gemini/human
guide — do not chase a telemetry shortcut.

### 3.3 The gate is already correct (and this data validates it)

`gate_decision` already requires `scale_first` for `auto` (committed `3777a10`,
2026-07-02 19:45). All 24 `auto`+non-`scale_first` rows — including a **`271→1`**
auto-confirm (`scale_conf=0.00`, but `layout_conf=1.0` because one circle is
trivially "aligned") — are timestamped **before** that commit. So the 329-image
analysis **independently re-derived a fix that is already live**; the wrong-auto
class is entirely pre-fix. The two remaining `auto+scale_first` misses are both
**±1** and feature-indistinguishable from correct autos, so **no further gate
tightening is safe** — 96%/100%±1 is the ceiling.

### 3.4 Structure inside `scale_first` (where the residual error lives)

- **Singles over-count** (+2.4 mean gap, 66% exact) — glare/concentric rings
  survive as different-radius circles (`log_analysis.md` defect B).
- **Dense lots under-count** — touching buttons fuse in the mask (defect A).
- Sweet spot is **2–6 buttons** (77% exact). `layout_conf ≥ 0.9` → 76%/96%±1.

---

## 4. Confirmed / Refuted / Pending

**Confirmed**
- White/blue-on-matching-background is one disease: *color-blind to a button
  whose color matches its background; only the rim survives.*
- Rim-support gate recovers white-on-white with 0 FP on 5 backgrounds.
- `scale_path=scale_first` (with `gate=auto`) is the count-trust signal (96%).
- Radius collapse (`sweep_fallback`) is the shared root cause of every hard lot.
- The gate fix is already deployed and correct (validated on 329 images).

**Refuted**
- "`scale_first` ⇒ ~100%." (Small-sample artifact; 68% at scale.)
- "`dt_peaks`/`mask_blobs` give a usable count-free estimate." (Off by 7–21.)
- "The gate under-promotes trustworthy lots." (Withheld lots are 45% exact —
  the gate is right to hold them.)
- "The bright/`V>bg+60` variant catches white-on-white." (0.000 coverage.)

**Pending (needs more data / images)**
- Coin / round-clutter false positive at a *correct* radius (latent, untested).
- The exact button-count density boundary where `scale_first` starts fusing.
- ~~The automatable volume % (what fraction of pipeline lots are `scale_first`)~~
  — **answered 2026-07-08: ~33% of the organic feed** (Part II §3).

---

## 5. What was implemented this session

1. **Fixture regression battery** (AUTOMATION_VISION §3, roadmap item #1):
   `tests/fixtures/lots/` — 8 real lots at 800px PNG + `manifest.json` +
   `tests/test_detect_fixtures.py`. Locks the unguided snapshot, guards the two
   clean lots at `auto`+exact, and asserts the Layer-1 safety property
   (*a non-`scale_first` path never reaches `gate=auto`* — the scale_path
   plumbing between `detect_unguided` and `gate_decision`). Lives in
   buttonmatcher; `ebayscout/detect_pipeline.py` produces **identical** counts on
   all 8 (parity verified this session), so the battery covers both detectors.
2. **This document** (byte-duplicated to ebayscout, per the AUTOMATION_VISION
   convention) **+ `log_analysis.md`** Layer-1 section (buttonmatcher only).

**Deliberately NOT implemented** (would be premature/unsafe):
- The rim-union pass (blocked on Layer-1 radius; owes the dedup fix).
- Any `sweep_fallback` radius fix (needs the hard CV work + the failing images).
- Further gate tightening (no safe lever left; the 2 misses are ±1).

---

## 6. Next, in priority order

1. **`/crawl200` (ignore-seen)** — first fresh-data validation of the live gate:
   confirm `gate=auto` fires only on `scale_first`, and measure `auto+scale_first`
   agreement vs Gemini (the Stage-B entry gate; needs ≥98%, currently 96%) and
   the true `scale_first` volume %. It also *harvests* the failing single/dense
   lots (with images) for the next fix.
2. **Singles over-count** (concentric/glare-ring dedup) — the biggest residual
   error in the trustworthy set; `/crawl200` measures it directly and supplies
   the failing images to test against.
3. **Layer-1 radius robustness** for `sweep_fallback` (banding/saturation/
   blue-on-blue) — the hard research track. Self-bootstrapping wide-radius rim
   Hough was tried and is *not* a clean win (multimodal radius: logos + arcs +
   rims). Earn a learned segmenter with data first (AUTOMATION_VISION §2).
4. **Then** the rim-union pass for white-on-white, once radius is trustworthy —
   with the contained-fragment dedup fix, gated behind a kill switch, re-run
   against all 9 fixtures.

---

# Part II — Logger_10/11 round (2026-07-08→09): the gate loophole, ref_sim, and human-truth grading

*Data: Logger_10 (organic daily-feed export; operator visually audited all 759
`gemini_auto` confirmations — 759/759 correct) and Logger_11 (8 Jul pipeline
batch, graded against the operator's confirmed truth). Full working analysis:
`buttonmatcher/log_analysis.md` Layer-1/Layer-2 sections (Layer-2 currently on
branch `claude/log-analysis-hough-gate`).*

**Confirmed**

- **The trust gate had a loophole, and closing it works.** Hypothesis:
  `ni_gate=auto` could survive when the *guided* detector bailed to
  grid/Gemini-led — the shadow numbers then describe a detector that wasn't
  used. Confirmed in Logger_10 (gated shadow-vs-truth disagreement 2.6%, and
  the one harmful case was exactly this shape — the 66-button lot). Patch —
  `demote_auto_on_detector_bailout`: AUTO demotes to SUGGEST unless
  `detector_used` starts with `hough` (merged buttonmatcher #116 /
  ebayscout #50). **Post-patch the gated organic disagreement is 0%.**
- **Gemini per-button reads: 96.5% correct raw** (the operator overwrote the
  rest — confirmed rows ARE truth). ~~Per-lot Gemini is weak (74%), so grade
  Stage B against human truth only~~ — **CORRECTED 2026-07-10 by the
  operator**: every Gemini decision is visually confirmed and overwritten
  when wrong, so **Gemini can be assumed correct in the reviewed flow**. The
  74% "per-lot" figure was mis-attributed — it measured *pipeline* per-lot
  cleanliness, and the typical intervention was a **Hough-misplaced circle
  or a non-button object in the photo**, with Gemini's count right. Revised
  doctrine: the Stage-B **count** gate may be certified against Gemini count
  agreement (passive, accrues free); **placement/identity** errors are what
  a count ruler cannot see — grade those per-button (review taps, and
  Gemini's per-button x/y as a passive placement ruler:
  `gemini_geometry.plan_reconciliation` already computes the Hough-only
  unmatched-circle list and currently discards it). Against human truth,
  auto+scale_first measured 8/9 (n=9). The raw-crawl guards stay for
  unreviewed inputs (the 346-button hallucination, thumbnail distrust,
  ≤60 clamp).
- **Count-exact ≠ button-exact** (lot `1855dcee`): detection found the right
  *number* of circles while one was a non-button and one real button was
  missed. Per-button review taps (`not_a_button` / `missed_button`) are the
  only signal that catches this — and each tap is a labeled training example
  for the learned-detection track.
- **The `scale_first` automatable share is ~33%** of the organic feed —
  answers Part I's open volume question and sizes the Stage-B prize.
- **The live-gate invariant held on fresh data:** 0 `gate=auto` rows with
  `ni_scale_path != scale_first` in Logger_11 (0/9).

**Refuted**

- **"`ref_sim` has been flowing since PRs #110/#46."** 0/300 leaderboard rows
  had it non-null — the serializer was wired but the rows never carried the
  value. Fixed at the source (stamp entry-level sims onto both trimmed
  snapshots in `match_crops_with_diagnostics`; merged #116/#50). The
  `ref_sim` calibration (VISION §5) only starts accruing data from that merge.

**Newly instrumented, verdict pending**

- **Whitepass telemetry** (merged buttonmatcher #118 / ebayscout #51): the
  guided white-rescue pass now tags `mask_path += "+whitepass"` and logs
  `det_white_recovered`. Hypothesis to test on the next export: the rim
  rescue is doing real, previously-invisible work on white-button lots.
- **Label harvester** (`label_harvest.py`, merged): every pipeline lot writes
  `pipeline/labels/<job_id>.json` + `.jpg` sidecars (detection-space image,
  circles with provenance, Gemini reading verbatim; confirms join via
  `confirm_log.job_id`). This is the data engine for the learned-segmentation
  track — no verdict until a training set accrues.

---

# Part III — older strategic decisions, since validated (moved here from the strategy docs)

These were once open recommendations in `log_analysis.md` /
`HOUGH_AND_LOGGING_UPDATES.md`; they shipped and their predictions held, so
they are now record, not strategy:

- **Relax the guided Hough acceptance floor of 6** (`log_analysis.md`,
  2026-06-19): predicted Hough would own few-button lots. **Validated live on
  685 images** (2026-06-20→22): engagement 0%→92% on singles, **95% exact /
  98% ±1 overall**, 99/100 singles returned exactly 1 crop.
- **Agreement gates reference staging, not a score threshold**: the 0.90 gate
  kept a 0.968 *wrong* crop (wrestling-pin visual twin) and blocked ~3.5×
  more good ones. Replaced by Gemini-agreement/human-confirm saves. The
  Logger_10 audit (759/759 `gemini_auto` correct) is the strongest evidence
  yet that agreement-gated auto-saves are precise.
- **Multi-pass unguided Hough (3×param2) + contour fallback + CLAHE variant**
  (`HOUGH_AND_LOGGING_UPDATES.md` phases 1–3): shipped and long since
  superseded as the frontier — the binding constraint moved to the mask and
  the radius estimate (Part I), not the Hough pass structure.
- **"DT peaks can be a count-free counter"** (hoped in the Logger_5
  instrumentation plan): **refuted twice** — Logger_4 (12% exact on fused
  lots) and Part I §3.2 (median |error| 7–21). DT peaks remain the
  radius/fusion *signal* only. Kept here so nobody re-proposes it.
- **Cross-sport auto-confirm gate + unfiltered 4th suggestion** (the 4d
  split): shipped after a live basketball lot auto-confirmed as football
  twins; the 4th option saved 30 of 35 typings on its first lot. The
  football pre-filter survives as a prior on auto-confirm only.

---

# Part IV — building on small-N failure sets: gate the new path, verify it's on-target, fall back

*Session 2026-07-12. Method: the REAL detector (`detect_buttons`) run in-session
on the actual failing lot (cv2 installed), bisected across commits, circle
placement graded numerically against the image — never a mental model.*

## 4.1 The turf-cross regression (deficit-fill over-trust) — CONFIRMED, fixed

**Symptom.** A 32-button blue-on-green-turf lot in a cross layout went from a
clean run to phantom circles on empty grass and inflated numbering after the
2026-07-11 detection changes. The first guess was low image quality; **refuted**
— same file, same pixels, only the code changed (both runs cap identically at
2200px).

**Root cause (bisected on the real image).** `bb12ebf`'s **deficit-fill** (Fix C).
When the guided Hough holds ≥60% of `expected` it keeps those circles and
*commits the lot to the hough path, permanently skipping the projection
fallback*. But blue-on-turf defeats the colour mask — it floods **~68% of the
frame** and Hough locks onto grass texture: measured, **18 of 21 "kept" circles
land on grass (blue-fill 0.00), only 3 on buttons.** deficit-fill saw "21 ≥ 60%
of 32" and trusted the grass. The *old* path discarded those circles for a blind
projection grid, which the pipeline's Gemini-reconcile step then snapped onto the
real buttons — so **detection was always failing here; projection + reconcile was
silently rescuing it**, and deficit-fill removed the rescue. (The mask-radius
prior in the same commit was ruled out empirically: conf 0.52 < 0.55 threshold,
byte-identical output prior-on vs prior-off.)

**Fix (shipped, both repos).** Gate deficit-fill on mask-foreground fraction
(`_deficit_fill_decision`, `DEFICIT_FILL_MAX_MASK_FRACTION = 0.50`): a mask
covering > 50% of the frame has not isolated the buttons, so **decline and fall
back to projection**. Calibrated on the deficit-fill fixtures — the one legit
case (`case1_wood_glare_37`) fills 30% of the frame, the turf failure 68%, floor
at 0.50 clears both. Verified: turf restored 21→32; all 15 fixtures unchanged;
`test_deficit_fill_gate` locks the predicate + the calibration margin.

## 4.2 The reusable lesson

**When you build a detection path from a small N of failure examples, it will
overfit — so gate it on an independent check that its own output is actually
on-target, and defer to the prior behaviour when the check fails. Then iterate.**

- **Six examples is not a distribution.** deficit-fill was tuned on `case1..6`,
  none a many-button lot on a same-saturation background. It generalised to
  *trust garbage* on the 7th real case. Every small-N feature should be assumed
  to overfit until real traffic says otherwise.
- **Gate on an independent, output-checking signal — not on the training
  metric.** The failure was invisible to the count metric it was built on (21 ≥
  60% looked fine). The cheap independent guard was "are the new circles on
  buttons?" (mask-foreground fraction / on-mask fill). A new path that can't pass
  its own sanity check must **defer, not overwrite**.
- **Keep the fallback reachable; make the new path reversible.** Prefer a gated
  rollout with a kill switch and a logged decline (`deficit_declined_mask_
  fraction`) over "once a lot earns this path it is committed." Widen the new
  path only as more *real* failures confirm it.
- **Grade on the real detector, on the real image, before and after.** Running
  `detect_buttons` in-session and measuring 18/21 circles on grass is what turned
  "maybe low quality" into a one-line root cause and a calibrated threshold.
  This is the same method as Parts I–II; the turf case is the reminder that it
  applies to *guardrails on new heuristics*, not just the heuristics themselves.

**Still open (not solved by the gate).** This restores the prior behaviour
(projection + Gemini reconcile); it does **not** teach Hough to find buttons on a
same-saturation background — the Layer-1/Layer-2 mask+radius problem (Part I)
remains the real bottleneck. The gate just stops a small-N heuristic from
overwriting the rescue that was covering for it.

## 4.3 Carpet round (2026-07-12) — the flood gate generalised, and where it stops

Textured carpets are the same disease as turf (a background the colour mask can't
separate from the buttons), reported as a fresh fail case. Two raw lots run
through the real detector in-session, then a ~10-image pipeline verification by
the operator ("many successes, few failures"). What the round established:

- **Navy-on-carpet reached the acceptance floor on the plain hough path**, so the
  deficit-fill gate (4.1) never fired — yet the mask flooded 66% and all the
  "detected" circles were on the rug. Fix: `_guided_mask_floods` generalises the
  flood gate to the WHOLE guided acceptance (refuse + route to projection for a
  non-small lot whose mask floods), not just the deficit-fill fork. Zero fixture
  impact (no fixture floods AND has expected > 5); shipped both repos.

- **The generalised gate is only as good as the rescue behind it.** Pipeline
  verification, image 3 (navy-8): the gate routed to projection correctly, but the
  result was an empty 8-cell grid sprawled on the carpet with **zero Gemini
  confirmations** — because on a busy carpet **Gemini also returned nothing
  usable**, so there were no coordinates to snap the projection onto (the
  detector-is-grid → gemini-led-crops path had no slogans). Lesson extending 4.2:
  a "route to the fallback" fix silently assumes the fallback works; when the
  background defeats *both* the mask and Gemini, projection-on-carpet is worse
  than useless. Candidate direction (unbuilt): detect "flooded mask AND no usable
  Gemini reading" and **flag the lot unreadable for manual handling** rather than
  emit a carpet grid.

**Open item #1 — minority-colour miss + count-driven carpet phantoms (diagnosed,
NOT yet implemented; operator holding until a non-carpet regression check).**
Distinct from the flood cases: the mask is *clean* (does not flood), so the flood
gate correctly does not engage, but two things still go wrong on carpet:

- *A minority-colour button is missed.* White-on-gray lot (5 buttons: 4 white + 1
  blue): the mask isolates the four white buttons, but the lone **blue** button
  is absent from the (white-biased) mask and never detected. Pipeline confirmed 4,
  missed the blue entirely.
- *A count-driven fill then places a phantom on the carpet.* To reach the expected
  count, `white-rescue` (and the fill family generally) adds an "edge-supported"
  circle — carpet weave has edges — that lands on empty carpet, not on the missed
  button (measured: on the raw lot, 4/5 circles on-mask, the 5th on carpet with
  0.00 on-button fill). The pipeline correctly routes it to *review*, not
  auto-confirm, so nothing wrong enters inventory — but it is reviewer noise and
  the real button is still uncatalogued.
- Small-lot carpet phantoms (1–2 button lots) show the same fill-phantom, and are
  *deliberately* outside the flood gate (scoped to expected > 5), so they need the
  same fix, not a wider flood gate.

  **Proposed fix (per 4.2's rule — gate the fill on an independent on-target
  check):** when the mask is clean (not flooding), require a fill/`white-rescue`
  proposal to sit on the button mask (non-trivial on-mask fill) before it is
  added; an off-mask "edge-supported" circle on a clean mask is background, so
  drop it. Optionally add a minority-colour mask variant so the blue button is
  seen in the first place rather than back-filled. Validate on the fixtures that
  legitimately use white-rescue (case2, granite_glare, mixed_bluewhite) so the
  guard doesn't suppress real recoveries — this is the risk that warrants the
  operator's non-carpet regression pass first.

## 4.4 Decision (2026-07-12): carpets are too niche to over-code — DASH the gates, ship the count companion

Operator verdict after the pipeline run: **carpets are too niche a case to build
a stack of gates for, and the residual failure is Gemini OVER-COUNTING the busy
background — an upstream input we do not control.** Compensating for a bad input
count with downstream heuristics is the §4.2 overfitting trap in another outfit.
So:

- **Open items #1 (white-rescue on-target gate) and #2 (flag-unreadable) are
  SHELVED.** They are recorded above for provenance; do not re-propose them for
  carpets. The carpet phantoms they targeted are already safely routed to *review*
  (never auto-confirmed into inventory), so the cost of not building them is
  reviewer noise, not bad data.

- **Kept learning (worth knowing, documenting, logging): Gemini is *also* confused
  by these backgrounds.** On turf/patterned carpet Gemini's `total_button_count`
  runs ahead of the buttons it can actually place (image 3: an empty projection
  grid because Gemini returned nothing snappable). The busy background beats the
  mask *and* the reader.

**Companion SHIPPED (both repos) — small, broad-value, and a free data engine:**

1. **Guide detection with the conservative count**
   `expected = min(total_button_count, len(detected_slogans))` (falls back to
   `total − flagged` only when Gemini localised nothing). Caps Gemini's claimed
   total at what it actually localised, so an over-count can no longer drive
   back-fill phantoms — **this one change would have prevented case-7's phantom.**
   No-op on consistent lots: when `total == localized + flagged` it equals the old
   `total − flagged`, verified (10→8 both; over-count 15→8 vs old 13). Lives in
   `main.py` (pipeline handler) in both services.

2. **Log `gemini_count_inconsistent`** in the label record (`label_harvest.py`,
   byte-shared, computed once so both services agree): True when Gemini's claimed
   total ≠ the length of its `detected_slogans` list. Each pipeline lot now emits a
   free **measured-Gemini-error** row (the detector's own count is the circles
   list, for a cross-check), feeding Phase 4c and the Stage-B "Gemini as ruler"
   question with real data instead of guesses. Pipeline stdout also prints the
   inconsistency inline for live triage.
   *(Realigned 2026-07-12 with the updated Gem prompt: Counting Rule 1 now defines
   `total_button_count = len(detected_slogans)` and puts flagged buttons in a
   separate list, so the check is `total ≠ len(detected)` — the earlier
   `≠ localised + flagged` would false-positive on every lot that has a flagged
   button. See `GEMINI_PIPELINE.md` "The Gem prompt".)*

Net: we stopped trying to out-gate a bad upstream count, took the one conservative
count change that removes the phantom class for free, and turned the failure into
a logged measurement that informs whether Gemini can be trusted as the counter at
all.

## 4.5 The real "navy-8 complete fail" cause: Gemini coordinate SCALE (0-100 vs 0-1000) — FIXED

The navy-8 carpet "complete fail" was **never a mask/detection problem, and not
an overcount** — it was a coordinate-units bug, proven from three live label
records + their images:

- **Gemini did not fail navy-8. It aced it.** `button_count: 8`, zero flagged, all
  8 slogans located and read correctly. But the output was a blind projection grid
  with **every circle `gemini_backed: false`** — we discarded a perfect reading.
- **Root cause:** the Gem prompt asks for 0-100 PERCENT coordinates, but Gemini
  **intermittently answers on its native 0-1000 scale**. Downstream
  `gemini_geometry.pct_to_px` divides by 100, so a 0-1000 lot lands ~10x off the
  frame: every point outside the image → `gemini_led_crops` returns empty →
  `reconcile_with_gemini` matches nothing → blind grid. Overlaying the navy-8
  coords **÷1000** onto its own detection-space label image lands **dead on all 8
  buttons** (r≈44, exact). Overlaying ÷100 puts 0/8 on-image.
- **Confirmed inconsistent across lots** (the key evidence):
  | lot | coords | scale | result before fix |
  |---|---|---|---|
  | navy-8 (IMG-1001) | 224–692 | **0-1000** | ÷100 → off-image → blind grid ✗ |
  | single button (IMG-1014) | 40, 45 | **0-100** | ÷100 → matched, `gemini_backed` ✓ |
  | white-carpet ×5 (IMG-0125) | ≤74 | **0-100** | ÷100 → 4/5 matched ✓ |

**Fix (SHIPPED, both repos):** `parse_gemini_response` (byte-shared
`pipeline_ingest.py`) detects the scale from the response's max coordinate — a
percent value can't exceed 100, so **max > 100 ⇒ 0-1000 ⇒ rescale ÷10 back to
percent**; otherwise leave as percent. One normalization point, everything
downstream unchanged. Verified against all three real records (navy-8 → permille,
rescaled, lands on buttons; both percent lots untouched). Logs `coord_scale`
(percent/permille/None) per lot in the label record, so we can measure how often
Gemini ignores the percent instruction. Unit tests in `test_pipeline_ingest.py`.

**Why this matters beyond carpets:** it is a **general correctness bug**. Any lot
where Gemini answers in 0-1000 silently lost its entire localization and fell to a
blind grid — the carpet lots only made it visible because Hough also failed there,
so there was no second safety net. This is the highest-leverage fix in the whole
carpet investigation, and it is a units bug, not a CV problem.

**Still separate / still open:** the white-carpet residual (blue minority-colour
button missed by Hough, a carpet phantom taking its count slot — open item #1) is
NOT a coordinate issue; it persists after this fix (verified: that lot is percent
and unchanged). Resolved in 4.6 below.

## 4.5a The 4.5 fix was HALF right: the scale is PER AXIS — FIXED

4.5's rule is whole-response: take the max over every coordinate in the object,
and if it exceeds 100 divide **everything** by 10. That is correct only when
Gemini picks one convention for the whole answer. It does not.

**The 2008 Citizens lot (2026-09-16, pipeline job posted 17:28 EDT)** came back
with the two axes on *different* scales in the same object:

| field | values | scale | after the 4.5 rule |
|---|---|---|---|
| `x` / `edge_x` | 18, 19, 42, 44, 68, 69 | **0-100, already correct** | ÷10 → 1.8–6.9% → **crushed into an 11–41px strip down the left edge** ✗ |
| `y` / `edge_y` | 64, 210, 393, 693 | **0-1000** | ÷10 → 6.4/21/39.3/69.3% → lands correctly ✓ |

`max = 693` called the whole set permille, so the rule **fixed y by destroying
x**. Gemini's measurements were fine; only the units were mixed.

**What that did downstream** (replayed through the real `gemini_geometry`):

- All 12 Hough circles read **unanchored** — nearest Gemini point 81–399px
  against a `0.75×r = 37.5px` gate — so AUTO was refused for **every real
  button**.
- `plan_anchor_recovery` then synthesized a crop at each of the 10 mis-placed
  points. **The count deficit was 0** (Gemini read 10, Hough found 12), so this
  was *not* the deficit path — see `GEMINI_PIPELINE.md` Phase 1.
- A synthesized crop sits *at* its Gemini point, so `dist ≈ 0` and it is
  anchored **by construction**. All 10 phantoms auto-confirmed.
- Posted: **"22 buttons (Hough 12, +10 recovered from Gemini) · 10
  Gemini-confirmed · 12 need review"** — on a photo of 13 buttons. The 10
  green-checked crops in the overlay sit on the floor beside the paper.
- Had the operator clicked 📋 Inventory, **10 phantom counts would have written
  to the sheet with no click** (`auto:gemini` rows on the Bot Writes tab). They
  did not; they re-ran the lot manually through `/count` instead, which is the
  only reason this cost nothing.

**Why 4.5's own safety nets did not catch it:** `fit_frame_map` exists to
correct exactly this kind of frame error, and it needs `2 <= len(g_cent)`
clusters per axis to fit a line. Crushing x into a 30px strip leaves **one**
x-cluster, so the only x candidate was identity and the fit was refused
(`applied=False`). The act of breaking the axis blinded the mechanism built to
repair it.

**Fix (SHIPPED, both repos):** scale is decided **per axis** over that axis'
own coordinates — `x`/`edge_x` on their max, `y`/`edge_y` on theirs — so a
correct axis is never rescaled to fix a wrong one. An axis with no coordinates
has no opinion and defers rather than forcing a disagreement. `coord_scale`
keeps its summary role in the label record and gains **`mixed`**;
`coord_scale_x` / `coord_scale_y` carry the detail, so a recurrence is visible
instead of silent. `size` is a length with no axis, so it is rescaled only when
both axes agree and **dropped to `None` on a mixed response** — callers fall
back to the median detected radius rather than guess a radius 10× off.

**Verification:** the live response is carried verbatim as a fixture in
`test_pipeline_ingest.py`. Replayed through `gemini_geometry` with the fix:
**9 of 10 slogans anchor onto their correct buttons** (was 0 of 12), anchor
recovery fires **once** instead of ten times, and the single crop it
synthesizes lands on the **white USC-U-Later button Hough cannot see** — the
button this bug forced the operator to type in by hand. Final crop count
**13**, which is the truth; it was 22.

**Two things this fix does NOT address**, both live:

1. **The anchoring gate cannot reject a phantom** — CLOSED 2026-09-18 as
   B33, after this section was written. A synthesized crop is now stamped
   `synthesized` and refused AUTO when its only support is the DB-direct row
   carrying Gemini's own slogan; it must be corroborated by a candidate CLIP's
   own ranking surfaced. Replayed on THESE broken coordinates the lot yields 22
   crops and **0 AUTO** instead of 10 — so B33 alone would have held this lot
   even without the coordinate fix. See `LOGGER_FRONTS.md` B33 for the residual
   and what to watch.
2. **The `edge` point was fabricated.** `edge_y == y - 14` and `edge_x == x` on
   all ten buttons — always straight up, always the same offset, which derives
   an ~11px radius against a real ~50px one. That is a Gem-prompt problem, not
   a parser one; the 2026-09-18 prompt adds an explicit "measure it, do not
   assume it" rule (§2c).

**Also read, separately:** Gemini **under**-counted this lot — `total_button_count: 10`
on 13 buttons, missing the entire fourth row. The existing
`blue + white == total` checksum stayed self-consistent throughout, because a
checksum over the model's own numbers cannot detect an omission. Counting Rules
6–8 of the 2026-09-18 prompt (row-completeness pass, "do not stop at a visual
boundary", `row_tally`) are the response to that.

## 4.6 Two-signal reconcile swap: a Hough phantom was SUPPRESSING a real Gemini button — FIXED

Open item #1 (the white-carpet "missed blue button") was mechanised from a live
label record: **it was not a separate miss — the carpet phantom and the missing
blue were the SAME failure.**

- 5 Gemini slogans, all located (percent), **including the blue at (472,172),
  confidence 0.9**.  5 Hough circles: 4 whites + 1 carpet phantom (124,480,
  `gemini_backed:false`).  The blue is missing from the output.
- Cause: `plan_reconciliation` caps recovery at the **count deficit** =
  `len(gemini) − len(detected)` = 5 − 5 = **0**.  The phantom inflated the
  detected count, zeroed the deficit, and the genuinely-uncovered blue was never
  recovered.  **The phantom ate the blue's slot.**  (The deficit cap exists to
  stop double-counting on the projection path — it wasn't wrong, just blind to a
  false positive.)

**Fix (SHIPPED):** a **two-signal swap** — the risky action is DROPPING a Hough
circle, so gate it on two independent signals: the circle is **unbacked**
(coverage geometry) AND sits **off the button mask** (`fill < 0.50`, photometric).
Both hold ⇒ it's a phantom; drop it and recover the uncovered Gemini button in its
place (1 in, 1 out, count invariant, deficit-cap guard preserved).  Kill switch
`*_RECONCILE_SWAP`; two-phase so the mask is only built when a swap is plausible.

**The measurement that reshaped the design — worth remembering.** The first plan
gated recovery on the *button's* mask-fill too.  Tested on the REAL pipeline mask,
it failed: **phantom fill 0.0 (great) but the real blue button fill 0.2** — because
the mask that MISSED the blue (blue_or_white flooded on the bluish carpet → white-
only fallback) is the same mask, so it reads ~0 there.  **Mask-fill can flag a
phantom but cannot vouch for a miss** (the mask is the shared failure point).  So
recovery is gated on **Gemini's own confidence** (≥0.90/high) instead — consistent
with the pipeline already trusting Gemini's x/y everywhere.  End-to-end on the real
image: phantom dropped, blue recovered at its Gemini location with its slogan,
count still 5, associations aligned.

**Generalization (SHIPPED) — the drop must not require a button to recover.** The
first 4.6 fire condition only DROPPED a phantom when it could be PAIRED with an
uncovered high-confidence miss (gate `n_uncovered > deficit`), and the swap loop
`zip`'d phantoms to recoverable buttons. Three live label records showed that
misses the common case:

| lot (job) | scene | phantom(s) | uncovered button to recover? |
|---|---|---|---|
| c0f97de7 | 1 real button on carpet | 1 (huge r=116 carpet circle) | **none** — the 1 button is covered |
| 84e75a23 | 31-button corkboard | 2 on bare wood (ann. "24","27") | none spare |
| db3afe3c | 15-button board | 1 on bare wood (ann. "12") | none spare |

In every case `deficit = 0` and the phantom is COVERED-count-neutral, so
`n_uncovered > deficit` was false and the probe never ran — the phantom shipped
as an extra button. **An unbacked off-mask circle is a Hough false-positive
whether or not a Gemini button can take its place** (Gemini located all its
buttons; an unbacked off-mask circle is not one it merely missed). So: (1) the
detect-side gate now fires on `n_unmatched_crops` alone; (2) `plan_reconciliation`
DROPS every off-mask phantom, PAIRS each with an uncovered high-conf miss where one
exists (true swap, count invariant), and drops UNPAIRED phantoms outright — they
only inflated the count. Each drop logs `recovered` (bool) so paired vs unpaired
drops are distinguishable in `det_reconcile_swaps_json`.

**Same root cause fixes the "misparsed slogan" symptom.** The operator also saw
slogans mislabeled. It was not a JSON parse bug (`json.loads` handles embedded
apostrophes like `PSU Dots the 'I' In Win`; `parse_gemini_response` drops only
non-dict/empty entries). A surviving phantom in the FINAL crop set consumes an
`associate_slogans` nearest-neighbour slot, stealing a real button's slogan and
shifting the labels after it. Dropping the phantom BEFORE association (reconcile
removes `dropped_crop_indices` from `final_centers`) fixes the count AND the
labeling in one move.

## 4.7 The recurring error class — audit heuristic (operator's "look for errors like this")

Three of the carpet failures (4.4, 4.5, 4.6) were the **same shape**: **Gemini read
the lot correctly and the pipeline threw its answer away.**

| § | Gemini got right | how we discarded it |
|---|---|---|
| 4.4 | localized N buttons | trusted its inflated *scalar* count over the localized ones → phantom back-fill |
| 4.5 | 8 buttons, exact x/y | misread its coordinate SCALE (0-1000 as 0-100) → points off-image → blind grid |
| 4.6 | blue button, x/y + conf | a Hough phantom zeroed the recovery deficit → its localization suppressed |

**Heuristic when a lot fails: FIRST check whether Gemini already got it right.**
The label record has everything to tell — `gemini.button_count`, `slogans` with
x/y + confidence, `coord_scale`, `count_inconsistent`.  Overlay the slogans on the
detection-space image (`pipeline/labels/<job>.jpg`).  If Gemini's reading is good
but the output is wrong, **the bug is in how we CONSUME Gemini, not in Gemini or
the detector** — and it is usually cheap and general to fix (a scale divide, a
count min, a swap), unlike the genuinely hard mask/detection work (Part I).  These
are the highest-leverage bugs in the pipeline; look for them before touching
detection.  Signals that a lot is in this class: `detector_used == "grid"` with
0 `gemini_backed` circles (4.5); `count_inconsistent == true` (4.4); an unbacked
off-mask circle coexisting with an uncovered high-confidence slogan (4.6).

## 4.8 HYPOTHESIS (under test): flip to Gemini-anchored, Hough-refined layout

**Claim.** The architecture is backwards. Hough is the *primary* detector and
Gemini's x/y only a fallback (`gemini_led_crops` on grid-collapse) + a patch
(`reconcile`/swap). But every carpet/turf/low-contrast failure this session was
**Hough garbage + Gemini right**, and we keep re-deriving "trust Gemini's x/y" one
patch at a time. Gemini supplies a position for *every* button, so the natural
design is **Gemini-anchored, Hough-refined**: place one crop per Gemini button at
its x/y; snap to a nearby Hough circle for the exact centre/radius when one exists;
else use Gemini's position + edge radius. That makes phantoms **structurally
impossible** (you never crop where Gemini sees no button) while keeping Hough's
precision where it helps.

**Why it's a hypothesis, not a patch.** It makes us fully dependent on Gemini's
*count* (over/undercount propagates directly — the new prompt's anti-hallucination
rules, §4.4 companion, are the precondition), and the anchored crop's quality for
CLIP is unproven. So: **measure before flipping.**

**The shadow (shipped 2026-07-12, measurement-only, zero extra cost).** The
reconcile match already *is* the A/B comparison — covered buttons are ones Hough &
Gemini agree on, the match distance is how far Gemini's centre is from Hough's,
misses are Gemini-only, unmatched crops are Hough-only. `plan_reconciliation` now
emits a per-lot `gemini_anchored` summary, logged to the `det_gemini_anchored_json`
Sheet column:

| field | reads as |
|---|---|
| `snap_px_median` / `snap_frac_median` | how tight Gemini's centre is vs Hough's (as px and as a fraction of a radius). **Small ⇒ Gemini can anchor the crop.** |
| `n_agree` | buttons both found (the snap sample) |
| `n_gemini_only` | Hough missed — anchoring would **ADD** these (join to confirms: are they real?) |
| `n_hough_only` | Hough circles no Gemini backs — anchoring would **DROP** these (the phantoms) |

**First real datapoint** (example-3 white-carpet 5-lot): `snap_frac_median 0.072`
(Gemini's centres ~6px from Hough's, 7% of a radius), `n_gemini_only 1` (the blue
Hough missed), `n_hough_only 1` (the carpet phantom). i.e. on this lot anchoring
would add the blue, drop the phantom, and place the 4 agreed buttons essentially
where Hough did. Promising, but n=1.

**Measure "how often is Gemini's x/y correct?" against the FINAL decision.** Each
shipped crop carries its source and its associated Gemini slogan (`crop_to_slogan`),
and `confirm_log` carries the outcome per crop, joined on `job_id`+`crop_num`. So
over a crawl: of Gemini's positions, how many map to a crop that *confirmed* to a
real button (correct) vs none (Gemini hallucinated) vs a real button with no Gemini
position (Gemini missed). That precision/recall of Gemini's x/y against confirmed
truth is the go/no-go for the flip.

**Signals to watch for defaulting to Gemini x/y (the "over time" goal).** low
`snap_frac_median` (tight positioning); high `n_hough_only` correlated with
`det_mask_coverage` high / turf-carpet backgrounds (Hough phantoms cluster there);
`n_gemini_only` buttons that consistently confirm (Hough's misses were real). When
those hold on a background class, that class should **default to Gemini x/y** — the
first concrete step toward the flip, ahead of a full switch.

**Next step (not yet built):** once the shadow shows the agreement holds, add a
`GEMINI_ANCHORED` flag that actually *ships* the anchored layout for an A/B crawl,
so the confirm-rate comparison is downstream-real, not just positional.

## 4.9 The flood gate overfit its own calibration set: dense lots ARE a flooded mask — FIXED (2026-07-15)

The §4.2 lesson applied to the §4.1/4.3 guard itself.  A clean dense lot (11
large Mellon-1984 buttons on tan cardboard, operator-reported) came back as
eleven full-width projection strips: Hough had found a PERFECT 11/11 set
(radius std 2.6, zero rejections, every centre on a button — verified by
running the real detector in-session), and `_guided_mask_floods` REFUSED it
because the mask read 58% > 50%.  But 11 buttons at r≈85 on a 644×800 frame
cover ~50% of it *by themselves* — the "flood" was the buttons.  The gate was
calibrated on turf 68% vs case1's 30% with nothing dense in between (§4.2:
six examples is not a distribution — this time the GUARD was the overfit
small-N feature).

**Fix (SHIPPED, both repos, same §4.2 shape — an independent on-target check
before the destructive action):** before refusing an accepted guided set, ask
whether the circles EXPLAIN the mask: `_circles_explain_mask` = fraction of
mask foreground covered by the accepted circle disks.  Dense-Mellon measures
**0.834**; turf/carpet by area arithmetic sits ~0.1–0.3 (a flooded background
vastly exceeds its circles).  `FLOOD_EXPLAINED_MIN = 0.60` splits them with
wide margins; `_flood_refusal_decision` is pure and unit-tested, a failed or
erroring check degrades to the shipped refusal (never a silent accept), and
`guided_flood_explained` is logged per lot.  Scoped to the whole-acceptance
refusal fork only — the deficit-fill branch (starved Hough, §4.1 turf) is
unchanged, because an incomplete circle set under-explains by construction.
Verified: dense-Mellon restored 11×1-grid → hough 4×3 11/11 (buttonmatcher
AND ebayscout parity on identical bytes); all 15 prior fixtures + gate tests
unchanged (35 pass); the lot is committed as `dense_mellon_11.png` with a
guided regression test locking hough-path + all 11 centres.


## 4.10 The hole-inversion ate a good mask: slogan-text blocks read as "button holes" — FIXED (2026-07-15)

Same class as 4.9 — a rescue path replacing a good result — reported as a
"confusing" 6-lot failure: 6 blue Citizens buttons on white speckled paint
came back as 4 offset projection rectangles with two buttons uncropped.  Run
in-session: the `blue_only` mask was GOOD (mask-scale prior r_est=107,
conf=0.98) — but the **dark-on-light hole-inversion** replaced it.  The
multi-line slogan-text blocks inside each button are enclosed holes, and
after the morphology close they pass the circularity/area filters: 15
"circular button-holes", cov 0.043, r~21.  Hough on the text-speck mask found
1 circle, the fill filter (against the same broken mask) killed it → 2×3
projection with 2 cells dropped as "background-only" → the 4 offset rects.
The inversion's guard premise ("holes cannot occur when buttons ARE the
foreground") was refuted — text holes are exactly that; the existing
synthetic test only covered THIN specks, which the filters do drop (§4.2:
synthetics are small-N too).

**Fix (SHIPPED, both repos):** `HOLE_INVERT_MIN_COVERAGE = 0.08` — the kept
holes must cover ≥ 8% of the frame before the inversion may replace the mask
(the same 8% plausibility floor the mask variants already use).  Measured:
real buttons-as-holes (dark_on_white_13) = **0.157**; the text-hole failure =
**0.043** — ~2× margin both ways.  A sub-floor holes mask now means "leave
the mask alone".  Verified: the 6-lot restored 4-offset-rects → hough 2×3
6/6 (and unguided healed too: garbage → 6 @ `scale_first`), buttonmatcher +
ebayscout parity on identical bytes; dark_on_white_13 still inverts; full
battery 41 green.  Fixture `blue_on_white_text_6.jpg` + a real-shape
text-block unit test lock it.

**Pattern note (4.9 + 4.10, one session):** both failures were *rescue paths
firing on lots that did not need rescuing* — the flood refusal discarding a
perfect Hough set, the hole-inversion discarding a confident mask.  When a
lot fails confusingly, check the §4.7 heuristic first (did we discard a good
Gemini read?), then this one: **did a rescue/fallback OVERRIDE a good primary
result?**  The telemetry tells: a confident upstream signal (`mask_radius_
conf` 0.98, `det_raw_hough` == expected with tight radius std) followed by
`detector_used=grid`/`projection` or a `+holeinvert`/refusal tag.


## 4.11 Two more doors into the projection-strips failure — the flood floor overfit AGAIN, and the fused band under the saturation trigger (2026-07-16)

Operator report: "a lot of the same errors in /sort" — full-width strip crops.
Both lots run through the real detector in-session; two distinct mechanisms,
both now fixed and fixtured:

- **CCB-11 on dark wood — the 4.9 fix's own §4.2 event.**  Guided Hough found
  every button (12 raw, 11 kept, radius std 2.9) and the flood gate refused
  them: mask 61% (the wood leaks into the blue range), circles explained only
  53% < the 0.60 floor.  The explained-RATIO was calibrated on ONE positive
  case (dense-Mellon 0.83) and conflates "leaky mask" with "circles on
  background".  **Fix: judge the RESIDUAL** — mask area OUTSIDE the circles
  as a fraction of the frame (dense-Mellon 0.10, CCB 0.30 → accept;
  navy-carpet ~0.56, turf ~0.58 → refuse; `FLOOD_RESIDUAL_MAX = 0.42`, ~0.14
  margins both ways).  Restored 11/11 hough; carpet margins re-verified in
  the pure tests.
- **Mellon-13 on a white envelope — the fused band below the trigger.**  The
  envelope passes the white range → one fused sheet at **72% coverage, just
  UNDER the 0.75 saturation-fallback trigger** — so no rescue fired, Hough
  found 0 of 13, and the count-guided projection shipped 13×1 strips.
  Lowering the trigger blindly was rejected (healthy dense lots live at
  0.58-0.61 — thin margins).  **Fix: the starved-Hough fused-mask retry** —
  only when pass-1 finds under 30% of `expected` AND coverage sits in the
  0.50-0.75 band, rebuild with the SAME satfallback variants and re-run
  Hough once (`_fused_mask_fallback`, tag `+fusedretry_*`).  Gated on the
  demonstrated failure of the current mask (§4.2), so a working lot can
  never switch.  On the real lot: blue variant (34% coverage) → 12 circles +
  white-rescue recovers the white Fiesta button = **13/13** (the whitepass
  earning its keep on exactly its designed case).

Fixtures `ccb_darkwood_11.jpg` + `mellon_envelope_13.jpg` lock both; battery
43 green; buttonmatcher/ebayscout parity verified on identical bytes.
**Operator-verified live 2026-07-16:** both original problem photos re-run
through `/sort` on the deployed build — fixed.
**Meta-lesson (now twice):** every constant calibrated on one positive
example WILL meet its counterexample; prefer quantities whose accept/refuse
populations separate by construction (residual area) and rescues gated on
the primary path's demonstrated failure (fused retry) over threshold
tuning.


---

# Part V — slogan auto-confirm signals (Logger_14 dual-run, 2026-07-15)

*Data: Logger_14 — the operator's dual-run batch (same buttons through the
Gemini pipeline and `/sort`), 731 gradeable buttons / 69 wrong-#1 rows. Full
working analysis: `buttonmatcher/log_analysis.md` (Logger_14 layer). Method:
replay every confirmed button's match-time leaderboards against
operator-reviewed truth; price every candidate rule by wrong autos, not
coverage.*

**Confirmed**

- **gap_only (raw #1→#2 gap ≥ 0.15) — third independent validation:**
  222/222 correct, **452/452 cumulative** across Logger_11/12/14. Flipping
  `BUTTONMATCHER_GAP_ONLY_LIVE=1` is justified; raises `/sort` auto coverage
  of the Gemini-certified set from 23.3% → 43.8% with zero code.
- **The raw gap is edition-blinded; the slogan-level gap is the fix.** Gap to
  the first candidate with a *different normalized slogan* (edition siblings
  crowd the top and crush the raw gap without contesting the slogan).
  `slogan_gap ≥ 0.12`: 327 fires, 0 wrong (worst wrong row = 0.0956, so
  0.12 keeps a real cushion; 0.10 cleared this batch by only 0.004 — hold it
  for a second clean batch). Cumulative union at 0.12 → 52.6% coverage.
- **ref_sim separates right from wrong at entry level — but only as a second
  signal** (the VISION §5 calibration question, first real read since the
  #116/#50 fix). Two-signal combo `slogan_gap ≥ 0.05 AND ref_sim ≥ 0.90`:
  +42 confirms, 0 wrong, and the arms veto each other's failure modes —
  wrong rows passing the gap arm read ref_sim ≤ 0.802; wrong rows passing
  the ref arm are visual near-twins (≤ 0.888) with slogan_gap ≤ 0.0093.
  The full ladder (0.85-score ∪ gap_only ∪ slogan_gap ∪ combo) certifies
  **68.9% of what `gemini_auto` certifies, 0 wrong slogans in 731**.
- **The twin guard is load-bearing for score-based auto TODAY:** 4
  right-slogan/wrong-year edition twins score above the live 0.85 bar
  ("MSU Green With Envy" at 0.941). Every certified wrong-year case in the
  batch (13) was an edition twin visible to the registry (`fam_size > 1`).
  Slogan-level certification keeps the edition picker; no rung outranks the
  blocks. (Cross-sport block vetoed 0 correct rows — it costs nothing.)

**Refuted**

- **"ref_sim is an independent signal as logged."** 74% of leaderboard
  entries have ref_sim *identical* to `image_score` (median |Δ| 0.0003); it
  diverges on a minority of rows and only there adds information. Never use
  it alone (best solo zero-wrong threshold cleared the worst wrong row by
  0.002 — noise).
- **"A score/gap/ref boost can fully match Gemini."** 3.6% of `gemini_auto`
  confirms had the truth at CLIP rank 2–6 (unreachable by any #1-certify
  rule), and 35 typed rows had the truth in no leaderboard (reference
  coverage gaps, Phase 4b). The reader keeps the residual.

**Validated on Logger_15 (2026-07-15 batch, 256 reviewed rows) — VERDICTS**

- **`slogan_gap ≥ 0.12`: LIVE.**  Second independent clean batch — 121/121
  (cumulative **448/448** across Logger_14/15) — satisfying its documented
  gate.  Flipped 2026-07-15 (source `auto_slogan_gap`, kill switch
  `BUTTONMATCHER_SLOGAN_GAP_LIVE=0`, annotated-image status pass mirrored,
  both blocks still win, the unvalidated all-one-slogan snapshot never
  fires).
- **`ref_combo` (sgap ≥ 0.05 AND ref_sim ≥ 0.90): REFUTED at these
  thresholds — permanent shadow.**  Its first validation batch produced a
  wrong fire: "A&M: Remember the Nittany Lions" carried **ref_sim 0.986**
  against a "Here Come The Voluntears" button (sgap 0.057) — a visual twin
  WORSE than the 0.968 wrestling pin.  ref_sim alone can hit ~0.99 on the
  wrong button; the combo stays measurement-only (`SLOGAN_GAP_SHADOW
  rule=ref_combo` lines) unless a future calibration finds a safe shape.
  The shadow-first discipline (§4.2) caught this before it cost an
  inventory error.
- **`gap_only` (raw ≥ 0.15): fourth clean batch** — 85/85 on Logger_15,
  cumulative **537/537**.
- **Deep-agreement tiers: first live day.**  31/233 `gemini_auto` confirms
  (13.3%) arrived via the new tiers — 10 deep-pool (truth at leaderboard
  rank 4-10) + 21 DB-direct (truth on NO year-folded board row at all) —
  vs a 0.7% deep share and ZERO off-board in pre-fix Logger_14 (the
  attribution control).  Typed entries fell 35 → 2 per batch; "I-Oh-Was"
  auto-confirmed.  No `correction` rows logged against any deep-tier
  confirm.  The residual typed class is structural: puns Gemini reads in
  normalized form ("Voluntears" as "volunteers") — agreement cannot fire
  on a normalized mismatch; a fuzzy-agreement tier is the candidate lever
  if volume warrants.
- **Stage-B accrual:** gated `auto`+`scale_first` vs Gemini count 13/13
  exact on the day's feed (streak continues).

**Newly instrumented (2026-07-16) — printed-year + visual-final shadow**

- **`printed_year`** (Gem prompt field, parser strict 1960-2035): scenario-B
  repeated-slogan disambiguation now prefers the button's own printed year
  marker over the photo's majority era (`source=gemini_printed_year`), and
  the buttonmatcher twin guard auto-confirms the matching edition instead of
  demoting when the marker matches exactly one family member (kill switch
  `BUTTONMATCHER_PRINTED_YEAR=0`; a non-unique or out-of-family read never
  resolves).  Targets the 91-per-batch `edition_pick` tap class — visual
  arbitration cannot do this job (`edition_shadow` agrees with the human
  only 76%, n=88).  Also the year-axis audit ruler: label records ×
  confirm_log measures year-selection error against physical evidence.
- **Visual-final shadow — VERDICT (Logger_18, 47 flips on 473 reviewed
  rows): REFUTED as a resolver, CONFIRMED (inverted) as a veto.**  Acting on
  the flip would have fixed 8 wrong #1s but committed 37 wrong answers, and
  the inter_sim dissimilarity gate did NOT separate them (fixes at
  0.66–0.91, the one break at 0.58 — the "different-looking years are safe"
  hypothesis fails).  But the flip EVENT is a powerful wrongness detector:
  **P(#1 wrong | flip) = 94% vs 11% baseline**, and no score-based auto ever
  fired on a flip row — so the flip now VETOES all score-based auto-confirm
  rules (`_visual_veto_enabled`, default ON, kill switch
  `BUTTONMATCHER_VISUAL_VETO=0`; Gemini-agreement paths unaffected — 31/47
  flip rows were correctly rescued by agreement).  Zero observed coverage
  cost; pure downside protection.


---

# Part VI — the text-blocked pun slogans (Logger_14 layer 2, 2026-07-15)

*Operator question: why do "I-owa Doubt It" / "I-O-Wouldn't" / "I O Won't" /
"I-Oh-Was" / "Stuck In a Rut" never rank top-3 even when Gemini reads them
correctly?  Full working analysis: `buttonmatcher/log_analysis.md` (Logger_14
layer 2).  Method: leaderboard replay against operator truth + code trace +
fixes verified by replaying the real shipped functions over the batch.*

**Confirmed**

- **CLIP text-side deficit is real and phrase-level.** These puns' own-crop
  text_score reads 0.35–0.44 vs the batch own-crop truth median 0.671
  (n=698) — bottom ~5% — while their image/ref side is fine ("I-O-Wasn't":
  best-in-board image 0.853 + ref_sim 0.853, ranked 10).  Mechanism: one raw
  punctuated string per slogan into CLIP, cosine ~0.22–0.24, squashed by the
  `normalize_slogan` [0.15,0.35] window.
- **Year-folded leaderboards create within-year shadowing.** One row per
  year (best slogan per year) means "I-owa Doubt It" 1995 is eclipsed by
  "Michigan Impossible" 1995 at EVERY depth — no top-N widening alone can
  surface it.  The agreement pool additionally sat at the trimmed top-3 in
  buttonmatcher only (ebayscout has always passed 10).
- **The typed rescue was tokenizer-broken for apostrophe puns.**
  "wasn't"→wasn+t meant typing "I o wasnt" scored 0.067; hyphen-only
  "I oh was" scored 1.148.
- **Fixes verified by replay:** deep agreement pool (top-10) + DB-direct
  tier (Gemini read is a known DB slogan, conf ≥0.85) + apostrophe-safe
  tokenize → **10/10 Logger_14 family rows resolve `gemini_auto` with
  correct slogan AND year** (7 required typing before).  Kill switch
  `BUTTONMATCHER_GEMINI_DEEP_AGREE=0`; `matched_rank` logs the stratum.

**Refuted**

- "STOPWORDS/rarity penalize all-stopword puns" (i/oh/was aren't stopwords;
  rarity only adds, capped 0.04).
- "Twin registry or key normalization shadows the family" (distinct keys).
- "Reference coverage gap" (ref_sim 0.64–0.85 where charted).
- "A deeper top-N alone fixes it" (within-year shadowing survives any N —
  the DB-direct tier was required; replay proved 3/10 → 10/10).

**Newly instrumented / pending validation**

- Deep-pool + DB-direct precision per `matched_rank` stratum accrues in
  confirm_log from the next batch; any wrong deep auto → flag off.
- `BUTTONMATCHER_TEXT_VARIANTS` (default OFF): punctuation-normalized CLIP
  text variants, max-per-year additive.  Enable after A/B run clean; judge
  on family own-crop text_score (~0.4 → 0.55+ expected) and no new wrong
  #1s.  ("Stuck In a Rut" gets no variant — unpunctuated; its rescue is the
  agreement tiers.)

**Layer 3 (2026-07-15) — the per-slogan baseline advantage: CONFIRMED, centering shadow SHIPPED**

- **Confirmed: slogans carry a de-facto text advantage independent of the
  crop.**  Per-phrase background text_score (mean over appearances where the
  phrase is NOT the truth, n≥3) spans **0.34–0.80 across 515 phrases** in
  Logger_14 — a "hot"-embedding slogan ("Lady Lion Proud" 0.80) starts every
  contest up to +0.46 text_score (+0.23 overall) ahead of a "cold" one
  ("Deny Lehigh" 0.37) before any crop evidence.  This is the attractor
  disease ("Penn State Pins To Win" topping 17/72 listings, 2026-05-30)
  quantified, and the driver of the within-year shadowing above.
- **The correct normalization axis is per-SLOGAN, not per-year:** center each
  row's cosine on that slogan's own cross-crop baseline (within-year
  normalization on a single crop cannot tell "hot embedding" from "actually
  matches").  Precedent: the ref_sim CENTERED adjustment (2026-07-03
  "Plaster Pitt") is the same move for reference similarity.
- **Log-replay effect is positive but the test is structurally limited:**
  re-ranking within logged top-10 boards moves truth@#1 94.5% → 95.5%
  (17 improved / 10 worsened / 464 same).  It cannot see the cases centering
  should help most (truths shadowed OFF the board), and top-10-only baseline
  estimates are biased — the honest verdict needs the live shadow.
- **VERDICT (Logger_18, n=478): REFUTED as a live-formula change.**
  Centered vs raw on healthy rows: 394 same, 19 better, **65 worse**;
  truth@#1 423 raw vs 386 centered.  The de-facto advantage is real, but
  the "hot" baselines evidently encode useful prior signal (frequency /
  reference density) — subtracting them costs more truths than it saves.
  The column keeps logging (costless) but the live formula stays.  Phase
  4e closes REFUTED.
- **Shipped (measurement only): `rank_centered`.**  Baselines = mean cosine
  of each text row vs the ENTIRE reference bank, one matmul at hydration
  (`_recompute_text_baselines`, fail-open); `build_centered_leaderboard`
  (byte-shared match_logging.py) ranks each crop with centered text; the
  confirmed year's rank lands in the appended `rank_centered` confirm_log
  column.  Live ranking untouched.  **Decision gate:** flip only if centered
  beats raw at scale on confirmed truths (including off-board ones), and
  only WITH a recalibration of every score threshold (0.85 auto, green,
  gap rules) — they are all calibrated to today's distribution.
---

# Part VII — the shifted-lot mass-wrong-auto incident: unanchored associations (2026-07-17)

## The incident ("1979 front", job 822d38f1, /pipeline)

The pipeline auto-confirmed nearly every button wrong on one photo AND
auto-confirmed blank-bag crops — the operator's annotated render showed the
circle grid displaced (circles on empty bag, three real buttons uncovered).
The detect_labels record gives the full measured mechanism:

1. **Detection degraded but count-plausible.** `hough+blob`, scale via
   `sweep_fallback`, mask_coverage 0.55.  Gemini localized a clean 4×3 grid of
   12 buttons; detection also produced 12 circles — but **three of them sit on
   blank bag** (1.8–2.1×radius from ANY Gemini point) and **three real buttons
   got no circle** (Turtle Soup, Can the Juice, Wave Good-bye).
2. **The count matched, so nothing was recovered.** deficit = max(0, 12−12) = 0
   — the three phantoms filled the count and suppressed recovery of the three
   misses (the documented deficit-cap blind spot, §4.6: the fill-gated swap is
   the intended counter, but fill can't act on a degraded/flooded mask).
3. **Unlimited nearest-neighbor association papered over the hole.**
   `associate_slogans(max_dist=None)` pairs every orphaned slogan with SOME
   crop: the three uncovered slogans attached to the three blank-bag crops at
   **2.6× / 4.2× / 6.6× radius**.  Every correct pair on the same lot measures
   **≤0.72×radius** (median ~0.14; fleet-wide `det_gemini_anchored_json`
   snap_frac_median ≈ 0.07).  The separation between right and wrong is a
   factor of ~4 at the closest approach — a huge margin.
4. **The DB-direct agreement tier then auto-confirmed them.** It trusts a
   high-confidence Gemini read with NO CLIP corroboration (by design — it
   exists for slogans CLIP never surfaces), so a blank crop + a wrong-neighbor
   slogan sailed through as `gemini_auto`.
5. **A separate telemetry bug hid the evidence.** `unmatched_crop_indices`
   (reconcile's phantom list) was logged WITHOUT being remapped through the
   reading-order permutation, so the label sidecar's per-circle
   `gemini_backed` flags were shifted — a blank-bag phantom logged as backed,
   a real button as unbacked.  Training labels from renumbered lots carried
   scrambled backing flags.

## CONFIRMED: physical anchoring separates right from wrong associations

An association is *anchored* when Gemini's point sits ON the crop it would
confirm: `dist ≤ 0.75×radius` (`gemini_geometry.assoc_anchored`, fail-open on
missing dist/radius).  Margins measured on the incident batch:

| population | dist/radius |
|---|---|
| correct pairs, incident lot (n=9) | 0.10–0.72 |
| correct pairs, sibling lot "1977 front" (n=12, incl. 1 recovered) | 0.06–0.38 |
| fleet-wide snap_frac_median (det_gemini_anchored_json) | ≈0.07 |
| wrong-neighbor pairs, incident lot (n=3, all blank crops) | 2.6–6.6 |

The sibling lot (same batch, healthy detection) shows the gate passes every
correct association untouched — zero false positives on the data in hand.

## Fixes shipped (2026-07-17, both repos)

- **Anchoring gate** — each crop→slogan association is stamped `anchored` in
  both pipelines; `gemini_resolve.gate_ok` now requires it, so an unanchored
  pair can NEVER auto-resolve (it still surfaces as a boosted suggestion —
  blocks demote, they don't hide).  Telemetry: `n_unanchored` + a per-lot
  ANCHOR_GATE print.  Kill switch `BUTTONMATCHER_ANCHOR_GATE=0`.
- **DB-direct tier hard-skips unanchored associations** — the one tier with no
  CLIP corroboration gets no candidate rows at all for an unanchored crop.
- **Label-sidecar fix** — `unmatched_crop_indices` now rides the reading-order
  permutation, so `gemini_backed` flags land on the right circles again
  (buttonmatcher only; ebayscout's pipeline never renumbers).

## Root cause CONFIRMED on the real detector (raw photo, this session)

The operator supplied the raw photo (2160×3840: 12 buttons on a WHITE plastic
bag, incl. one white button — "Wave Good-bye").  Rerunning the exact
`/pipeline` detection path reproduced the failure class end-to-end:

- Hough found only 8; the radius-correction pass added 3 and the blob-buster
  added 1 distance-peak **on the bag** → 12 circles, two on blank bag, with
  Can the Juice + Wave Good-bye (white-on-white) missed.
- The white-inclusive mask flooded on the white bag (coverage 0.55), so the
  flood residual check read "dense lot" and — the known §4.6 blind spot —
  **the fill-gated swap could not fire: phantoms score high fill on a flooded
  mask.**  deficit 12−12 = 0 → nothing recovered.
- Association pinned the two orphaned slogans on the blank crops at 3.67× and
  5.15× radius; the anchoring gate flagged exactly those two and passed all
  ten correct pairs (max correct 0.69×).

## Anchor-gated recovery — the swap's flooded-mask replacement (SHIPPED 2026-07-17)

An unanchored association is itself the recovery evidence fill can't give: a
crop no Gemini point explains, holding a slogan no crop explains.  When that
slogan's point is ALSO clear of every final crop center (> median_r — the
plan_reconciliation coverage notion, so a sloppy-but-correct pair can never
double-count) and Gemini was confident (>= SWAP_MIN_CONFIDENCE, the swap's own
trust gate), `reconcile_with_gemini` synthesizes a crop at the point (the
deficit-miss recipe) and re-associates.  **No crop is dropped** — the phantom
stays as a manual card the anchoring gate already demoted, so a wrong fire
costs one extra card, never a lost button.  Replayed on the raw photo: all 12
real buttons end anchored (the two recovered at dist 0), the two blank crops
end associationless (manual), n_unanchored 0.  Kill switch
`BUTTONMATCHER_ANCHOR_RECOVERY=0` (ebayscout: `EBAYSCOUT_ANCHOR_RECOVERY`).
Telemetry `n_anchor_recovered` + a RECONCILE ANCHOR_RECOVERY print.  Rollback
trigger: any anchor-recovered crop confirmed wrong or blank.

## Still open
- **Count-consistency is logged but unused**: both lots in the batch carried
  `count_inconsistent: true` (Gemini declared 11, listed 12).  A miscount
  gate (downgrade autos when Gemini's own list disagrees with its count) is a
  candidate second signal, but on the sibling lot the 12-slogan list was
  correct and the count wrong — gating on it would have cost 12 good autos.
  Leave as telemetry until data says otherwise.

## The DUAL incident — "1987 front" (job efb99c29): Gemini's frame stretched (2026-07-17)

Problem two, same symptom, INVERTED root.  1979-front was detection wrong /
Gemini right; 1987-front is detection (mostly) right / **Gemini's y-frame
wrong**: it reported the 4×3 grid's rows at 19/48/76% of image height, but the
real rows sit at ~21/38/55% — the photo's bottom half is empty table and
Gemini stretched the layout over the full frame (x-columns matched exactly).
Consequences in the live sidecar: rows 2-3's points landed 80-170px below
their buttons, and deficit recovery synthesized crops at the STRETCHED points
— two blank-table crops that arrived with dist-0, anchored-by-construction
associations ("Irish Eyes Are Crying", "Lions' Pride") and auto-confirmed.
Position-trust inverts every guard built for the 1979 class: the anchoring
gate can't veto a crop synthesized AT the (wrong) Gemini point, and anchor
recovery actively makes it worse (replayed: 5 crops synthesized at stretched
points).  Precedent: §4.5's 0-100-vs-0-1000 coordinate-scale bug — same
disease, continuous instead of discrete.

## Frame fit — reconcile the coordinate FRAME before trusting positions (SHIPPED 2026-07-17)

`gemini_geometry.fit_frame_map`: cluster each axis into row/column centers on
both sides (the reading_order 1.3×median_r recipe), enumerate every
order-preserving assignment of Gemini clusters to detected clusters, fit a
per-axis line (slope sanity 0.4-2.5), and score every x×y candidate pair by
ANCHORED one-to-one pairs produced.  Applied in `plan_reconciliation` before
ANY position is consumed — coverage, deficit recovery, swap, association,
anchoring gate, anchor recovery all heal from the one insertion — and only
when the best fit beats identity by >= 2 anchored pairs (healthy lots keep the
raw frame; replayed 1979-front: identity kept, unchanged output).  Rim-point
radii are measured in the corrected frame (a mixed-frame distance would
inflate the crop).  Replayed on the live 1987 geometry: fit y' = 0.598y+72.3,
anchored 2→8, all 3 deficit recoveries land on REAL buttons, the white
"Lions' Pride" button is recovered by the anchor-recovery pass at its true
position, and the only leftover is the y=689 table phantom — unanchored,
demoted to a manual card (or dropped by the fill swap when the mask
cooperates).  Kill switch `BUTTONMATCHER_FRAME_FIT=0` (ebayscout:
`EBAYSCOUT_FRAME_FIT`).  Telemetry: `frame_fit` in reconcile telemetry + a
RECONCILE FRAME_FIT print.  Rollback trigger: a frame-fit lot whose
confirmations show the map was wrong (watch any `applied=true` lot's confirms
closely in the next Logger export).

---

# Part VIII — the white-on-white miss: detection is resolution-fragile, grid geometry is not (2026-07-18)

## The Mildcats/Minnesota lot (/inventory, user typed 12)

Operator typed **12** into `/inventory`; the annotated result numbered **11**
and dropped the 12th circle into empty paper below the buttons.  The missed one
was the single PURE-WHITE button ("Minnesota Go-Pher Cover") on white paper.
Not a count bug — traced end-to-end with the real detector on the raw photo:

1. `expected = count` for a typed count (main.py:4295) — no decrement.  (The
   only "count − 1" in the code is the /pipeline `min(gem_total, localized)`
   cap, which does not apply to a typed /inventory count.)
2. The white-on-white **saturates the colour mask** (coverage 0.77) → blue-only
   hole-filled fallback (0.29), which is BLIND to white buttons.
3. `white-rescue` (Hough on the image gradient + rim support) recovers white
   buttons — but it is **RESOLUTION-FRAGILE**.  Same code, same photo, only the
   input size changed:

   | input size | found | Minnesota |
   |---|---|---|
   | raw 4032px / jpeg re-encode | 12 | ✅ |
   | 1600 / 1200 / 800px | **11** | ❌ |
   | 1000px | 12 | ✅ |

   The pure-white rim survives a single big INTER_AREA downscale but is lost in
   a two-step resample (Slack pre-downscale → the 800px working frame), so
   white-rescue recovers 2 of 3 whites and the faint Minnesota loses the
   deficit-capped race.  The leftover 12th slot then lands by grid math in
   empty paper.

## CONFIRMED: the grid gap is a resolution-independent signal

The accepted 11 circles still form a clean 4-column lattice with one empty
INTERIOR cell exactly where Minnesota sits.  The grid geometry shows the hole
even when no rim survives — the operator's own diagnosis ("if it had forced
right in the gap it would have found it").

## Grid-hole force-fill — SHIPPED (2026-07-18, both repos)

`detect._grid_hole_cells` (pure, byte-shared with ebayscout
detect_pipeline.py): from the per-row circle groups, infer K column centres
(K = fullest row) and return empty cells that are (a) empty, (b) FLANKED left
AND right in their row, (c) in a column occupied by another row.
`detect_buttons` force-fills those cells up to the deficit when the guided
count is still short — geometry, not rim visibility.  Guards against the
1979/1987 "synthesise in empty space" lesson: **interior cells only** (a
genuinely-absent trailing/leading button in a short row is never invented),
regularity guard (any off-grid circle → fail closed), guided path only, capped
at the deficit.  A forced crop is a **review card, never an auto-confirm**, so
worst case is one extra card.  Kill switch `BUTTONMATCHER_GRID_HOLE_FILL=0`
(ebayscout `EBAYSCOUT_GRID_HOLE_FILL`); `grid_hole_fill` diag telemetry + a
per-lot print.  Fixture `white_on_white_minnesota_12.png` (800px) reproduces
the 11-miss with the switch off and the 12-recovery with it on; 7 pure unit
tests cover the interior/trailing/irregular guards.

## Complementary (not shipped): the resampling path itself

The root fragility is that detection runs at ≤800px and a two-step downscale
kills faint rims.  A mitigation — feed detection the FULL-res original (one big
INTER_AREA step) rather than a Slack-pre-shrunk copy — would help white-rescue
directly, but it depends on the image-fetch path and is fragile; the grid-hole
fill is the durable fix and covers the case regardless of resample path.

---

# Part IX — matching resolution: CLIP crops from full-res vs the 800px detection frame (EXPERIMENT, 2026-07-18)

## Motivation

Tracing the resize path (log_analysis / Part VIII) surfaced a second, higher-
leverage lever than the white-on-white miss.  The image passes through three
tiers: original → ≤2200px working image (INTER_AREA) → ≤800px detection image
(INTER_LINEAR).  **Both detection AND CLIP matching run on the ≤800px tier** —
the crops handed to `match_all_crops` are cut from the detection image
(main.py: `image_bgr = prep["img"]`), so a button is only ~140px across and
CLIP UPSCALES it to its 224px input (an upscaled blur).  The ≤2200px working
image is otherwise used only to re-cut reference crops (`_staging_crop_jpeg`),
never the live match.

Hypothesis: matching on full-res crops (~360-400px, DOWNSCALED to 224 — real
detail instead of an upscaled blur) sharpens the slogan/text embedding, which
is exactly where the pun-family and edition-twin cases are weakest — the core
of "make /sort autoconfirm as good as Gemini".

## What shipped (flag ON by default for the experiment)

`_match_fullres_enabled` (default ON; `BUTTONMATCHER_MATCH_FULLRES=0` reverts)
+ `_fullres_crop_bgr` / `_fullres_match_crops`.  Detection is UNCHANGED (still
≤800px, cheap); only the per-button crops fed to CLIP in `process_grid` are
re-sliced from the ≤2200px working image by scaling each crop's detection-space
`circle_info` up by full/detection (the proven `_staging_crop_jpeg` recipe).
Fail-open per button to the detection crop (an ROI-retry makes the x/y scales
diverge → keep the 800px crop; a bad scale can never DROP a button, only forgo
the resolution gain).  Measured on the Mildcats lot: median match crop
**144px → 399px (×2.8)**.  CPU: one extra crop-slice per button plus larger
CLIP preprocessing — the operator confirmed headroom for this.  Scope:
buttonmatcher `process_grid` (guided /sort + /inventory) only; the /pipeline
match and ebayscout are a follow-up if the experiment wins.

## The risk this experiment is gated on (why it is a flag, not a silent change)

Bigger, sharper crops almost certainly shift the CLIP cosine distribution UP.
Every downstream gate is calibrated to the 800px distribution: the
`normalize_slogan` [0.15, 0.35] window, the 0.85 AUTO floor, `GAP_ONLY` 0.15,
`SLOGAN_GAP` 0.12.  A systematic upward shift can silently push borderline
buttons over 0.85 → NEW WRONG AUTOS — the same failure class as the
DECISIONS.md #12 quantization output-space shift that collapsed all scores.
This is precisely the "tuned/calibrated on one distribution" trap §4.2 warns
about, so it ships behind a switch and is graded before any threshold is
trusted.

## How to grade the 10-lot run (operator)

Run ~10 lots through /sort or /inventory with the flag on, then on the next
Logger export compare against the prior 800px batches (Logger_14-18):

1. **Does it help the target class?** `confirm_log.rank_restricted` of confirmed
   truths — do the pun-family / twin slogans rank #1 more often?  Do the deep
   tiers (matched_rank > 3) shrink?
2. **Did the distribution shift?** `match_log` image_score / slogan_score /
   overall — histogram vs the prior batches.  A visible rightward shift, or a
   spike of near-1.0 overalls, means the thresholds are now mis-calibrated.
3. **The bright line: any NEW wrong auto** (auto_sort / gap_only / slogan_gap
   confirmed to the wrong slogan/year).  Zero is the pass bar; ≥1 → either
   recalibrate every threshold to the full-res distribution FIRST, or set
   BUTTONMATCHER_MATCH_FULLRES=0.

VERDICT: pending the 10-lot export.  If it improves ranks with no distribution
break, promote (and extend to /pipeline + ebayscout).  If it shifts scores,
the win requires a full threshold recalibration, not a free flip.

## First read — Logger_19 (7 /sort lots, 77 confirms, 2026-07-18)

First batch with the experiment deployed.  Cannot 100% confirm the flag was on
(no per-lot marker logged — a gap to fix), but the component signature says it
was, and it is behaving as hypothesised:

- **text_score (the slogan component full-res should sharpen most) rose the
  most: +0.040** (L19 mean 0.659 vs L18 0.619), across the whole distribution
  (quartiles +0.04–0.05).  image_score rose only **+0.012**, overall +0.025,
  ref_sim +0.022.  The text≫image differential is the mechanism fingerprint —
  an easier batch would lift image and text alike; full-res lifts text
  preferentially (small lettering benefits most from resolution).  The pun
  family now surfaces at rank 1 ("SM WHO", "Indi-gestion", "Enough Nois
  Already", "Not Thee...B.C.").
- **Safety bar PASSED: 0 wrong autos on 36 auto-confirms**, and no saturation
  (frac overall≥0.95 flat at 0.01; text_score p90 0.841, not blown to 1.0).
- **BUT the shift is ~uniform, not separation-improving** (rank-1 picks' #1→#2
  gap median 0.080 ≈ L18's 0.071).  So the +0.040 lift pushed more buttons over
  the fixed 0.85 / gap gates — auto rate **33% → 47%** — rather than pulling
  truths further from impostors.  Precision held at N=36, but a uniform up-shift
  means the thresholds are now effectively LOOSER than their 800px calibration:
  the wrong-auto risk grows with volume, and a wrong slogan that used to sit at
  0.82 can now clear 0.85.  This is the DECISIONS.md #12 distribution-shift
  concern materialising as predicted — benign so far, watch it.
- Detection bonus (same batch): two saturated white-on-white lots recovered
  their full count — cc6a0aac 12/12 at mask coverage 0.29, 17e1672a 14/14 at
  **0.09** (white_rec 2 and 6, satfallback+whitepass).  No white-on-white miss.

VERDICT (interim): promising + safe on 7 lots, but confounded (lot selection)
and the up-shift is uniform.  To settle causation: a same-lot A/B
(BUTTONMATCHER_MATCH_FULLRES=1 then =0 on 2-3 identical lots) proves the
text_score delta on identical crops.  Decision pending more volume: if any
wrong auto appears, recalibrate the 0.85 / gap / slogan_gap thresholds to the
full-res distribution BEFORE trusting the higher auto rate — do not just ride
the looser gates.

## SUPERSEDES the first read — Logger_19 SAME-PHOTO A/B: full-res REFUTED (2026-07-18)

The operator re-ran the EXACT SAME photos as a prior /sort batch — a true 1-to-1
control (identical buttons; only the match resolution differs).  Matching 5 L19
lots to their prior twins by confirmed-slogan set and comparing the SAME buttons
(rank recomputed from restricted_top_json, NOT the buggy column below):

- **Truth rank UNCHANGED.** 42 buttons on-list in both: mean rank 1.02 both,
  truth@#1 0.98 both, 40/42 identical (1 better, 1 worse).  Full-res does not
  move where the truth ranks — the thing that decides presentation/auto.
- **Hard slogans NOT surfaced.** 2 slogans moved onto the list, 2 pushed off —
  net zero.  The pun family stayed off-list (SM WHO was even rank-1 at 800px and
  OFF-list at full-res).  The whole premise — full-res sharpens text so the hard
  slogans chart — is false.
- **Only effect: a small ~UNIFORM score lift** (+0.011 paired median overall).
  The cross-batch "+0.040 text_score / +0.025 overall" first read was mostly
  LOT CONFOUND; the true paired effect is ~+0.015 and it does not improve
  SEPARATION (gaps unchanged).  It just loosens the fixed 0.85 / gap gates (auto
  33→47%) — the DECISIONS.md #12 distribution-shift LIABILITY with none of the
  discrimination benefit.

VERDICT: **REFUTED for its goal; default flipped OFF** (kept behind
BUTTONMATCHER_MATCH_FULLRES for future experiments).  The lesson: the first read
trusted a cross-batch score shift AND a broken rank column; the same-photo A/B
the operator set up is what exposed both.  Grade resolution/model changes on
identical photos, never cross-batch score means.

## BUG found while grading: `rank_restricted` is YEAR-based, misleads on typed entries

`confirm_log.rank_restricted = mlog.rank_of(chosen_year, restricted_lb)` and
`rank_of` matches by **year only** (match_logging.py).  So a TYPED slogan that
is off-list but whose year collides with the #1 candidate's year is logged as
rank_restricted=1 — e.g. SM WHO (2024) typed because it was off-list, while the
crop's real #1 was "All Helmet, No Heart" (also 2024) → logged rank 1.  Every
typed_search row in Loggers 16-19 with rank_restricted=1 is suspect; the
headline "rank 1 = would've nailed it" metric and tools/calibrate_from_logs.py
(`rank_restricted=="1"` ⇒ correct) are contaminated for typed rows.
FIX (proposed, focused follow-up): rank by (year, phrase) against the
phrase-carrying leaderboard (restricted_top_json), so an off-list typed slogan
correctly logs rank None; update the calibration tool + tests.  Re-grading
should always recompute rank from the JSON meanwhile.

## The threshold question answered, and the SHADOW deployed for a 100-lot A/B (2026-07-18)

Operator asked the precise question: did full-res push any slogan over the
auto-confirm threshold?  Paired answer on the same buttons (Logger_19):

- **3 crossed the 0.85 score line** (Clam Up Boston 0.848→0.890, Orange ya glad
  0.834→0.854, Birdbusters 0.848→0.877) — all with the CORRECT slogan at #1.
- **5 crossed the full auto decision** (score-or-gap; several via the GAP
  widening — Lions Buck 0.050→0.113, Teddy Bearcats 0.041→0.103), 1 lost
  (Minnesota, still correct #1).  **Net +4 correct autos on 47 buttons, 0 wrong.**

So the earlier "pure liability" framing was too harsh: full-res does not improve
RANK, but it does convert ~4 correct picks into autos via the score/gap lift.
The unresolved risk is whether the same lift pushes a WRONG #1 over the line at
scale — unanswerable on 7 lots.  Hence the shadow.

**SHIPPED: full-res match SHADOW** (`_match_fullres_shadow_enabled`, default ON;
`BUTTONMATCHER_MATCH_FULLRES_SHADOW=0` to disable; skipped when the live flag is
on).  The ≤800px match stays LIVE and authoritative; the full-res crops are
matched in PARALLEL and their top-10 logged to the new `match_log.fullres_top_json`
column (measurement only, no decision touched; fail-open; doubles CLIP cost per
lot, operator-approved).  Grade over ~100 lots by joining `fullres_top_json` to
`restricted_top_json` on the same row: per crop, does full-res change the
confirmed slogan's rank/score and its would-auto verdict — and crucially, **how
many WRONG #1s does full-res push over 0.85 that 800px did not**?  Decision:
promote to live (with threshold recalibration) only if the correct-auto gain
clearly beats any wrong-auto cost across the 100 lots.

## ebayscout addendum — the SAME shadow on the Gemini pipeline (flag-gated, 100-lot data run, 2026-07-18)

**Why extend it to ebayscout.**  buttonmatcher's shadow (above) accrues data
only on the human-driven `/sort` path.  ebayscout's Gemini pipeline is a
DIFFERENT crop provenance — Hough + `gemini_led_crops` + reconciled `rec_crops`
on real crawl lots — so a parallel sample tells us whether the resolution effect
behaves the same on pipeline crops.  This is a scale check, **not a fresh
question**: the same-photo A/B above already **REFUTED** full-res for its goal
(truth rank unchanged; only a uniform score lift that loosens the gates).  Early
data says this will fail on the pipeline too; we run one bounded sample to
confirm at pipeline provenance, then revert.  **Status: OPEN — come back to it.**

**What shipped (ebayscout, measurement-only, DEFAULT OFF).**
`_match_fullres_shadow_enabled()` (`main.py`) gates a parallel match inside
`process_pipeline_lot` (step "5b", right after the live match): each pipeline
crop is re-cut from the ≤2200px working image via the existing
`_stage_crop_fullres` (the same recipe that stages reference crops — it PRESERVES
the live crop's framing and is fail-open per crop), matched a SECOND time with
`match_crops_with_diagnostics`, and its `restricted_top` logged to the shared
`match_log.fullres_top_json` column.  The ≤800px match stays LIVE and
authoritative; the shadow drives NO decision and never raises into the lot
(guarded by `len(crops)==len(circle_info)` + a broad try/except).  It is **DEFAULT
OFF** because the pipeline is the automated `/crawl`/daily path (up to 1000 lots)
and the shadow doubles the CLIP match cost per lot — unlike buttonmatcher's
`/sort` shadow (human-driven, low volume, default ON).

**How to RUN the 100-lot data collection.**
1. Deploy ebayscout from this branch (the shadow code must be live).  (buttonmatcher's
   `/sort` shadow also only emits once its Cloud Run revision is redeployed past the
   `fullres_top_json` column — a stale deploy writes the pre-column 84-col row.)
2. Set the Cloud Run env `EBAYSCOUT_MATCH_FULLRES_SHADOW=1`.
3. Run a plain **`/crawl 100`** (seen-aware ~100-lot pass).  Cost ≈ a normal
   `/crawl 100` PLUS one extra CLIP match per crop.  Do NOT add `?ignore_seen` /
   `?year_crawl` — a plain `/crawl 100` is the entire ask.
4. When the lots finish, **unset `EBAYSCOUT_MATCH_FULLRES_SHADOW` (or set `=0`)**
   so automation returns to single-cost.

**Kill switches — how to turn the whole experiment OFF, in BOTH repos:**

| repo | flag | default | to DISABLE | what it controls |
|---|---|---|---|---|
| ebayscout | `EBAYSCOUT_MATCH_FULLRES_SHADOW` | **OFF** | unset / `=0` | pipeline full-res shadow — ON only during the data run |
| buttonmatcher | `BUTTONMATCHER_MATCH_FULLRES_SHADOW` | ON | `=0` | `/sort` full-res shadow (measurement-only) |
| buttonmatcher | `BUTTONMATCHER_MATCH_FULLRES` | OFF | keep `0` | the LIVE full-res match — REFUTED; never enable without a full 0.85 / gap / slogan_gap recalibration |

ebayscout has **no** live full-res flag — it never matches at full-res on the
live path, only inside this shadow.

**How to GRADE (join `fullres_top_json` ↔ `restricted_top_json` per row).**  Same
bar as buttonmatcher: (1) does full-res change the confirmed slogan's rank?
(expect NO — the refutation); (2) the score/gap lift — how many CORRECT #1s cross
0.85, and crucially **how many WRONG #1s does it push over 0.85 that 800px did
not**; (3) any distribution break in image/slogan/overall vs the prior 800px
batches.  Promote to live only if the correct-auto gain clearly beats the
wrong-auto cost AND every threshold is recalibrated first — otherwise REVERT.

**Full REVERT (when the data confirms the refutation).**
- **ebayscout:** delete `_match_fullres_shadow_enabled()`, the "5b" shadow block
  in `process_pipeline_lot`, and the `fullres_top=` arg in that function's
  `build_match_record` call (all in `main.py`).
- **buttonmatcher:** set `BUTTONMATCHER_MATCH_FULLRES_SHADOW=0` (fast off), or
  delete `_match_fullres_shadow_enabled` + the shadow block in `process_grid`.
  Leave `_match_fullres_enabled` alone (already default OFF).
- The `fullres_top` / `fullres_top_json` plumbing in the shared `match_logging.py`
  is measurement-only and can STAY in both repos (harmless empty column).

---

# Part X — idempotency: every trigger fires at least once (2026-09-09)

*Not a detection hypothesis. This is the engineering error class that has now
produced five separate incidents across the write path, and it recurs because
each one looked like a different bug. Written after the 2026-09-08 55-crop lot;
the evidence for that one is the `Bot Writes` tab, the Logger's `confirm_log`,
and the Slack thread, cross-read against each other.*

## 10.1 The five incidents, and the one shape

| # | What was seen | What it actually was |
|---|---|---|
| 2026-09-02 | 2000 "Take The Steam Out" confirmed twice, 6s apart; the count moved by **one** | read-modify-write race: both writers read the same cached count and wrote `cached + 1` |
| 2026-09-04 | `/inventory backfill apply` died mid-deletion; its own message said a re-run was safe | a bulk repair that was neither atomic nor resumable, **and said the opposite** |
| 2026-09-05/06 | five buttons lost to `[429]`, and the audit rows for some of them lost too | at-most-once write with no retry — the record and the thing it records degraded independently |
| 2026-09-08 | 46 buttons already in the sheet re-posted as review cards under a summary saying they were already written | the whole confirm loop ran **twice**; "already counted" and "the write failed" were the same `False` |
| 2026-09-06 → 09 | 3 of the 49 lots that reached the sheet lost their entire `match_log` batch | the Logger had no retry: one `append_rows`, and a 429 dropped the batch |

Different symptoms, one shape: **an action that is triggered from outside is
triggered at least once, not exactly once** — and the code decided what to do
about the second copy either by accident or not at all. Slack redelivers, an
operator double-clicks a button that has not visibly responded yet, an internal
HTTP kick can be retried, a container can restart mid-lot. The second copy is
not an anomaly to be prevented; it is the normal case to be designed for.

## 10.2 The reusable rule

**Every externally-triggered action gets a second copy. Decide what the second
copy does, in code, at the point where it arrives — and never let "already done"
and "failed" reach the caller as the same answer.**

- **Claim before you work; release on exit, not on completion.** The 2026-09-08
  loop had nothing marking the job as running (`_delete_pipeline_job` only ran at
  the END), so a second click re-entered all 55 crops. The claim must be taken
  before the first side effect. It must also be released in a `finally` and not
  held forever: a run that died half-way leaves work undone, and a deliberate
  second click is then the *recovery*, not the bug.
- **"Already done" is a success, not a failure.** `record_inventory_sheet`
  returned `False` for both "this crop is already counted" and "the write did not
  happen", and the auto path read that single `False` as "the sheet did not get
  this button" — so it demoted 46 already-counted buttons to review cards asking
  the operator to confirm them again. They now return `WRITE_OK` /
  `WRITE_ALREADY` / `WRITE_NONE`. Two states that demand opposite responses must
  never share a return value.
- **Know how long your idempotency key lives, and what its loss costs.**
  `_inventory_written` is in-memory: it deduped perfectly *while one container
  served the lot* — which is the only reason 2026-09-08 did not double-count 46
  buttons — and it dies with the container. Those stale review cards were
  therefore live double-count traps the moment the instance recycled. A
  process-local key is correct only under `--max-instances=1` and only within one
  container's life; say so where it is defined.
- **Retry and dedupe are one design, not two.** Retrying without a key
  double-counts; a key without retries drops. The count write has both (the
  `sheet_retry` ladder plus the ledger). The Logger had the key's protection but
  no retry, so it dropped. Whenever you add one, check the other is there.
- **Read-modify-write on a shared cell is not idempotent.** `cached + 1` is a
  blind set that silently reverts whatever happened in between — another
  instance's write, or a person's edit in the UI. Re-read at write time and apply
  the *delta*, not the total (`rebase_write`). This narrows the race to
  milliseconds; it does not close it, because Sheets has no atomic increment.
- **A bulk repair is one atomic write, or it is resumable — and its failure
  message must never promise a safe re-run unless it is one.** The half-applied
  backfill wrote the folded counts before deleting the orphans, so the partial
  state was the one a replay would double-count.

## 10.3 Audit heuristic — "did this run twice?"

The 2026-09-08 lot was misread for a whole session as *lost* buttons when it was
actually *duplicated work*. Ask this first, before reconstructing anything:

- **A terminal message posted twice.** The "Fix an error?" footer is emitted once
  per confirm loop; the thread had two, **0.14s apart**. One line of evidence,
  and it settles the question — look for whatever message your loop posts exactly
  once at the end.
- **Paired rows seconds apart in `confirm_log`.** Every `gemini_auto` crop in that
  lot is logged twice, ~0.15s apart. `confirm_log` records what the matcher
  *decided*, so a decision made twice is two rows.
- **`skip` rows in `Bot Writes` that rival the `update` rows.** That lot: **55
  updates, 55 skips, 3 errors**. The skips all read "crop already counted in this
  thread" — that is the ledger catching the second pass, i.e. the system telling
  you it ran twice and holding the line.
- **A summary that disagrees with the audit.** The Slack summary still said "47 of
  48 reached the sheet — Button 29 did NOT" hours after button 29 had landed
  (`pick`, 01:40:50, row 697, 4→5). In-memory summaries go stale; **`Bot Writes`
  is the record of what happened to the sheet, and the Slack summary is not.**

The corollary is the one that cost the most time: **a gap in the Slack thread is
not proof of a lost button.** Cards that were clicked are deleted, twin-picker
cards never look like ordinary cards, and the summary can be stale. Reconcile
`match_log` (detected) → `confirm_log` (decided) → `Bot Writes` (written) before
concluding anything is missing. On that lot all 55 crops were counted exactly
once and the sheet needed no correction at all.
# Part XI — the 2026-09 shadow-promotion sweep: four verdicts (2026-09-09)

*Every shadow and every built-but-ungraded flag was graded against its own
stated gate on the 2026-09-07 Logger export. Four fronts reached a verdict and
are closed here. The ones still accruing evidence stay in
`HYPOTHESES_IN_PROGRESS.md`; the register spanning both is `LOGGER_FRONTS.md`.*

## 11.1 Full-res matching (front A1) — REFUTED, third independent read

**Closes the Part IX experiment.** The question was whether matching the crop at
≤2200px instead of the ≤800px detection frame produces better #1s or more
correct auto-confirms. The gate Part IX set was explicit: *promote only if
truth@#1 and net-new correct autos beat ≤800px at scale with **zero new wrong
autos***.

Graded on the 2026-09-07 export — n=196 paired confirmations out of 310
instrumented crops, the largest read the front has ever had:

| | ≤800px (live) | ≤2200px (shadow) |
|---|---|---|
| #1 identical | — | 195 / 196 |
| truth@#1 | 188 | 189 |
| new correct autos | — | +6 |
| **new WRONG autos** | — | **+1** |
| correct autos lost | — | −2 |

The one wrong auto is the whole verdict: `1994 "Eye Don't Think So"`
auto-confirmed as its punctuation twin `1997 "'Eye' Don't Think So"`. The gate
named zero, so the front fails on its own terms — and it fails on the same
failure class (punctuation twins) that A2 exists to handle, at higher
resolution, which is the opposite of the mechanism full-res was supposed to
supply.

**It is also unreachable at scale.** The shadow only ever runs on `/sort`,
`/inventory` and `/scout`. The Gemini pipeline path is **92.5% of volume** and
never had it, so even a positive read would have bought a win on 7.5% of the
fleet.

Two earlier reads agreed and are superseded by this one: refuted live on
Logger_19 (7 lots, same-photo A/B — Part IX "SUPERSEDES the first read"), and
neutral-to-negative on the Logger_21 paired A/B (n≈100, 90/93 identical,
−1 truth@#1).

**Done 2026-09-07.** `BUTTONMATCHER_MATCH_FULLRES_SHADOW` now defaults to `0`;
the second full-res encode and match no longer run. Per the retirement rule,
**the producer stopped, the column did not**: `fullres_top_json` keeps its
positional slot and writes `[]`, exactly what it already carried on the 3,860
rows where the shadow never fired. No header change, no workbook rebuild.

**What is NOT affected.** The `/reference` staging crop still cuts confirmed
crops from the full-res working image — `_staging_crop_jpeg` is gated on
`BUTTONMATCHER_STAGE_CONFIRMS` alone and is pinned by
`tests/test_reference_staging_crop.py`. Full-res is refuted *as a matching
resolution*, not as a source for reference photos.

**Do not re-propose** without a full recalibration of `AUTO_RESOLVE_THRESHOLD`
/ `GAP_ONLY` / `SLOGAN_GAP` first, and not at all until the shadow can reach
the pipeline path.

## 11.2 Gemini-x/y crop anchoring (front B6) — REFUTED as a blanket anchor; the instrument STAYS

**Closes §4.8.** The proposal was to anchor crops on Gemini's x/y instead of
Hough's centres, fixing grid-fallback mis-centring. §4.8's own revisit
condition was: *only gated on low `snap_frac` AND `n_agree ≈ n_gemini` — and
there, by definition, there is little left to fix.*

The 2026-09-07 export meets that drop condition outright. Across 480 lots
carrying Gemini points: **n_gemini 3132, n_agree 2984 (95.3%)**, and
`snap_frac_median` has a median of **0.075** (p90 0.310). Hough and Gemini
already agree on 19 of every 20 buttons, and where they agree the centres are
within 7.5% of a radius. So blanket anchoring is **dropped**.

The earlier read (2026-07-19, 99 Gemini lots pooled L16/17/18/20/21) reached
the same place by a different route, and explains *why* the residual 30% is not
an opportunity: it is dominated by lots where **Gemini is the untrustworthy
one** — `agree=0` lots where Gemini read 1 button and Hough read 23 (anchoring
would delete 22 real buttons), and frame-distortion lots at `snap_frac` 0.764,
the §4.8 incident class. The outcome join is the tell: of 24 lots where
anchoring would ADD a "missed" Gemini button, only **2** had a human
`missed_button`. Anchoring is most needed exactly where Gemini is least
trustworthy.

**The logging stays on** — this corrects the first pass of the sweep, which had
it queued for retirement:

1. `gemini_anchored` is a dict assembled over values the reconcile **already
   computes** (`covered`, `median_r`, `unmatched_*`). It costs one
   `json.dumps` and no extra pass, matmul or encode. There is no producer to
   stop.
2. `snap_frac_median` is the calibration the **LIVE** `_anchor_gate_enabled()`
   cites for its 0.75×radius threshold — its docstring reads "fleet-wide
   snap_frac_median ≈ 0.07", and this export reads 0.075, still on target.
   Retiring the column would remove the only running check on a shipped gate to
   save nothing.

**The DROP half survives as B7.** `n_hough_only` (185 unbacked circles on this
export) is a real phantom signal — 9 of 21 `n_hough_only>0` lots coincided with
a human `not_a_button` pooled L16–L21. That value belongs to the on-mask
phantom dup-drop front, and reaches it through `det_gem_unmatched`. B6 gives up
the ADD half only.

## 11.3 TTA weak-crop second pass (front D1) — REMOVED, ungradable by construction

Re-matching crops whose #1 landed below `RED_THRESHOLD` with test-time
augmentation. It carried a flag (`TTA`, default off) and shipped code, and was
never A/B'd — **and never could have been**, which is the finding worth
recording:

- It had **no shadow column**, and it changed the live answer when enabled. No
  export could grade it without shipping it first.
- Unlike the rerank (11.4) it **cannot be replayed offline**. Re-cropping and
  rotating changes the pixels, so a logged leaderboard cannot be re-scored
  against it. There is no path from stored data to a verdict.

The prize was small independently: the sub-`RED_THRESHOLD` trigger fires on
**41 of 1,416 confirmed crops (2.9%)**, of which 32 have a wrong #1.

**Done 2026-09-07.** `_tta_enabled`, `_tta_variants` and the weak-crop retry
block removed from `main.py`. No column ever existed, so no schema change.

**The idea is not dead — its aim was wrong.** Pointing the same machinery at
**low-GAP** rather than low-score crops survives as front A15, which records the
recipe for rebuilding it shadow-first. The lesson generalizes: *a lever that
changes the live answer and has no shadow column is not an experiment, it is an
unreviewed change.* Build the column first.

## 11.4 The leaderboard is far tighter than the rerank assumed (front D2) — CONFIRMED; weights cut 5×

The two-level reference rerank (`year_score` / `sid_score` / `rerank_delta` per
candidate) shipped behind `RERANK`, default off "until calibrated", and sat
ungraded because its columns are empty (`rerank_json` 0 of 4170, `rank_rerank`
0 of 2010).

"It cannot be graded without turning it on" was **wrong**, and that is the
first finding. `tools/calibrate_from_logs.py rerank` replays the rerank's
*ceiling* offline from `confirm_log` — no flag flip, no deploy — by asking what
a perfectly-informed signal and a maximally-wrong one would each do to the
already-logged leaderboards. Over 1,416 confirmations (1,297 already at rank 1):

| combined bound | deep answers rescued (of 119) | correct #1s flipped (of 1,297) |
|---|---|---|
| ±0.10 (as shipped) | 103 | **536** |
| ±0.05 | 89 | 251 |
| ±0.02 | 60 | 76 |

**41% of correct #1s sit within 0.10 of their runner-up.** The leaderboard is
much tighter than the original hand-picked weights assumed, so the shipped
bound could destroy four correct answers for every deep one it rescued. The
weight was roughly **5× too high**.

**Done 2026-09-07.** `YEAR_WEIGHT` and `SID_WEIGHT` dropped 0.05 → **0.02**
each, with the replay table recorded in the `rerank.py` docstring and a test
pinning the bound. Code and both columns kept.

**Kept, not removed,** because the design is the measurement that would replace
two human clicks: Year Score ("does this crop look like year Y versus the rest
of its era?") is the answer to the bank-era pick (A24), and SloganID Score
("does it look like THIS button versus look-alike peers in other years?") is
the answer to the same-wording reissue stratum (A7/A16). The front stays open
in `HYPOTHESES_IN_PROGRESS.md` for the one step that remains: re-run the replay
against the REAL Year/SloganID scores rather than the perfect-signal proxy, and
if the measured accuracy makes ±0.04 favourable, ship it shadow-first so
`rerank_json` finally fills.

**The reusable half** (compare §4.2): before turning a flag on to grade it, ask
whether the logs already contain enough to replay its ceiling. Two of the four
fronts in this sweep could be settled from stored data alone; the one that
could not (11.3) was deleted for exactly that reason.

---

# Part XII — "tiny circle syndrome": Hough detects the printing on the buttons (2026-09-09)

*Reported by the user as a persistent, recognisable failure — a lot photo comes
back with small circles drawn on the letters, the bank logo and the year rather
than on the buttons. Method: instrument the REAL detectors (spy on every
`cv2.HoughCircles` call and on `_score_solution`'s inputs), reproduce on the
user's own photo and on the 26 committed fixtures, then measure the fix on the
same battery. Nothing here is a mental model; every number below came out of a
run in this session.*

## 12.0 TL;DR

**Cause — three compounding defects, not one.** The multi-scale sweep searches a
~4× radius range, so it *does* find the round printing on each button (letter
bowls of o/e/g/0/9, the Mellon/Citizens/`cb` logo roundel, the two-digit year)
plus the half-radius accumulator ghost inside a real rim. Every downstream
filter then **passes** those sub-button circles, and the pass-scoring function
**rewards** them.

**Confirmed on the user's photo:** at the 1400px scan frame the loose pass
returned **98 circles for 24 buttons**, with the median radius collapsed to
**52px against a true 102px** — i.e. the contaminated set's own "consensus" was
the half-radius ghost, not the button.

**Fix — a tiny-circle guard**, two pure rules in `detect_scale.py`
(`is_contained`, `dominant_radius`/`cohort_band`) applied by `_drop_subfeatures`
in `detect.py`/`detect_pipeline.py` (guided) and `image_proc.py` (scan).
Purely subtractive, off by `*_TINY_GUARD=0`.

**Measured:** total |scan crops − truth| over the 26 fixtures **251 → 199**;
total crops 310 → 236; scan-path precision 0.579 → 0.595 with **recall
unchanged** (22 TP / 14 FN in both arms — no real button was lost). The 18-test
fixture battery and the manifest snapshot lock are **unchanged**.

## 12.1 The three defects, and why each one alone looks harmless

| # | Stage | What it does with a letter bowl inside a button |
|---|---|---|
| 1 | fill-ratio filter | **passes at ~1.0** — a small disc inside a blue button is entirely "blue", so it scores *better* than any real button, whose rim and background bite into the disc |
| 2 | overlap dedup | **passes** — rejection is `0.7 × min(r_cand, r_accepted)`, i.e. 0.7 × the *tiny* radius, so anything more than a few px off-centre survives |
| 3 | inner-circle removal | **passes** — needs the centre within `0.3 × r_big`; a logo low on the face or a year at the top sits further out |
| 4 | radius consistency | **not run** in ebayscout scan mode, deliberately (it would prune a size-outlier needed button) |

Defect 1 is also a *selection* defect: `_score_solution`'s `fill_mean` term
(weight 0.40) is computed over exactly these circles, so the pass that finds the
most printing gets a better score for it.

The buttonmatcher **unguided** path was already largely immune — it applies a
0.7–1.3× median band plus `_collapse_concentric` — which is why the syndrome
shows up in production on the **ebayscout scan path** (`/crawl`, the daily
scan), the one with no radius filter at all. The guided path's exposure is
narrower but real: the truncation to the user's count ranks survivors by
`fill_ratio`, and by defect 1 a letter bowl outranks every real button, so
printing can **displace** buttons from the count.

## 12.2 The signature is the radius spread, not the count

Every button in one lot is the same size, so a healthy accepted set has
`r_max/r_min` ≈ 1.0–1.3 (`wood_pale_on_dark` 1.05, the user's lot 1.12,
`dense_mellon` 1.17, `ccb_darkwood` 1.26). Diseased sets sit at 3.5–6.4×:

| fixture | truth | scan crops before | spread before | after | spread after |
|---|---|---|---|---|---|
| `banded_quad_4` | 4 | **86** | 6.43 | 35 | 6.00 |
| `case1_wood_glare_37` | 37 | 46 | 5.50 | **31** | 2.78 |
| `case5_frame_display_13` | 13 | 14 | 6.20 | 11 | 5.64 |
| `dark_on_white_13` | 13 | 15 | 3.93 | 14 | 3.93 |
| `white_on_white_minnesota_12` | 12 | 7 | 1.78 | 6 | 1.18 |
| `cast_mellon99_13` | 13 | 4 | 4.14 | 3 | 1.27 |

`banded_quad_4` is the reminder that the guard is not a cure-all: the banded
(blue/white/blue) faces mean the true rim is never detected at all, so 35 of 86
survive and none of them is a button. Banded fragmentation stays its own
disease (Part I).

## 12.3 Two rules, and the ordering between them is load-bearing

**(a) Containment.** A circle whose centre lies inside a larger accepted
circle's disc is printing ON that button. Buttons lie flat; their centres cannot
be inside one another. This is the same geometry as `_fill_veto_reason` check
(a) — which the fill-veto applies to deficit-fill *proposals* only, explicitly
never to the primary Hough set. The primary set is exactly where the syndrome
lives, and the veto's own docstring names the gap it was leaving: *"the
pre-existing 0.7 × min(r1,r2) overlap dedup … lets a SMALL phantom fully inside
a big correct circle survive today."*

**(b) Cohort band.** Once a clear majority of the set agrees on a radius
(`dominant_radius`, modal not median), drop circles outside 0.55–1.8× of it.
Deliberately looser than the guided path's 0.7–1.3×: this is a syndrome guard,
not a uniformity filter, so a genuinely odd-sized button still survives — that
recall worry is exactly why scan mode had no radius filter in the first place.
When there is no dominant radius, `cohort_band` returns None and the set is left
alone.

**Containment must run first.** Fed a raw pass where sub-features *outnumber*
buttons, the modal radius picks the wrong cluster and the band would delete
every real button — on the user's loose pass the raw median was 52px, the ghost.
Containment removes sub-features structurally (they sit inside the buttons that
carry them), which took that pass from **98 → 32** circles and moved the
dominant radius onto the buttons (r*=106, support 0.78). Only the remainder,
now a minority, ever reaches the band. `test_dominant_radius_needs_containment_to_run_first`
locks this ordering.

## 12.4 Three placement mistakes, all caught by measurement

Recorded because all three looked obviously correct and all three made
things worse:

1. **Filtering inside each Hough pass, before `_score_solution`.** Pruning a
   pass makes it look *more* radius-coherent, which can hand a noise-heavy pass
   the win. Measured: `case3_turf_herky_2` went from 1 crop to **17** (16 of
   them turf), and scan precision fell 0.870 → 0.524. The guard now runs
   **only on the already-selected set**, so pass selection is bit-for-bit
   unchanged and the guard is purely subtractive.
2. **Running it before the blob-buster.** A smaller set trips the blob-buster's
   `len(cleaned) < expected` trigger and it refills with distance-transform
   proposals. Measured: `case5_frame_display_13` went 14 crops → **21**. The
   guard now runs **last**, after the blob-buster, so it has the final word on
   what gets cropped.

3. **Letting the two stages run once, in order.** Containment goes largest-first,
   so a giant phantom (a glare ring spanning several buttons) is accepted as an
   anchor, swallows every real button whose centre falls inside it, and is only
   *then* deleted by the band — the buttons are gone and nothing was gained.
   Found by auditing every circle the guard removed rather than by reading the
   code: on `case1_wood_glare_37` a 55px phantom ate three 24px circles sitting
   at the dominant radius (r*=29). The stages now **iterate** — off-band circles
   leave the pool and containment is redone without them — which rescues all
   three (scan crops 28 → 31, total |crops − truth| 202 → 199).

*The reusable half:* a filter that improves a set's internal quality score can
change which candidate set is selected, and that second-order effect can swamp
the first-order cleanup. Put purely-subtractive guards after every selection and
every deficit-fill, never inside them — and when two subtractive rules compose,
check that the first cannot destroy evidence the second would have vindicated.

## 12.5 The audit: every circle the guard removes

The count metric alone cannot answer "is this helping?" — a lot going from 14
crops to 11 could be three phantoms removed or three buttons lost. So every
removal across the 26 photos was enumerated, rendered and inspected:

- **74 circles removed in total**, all on the scan path. The guided path was
  **untouched on all 26 photos** — `detect_buttons`' own median band and
  `_collapse_concentric` already cover these lots.
- **18 of the 26 photos are bit-identical** with the guard on or off. The
  removals concentrate in three: `banded_quad_4` (51), `case1_wood_glare_37`
  (15), `case5_frame_display_13` (3).
- Of the containment removals, the median circle is **0.44× the radius of the
  circle containing it** (max 0.85×); exactly one was the same size as its
  anchor, i.e. a duplicate detection of that same button.
- The 7 band removals are two giants (1.9× and 3.25× the dominant radius) and
  five circles at 0.34–0.52× of it.
- Visual inspection of all eight photos where the guard acted: every removed
  circle is printing on an already-detected button, a duplicate of one, or a
  phantom spanning several. The single-drop lots are the clearest —
  `white_on_white_minnesota_12` loses a circle inside the already-detected
  "Don't Volunteer for Lion Duty"; `granite_glare_13` one inside "Knock 'Em
  Seedless"; `cast_mellon99_13` a giant spanning four buttons.

Two caveats stated plainly. The count metric is **meaningless on lots where
detection misses everything** — on `case5_frame_display_13` the scan path finds
zero real buttons in either arm (maroon-on-black Citizens buttons the colour
mask cannot see), so its 14 → 11 is fourteen phantoms becoming eleven. And the
fixtures are committed at the **800px guided working frame**, while production
scan runs at up to 1400px; the user's own photo was measured at six sizes from
500px to 1600px with no change either way, but the fixture corpus does not
exercise full-resolution scan.

## 12.6 What is locked

- `tests/test_detect_scale.py` (shared, byte-identical) — the pure rules,
  including the ordering contract and a regression built from the radii actually
  measured on the user's photo.
- `ebayscout/tests/test_image_proc_tiny.py` — the scan path end to end on a
  **code-drawn** lot (no binary fixture): blue discs printed with white letter
  bowls and a logo roundel, blurred so the loose/standard pass wins. Guard off
  reproduces the disease (21 crops for 20 buttons, radii 21–109); guard on
  returns exactly 20 at radii 70–109. The "still reproduces" assertion means a
  future change that makes the fixture healthy fails loudly instead of quietly
  testing nothing.
- `buttonmatcher/tests/test_detect_fixtures.py` — a battery-wide invariant: no
  guided crop may sit inside another guided crop. It passes with the guard off
  today (the guided path's median band and `_collapse_concentric` cover these
  particular lots); it is a forward guard, not evidence of the fix.

## 12.7 Not fixed here

The sweep still *searches* down to `0.30 × base_r` (floor 9px), so the tiny
circles are still found — they are removed afterwards rather than never
proposed. Narrowing the sweep is the cheaper fix but it trades away recall on
dense lots, where `base_r` (derived from a 4×3 grid hint that is wrong for a
37-button lot) is far too large. The real repair is Layer 1 from Part I: a
trustworthy radius estimate would let the sweep be one seeded window instead of
four. Until then the guard is the medication, not the cure.

## 11.5 Reference quality metric: resolution is NOT the dominant term (front C2) — REFUTED

**The question.** `_ref_quality_score` was sharpness-first (Laplacian variance),
which is not comparable across resolutions: a tiny thumbnail can post a high
variance and dodge the "weakest ref" flag entirely. The standing proposal was to
make resolution the dominant signal. It sat BLOCKED from 2026-07 because it was
framed as needing an operator decision on direction rather than a measurement.

**What settled it.** RS-02 (2026-09-15) made the floor measurable instead of
arguable: the absolute `MP_FLOOR_PIXELS = 50_000` was replaced with
`MIN_SHORT_SIDE = 160` taken from the decoded image's real short side, and
`plan_at_cap_decisions` began naming the reason each candidate was refused —
but only when a floor ACTUALLY blocked a swap, never for a crop that was going
to a human anyway.

**The live run, 2026-09-17.** 177 candidates reached review across 119 shelves.
Every one of them was refused for `review:within_margin`. Zero
`review:below_size_floor`. Zero `review:below_quality_floor`. Zero
`review:no_ref_to_displace`.

**Verdict: REFUTED.** Once size is measured on the short side rather than on a
pixel count, it refuses nothing — so promoting it to the dominant term would
change no decision the flow actually makes, and would demote the one term that
does (the composite margin). The old defect was real; it was a defect in HOW
size was measured, not in how heavily it was weighted, and RS-02 fixed it.

**What this does not say.** It does not say the composite is well-calibrated —
front C8 shows the opposite, that it is 45% a sameness test. It says only that
the resolution question is closed and should not be reopened as a weighting
argument.

# Part XIII — the 2026-09 shipped-watch sweep: seven closings (2026-09-12)

*The complement of Part XI. That sweep graded the fronts that were still
**paying** for an ungraded instrument — the shadows. This one grades the
fronts that had already **shipped** and were sitting at `SHIPPED-WATCH`,
which cost nothing to run and everything to leave unread. Seven reached a
verdict and are closed here; the other ten stay on watch with their next
reading named in `SHIPPED_WATCH_REVIEW.md`. The register spanning both is
`LOGGER_FRONTS.md`.*

**Why this pool settles them.** Every fix below shipped on or before
2026-07-19. The 2026-09-07 export covers 2026-07-19 → 09-07: **4,170
`match_log` rows over 637 images**, and 2,468 `confirm_log` rows of which
458 are `gemini_count` bookkeeping and **2,010 are real confirmations**
(390 human-sourced). So the whole pool is a batch none of these was tuned
on — the §4.2 condition, met by the calendar rather than by construction.

**Two counting rules every reading below obeys**, both learned the hard way
in §1 of the review:

- **Detection facts are per image.** `match_log` has one row per crop, so an
  80-button sheet contributes its one mask path 80 times. Every detection
  number here is pinned to `crop_num = 1`: **637 images**, not 4,170 rows.
- **Tap and type rates are per real confirmation** — 2,010, not the 2,468
  rows that include `gemini_count` bookkeeping.

**Nothing was promoted and nothing was retired.** `SHIPPED-WATCH` already
means live in production; these fixes have been running since July. No code
changed in this sweep. What changed is the record: seven fronts move to
`SETTLED-CONFIRMED` / Stage 6 and stop being watched.

## 13.1 Football pre-filter split (front A11) — CONFIRMED, gate met on a fresh batch

**Closes the 2026-07-02 basketball-lot incident.** That lot auto-confirmed as
football visual twins — 5 wrong AUTOs — and forced the auto-confirm half of
the split. The gate: *score-only AUTO is blocked whenever the unrestricted
(shadow) #1 is a different, non-Football candidate.*

Graded on 1,435 confirmations carrying both leaderboards:

| | reading |
|---|---|
| score-only autos in the pool | **63** (`auto_sort` 38, `auto_gap_only` 24, `auto_slogan_gap` 1) |
| of those, fired against a different non-Football shadow #1 | **0** |
| boards disagree at #1 | 12 of 1,435 (**0.9%**) |
| how each disagreement resolved | human pick ×8, `not_a_button` ×3, `missed_button` ×1 — **never an auto** |

Logger_2 read the disagreement rate at 9% on 2,590 crawl rows; at 0.9% on
confirmations the cross-sport surface is far narrower than feared, and the
gate covers it completely.

**The unrestricted board is now load-bearing and must keep running.** It is
no longer a measurement: `_cross_sport_blocked()` reads it to block the auto
(this front's fix), and `_augment_results_with_nonfootball()` reads it to
offer the winter-sports answer as a 4th picker option. Switching off
`shadow_top_json` would delete the fix, not the instrument. It is earning its
keep in the picker too — the operator took Hockey `Blue & White Chill Thrill`
0.908 over Football `Southern Cal-amity` 0.660, and Men's Basketball
`TTIP PITT` 0.794 over 0.626.

**What is NOT closed.** The entry's "unfiltered-suggestions half remains
open" is **C4's** question — whether the reference shelf fills until the
football filter dissolves into an ordinary prior. On this export C4 is not
accruing (five non-football typed confirms in seven weeks against 1,985
Football), and that is a decision, not a measurement. A11's own gate is met.

## 13.2 Grid-hole force-fill (front B10) — CONFIRMED, no recurrence

**Closes Part VIII.** The finding was that white-on-white detection is
resolution-fragile but the grid *geometry* is not, so a hole in the lattice
can be force-filled even when the button is invisible to the mask. Shipped
2026-07-18 in both repos.

There is no live column that grades this — the front's instrument was the
Mildcats/Minnesota lot and the `ni_est_rows` / `ni_est_cols` / `ni_layout_conf`
triple. Across 637 images and eight weeks the failure class did not recur, and
no reading a further watch could take would say more than that. Closed on
absence of regression, which is the only evidence this shape of fix can
produce.

## 13.3 Hole-inversion coverage floor (front B12) — CONFIRMED, with a thin margin recorded

**Closes §4.10.** Slogan-text blocks inside a button read as "button holes" to
the inversion step and destroyed the mask; the fix was a coverage floor,
`HOLE_INVERT_MIN_COVERAGE = 0.08`, below which inversion is not trusted.

On 637 images, **8 took the `+holeinvert` path and all 8 reached Hough — none
fell to the grid.** The inversion is doing the job it was kept for, and the
floor is not rejecting the lots that need it.

**Record the margin, because it is small.** Four of those eight sat at mask
coverage **0.085** — five thousandths above the floor. The floor is correctly
placed on this evidence but it is not roomy. If inversion ever regresses, that
is the first number to look at, and any change to the floor should be treated
as a threshold move (clear a set it was not tuned on first — §4.2, and B11's
warning that this family of gate has overfit its calibration set twice).

## 13.4 Two-signal reconcile swap (front B14) — CONFIRMED and dormant; stop watching

**Closes §4.6.** A Hough phantom was *suppressing* a real Gemini button; the
fix drops the phantom only when two independent signals agree it is unbacked
**and** off-mask (`detected_fills < SWAP_OFF_MASK_MAX` 0.50), since the risky
action is dropping.

Per image, on 637 lots:

| | reading |
|---|---|
| lots where the swap fired | **5 (0.8%)** |
| lots carrying an unbacked circle — the population it exists for | **65 (10.2%)** |

Working exactly as designed and almost never firing. This is the third read in
a row to say "dormant", and the first to say it per image: **the tracker tab
showed 51 and 698, both per-crop — a 10× inflation on the one front whose
entire question is "does this ever fire?"**

**Stop watching it.** A rule this conservative does not drift, and another
export will report the same thing. Widening the population it can act on is
B7's question (on-mask phantom dup-drop), not this one's — B14 is the proof
that the two-signal shape is safe, and B7 is the proposal to spend that safety.

## 13.5 Deficit-fill over-trust (front B15) — CONFIRMED as doctrine

**Closes §4.1/§4.2.** The turf-cross regression: deficit fill trusted a bad
path and manufactured detections. The fix gated the new path, verified it was
on-target, and fell back.

The path itself is now nearly inert — **3 of 637 lots** took
`hough+deficit` — so there is no rate here worth tracking. The front's real
product was never the path; it was the **reusable rule**: *gate the new path,
verify it is on-target, fall back.* B2's saturation chooser, B11's flood gate
and B17's anchor-gated recovery all shipped under it, and §10.2 carries it as
the general form. A doctrine cannot regress the way a threshold can, and there
is nothing left to read.

**What stays open, elsewhere.** The entry's remaining item — *the gate
restores the prior behaviour rather than solving the underlying trust
question* — is real, and it belongs to B7 and B20 (rim-support union), which
are the fronts proposing to make the underlying signal trustworthy. It is not
a reason to keep B15 on watch.

## 13.6 Frame fit (front B18) — CONFIRMED, no recurrence

**Closes the Part VII DUAL incident** ("1987 front", job `efb99c29`), where
Gemini's coordinate frame stretched and every position derived from it was
wrong. Shipped 2026-07-17: reconcile the coordinate **frame** before trusting
any position.

Like B10 this has no gradeable column — the fix is an ordering constraint, and
the evidence it can produce is the absence of the incident class. Across 637
images the DUAL shape did not recur. Closed on that basis.

## 13.7 Per-button review taps (front B23) — CONFIRMED, rate half

**Closes the count-exact ≠ button-exact question** (lot `1855dcee`: detection
finds the right *number* of circles while one is a non-button and one real
button is missed). The taps `not_a_button` and `missed_button` are what catch
it.

As rates against **real confirmations**:

| | n | `not_a_button` | `missed_button` |
|---|---|---|---|
| 2026-08 | 86 | 4.65% | 13.95% |
| 2026-09 | 1,916 | **0.63%** | **1.10%** |

The standing was `not_a_button` ~1.5–2.5% with the `missed_button` spike traced
to the same root cause as the 1979-front incident (Part VII). Post-anchor-gate
both sit **below** that band and the spike is gone. The August column is the
tail of the incident; September is the system as it now runs.

**One counting note, since it changes the number.** The tracker divided by
every `confirm_log` row, but 458 of 2,468 are `gemini_count` bookkeeping that
no person could have tapped. Pooled it read 0.65% / 1.30%; against real
confirmations it is 0.80% / 1.59%. Both are inside the verdict, but the rate
to quote is the second.

**What stays open, elsewhere.** The front's other half — *each tap is also a
labeled training example for the learned-detection track* — is accrual, not a
rate, and that gate belongs to **C5** (the label harvester). B23's rate
question is answered; C5 carries the accrual.

## 13.8 Text-variant match shadow (front A2) — REFUTED at quorum

**2027-01-01**, BigQuery export (`match_log` 16,729 / `confirm_log` 12,812),
`tools/shadow_quorum.py a2 --replay`: **647 / 250** punctuated-pun
confirmations (205 human-confirmed, 184 distinct pun slogans; 2,392 total
confirmations on variant crops).

While truth at #1 rose `578 → 593` (7 brought onto the board), it **failed
both hard gates**:

- **12 correct-#1 demotions** (gate required 0)
- **3 WRONG new autos** vs 24 correct (gate required 0 wrong):
  - `1991 They're Barely Cats!` (`0.834` live #1, right) → `1991 Collar the 'cats` (`0.853`/`0.852`, **×2**: `643df0f4 #12`, `6946b12f #12`)
  - `1993 PSU-Dances With Wolves` (`0.835` live #1, right) → `1979 We Are Penn State 1979 Nittany Lions [WVU] October 27` (`0.954`, truth dropped to rank 5: `f24e3d54 #5`)
- **15 autos lost** across 8 distinct slogans.

None of the 3 wrong new autos are in `tests/fixtures/answer_errors/manifest.json`.
The clean 2026-09-07 read (`n=64`, 0 demotions, 0 wrong, 0 lost) did not hold
at scale. `BUTTONMATCHER_VARIANT_SHADOW` now defaults to `0` (`variant_top_json`
keeps its column position and writes `[]`).

## 13.9 Within-year slogan margin (front A7) — CONFIRMED (withhold-only at 0.05)

**2027-01-01**, BigQuery export, after fixing `MACHINE_PREFIXES` in
`tools/shadow_quorum.py` to exclude `app_auto` and `audit_*`:
**1,472 / 250** strict human-confirmed within-year rows (`8,539` machine rows,
`180` human rows below `0.05`, `61` distinct years).

Replay on human rows only (`n=1,472`, `507` would auto-confirm; live #1 wrong
on `375`):

| `M` | WRONG autos withheld | Correct autos lost |
|---|---:|---:|
| `0.002 / 0.005 / 0.01` | 0 | 0 |
| `0.02` | 2 | 2 |
| `0.03` | 3 | 2 |
| **`0.05`** | **7** | **2** |

Shipped withhold-only as the `within_year_margin` guard in `auto_gate.py`
(`BUTTONMATCHER_WITHIN_YEAR_MARGIN=0.05`, `0` disables).

## 13.10 No-flip auto-unlock shadow (front A5) — DECIDED-HOLD / RETIRED

**2027-01-01**, Cloud Run `NOFLIP_UNLOCK_SHADOW` logs (Dec 3–12, **70**
events, stopped firing after traffic moved to the Pin State app), joined to
`match_log` / `confirm_log`:

- **69 / 70** matched with `confirm_log` (1 unconfirmed).
- **69 / 69 exact right (year + slogan)** — and **all 69 were already
  auto-confirmed by `auto_ocr`**.
- **0 human rows**, **0 marginal net-new autos**.

The shadow adds no coverage beyond `auto_ocr` and produces zero human-confirmed
rows to price its error cost. `NOFLIP_GAP`, `NOFLIP_OVERALL`,
`noflip_unlock_shadow()`, and its caller/tests were removed.


