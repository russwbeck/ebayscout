"""
match_logging — structured, analysis-grade logging for the button-matching pipeline.

WHY THIS EXISTS
---------------
Google Cloud Run's log viewer is fine for debugging but useless for the thing we
actually want: learning how to *automate* button identification so the human does
less work over time.  To do that we need structured rows we can sort and pivot,
not free-text log lines.  Records are written to a Google Sheet (one tab for
per-crop detection/match data, one tab for human confirmations) so they're
browsable by eye and exportable.

This module is deliberately dependency-light: it imports only the standard
library.  The Sheet write is performed through an injected ``worksheet`` object
(anything with ``append_row`` / ``append_rows``), so the module is fully
unit-testable with no gspread, torch, cv2 or cloud access.  The same file is
copied verbatim into both bots (buttonmatcher, ebayscout — buybot was
decommissioned 2026-07-05) so there is *no delta* in how the slash commands log.

SCALE NOTE
----------
An image produces one row per crop.  ``SheetLogger.log_image_crops`` batches all
of those rows into a single ``append_rows`` call so we make ~1 write per image
(plus 1 per confirmation) rather than one per crop — this keeps us well under
Sheets' write-rate quota for human-driven slash commands.  Every write is
fail-open: a logging failure is printed and swallowed, never raised into the bot.

THE TWO SIGNALS WE CARE ABOUT
-----------------------------
1. Detection: how many circles Hough finds *with* the user-supplied count/grid
   (the number that drives the real pipeline) vs *without any user input* (an
   unguided multi-scale sweep).  Only the with-count result is shown to the
   user; the no-input number is logged purely to measure — and eventually close
   — the gap, so detection can be automated.
2. Counterfactual ("shadow") matching: alongside the restricted result the user
   sees (bank era + Football only), we score the *unrestricted* universe (all
   years, all sports, no filter) and log where the eventually-confirmed answer
   ranks in it.  If that rank is consistently 1, the manual limitations are no
   longer earning their keep and we can automate them away.
"""

from __future__ import annotations

import datetime
import json
import os
import re
import threading
import time
import traceback

# The Sheets write quota is per PROJECT, not per spreadsheet — the live 429 says
# so: "limit 'Write requests per minute per user' ... for consumer
# 'project_number:...'".  So the Logger competes with the inventory sheet for the
# same 60 writes/minute, and under a burst the Logger is what loses: its writes
# had no retry, so a batch that came back 429 was printed and dropped.  Measured:
# 3 lots of the 196 logged lost their whole match_log batch that way, two of them
# in a window that was already returning 429 (2026-09-06 and 2026-09-09).
#
# ``sheet_retry`` is the same ladder the inventory count write uses, kept as ONE
# definition of "is this a rate limit" — gspread has moved its error classes
# around across versions and that judgement must not fork.  This module is
# byte-identical across buttonmatcher (flat layout) and ebayscout (a package),
# so the import has to work both ways; that is all the fallback below is for.
try:                                    # ebayscout: ebayscout/match_logging.py
    from . import sheet_retry as _retry
except ImportError:                     # buttonmatcher: ./match_logging.py
    import sheet_retry as _retry


# --- Configuration -----------------------------------------------------------

SCHEMA_MATCH = "match.v1"
SCHEMA_CONFIRM = "confirm.v1"

MATCH_TAB = "match_log"
CONFIRM_TAB = "confirm_log"


def shadow_pass_enabled() -> bool:
    """The unrestricted counterfactual pass + unguided detection count run on
    every crop by default.

    Set BUTTONMATCHER_SHADOW_PASS=0 to disable them if CPU cost ever bites; the
    rest of the logging keeps working.
    """
    return os.environ.get("BUTTONMATCHER_SHADOW_PASS", "1").strip() not in (
        "0", "false", "False", "",
    )


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


# --- Counterfactual scoring (pure python, unit-testable) ---------------------

TEXT_BASELINE_CENTER = 0.25   # midpoint of the normalize_slogan [0.15, 0.35]
                              # window: centered sims (raw cosine minus the
                              # slogan's own cross-crop baseline, ~±0.10) are
                              # shifted here so the existing normalize/tier
                              # math applies unchanged to the SHADOW ranking.


def build_centered_leaderboard(
    text_sims,
    year_scores,
    text_years,
    text_phrases,
    text_types,
    text_baselines,
    **kwargs,
):
    """build_leaderboard with per-slogan BASELINE-CENTERED text sims.

    Logger_14 layer 3: slogans have wildly different background text_scores
    against arbitrary button crops (measured 0.34–0.80 across 515 phrases) —
    a "hot"-embedding slogan starts every contest with up to a +0.46 text
    head start before the crop is even seen, and a "cold" pun is handicapped
    everywhere (including within its own year, where the year-folded board
    gives its slot to the hotter sibling).  Centering each row's raw cosine
    on that slogan's own baseline (mean cosine vs the reference-photo bank)
    scores the crop-specific EVIDENCE instead of the embedding temperature.

    MEASUREMENT ONLY: this feeds the ``rank_centered`` confirm_log column
    (the counterfactual "where would the truth rank under centered text?"),
    never the live ranking.  ``text_baselines`` is parallel to ``text_sims``;
    on any mismatch or missing baselines the caller should skip the shadow
    (return []), never guess.
    """
    if text_baselines is None or len(text_baselines) != len(text_sims):
        return []
    centered = [float(s) - float(b) + TEXT_BASELINE_CENTER
                for s, b in zip(text_sims, text_baselines)]
    return build_leaderboard(
        centered, year_scores, text_years, text_phrases, text_types, **kwargs)


# --- THE UN-FOLD: a year contributes more than one slogan row -----------------
#
# Every board is folded to one row per YEAR: the text-similarity argmax inside
# that year wins, and the image term is per-year, so a slogan that is not its
# year's best TEXT match has no row on any board at any depth with any image
# evidence.  Measured on outcomes 2026-09-18: 364 of 581 confirmed misses never
# reached the board, and on 183 of them the year was present under a DIFFERENT
# slogan.  `Penn State and Proud of it` 1992 alone holds 28 of those slots.  The
# usurpers average text 0.482 against 0.645 for genuine #1 rows, on an image
# score of 0.841 the truth would have inherited: generic wording with a hot text
# embedding wins the argmax and the year's image score does the rest.
#
# So: emit the winner AND its close siblings.  Same year, same image score,
# their own text score, the unchanged formula.
#
# ONE INVARIANT, and it is what the cost was priced on.  A sibling must never
# outrank its own year's winner.  The rescue was priced as "the truth's row
# lands just under the usurper", costing 4 of 187 correct gap-rule autos at
# M=0.10 — an ADDITIVE change that withholds nothing by itself.  But the rarity
# tiebreaker is per phrase and worth up to 0.04, while a normalized text margin
# of M is worth only 0.5*M in `overall`.  At the measured median margin (0.028 →
# 0.014) a distinctive pun outscores a generic usurper on rarity alone, which
# would change the #1 answer rather than add an option — a live re-ranking
# nobody has priced.  `sort_key` therefore orders each year's rows as a block
# behind that year's winner: years rank exactly as they do today, and a sibling
# lands immediately under the row that displaced it.  Scores are logged honestly;
# only the ORDER is constrained.
#
# Kill switch BUTTONMATCHER_UNFOLD=0.  One shared name in both services, as
# BUTTONMATCHER_SHADOW_PASS and BUTTONMATCHER_LABEL_HARVEST already are — this
# file is copied byte-identical, so it cannot read a different name per repo.

UNFOLD_MARGIN = 0.10      # normalized text distance from the year's winner
UNFOLD_CAP = 4            # rows per year INCLUDING the winner


def unfold_enabled() -> bool:
    return os.environ.get("BUTTONMATCHER_UNFOLD", "1").strip() not in (
        "0", "false", "False", "")


def year_slogan_rows(entries, *, normalize_fn, margin=UNFOLD_MARGIN,
                     cap=UNFOLD_CAP, enabled=None):
    """The rows one YEAR contributes to a board, best text first.

    ``entries`` is that year's ``(raw_text_sim, phrase, type)`` triples.  Returns
    the same triples: the text argmax, then every sibling whose NORMALIZED score
    is within ``margin`` of the winner's, capped at ``cap`` rows in total.

    The margin is on the normalized scale because that is the scale the 0.5/0.5
    blend consumes and the scale `within_year_json.runner_up_margin` was measured
    on — raw CLIP cosines run ~5x tighter (normalize_slogan stretches [0.15,
    0.35] onto [0, 1]), so a margin read off the wrong scale is wrong by 5x.

    Ordering is total and deterministic — normalized score, then phrase — so the
    two services cannot disagree about which sibling was kept.  With ``enabled``
    false it returns exactly one row: the fold, unchanged.
    """
    rows = []
    for raw, phrase, ty in entries or []:
        try:
            rows.append((float(normalize_fn(float(raw))), float(raw),
                         phrase, ty))
        except (TypeError, ValueError):
            continue
    if not rows:
        return []
    rows.sort(key=lambda r: (-r[0], str(r[2])))
    keep = [rows[0]]
    if (unfold_enabled() if enabled is None else enabled) and cap > 1:
        top = rows[0][0]
        for r in rows[1:]:
            if len(keep) >= cap or top - r[0] > margin:
                break
            keep.append(r)
    return [(raw, phrase, ty) for _n, raw, phrase, ty in keep]


def sort_key(row, winner_overall=None):
    """Board ordering that keeps each year's rows together, winner first.

    See the invariant above: a year sorts by its WINNER's overall exactly as it
    does today, and its siblings follow immediately behind it rather than
    floating up past the row that displaced them.
    """
    own = float(row.get("overall") or 0.0)
    lead = own if winner_overall is None else float(winner_overall)
    return (-lead, 0 if winner_overall is None else 1, -own,
            str(row.get("phrase") or row.get("slogan") or ""))


def build_leaderboard(
    text_sims,
    year_scores,
    text_years,
    text_phrases,
    text_types,
    *,
    normalize_fn,
    tokenize_fn,
    rarity_fn,
    stopwords,
    allowed_years=None,
    allowed_types=None,
    top_n=None,
):
    """Score *every* year and return them ranked best-first.

    This mirrors the live ``score_slogans`` formula EXACTLY —
    ``overall = 0.5*image + 0.5*text``, plus the near-certain-text boost
    (``+(text-0.9)*2.5`` when text>0.9), the weak-text penalty (``*0.7`` when
    text<0.3), and the rarity tiebreaker (capped at 0.04) — but, unlike
    ``score_slogans``, does NOT restrict the candidate pool to the dual-signal
    top-6.  That makes it suitable for the counterfactual question "with no
    limitations, where would the right answer rank?" while guaranteeing logged
    leaderboard scores equal the live ones (same weights, boost and penalty).

    Parameters
    ----------
    text_sims : sequence[float]
        Per-slogan CLIP text similarity, parallel to text_years/phrases/types.
    year_scores : dict[str|int, float]
        Per-year best image similarity (already computed for all years).
    allowed_years / allowed_types : set | None
        Optional filters.  Pass None for the fully-unrestricted leaderboard.
    top_n : int | None
        Trim to this many; None returns the full ranking (needed to compute the
        rank of a confirmed year that may sit deep in the list).

    Returns
    -------
    list[dict] with keys: year, image_score, text_score, overall, phrase, type
    """
    by_year = {}  # year(str) -> [(text_sim, phrase, type), ...]
    n = len(text_sims)
    for k in range(n):
        yr = str(text_years[k])
        if allowed_years is not None and yr not in allowed_years:
            continue
        ty = str(text_types[k])
        if allowed_types is not None and ty not in allowed_types:
            continue
        by_year.setdefault(yr, []).append(
            (float(text_sims[k]), text_phrases[k], ty))

    # One row per year became up to UNFOLD_CAP; see year_slogan_rows.
    best_by_year = {}
    for yr, entries in by_year.items():
        kept = year_slogan_rows(entries, normalize_fn=normalize_fn)
        if kept:
            best_by_year[yr] = kept

    results = []
    for yr, kept in best_by_year.items():
        img_score = float(year_scores.get(yr, year_scores.get(_maybe_int(yr), 0.0)))
        _winner_overall = None
        for best_text, phrase, ty in kept:
            norm_text = float(normalize_fn(best_text))
            # Mirror score_slogans EXACTLY so logged leaderboards == live scores.
            overall = 0.5 * img_score + 0.5 * norm_text
            if norm_text > 0.9:
                overall += (norm_text - 0.9) * 2.5
            if norm_text < 0.3:
                overall *= 0.7
            words = set(tokenize_fn(phrase)) - set(stopwords)
            if words:
                bonus = min(0.04 * sum(rarity_fn(w) for w in words) / len(words),
                            0.04)
                overall = min(1.0, overall + bonus)
            row = {
                "year": yr,
                "image_score": round(img_score, 5),
                "text_score": round(norm_text, 5),
                "overall": round(overall, 5),
                "phrase": phrase,
                "type": ty,
            }
            # The year's winner leads its block; siblings follow it.  Recorded
            # BEFORE the row is appended so the winner keys off its own score.
            row["_lead"] = _winner_overall
            if _winner_overall is None:
                _winner_overall = row["overall"]
            results.append(row)

    results.sort(key=lambda r: sort_key(r, r.get("_lead")))
    for r in results:
        r.pop("_lead", None)
    if top_n is not None:
        return results[:top_n]
    return results


def _maybe_int(s):
    try:
        return int(s)
    except (TypeError, ValueError):
        return s


def rank_of(year, ordered_results):
    """1-based rank of ``year`` within an ordered list of result dicts (or list
    of year strings).  Returns None if absent.  This is the headline automation
    metric: rank 1 means the unrestricted pipeline would have nailed it alone.

    NOTE: this matches by YEAR ONLY.  For a TYPED slogan that is off the board
    but whose year collides with the #1 candidate's year, it reports a false
    rank 1 (Logger_19: SM WHO 2024 typed off-list, #1 was "All Helmet No Heart"
    also 2024 → rank 1).  Use ``rank_of_slogan`` against a phrase-carrying board
    (restricted_top / shadow_top) for the confirmed slogan's true rank.
    """
    target = str(year)
    for i, r in enumerate(ordered_results, 1):
        ry = r["year"] if isinstance(r, dict) else r
        if str(ry) == target:
            return i
    return None


def _year4(y):
    """First 4-digit run of a year label (so '1984' and '1984 (Mellon)' match)."""
    digits = "".join(c for c in str(y) if c.isdigit())
    return digits[:4] if len(digits) >= 4 else str(y).strip()


def _basic_norm(s):
    return "".join(c for c in str(s).lower() if c.isalnum())


def rank_of_slogan(year, phrase, ordered_results, normalize_fn=None):
    """1-based rank of the (year, phrase) SLOGAN within a phrase-carrying board
    (``restricted_top`` / ``shadow_top`` dicts), or None if absent.

    Unlike ``rank_of`` (year only), this matches the slogan IDENTITY — normalized
    phrase AND year — so a typed off-board slogan correctly logs None instead of
    a false rank 1 (the Logger_19 rank_restricted bug).  ``ordered_results`` rows
    must carry ``phrase`` and ``year``; ``normalize_fn`` defaults to lowercase-
    alphanumeric.  Fail-open: a malformed row is skipped, not fatal.
    """
    nf = normalize_fn or _basic_norm
    tp, ty = nf(phrase), _year4(year)
    for i, r in enumerate(ordered_results, 1):
        if not isinstance(r, dict):
            continue
        if nf(r.get("phrase", "")) == tp and _year4(r.get("year")) == ty:
            return i
    return None


def trim_top(results, n=10):
    """Serialize the top-n results compactly for logging into a single cell.

    Defaults to the top 10 ("bulk slogan detection"): we want to see whether the
    correct slogan even reaches the front of the line across ALL reference
    images and slogans, and which references/slogans get over-promoted over time.
    """
    out = []
    for r in (results or [])[:n]:
        out.append({
            "year": str(r.get("year")),
            "phrase": r.get("phrase") or r.get("slogan"),
            "overall": _round_or_none(r.get("overall")),
            "image_score": _round_or_none(r.get("image_score")),
            "text_score": _round_or_none(r.get("text_score", r.get("slogan_score"))),
            "type": r.get("type"),
            # Entry-level reference-photo similarity (None when the entry has
            # no reference photos) — logged so the visual-mismatch penalty can
            # be calibrated on confirmed outcomes (Plaster Pitt incident).
            "ref_sim": _round_or_none(r.get("ref_sim")),
        })
    return out


def _round_or_none(x):
    return round(float(x), 5) if x is not None else None


# --- Record builders ---------------------------------------------------------

def build_detection_diag(
    *,
    h,
    w,
    bg_brightness,
    bg_is_white,
    mask_path,
    hough_pass1_count,
    hough_retry_count,
    final_count_user,
    final_count_noinput,
    user_count,
    detector_used,
    n_crops,
    bg_saturation=None,
    noinput_diag=None,
    raw_hough=None,
    circles_rejected=None,
    rejection_rate=None,
    radius_min=None,
    radius_max=None,
    radius_mean=None,
    radius_std=None,
    buttons_per_megapixel=None,
    expected_radius=None,
    mask_components=None,
    # Detection-tuning instrumentation: the Hough params actually used per image
    # (so dense-miss failures trace to minDist/param2) + the radii of the circles
    # the filters REJECTED (so the concentric/glare-ring over-count is visible).
    hough_dp=None, hough_mindist=None, hough_param1=None, hough_param2=None,
    hough_minradius=None, hough_maxradius=None,
    rej_radius_min=None, rej_radius_median=None, rej_radius_max=None,
    # Count-free over-merge signal (log_analysis.md gap 5): raw mask blob count
    # (no min-area filter) + summed per-blob distance-transform peak count —
    # the count-free estimate of how many buttons the mask holds. Drives the
    # dense-lot (defect A) DT-peak blob-split work. mask_coverage is the
    # saturation trigger (defect C): near 1.0 = mask blind, background bled in.
    mask_blobs_raw=None, dt_peaks_total=None,
    # White-rescue rim pass: circles recovered on the image gradient after the
    # colour mask missed them (white-on-white). None when the pass didn't fire.
    white_recovered=None, mask_coverage=None,
    satfb_blue_cov=None, satfb_bright_cov=None,
    # Priority 5: per-stage filter breakdown (how many circles each stage dropped)
    border_removed=None,
    fill_removed=None,
    overlap_removed=None,
    # Priority 4: whole-image quality signals
    edge_density=None,
    brightness_std=None,
    # Where the count/grid came from: "user" (default) | "auto" |
    # "auto_overridden" | "suggest" | "gemini" — the live precision monitor for
    # the auto-detection rollout is the auto_overridden rate.
    count_source=None,
    # Gemini-pipeline reconciliation (Phase 2).  None on the slash-command path
    # (no Gemini JSON); set only for GCS-triggered pipeline jobs:
    #   gemini_button_count  int   Gemini's total_button_count for the photo
    #   n_recovered          int   buttons Hough missed that Gemini x/y recovered
    #   reconcile_misses     list  per-miss telemetry [{slogan, gx, gy, r_px}]
    #   gem_unmatched        int|None  detected Hough circles no Gemini point
    #                                  covered (placement/non-button blind
    #                                  spot); None = match couldn't meaningfully
    #                                  run (unknown, NOT zero unbacked circles)
    #   gem_unmatched_indices list|None  the unmatched crop indices themselves
    #   n_swapped            int   Hough phantoms dropped for a real Gemini miss
    #                              (two-signal reconcile swap: unbacked AND off-mask)
    #   reconcile_swaps      list  per-swap [{slogan, confidence, phantom_x/y/r/fill}]
    #                              — a labeled pool of confirmed Hough phantoms
    #   gemini_anchored      dict  A/B shadow "anchor crops on Gemini x/y vs Hough?":
    #                              {n_gemini, n_agree, snap_px_median/max,
    #                               snap_frac_median, n_gemini_only, n_hough_only}
    gemini_button_count=None,
    n_recovered=None,
    reconcile_misses=None,
    gem_unmatched=None,
    gem_unmatched_indices=None,
    n_swapped=None,
    reconcile_swaps=None,
    gemini_anchored=None,
    # Learned (YOLO) detector against the crops, per lot (rollout step 4):
    #   learned  dict|None  learned_detector.lot_record -- model generation, live
    #                       threshold, its count, the layout that cut the crops,
    #                       and the boxes no crop covered.  None = no reading.
    learned=None,
):
    """Detection diagnostics block.

    ``final_count_user`` and ``final_count_noinput`` are the heart of the
    detection-automation question: the first uses the user-supplied count/grid,
    the second is an unguided sweep with no count.  The delta between them
    measures how much the human's count is still doing for us.

    ``bg_brightness`` / ``bg_saturation`` / ``bg_is_white`` / ``mask_path`` are
    "what the background sampler saw" — logged so we can correlate the sampled
    background against how many circles Hough finds.

    Localization-quality fields (promoted from the DETECT_TELEMETRY print line so
    they're joinable to confirmation outcomes in the Sheet):
        raw_hough          int   total raw Hough output before any filtering
        circles_rejected   int   discarded by margin + fill_ratio + dedup
        rejection_rate     float rejected / raw_hough (high → noisy mask)
        radius_min/max/mean/std  cleaned-circle radius spread (high std → the
                                 crops are size-inconsistent → likely mis-located)
        buttons_per_megapixel    layout density
        expected_radius    int   radius the count IMPLIED (vs the radius actually
                                 found above — if they track, count↔radius are
                                 interchangeable and the count can be derived)
        mask_components    int   connected components in the HSV mask; compare to
                                 the count: ≫ → mask is fragmenting buttons,
                                 ≪ → buttons merged.  Works on the projection
                                 fallback path too (where radius stats are null).

    Per-stage filter breakdown (Priority 5) — how many candidate circles each
    filter stage discarded, so a high rejection rate can be attributed:
        border_removed   int   circles dropped for being outside the image margin
        fill_removed     int   circles dropped for failing the fill-ratio check
        overlap_removed  int   circles dropped by the overlap/inner-circle dedup

    Whole-image quality (Priority 4) — computed on the whole image, not the
    border sample, to characterise the photo independent of any one circle:
        edge_density     float fraction of Canny edge pixels over the whole image
        brightness_std   float std of the HSV V channel over the whole image

    ``noinput_diag`` is an optional dict produced by ``count_circles_unguided``
    (Phase 1).  When provided it is stored under the key ``noinput_diag`` and
    its fields are also flattened into the Sheet row via ``flatten_match_record``.
    Callers that don't pass it receive None — all ni_* Sheet columns will be blank.

    Expected keys in ``noinput_diag`` (all optional — missing → blank cell):
        conservative  int   candidate count from tight Hough pass (high param2)
        standard      int   candidate count from normal Hough pass
        aggressive    int   candidate count from loose Hough pass (low param2)
        selected      int   count chosen by the scoring function
        confidence    float composite quality score of the winning set (0–1)
        layout_conf   float fraction of selected circles fitting the inferred grid
        outliers      int   circles that didn't fit any inferred row or column
        pass_winner   str   "conservative" | "standard" | "aggressive"
        band_removed  int   circles dropped by the unguided 0.7-1.3x median
                            radius band (Phase 3 / defect B)
        concentric_removed
                      int   circles collapsed as concentric duplicates of the
                            same button (Phase 3 / defect B).  Both are 0 when
                            the dedup ran and removed nothing -- a real reading
                            for B4's gate, not a missing one.
    """
    def _i(v):
        return None if v is None else int(v)

    def _f(v, nd=3):
        return None if v is None else round(float(v), nd)

    return {
        "h": int(h),
        "w": int(w),
        "bg_brightness": round(float(bg_brightness), 2),
        "bg_saturation": (None if bg_saturation is None else round(float(bg_saturation), 2)),
        "bg_is_white": bool(bg_is_white),
        "mask_path": mask_path,                       # "blue_only" | "blue_or_white"
                                                      #   (+ "+bgdiff" when the
                                                      #   colour-vs-background mask
                                                      #   also fired on a uniform bg)
        "hough_pass1_count": int(hough_pass1_count),
        "hough_retry_count": (None if hough_retry_count is None else int(hough_retry_count)),
        "final_count_user": int(final_count_user),
        "final_count_noinput": (None if final_count_noinput is None else int(final_count_noinput)),
        "user_count": (None if user_count in (None, "") else int(user_count)),
        "detector_used": detector_used,               # "hough" | "grid"
                                                      #   (+ "+blob" when the
                                                      #   blob-buster split touching
                                                      #   buttons on the hough path)
        "n_crops": int(n_crops),
        # Localization-quality fields (joinable in the Sheet).
        "raw_hough": _i(raw_hough),
        "circles_rejected": _i(circles_rejected),
        "rejection_rate": _f(rejection_rate),
        # Priority 5: per-stage filter breakdown.
        "border_removed": _i(border_removed),
        "fill_removed": _i(fill_removed),
        "overlap_removed": _i(overlap_removed),
        "radius_min": _i(radius_min),
        "radius_max": _i(radius_max),
        "radius_mean": _f(radius_mean, 1),
        "radius_std": _f(radius_std, 1),
        "buttons_per_megapixel": _f(buttons_per_megapixel, 1),
        "expected_radius": _i(expected_radius),
        "mask_components": _i(mask_components),
        # Detection-tuning instrumentation (Hough params + rejected-circle radii).
        "hough_dp": _f(hough_dp, 2),
        "hough_mindist": _i(hough_mindist),
        "hough_param1": _i(hough_param1),
        "hough_param2": _i(hough_param2),
        "hough_minradius": _i(hough_minradius),
        "hough_maxradius": _i(hough_maxradius),
        "rej_radius_min": _i(rej_radius_min),
        "rej_radius_median": _i(rej_radius_median),
        "rej_radius_max": _i(rej_radius_max),
        # Count-free over-merge signal (DT peaks per mask blob) + saturation.
        "mask_blobs_raw": _i(mask_blobs_raw),
        "dt_peaks_total": _i(dt_peaks_total),
        "white_recovered": _i(white_recovered),
        "satfb_blue_cov": _f(satfb_blue_cov, 4),
        "satfb_bright_cov": _f(satfb_bright_cov, 4),
        "mask_coverage": _f(mask_coverage, 4),
        # Priority 4: whole-image quality signals.
        "edge_density": _f(edge_density, 4),
        "brightness_std": _f(brightness_std, 2),
        # Phase 1: unguided multi-pass diagnostics.  None when shadow pass is
        # disabled or count_circles_unguided hasn't been updated yet.
        "noinput_diag": noinput_diag or None,
        "count_source": count_source,
        # Gemini-pipeline reconciliation (Phase 2) — None on the slash path.
        "gemini_button_count": _i(gemini_button_count),
        "n_recovered": _i(n_recovered),
        "reconcile_misses": reconcile_misses or None,
        "gem_unmatched": _i(gem_unmatched),
        "gem_unmatched_indices": gem_unmatched_indices or None,
        "n_swapped": _i(n_swapped),
        "reconcile_swaps": reconcile_swaps or None,
        "gemini_anchored": gemini_anchored or None,
        "learned": learned or None,
    }


def build_match_record(
    *,
    service,
    command,
    mode,
    job_id,
    thread_ts,
    channel_id,
    user_id,
    crop_num,
    check_id,
    detection,
    bank,
    restricted_top,
    shadow_top,
    shadow_enabled,
    rerank_top=None,
    fullres_top=None,
    variant_top=None,
    within_year=None,
    db_direct=None,
    learned_box=None,
    ocr=None,
):
    """One record per crop, written at detection/match time.

    ``rerank_top`` (optional) holds the two-level reference re-rank scores
    (year_score / sid_score / rerank_delta per offered candidate) when the
    BUTTONMATCHER_RERANK path ran for this crop.

    ``fullres_top`` (optional) holds the crop's top-10 leaderboard matched at
    full resolution (≤2200px) — the Logger_19 A/B shadow.  Measurement only;
    the live match/auto-confirm stays on the ≤800px ``restricted_top``.

    ``variant_top`` (optional) holds the crop's top-10 leaderboard when the
    punctuation-normalized text VARIANTS are unioned into the bank — the
    variant-augmentation A/B shadow.  Measurement only; the live match uses the
    un-augmented ``restricted_top`` unless BUTTONMATCHER_TEXT_VARIANTS is on.

    ``within_year`` (optional) holds the competition INSIDE #1's own year — the
    slogans the per-year fold discarded, with their text sims and the winner's
    margin over the runner-up.  Measurement only, and the only column that sees
    that stratum at all: every leaderboard column here is one-row-per-year, so a
    same-year rival is absent from all of them by construction.  ``{}`` when the
    crop produced no results.

    ``learned_box`` (optional) is the learned detector's box on this crop
    (learned_detector.crop_placement): ``{conf, dist, in_frame}``, ``{}`` when
    the model put no box on it, None when there was no model reading.

    ``ocr`` (optional) is the scene-text reading of this crop (buttonmatcher's
    ocr_reader.py): ``{text, slogan, score, agree, year}``, ``agree`` meaning
    OCR's best slogan is CLIP's #1 slogan at any score and ``year`` the printed
    year(s) read, comma-joined.  None when OCR did not run.
    """
    return {
        "schema": SCHEMA_MATCH,
        "ts": _now_iso(),
        "service": service,
        "command": command,
        "mode": mode,
        "job_id": job_id,
        "thread_ts": thread_ts,
        "channel_id": channel_id,
        "user_id": user_id,
        "crop_num": crop_num,
        "check_id": check_id,          # join key → confirmation record
        "detection": detection,        # dict from build_detection_diag()
        "bank": bank,
        "restricted_top": restricted_top,
        "shadow_enabled": bool(shadow_enabled),
        "shadow_top": shadow_top,
        "rerank_top": rerank_top or [],
        "fullres_top": fullres_top or [],
        "variant_top": variant_top or [],
        "within_year": within_year or {},
        # Per-CROP, not per-lot: the pipeline's DB_DIRECT print reports n/13 for
        # the whole lot, which cannot say WHICH crops needed the rescue.  None
        # on every non-pipeline path, where the tier does not exist.
        "db_direct": (None if db_direct is None else int(bool(db_direct))),
        "learned_box": learned_box,
        "ocr": ocr,
    }


def build_confirm_record(
    *,
    service,
    command,
    job_id,
    thread_ts,
    crop_num,
    check_id,
    user_id,
    chosen_year,
    chosen_phrase,
    chosen_type,
    source,
    rank_restricted,
    rank_shadow,
    shadow_leaderboard_size,
    restricted_top=None,
    shadow_top=None,
    typed_slogan=None,
    typed_top=None,
    rank_image_only=None,
    rank_rerank=None,
    edition_shadow=None,
    rank_centered=None,
    auto_rule=None,
    rules_shadow=None,
):
    """One record per user confirmation, written when the human picks an answer.

    ``rank_shadow`` is the key signal: the rank of the confirmed year in the
    *unrestricted* leaderboard.

    ``rank_image_only`` is the rank of the confirmed year by PURE image
    similarity (no text/rarity blend).  It is the apples-to-apples "before"
    baseline for the year-label-vs-slogan-id reference experiment: a confirmed
    answer that ranks well by image alone needs no help; one that ranks deep
    (e.g. crop 1 = 7) is exactly what slogan-level references aim to fix.

    ``typed_slogan`` captures the raw text the user typed (when they corrected a
    bad/missing match by typing a slogan), kept separate from ``chosen_phrase``
    (the database slogan they ultimately confirmed).  It is logged for EVERY
    typed path — typed-search picks, missed-button picks, and skips after a
    typed search — so we can study what humans type vs. what the matcher offered.

    ``restricted_top`` / ``shadow_top`` are the full top-10 leaderboards at
    match time, included here so over-scoring can be analysed without joining
    to match_log.

    ``edition_shadow`` (edition_twins guard, appended column): for a twin-family
    confirmation (source="edition_pick"/"edition_pick_unknown"), the reference-
    photo shadow arbitration computed at match time — which family edition's
    reference photos looked most similar to the crop, e.g.
    {"family_key": "plasterpitt", "shadow_year": 1979, "shadow_type":
    "Basketball", "sims": {...}}. Measurement only (never influenced the
    ranking/auto-confirm); lets confirm_log compare the human's pick to the
    shadow's pick. None for every non-twin confirmation.

    ``rules_shadow`` (appended column, 2026-10-22): buttonmatcher's
    ``photo_rules.evaluate`` on the crop -- what the photo-match rules
    (photo_lead, photo_ocr, twin_year) would have chosen -- plus ``gate``, the
    auto gate's decision and the guards that refused.  Logged beside every
    answer so a week of lots grades the rules from the Logger alone.  {} when
    the service does not compute them (ebayscout).

    ``auto_rule`` (appended column, 2026-10-08): on the audit sample's rows
    (``audit_shadow`` / ``audit_hit`` / ``audit_miss``), the auto source the
    held crop would have confirmed under -- ``auto_ocr``, ``auto_sort``,
    ``gemini_auto``, ``auto_pipeline_*`` ... -- so each rule's precision can be
    graded on its own.  Blank on every other row (an auto row's ``source``
    already names its rule).
    """
    return {
        "schema": SCHEMA_CONFIRM,
        "ts": _now_iso(),
        "service": service,
        "command": command,
        "job_id": job_id,
        "thread_ts": thread_ts,
        "crop_num": crop_num,
        "check_id": check_id,
        "user_id": user_id,
        "chosen_year": str(chosen_year),
        "chosen_phrase": chosen_phrase,
        "chosen_type": chosen_type,
        "typed_slogan": typed_slogan,
        "source": source,                 # pick|manual|dussellbot|other_sports|
                                          # typed_search|missed_button|skip|skip_after_type|
                                          # gemini_auto|gemini_majority|gemini_clip_fallback|
                                          # correction|skip_correction
        "rank_restricted": rank_restricted,
        "rank_shadow": rank_shadow,
        "rank_image_only": rank_image_only,
        "rank_rerank": rank_rerank,
        "shadow_leaderboard_size": shadow_leaderboard_size,
        # restricted_top / shadow_top are the ORIGINAL match-time top-10
        # leaderboards.  They are preserved across typed-slogan / missed-button /
        # Dussellbot rounds so we can always see where the answer ranked first.
        "restricted_top": restricted_top or [],
        "shadow_top": shadow_top or [],
        # typed_top holds the results the user saw AFTER typing a slogan (the
        # typed-search / missed-button / Dussellbot re-rank), kept separate so it
        # never overwrites the originals above.
        "typed_top": typed_top or [],
        # edition_twins guard: see docstring above. {} (not None) so
        # flatten_confirm_record always has a dict to json.dumps.
        "edition_shadow": edition_shadow or {},
        # per-slogan baseline-centered shadow rank (see CONFIRM_HEADER note)
        "rank_centered": rank_centered,
        "auto_rule": auto_rule,
        "rules_shadow": rules_shadow or {},
    }


# --- Flatteners: nested record → flat Sheet row ------------------------------

MATCH_HEADER = [
    "ts", "service", "command", "mode", "job_id", "thread_ts", "channel_id",
    "user_id", "crop_num", "check_id",
    "det_h", "det_w", "det_bg_brightness", "det_bg_saturation", "det_bg_is_white",
    "det_mask_path", "det_hough_pass1", "det_hough_retry", "det_count_user",
    "det_count_noinput", "det_user_count", "det_detector_used", "det_n_crops",
    # Localization-quality fields (joinable to outcomes)
    "det_raw_hough", "det_circles_rejected", "det_rejection_rate",
    # Priority 5 — per-stage filter breakdown
    "det_border_removed", "det_fill_removed", "det_overlap_removed",
    "det_radius_min", "det_radius_max", "det_radius_mean", "det_radius_std",
    "det_buttons_per_megapixel", "det_expected_radius", "det_mask_components",
    # Priority 4 — whole-image quality
    "det_edge_density", "det_brightness_std",
    # Phase 1 — unguided multi-pass fields (ni = "no-input")
    "ni_conservative", "ni_standard", "ni_aggressive",
    "ni_selected", "ni_confidence", "ni_layout_conf", "ni_outliers",
    "ni_pass_winner",
    # Phase 2 — contour fallback fields
    "ni_contour_count", "ni_merged_count", "ni_source",
    # Phase 3 — CLAHE/LAB preprocessing variant
    "ni_variant",
    # existing tail columns
    "bank", "restricted_top_json", "shadow_enabled", "shadow_top_json",
    # --- Appended columns (operator must extend the header row of existing
    # tabs by hand — _ensure_tab only writes headers to EMPTY tabs) ---
    # Mask parity + scale-first unguided detection
    "ni_bgdiff", "ni_r_est", "ni_scale_conf", "ni_scale_path",
    "ni_est_rows", "ni_est_cols", "ni_gate",
    # Where the count/grid came from: user | auto | auto_overridden | suggest | gemini
    "count_source",
    # Two-level reference re-rank scores for the offered candidates
    "rerank_json",
    # --- appended: Gemini-pipeline reconciliation (Phase 2) ---
    "gemini_button_count", "n_recovered", "reconcile_misses_json",
    # --- appended: detection-tuning instrumentation (Hough params + rejected radii) ---
    "det_hough_dp", "det_hough_mindist", "det_hough_param1", "det_hough_param2",
    "det_hough_minradius", "det_hough_maxradius",
    "det_rej_radius_min", "det_rej_radius_median", "det_rej_radius_max",
    # --- appended: count-free over-merge signal (DT peaks per mask blob) +
    # mask saturation (the defect-C trigger) ---
    "det_mask_blobs_raw", "det_dt_peaks_total", "det_mask_coverage",
    # --- appended: white-rescue rim-pass recovery count (Layer-2 gap) ---
    "det_white_recovered",
    # --- appended: Hough circles unbacked by any Gemini point (placement/
    # non-button blind-spot metric); count blank = match couldn't run (unknown) ---
    "det_gem_unmatched", "det_gem_unmatched_json",
    # --- appended: reconcile swap — Hough phantoms dropped for a real Gemini miss
    # (two-signal: unbacked AND off-mask). The swaps_json is a labeled phantom pool ---
    "det_n_swapped", "det_reconcile_swaps_json",
    # --- appended: Gemini-anchored A/B shadow (anchor crops on Gemini x/y vs Hough)
    # — agreement + snap distance + gemini-only/hough-only counts, one JSON blob ---
    "det_gemini_anchored_json",
    # --- appended: full-res match SHADOW (Logger_19 A/B) — the crop's top-10
    # leaderboard when matched at ≤2200px instead of the ≤800px detection frame.
    # 800px stays LIVE; this column is measurement-only.  Empty when the shadow
    # didn't run (flag off / no full-res crop).  Join to restricted_top_json (same
    # row) for the paired rank/score/would-auto comparison on identical buttons. ---
    "fullres_top_json",
    # --- appended: text-VARIANT match SHADOW — the crop's top-10 leaderboard
    # with punctuation-normalized variants unioned into the bank (helps the
    # hyphen/apostrophe pun family, e.g. "I-O-Wasn't", embed better). Live match
    # uses restricted_top_json unless BUTTONMATCHER_TEXT_VARIANTS is on; this
    # column is measurement-only. Empty when the shadow didn't run (variants
    # already live, no variant bank, or kill switch). Join to restricted_top_json
    # (same row): does a truth off the restricted board come ON with variants? ---
    "variant_top_json",
    # --- appended: WITHIN-YEAR scoring for #1's year (measurement only).
    # Every other leaderboard column is folded to one row per year, so the
    # slogans that lost their own year appear nowhere — and the gap rules and
    # visual veto only compare ACROSS years, so none of them can see a wrong
    # within-year slogan pick (the 2026-09-03 "'Eers to Penn State" wrong auto;
    # see confusable_slogans.py). This column carries that hidden competition:
    # {year, image_score, n_slogans, runner_up_margin, winner_is_top1, top[5]}.
    # Grade runner_up_margin against confirmed truth to calibrate a general
    # within-year demotion margin; until then the guard is a curated list. ---
    "within_year_json",
    # --- appended 2026-09-12: the numbers the two stuck detection fronts need
    # (shipped-watch review section 4).  Both were already computed and printed
    # to Cloud Run stdout, which is neither readable from a web session nor
    # joinable to an outcome, so each front was blocked on its own instrument
    # rather than on data.  No new work is done to fill these.
    #
    # B4 -- the unguided Phase-3 dedup, per lot.  `det_overlap_removed` belongs
    # to the GUIDED dedup and reads 0 on every row whatever the unguided path
    # does, so the gate ("removes >=80% of the spurious extras, ZERO on
    # exact-match lots") could not be read at all.  0 here is a real reading:
    # the dedup ran and removed nothing. ---
    "det_unguided_band_removed",
    "det_unguided_concentric_removed",
    # B2 -- what the blue and bright variants scored at the saturation fork.
    # Blank means the mask never saturated and the fork was not reached; a pair
    # of values on a lot that still shows coverage > 0.75 says WHY no variant
    # was plausible, which is the next reading on the 6.1% residual. ---
    "det_satfb_blue_cov",
    "det_satfb_bright_cov",
    # --- appended 2026-09-12: per-crop DB-direct rescue (front C7).  A crop's
    # CLIP board carries ONE row per candidate year, so a slogan with a
    # same-year sibling in the lot can be invisible on its own board at every
    # depth; db_direct appends the DB rows so the resolver can see it.  The
    # mechanism was print-only (">>> PIPELINE DB_DIRECT: ... n/13"), so its
    # rate across lots was unknowable -- and 92.9% of confirmed buttons share a
    # year with a sibling in their own lot, so it is load-bearing, not an edge
    # case.  1 = this crop needed the rescue, 0 = it did not, blank = not a
    # pipeline crop (the tier exists only there). ---
    "det_db_direct",
    # --- appended 2026-10-07: the learned (YOLO) detector against the crops
    # (rollout step 4: may its boxes replace Hough's circles on small lots?).
    # Its count alone was print-only and could not say whether a box sat on a
    # real button or a phantom.  Per lot: the model's count at the live rule,
    # and a blob {gen, conf, layout, extra:[[cx,cy,r,score,in_frame]]} -- the
    # boxes no crop covered.  Per crop: the score of the model box on it (0 =
    # the model put none there; blank = no reading) and {dist, in_frame}.
    # Joined to confirm_log by job_id + crop_num, every threshold can be
    # graded: tools/detector/grade_placement.py. ---
    "det_learned_count", "det_learned_json",
    "det_learned_box_conf", "det_learned_box_json",
    # --- appended 2026-10-08: scene-text OCR of the crop (rollout step 5: can
    # CLIP + OCR identify without Gemini?).  What OCR read, the slogan it
    # matched and its match score (0-100), and whether that slogan is CLIP's
    # #1 (1/0; blank = OCR did not run).  The auto rule is agree AND score >=
    # BUTTONMATCHER_OCR_AUTO_MIN, so any threshold can be graded against
    # confirm_log by job_id + crop_num. ---
    "ocr_text", "ocr_slogan", "ocr_score", "ocr_agree",
    # --- appended 2026-10-08: the year(s) printed on the button as OCR read
    # them ('99 -> 1999; marker-era rules of the Gem's printed_year), comma-
    # joined in reading order, blank when none.  Measurement only: can OCR's
    # year settle an edition twin?  Grade against confirm_log's chosen_year. ---
    "ocr_year",
]

CONFIRM_HEADER = [
    "ts", "service", "command", "job_id", "thread_ts", "crop_num", "check_id",
    "user_id", "chosen_year", "chosen_phrase", "chosen_type", "typed_slogan",
    "source", "rank_restricted", "rank_shadow", "shadow_leaderboard_size",
    "restricted_top_json", "shadow_top_json", "typed_top_json",
    "rank_image_only",
    # --- Appended columns (extend existing tab headers by hand) ---
    # Rank of the confirmed year in the unrestricted+rerank leaderboard
    "rank_rerank",
    # --- appended: edition_twins guard — reference-photo shadow arbitration
    # for twin-family confirmations (source=edition_pick/edition_pick_unknown).
    # {} for every non-twin confirmation.
    "edition_shadow_json",
    # --- appended: per-slogan baseline-centered SHADOW rank (Logger_14 layer
    # 3) — rank of the confirmed year when each candidate's text sim is
    # centered on that slogan's own background baseline.  Blank when the
    # baseline bank wasn't available at match time.
    "rank_centered",
    # --- appended 2026-10-08: on audit-sample rows, the auto rule the held
    # crop would have confirmed under (auto_ocr, auto_sort, gemini_auto, ...),
    # so the audit grades each rule separately.  Blank elsewhere. ---
    "auto_rule",
    # --- appended 2026-10-22: buttonmatcher's photo-match rules in shadow
    # (photo_rules.py) and the auto gate's decision, as JSON.  {} elsewhere. ---
    "rules_shadow_json",
]


def _cell(v):
    """Render a value into a Sheet-safe scalar cell."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    return v


def flatten_match_record(rec):
    d  = rec.get("detection", {}) or {}
    ni = d.get("noinput_diag") or {}   # Phase 1 sub-dict — empty dict → all blanks
    return [
        # --- identity / job ---
        _cell(rec.get("ts")), _cell(rec.get("service")), _cell(rec.get("command")),
        _cell(rec.get("mode")), _cell(rec.get("job_id")), _cell(rec.get("thread_ts")),
        _cell(rec.get("channel_id")), _cell(rec.get("user_id")), _cell(rec.get("crop_num")),
        _cell(rec.get("check_id")),
        # --- detection (guided / user-supplied) ---
        _cell(d.get("h")), _cell(d.get("w")), _cell(d.get("bg_brightness")),
        _cell(d.get("bg_saturation")),
        _cell(d.get("bg_is_white")), _cell(d.get("mask_path")),
        _cell(d.get("hough_pass1_count")), _cell(d.get("hough_retry_count")),
        _cell(d.get("final_count_user")), _cell(d.get("final_count_noinput")),
        _cell(d.get("user_count")), _cell(d.get("detector_used")), _cell(d.get("n_crops")),
        # --- localization-quality fields ---
        _cell(d.get("raw_hough")), _cell(d.get("circles_rejected")),
        _cell(d.get("rejection_rate")),
        # --- Priority 5: per-stage filter breakdown ---
        _cell(d.get("border_removed")), _cell(d.get("fill_removed")),
        _cell(d.get("overlap_removed")),
        _cell(d.get("radius_min")), _cell(d.get("radius_max")),
        _cell(d.get("radius_mean")), _cell(d.get("radius_std")),
        _cell(d.get("buttons_per_megapixel")), _cell(d.get("expected_radius")),
        _cell(d.get("mask_components")),
        # --- Priority 4: whole-image quality ---
        _cell(d.get("edge_density")), _cell(d.get("brightness_std")),
        # --- Phase 1: unguided multi-pass diagnostics ---
        _cell(ni.get("conservative")),
        _cell(ni.get("standard")),
        _cell(ni.get("aggressive")),
        _cell(ni.get("selected")),
        _cell(ni.get("confidence")),
        _cell(ni.get("layout_conf")),
        _cell(ni.get("outliers")),
        _cell(ni.get("pass_winner")),
        # --- Phase 2: contour fallback diagnostics ---
        _cell(ni.get("contour_count")),
        _cell(ni.get("merged_count")),
        _cell(ni.get("source")),
        # --- Phase 3: CLAHE/LAB preprocessing variant ---
        _cell(ni.get("variant")),
        # --- match / shadow ---
        _cell(rec.get("bank")),
        json.dumps(rec.get("restricted_top") or [], default=str),
        _cell(rec.get("shadow_enabled")),
        json.dumps(rec.get("shadow_top") or [], default=str),
        # --- appended: mask parity + scale-first unguided detection ---
        _cell(ni.get("bgdiff")),
        _cell(ni.get("r_est")),
        _cell(ni.get("scale_conf")),
        _cell(ni.get("scale_path")),
        _cell(ni.get("est_rows")),
        _cell(ni.get("est_cols")),
        _cell(ni.get("gate")),
        # --- appended: count provenance + re-rank scores ---
        _cell(d.get("count_source")),
        json.dumps(rec.get("rerank_top") or [], default=str),
        # --- appended: Gemini-pipeline reconciliation (Phase 2) ---
        _cell(d.get("gemini_button_count")), _cell(d.get("n_recovered")),
        json.dumps(d.get("reconcile_misses") or [], default=str),
        # --- appended: detection-tuning instrumentation ---
        _cell(d.get("hough_dp")), _cell(d.get("hough_mindist")),
        _cell(d.get("hough_param1")), _cell(d.get("hough_param2")),
        _cell(d.get("hough_minradius")), _cell(d.get("hough_maxradius")),
        _cell(d.get("rej_radius_min")), _cell(d.get("rej_radius_median")),
        _cell(d.get("rej_radius_max")),
        # --- appended: count-free over-merge signal (DT peaks per mask blob) +
        # mask saturation (the defect-C trigger) ---
        _cell(d.get("mask_blobs_raw")), _cell(d.get("dt_peaks_total")),
        _cell(d.get("mask_coverage")),
        _cell(d.get("white_recovered")),
        # --- appended: Hough circles unbacked by any Gemini point (placement/
        # non-button blind-spot metric). Count blank when unknown (not zero).
        _cell(d.get("gem_unmatched")),
        json.dumps(d.get("gem_unmatched_indices") or [], default=str),
        # --- appended: reconcile swap (Hough phantom pool) ---
        _cell(d.get("n_swapped")),
        json.dumps(d.get("reconcile_swaps") or [], default=str),
        # --- appended: Gemini-anchored A/B shadow summary ---
        json.dumps(d.get("gemini_anchored") or {}, default=str),
        # --- appended: full-res match shadow leaderboard (Logger_19 A/B) ---
        json.dumps(rec.get("fullres_top") or [], default=str),
        # --- appended: text-variant match shadow leaderboard ---
        json.dumps(rec.get("variant_top") or [], default=str),
        # --- appended: within-year competition for #1's year ---
        json.dumps(rec.get("within_year") or {}, default=str),
        # --- appended 2026-09-12: unguided Phase-3 dedup counts (B4) and the
        # saturation fork's two variant coverages (B2).  The dedup counts come
        # off the unguided sub-dict; the coverages off the guided prep, which
        # is the same diag `det_mask_coverage` is read from, so the three are
        # directly comparable on one row. ---
        _cell(ni.get("band_removed")),
        _cell(ni.get("concentric_removed")),
        _cell(d.get("satfb_blue_cov")),
        _cell(d.get("satfb_bright_cov")),
        # --- appended 2026-09-12: per-crop DB-direct rescue (C7).  LAST, to
        # match MATCH_HEADER: this cell was briefly emitted ahead of the four
        # B4/B2 columns, which silently shifted all five by one. ---
        _cell(rec.get("db_direct")),
        # --- appended 2026-10-07: learned detector vs the crops (step 4) ---
        _cell((d.get("learned") or {}).get("count")),
        json.dumps(d.get("learned") or {}, default=str),
        _learned_box_conf(rec.get("learned_box")),
        json.dumps(rec.get("learned_box") or {}, default=str),
        # --- appended 2026-10-08: OCR of the crop ---
        *_ocr_cells(rec.get("ocr")),
    ]


def _ocr_cells(ocr):
    """[text, slogan, score, agree, year] -- all blank when OCR did not run."""
    if not ocr:
        return ["", "", "", "", ""]
    agree = ocr.get("agree")
    return [str(ocr.get("text") or ""), str(ocr.get("slogan") or ""),
            _cell(ocr.get("score")),
            "" if agree is None else int(bool(agree)),
            str(ocr.get("year") or "")]


def _learned_box_conf(box):
    """The model box's score on a crop: blank with no reading, 0 when the
    model put no box on the crop."""
    if box is None:
        return ""
    return _cell(box.get("conf", 0) if isinstance(box, dict) else 0)


def flatten_confirm_record(rec):
    return [
        _cell(rec.get("ts")), _cell(rec.get("service")), _cell(rec.get("command")),
        _cell(rec.get("job_id")), _cell(rec.get("thread_ts")), _cell(rec.get("crop_num")),
        _cell(rec.get("check_id")), _cell(rec.get("user_id")), _cell(rec.get("chosen_year")),
        _cell(rec.get("chosen_phrase")), _cell(rec.get("chosen_type")),
        _cell(rec.get("typed_slogan")), _cell(rec.get("source")),
        _cell(rec.get("rank_restricted")), _cell(rec.get("rank_shadow")),
        _cell(rec.get("shadow_leaderboard_size")),
        json.dumps(rec.get("restricted_top") or [], default=str),
        json.dumps(rec.get("shadow_top") or [], default=str),
        json.dumps(rec.get("typed_top") or [], default=str),
        _cell(rec.get("rank_image_only")),
        _cell(rec.get("rank_rerank")),
        json.dumps(rec.get("edition_shadow") or {}, default=str),
        _cell(rec.get("rank_centered")),
        _cell(rec.get("auto_rule")),
        json.dumps(rec.get("rules_shadow") or {}, default=str),
    ]


# --- Sheet logger ------------------------------------------------------------

# Batched confirm rows (2026-11-07).  Eight /inventory lots in nine minutes,
# mostly auto-confirms, wrote one confirm_log row per button -- 15 in about four
# seconds on one lot -- beside the inventory count and Bot Writes row each
# button also writes, and the project hit Sheets' "write requests per minute
# per user" quota: one confirm row lost after the retries.  The Logger is a
# record, not a deliverable, and need not be instant (operator), so a logger
# built with ``batch_confirms=True`` queues confirm rows and writes them in one
# ``append_rows`` CONFIRM_FLUSH_DELAY_S after the first of a burst, at once when
# CONFIRM_FLUSH_MAX are queued, and whenever ``flush()`` is called (the caller
# flushes on its health ping and at exit, so a scale-to-zero does not drop
# rows).  Off by default: a service opts in.
CONFIRM_FLUSH_DELAY_S = 5.0
CONFIRM_FLUSH_MAX = 50


class SheetLogger:
    """Writes structured rows to two injected gspread-style worksheets.

    ``match_ws`` and ``confirm_ws`` need only support ``append_rows(rows)`` and
    ``append_row(row)``.  Either may be None (logging silently disabled).  Never
    raises into the caller: logging must not break the bot.

    A write the quota rejects is retried rather than dropped — see ``_append``.

    ``on_failure(text, attachment)`` is called when a write is lost for good,
    after the retries.  Until 2026-10-20 that loss was a log line only: 26
    confirm_log rows went missing over six weeks of quota events and were found
    by joining the inventory sheet's Bot Writes tab against the log by hand.
    The inventory write already told the operator when it failed; the Logger
    now does too.  ``text`` is a short line to post; ``attachment`` is
    ``(filename, content)``: every lost row, exactly as it would have been
    written, one JSON list per line, so nothing is lost.  (The first version put
    a confirm row in the message itself; at ~5,000 characters Slack split it
    across two messages on its first live use, 2026-10-21.)  The callback must
    not raise into the bot, and is not trusted to.
    """

    def __init__(self, match_ws, confirm_ws, *, service, on_failure=None,
                 batch_confirms=False, flush_delay=CONFIRM_FLUSH_DELAY_S,
                 flush_max=CONFIRM_FLUSH_MAX, timer_factory=None):
        self._match_ws = match_ws
        self._confirm_ws = confirm_ws
        self._service = service
        self._on_failure = on_failure
        self._warned_disabled = False   # so a disabled logger says so ONCE
        self._logged_first_write = False
        # Serializes the retry ladders, because sheet_retry's delays are
        # deliberately un-jittered on the promise that its callers cannot
        # stampede each other.  The inventory path keeps that promise with its
        # sheet write lock; this is the same promise for this module.  It costs
        # nothing when writes succeed (one append per image, one per click) and
        # is exactly what you want when they do not.
        self._write_lock = threading.Lock()
        # Batched confirm rows: see CONFIRM_FLUSH_DELAY_S.
        self._batch_confirms = bool(batch_confirms)
        self._flush_delay = float(flush_delay)
        self._flush_max = max(1, int(flush_max))
        self._timer_factory = timer_factory or threading.Timer
        self._pending = []              # [(check_id, row)], oldest first
        self._pending_lock = threading.Lock()
        self._flush_timer = None

    @property
    def service(self):
        return self._service

    @property
    def enabled(self):
        return self._match_ws is not None or self._confirm_ws is not None

    def _warn_disabled_once(self, what):
        if not self._warned_disabled:
            print(f">>> MATCH_LOG: SKIPPED {what} — logging is DISABLED "
                  f"(no worksheet handle; check LOGGER_ID + sheet sharing at "
                  f"startup).", flush=True)
            self._warned_disabled = True

    def _append(self, write, what, lost=None, rows=None, tab=None):
        """Run one worksheet append, retrying only what the quota rejected.

        A 429 means "not now", not "no", and this module's whole job is to be
        the record of what the matcher did — a batch dropped on the first 429 is
        a lot's diagnostics gone for good, and the bigger the lot the more
        likely both the drop and the loss.  Every other error (a deleted tab, a
        revoked token, a malformed row) will fail again just as fast, so it is
        reported at once rather than slept on.

        Still never raises: the count and the confirm are the deliverables, the
        record of them is not, and a logging outage must not become a broken bot.
        Returns True when the write landed.

        ``lost`` is the line ``on_failure`` is told; ``rows`` the rows that did
        not land, attached in full, named for ``tab``.  It is reported after the
        lock is released, so a slow alert never holds up the next write.
        """
        error = None
        with self._write_lock:
            for delay in _retry.retry_delays():
                try:
                    write()
                    return True
                except Exception as e:
                    if delay is None or not _retry.is_rate_limited(e):
                        print(f">>> MATCH_LOG: {what} FAILED: "
                              f"{type(e).__name__}: {e}", flush=True)
                        traceback.print_exc()
                        error = e
                        break
                    print(f">>> MATCH_LOG: {what} rate-limited — retrying in "
                          f"{delay:g}s", flush=True)
                    time.sleep(delay)
        self._report_loss(what, error, lost, rows, tab)
        return False

    def _report_loss(self, what, error, lost, rows=None, tab=None):
        if self._on_failure is None:
            return
        err = f"{type(error).__name__}: {error}" if error else "gave up"
        text = (f":warning: *Logger write lost* ({self._service}) — {what}, "
                f"after the quota retries. {err[:300]}")
        if lost:
            text += "\n" + lost
        attachment = lost_rows_file(tab, what, rows) if rows else None
        try:
            self._on_failure(text, attachment)
        except Exception as e:
            print(f">>> MATCH_LOG: loss alert failed: {type(e).__name__}: {e}",
                  flush=True)

    def log_image_crops(self, job_id, records):
        """Append all per-crop match rows for one image in a single batched call."""
        if not records:
            return
        if self._match_ws is None:
            self._warn_disabled_once("match write")
            return
        rows = [flatten_match_record(r) for r in records]
        if self._append(lambda: self._match_ws.append_rows(
                rows, value_input_option="RAW"), f"match write for job {job_id}",
                lost=f"{len(rows)} match_log row(s) for job `{job_id}` are not "
                     f"in the Logger; they are attached.",
                rows=rows, tab="match_log"):
            if not self._logged_first_write:
                print(f">>> MATCH_LOG: ✅ first match write OK "
                      f"({len(rows)} row(s), job {job_id}).", flush=True)
                self._logged_first_write = True

    def log_confirmation(self, check_id, record):
        if self._confirm_ws is None:
            self._warn_disabled_once("confirm write")
            return
        row = flatten_confirm_record(record)
        if not self._batch_confirms:
            self._append(lambda: self._confirm_ws.append_row(
                row, value_input_option="RAW"), f"confirm write for {check_id}",
                lost="This confirm_log row is not in the Logger; it is attached.",
                rows=[row], tab="confirm_log")
            return
        flush_now = False
        with self._pending_lock:
            self._pending.append((check_id, row))
            if len(self._pending) >= self._flush_max:
                flush_now = True
            elif self._flush_timer is None:
                t = self._timer_factory(self._flush_delay, self.flush)
                t.daemon = True
                self._flush_timer = t
                t.start()
        if flush_now:
            self.flush()

    @property
    def pending_confirms(self):
        """How many confirm rows are queued and not yet written."""
        with self._pending_lock:
            return len(self._pending)

    def flush(self):
        """Write every queued confirm row in one ``append_rows``.  Returns how
        many rows were in the batch (0 when none were queued).  Never raises;
        a batch the quota still refuses after the retries is reported through
        ``on_failure`` with every row attached, as a single row was."""
        with self._pending_lock:
            batch, self._pending = self._pending, []
            timer, self._flush_timer = self._flush_timer, None
        if timer is not None:
            try:
                timer.cancel()
            except Exception:
                pass
        if not batch:
            return 0
        rows = [r for _, r in batch]
        ids = [str(c) for c, _ in batch]
        what = (f"confirm write for {ids[0]}" if len(ids) == 1 else
                f"confirm write for {len(ids)} rows ({ids[0]} .. {ids[-1]})")
        self._append(lambda: self._confirm_ws.append_rows(
            rows, value_input_option="RAW"), what,
            lost=(f"These {len(rows)} confirm_log row(s) are not in the Logger; "
                  f"they are attached."),
            rows=rows, tab="confirm_log")
        return len(rows)


def lost_rows_file(tab, what, rows):
    """``(filename, content)`` for rows a Logger write lost: one JSON list per
    line, each exactly the row the write would have appended, so a row can be
    put back without retyping a cell."""
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", what).strip("-")[:80]
    content = "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n"
    return f"{tab or 'logger'}_lost_{stem}.json", content


def _extract_spreadsheet_key(raw):
    """Accept either a bare spreadsheet key or a full Google Sheets URL (and
    tolerate stray whitespace/newlines in the secret).  Returns the key.

    A common setup mistake is pasting the whole URL into the LOGGER_ID secret;
    gspread.open_by_key needs just the key, so we extract it here.
    """
    s = (raw or "").strip()
    m = re.search(r"/spreadsheets/d/([a-zA-Z0-9-_]+)", s)
    if m:
        return m.group(1)
    return s


def open_log_sheets(gspread_client, spreadsheet_id):
    """Open (creating if needed) the match_log / confirm_log tabs and ensure
    headers exist.  Returns (match_ws, confirm_ws).  On any failure returns
    (None, None) so the caller's SheetLogger is simply disabled — never fatal,
    but the reason is printed loudly so a silent disable is diagnosable.

    Not unit-tested for the live gspread path; the key extraction is.
    """
    key = _extract_spreadsheet_key(spreadsheet_id)
    _hint = f"key='{key[:6]}…{key[-4:]}' (len={len(key)})" if key else "key=EMPTY"
    if not key:
        print(">>> MATCH_LOG: open_log_sheets ABORT — LOGGER_ID is empty. "
              "Set the LOGGER_ID secret to the logging spreadsheet's key.", flush=True)
        return None, None
    try:
        ss = gspread_client.open_by_key(key)
        match_ws = _ensure_tab(ss, MATCH_TAB, MATCH_HEADER)
        confirm_ws = _ensure_tab(ss, CONFIRM_TAB, CONFIRM_HEADER)
        print(f">>> MATCH_LOG: opened logging workbook '{ss.title}' ({_hint}); "
              f"tabs '{MATCH_TAB}' + '{CONFIRM_TAB}' ready.", flush=True)
        return match_ws, confirm_ws
    except Exception as e:
        print(f">>> MATCH_LOG: open_log_sheets FAILED ({_hint}): {type(e).__name__}: {e}. "
              "Most likely the logging spreadsheet is NOT shared with the bot's "
              "service-account email (give it Editor), or LOGGER_ID is wrong.",
              flush=True)
        traceback.print_exc()
        return None, None


def _ensure_tab(ss, title, header):
    try:
        ws = ss.worksheet(title)
    except Exception:
        ws = ss.add_worksheet(title=title, rows=1000, cols=max(26, len(header)))
        ws.append_row(header, value_input_option="RAW")
        return ws
    # Backfill header if the tab is empty.
    try:
        first = ws.row_values(1)
        if not first:
            ws.append_row(header, value_input_option="RAW")
    except Exception:
        pass
    return ws


# --- BigQuery logger backend (2026-11-27) ------------------------------------
# Moves raw match_log and confirm_log telemetry off the shared 60 writes/min
# Google Sheets quota and into BigQuery (dataset button_logs).  Uses BigQuery's
# REST API directly via google.auth + urllib.request so no extra package (and no
# shared base-image rebuild) is needed.  Rollback: BUTTONMATCHER_LOG_BACKEND=sheets.

BQ_DATASET_DEFAULT = "button_logs"
_BQ_SCOPE = "https://www.googleapis.com/auth/bigquery"
_BQ_BASE = "https://bigquery.googleapis.com/bigquery/v2"
_BQ_STREAM_CHUNK = 500


def log_backend() -> str:
    """Where match_log / confirm_log rows go: 'bigquery' (default) or 'sheets'."""
    v = os.environ.get("BUTTONMATCHER_LOG_BACKEND", "bigquery").strip().lower()
    return "sheets" if v == "sheets" else "bigquery"


def bq_dataset() -> str:
    return os.environ.get("BUTTONMATCHER_BQ_DATASET", BQ_DATASET_DEFAULT).strip() or BQ_DATASET_DEFAULT


def _bq_cell_str(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    return str(v)


def _bq_http_json(method, url, token, payload=None, timeout=60):
    import urllib.error
    import urllib.request

    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Authorization": f"Bearer {token}"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode("utf-8", errors="replace")[:400]
        except Exception:
            pass
        raise RuntimeError(f"[{e.code}] BigQuery {method} failed: {body or e.reason}") from e


class BigQueryWorksheet:
    """Drop-in gspread-worksheet adapter backed by a BigQuery table.

    Implements ``append_rows``, ``append_row``, and ``get_all_values`` so
    ``SheetLogger`` and ``/reference refresh`` work unchanged without touching
    the Google Sheets write quota.
    """

    def __init__(self, project, dataset, table, header, *,
                 token_fn=None, http_fn=None):
        self._project = str(project).strip()
        self._dataset = str(dataset).strip()
        self._table = str(table).strip()
        self._header = list(header)
        self._token_fn = token_fn
        self._http_fn = http_fn or _bq_http_json
        self._creds = None
        self._cred_lock = threading.Lock()

    def _token(self):
        if self._token_fn is not None:
            return self._token_fn()
        with self._cred_lock:
            import google.auth
            from google.auth.transport.requests import Request
            if self._creds is None:
                self._creds, _ = google.auth.default(scopes=[_BQ_SCOPE])
            if not self._creds.valid:
                self._creds.refresh(Request())
            return self._creds.token

    def _row_to_json(self, row):
        out = {}
        n = len(row)
        for i, col in enumerate(self._header):
            out[col] = _bq_cell_str(row[i] if i < n else "")
        return out

    def append_rows(self, rows, value_input_option="RAW"):
        if not rows:
            return
        url = (f"{_BQ_BASE}/projects/{self._project}/datasets/{self._dataset}"
               f"/tables/{self._table}/insertAll")
        token = self._token()
        for i in range(0, len(rows), _BQ_STREAM_CHUNK):
            chunk = rows[i:i + _BQ_STREAM_CHUNK]
            body = {
                "kind": "bigquery#tableDataInsertAllRequest",
                "rows": [{"json": self._row_to_json(r)} for r in chunk],
            }
            resp = self._http_fn("POST", url, token, body, 60)
            errs = resp.get("insertErrors") or []
            if errs:
                raise RuntimeError(f"BigQuery insertAll rejected {len(errs)} row(s): {errs[0]}")

    def append_row(self, row, value_input_option="RAW"):
        self.append_rows([row], value_input_option=value_input_option)

    def get_all_values(self):
        """Return ``[header, row1, ...]`` ordered by ts, matching gspread."""
        cols = ", ".join(f"`{c}`" for c in self._header)
        sql = (f"SELECT {cols} FROM `{self._project}.{self._dataset}.{self._table}` "
               f"ORDER BY ts")
        token = self._token()
        url = f"{_BQ_BASE}/projects/{self._project}/queries"
        resp = self._http_fn("POST", url, token, {
            "query": sql,
            "useLegacySql": False,
            "maxResults": 10000,
            "timeoutMs": 60000,
        }, 120)
        job_id = (resp.get("jobReference") or {}).get("jobId")
        location = (resp.get("jobReference") or {}).get("location")
        out = [list(self._header)]

        def _collect(page):
            for r in page.get("rows") or []:
                vals = []
                for f in r.get("f") or []:
                    v = f.get("v")
                    vals.append("" if v is None else str(v))
                out.append(vals)

        _collect(resp)
        page_token = resp.get("pageToken")
        while page_token and job_id:
            qurl = (f"{_BQ_BASE}/projects/{self._project}/queries/{job_id}"
                    f"?pageToken={page_token}&maxResults=10000")
            if location:
                qurl += f"&location={location}"
            page = self._http_fn("GET", qurl, token, None, 120)
            _collect(page)
            page_token = page.get("pageToken")
        return out


def open_log_bigquery(project=None, dataset=None):
    """Build (match_ws, confirm_ws) backed by BigQuery tables.  Fail-open:
    returns (None, None) on auth/config failure so the bot keeps running."""
    ds = (dataset or bq_dataset()).strip()
    proj = (project or os.environ.get("BUTTONMATCHER_BQ_PROJECT", "")).strip()
    try:
        import google.auth
        from google.auth.transport.requests import Request
        creds, adc_proj = google.auth.default(scopes=[_BQ_SCOPE])
        creds.refresh(Request())
        if not proj:
            proj = (adc_proj or "").strip()
        if not proj:
            print(">>> MATCH_LOG: open_log_bigquery ABORT — could not determine GCP project.",
                  flush=True)
            return None, None
        mws = BigQueryWorksheet(proj, ds, MATCH_TAB, MATCH_HEADER)
        cws = BigQueryWorksheet(proj, ds, CONFIRM_TAB, CONFIRM_HEADER)
        mws._creds = creds
        cws._creds = creds
        print(f">>> MATCH_LOG: BigQuery backend ready ({proj}.{ds}.{MATCH_TAB} + {CONFIRM_TAB}).",
              flush=True)
        return mws, cws
    except Exception as e:
        print(f">>> MATCH_LOG: open_log_bigquery FAILED: {type(e).__name__}: {e}",
              flush=True)
        traceback.print_exc()
        return None, None
