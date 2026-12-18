# eBay Scout — Session Handoff (latest entry 2026-12-18)

Purpose: orient a fresh session fast. **Read "Where things stand" first**;
the dated entries below it are the log, newest first, and an older entry can
describe a state that has since changed. Hard rules: `CLAUDE.md`. Full design
rationale: `ebayscout/DECISIONS.md` (#1-#34; read the numbers a change touches,
not all of it). Lookup tables (glossary, switches, bucket layout, the contract
with buttonmatcher): `REFERENCE.md`. Doc map: `README.md`.

The title used to read 2026-05-29, which was the date of the OLDEST entry; the
newest is at the top, as in buttonmatcher's copy.

---

## Where things stand (2026-11-12)

**What the service does today.** The daily scan (Cloud Scheduler, 9 AM ET,
`POST /run-scan`) and `/crawl <N>` search eBay (Etsy is searched only by the
frozen scan), skip lots already seen and lots that are relists (`relists.py`), and hand every
other lot to buttonmatcher (`POST <BUTTONMATCHER_URL>/internal/ebay_scout_lot`,
`yolo_test.py`), which runs it as an automatic Scout lot in `#inventory-bot`.
A lot is marked seen once buttonmatcher answers 200. Since 2026-11-12
buttonmatcher closes, without posting it, a lot whose photo its detector
counts no button in (a coat, a bodysuit); it still answers 200, so nothing
changes here. ebayscout writes one
`handoff` row per lot to the Logger's `price_log` tab (with the seller and
condition) and posts a one-line summary to `#ebay-checker`. It does no
detection, matching or valuation of its own on this path; the contract is in
`REFERENCE.md`. **The legacy CLIP-only scan is frozen** (`_run_daily_scan`,
reachable only with `DAILY_PIPELINE_FEED=0` or `?year_crawl` / `?era_crawl` /
`?hunt_ids`; DECISIONS #33). The Gemini pipeline (watchers, `/pipeline/notify`,
`/internal/pipeline`) was retired and its code removed 2026-10-25.

**Routes** (`main.py`): `POST /run-scan` (Scheduler's OIDC token, or the
`X-Pipeline-Secret` header), `POST /slack/events` (Slack; only `/crawl` is
registered), `GET /health`, `GET /test-clip` (`X-Pipeline-Secret`),
`GET|POST /ebay/account-deletion` (eBay's compliance endpoint), and the
internal `POST /internal/crawl`, `/internal/seller`, `/internal/shipping`,
`/internal/purchases`, `/internal/titles` (per-process secret; each is the
CPU-funded body of a `/crawl` form). Slash command: `/crawl <N>`,
`/crawl seller <user>`, `/crawl shipping`, `/crawl purchases [days]`,
`/crawl titles` (2026-11-11: the titles of lots already handed over, for
buttonmatcher's "not a button" filter; lookups only); `/crawl catchup`
answers that it is retired.

**Off switches** (environment variables on `ebay-scout`; what is set in
production is not in the repo, see `REFERENCE.md`, Live configuration):

| Switch | Off does |
|---|---|
| `EBAYSCOUT_SKIP_RELISTS=0` | Relisted lots are handed over again |
| `DAILY_PIPELINE_FEED=0` | The daily run reverts to the frozen CLIP scan |
| `BUTTONMATCHER_TWIN_GUARD=0` | Edition twins in the frozen scan's alerts are not guarded |
| `EBAYSCOUT_LOOKALIKE_FLAG=0` | Deal alerts no longer flag a look-alike slogan (frozen scan) |
| `EBAYSCOUT_BG_DIFF=0`, `EBAYSCOUT_TINY_GUARD=0`, `EBAYSCOUT_BLOB_BUSTER=0` | Detector refinements in `image_proc.py` (frozen scan) |
| `EBAYSCOUT_RERANK=1` or `BUTTONMATCHER_RERANK=1` | Turns reference re-ranking on (off by default) |

`EBAYSCOUT_YOLO_TEST` does nothing now (removed 2026-10-25). `DAILY_HUNT_BUDGET`
is a constant in `config.py`, not a variable.

**Files named in the log below that are gone from this repo.** The dated
entries say "`detect.py`", "`watcher.py`" and so on as they were. Today:

| Gone from ebayscout, and from buttonmatcher too | Where they went |
|---|---|
| `catchup.py`, `detect_pipeline.py`, `gemini_resolve.py`, `pipeline_ingest.py`, `tests/test_catchup.py`, `tests/test_pipeline_ingest.py`, `tests/test_price_log_wiring.py` | Deleted with the Gemini pipeline (2026-10-25) |
| `watcher.py` | Never in this repo: the separate Chromebook watcher, now off |

| Gone from ebayscout, still in buttonmatcher | |
|---|---|
| `detect.py` (the detector; ebayscout's copy was `detect_pipeline.py`), `detect_color.py`, `detect_gate.py`, `gemini_geometry.py` (only `synth_box` is left), `label_harvest.py`, `crop_vectors.py`, `GEMINI_PIPELINE.md` (the record of the retired pipeline) | buttonmatcher's repo root |
| `ebay_handoff.py`, `ocr_reader.py` | buttonmatcher's (they were never ebayscout's: the receiving side of the handoff, and the OCR reader) |

Moved to `docs/archive/` here: `PIPELINE_WATCHER_CONTRACT.md`,
`GEMINI_TRIAGE_REMOVED.md`, `HOUGH_AND_LOGGING_UPDATES.md`, and the three
reviews buttonmatcher archived too.

**Shared with buttonmatcher** (byte-identical; `diff` before and after;
`CLAUDE.md`): `bank_cache.py`, `confusable_slogans.py`, `detect_mask.py`,
`detect_scale.py`, `edition_twins.py`, `match_logging.py`, `price_log.py`,
`sheet_retry.py` and the shared docs; `rerank.py` by hand.

**Open.**

1. **Relist false matches.** One seller using one title for different lots would
   be skipped as a relist; the day's `#ebay-checker` line lists each skipped
   lot with both links, which is where it shows (2026-11-08).
2. **Bank-cache phase 2** (both repos): drop the `.pt` banks once the `.npz`
   twins have carried a few deploys (2026-10-25).
3. ~~**Rotate `PIPELINE_SHARED_SECRET`**~~ — **Done 2026-11-27:** rotated to
   Secret Manager version 2, mounted via `secretKeyRef` on both `ebay-scout`
   and `button-inventory` (`button-inventory-sa`), dead env vars
   (`EBAYSCOUT_YOLO_TEST`, `DRIVE_FOLDER_ID`) and legacy `buybot` triggers
   removed, and `match_log`/`confirm_log` switched to BigQuery (`button_logs`,
   rollback: `BUTTONMATCHER_LOG_BACKEND=sheets`).
4. **The frozen scan's code** (`_run_daily_scan`, `_evaluate_listing`, the
   `?year_crawl` / `?era_crawl` / `?hunt_ids` paths, `scan_log.py`, `hunt_ids.json`)
   still ships; deleting it is the next cleanup if the operator wants it gone.
5. Nothing else is pending: buttonmatcher's `HANDOFF.md` is where the matching
   work (twin ladder, shadows, detector retrain) is tracked.

---

## 2026-12-18 — eBay retires Trading API `GetOrders` on 2027-06-30: `/crawl purchases` must move

eBay's developer notice (received 2026-12-18) deprecates five Trading API
calls: GetOrders, GetItemTransactions, CompleteSale, AddOrder and SendInvoice.
Responses start carrying deprecation warnings in January 2027, and the calls
fail from **2027-06-30**. The replacements eBay names are the Order API, the
Item Commitment API, the Purchase Quote API, the Fulfillment API and the
Feedback API (REST or the eBay Graph API).

What this repo calls:
- **GetOrders** (`OrderRole=Buyer`) in `purchases.py`, via
  `ebay_client.get_purchases`: `/crawl purchases` and the Monday pull at the
  end of the 9 AM scan, which keep the Logger's `purchases` tab current. This
  is the only affected call. buttonmatcher calls none of the five.
- **GetItem** (`shipping_backfill.py`, `sold_check.py`) is not on the list.

To do before June 2027:
1. Read eBay's Modern APIs Migration Guide and find which replacement returns
   the account's **buyer-side** order history (most of the new order APIs are
   seller-side; eBay's pages are blocked from the session container, so the
   operator pastes the relevant section).
2. Check whether the app's keys need a new OAuth scope in the developer
   portal; `EBAY_USER_TOKEN` is an Auth'n'Auth / Trading token today.
3. Port `purchases.request_xml` / `parse_page` to it, keeping the tab's
   `HEADER`, the merge by `line_item_id`, and the operator columns.

Fallback if no replacement covers buyer history: the monthly email pull
(`tools/email_sales.py`, 2026-11-11) already captures every purchase with its
totals and photo, so `purchases` can be filled from it alone, losing only the
automatic Monday refresh.

---

## 2026-12-15 — `/crawl` from the dealer app

`POST /internal/app_crawl` (`X-Pipeline-Secret` or the internal secret,
`_operator_request_ok`) takes `{"text": ...}`, the same text as Slack's
`/crawl`, and runs it through `_crawl_dispatch`, the one dispatcher both now
share. It only starts the run, as Slack's does, and returns the first reply
as `{"reply": ...}`; the report goes to `#ebay-checker`. buttonmatcher's Admin
tab calls it (its REFERENCE.md, "One call goes the other way"). Tests:
`tests/test_app_crawl.py`.

---

## 2026-12-15 — the operator's own sales go to the app

When the daily sold check sees a sale by an account in `EBAYSCOUT_OWN_SELLERS`
(default `wearepinstate`; add `pinstate` there if the account is renamed), it
writes the sold rows as before and also sends each copy sold to buttonmatcher
(`POST /internal/app_sold_lot`, REFERENCE.md). There it is a Scout lot in the
Pin State inbox, `sold-<item>-<copy>`, with every button left to confirm by
hand (a removal has no undo, and the taps are training data). "I sold these"
on that lot logs the sale with the confirmed buttons, which supersedes the
automatic row, and takes the buttons off the inventory sheet. What
buttonmatcher does not take waits in `ebay_scout/own_sold_to_app.json` for the
next run. Off: `EBAYSCOUT_OWN_SOLD_TO_APP=0`.

Known limit: `price_log.log_sale` keeps one live sale per item number, so a
multi-quantity listing's second copy supersedes the first copy's rows. That
was already so for the automatic rows.

---

## 2026-12-06 — automatic daily sold check (`sold_check.py`, `/crawl sold`)

Runs at the end of the plain daily 9 AM `/run-scan` (off switch:
`EBAYSCOUT_SOLD_CHECK=0`) and on demand via `/crawl sold` (`/internal/sold`).

- Reads unsettled `ebay_id`s from `price_log` (last 90 days, all sellers
  including the operator's own), inherits confirmed buttons across
  `relist-of-<earlier_id>` links, and checks each via Trading API `GetItem`
  (`ebay_client.get_item_status`, using `EBAY_USER_TOKEN`).
- Persists lightweight check state in GCS (`ebay_scout/sold_watch.json`) so
  `ended_unsold`, `sold_final`, and `gone` items are never re-polled, and
  multi-quantity active listings only log when `QuantitySold` increases.
- Writes `kind=sold`, `source=sold_check` rows to `price_log`: button-level
  even-split rows for confirmed lots, or a single lot-level row (blank
  year/slogan/price_per_button) for unconfirmed `handoff`/`seller` lots.
  Never overwrites a human/better sale (`scout_sold`, `purchase`); a later
  `/scout sold` or `email_sales` entry supersedes `sold_check` automatically.
- Best Offer sales (`BestOfferCount > 0`) are tagged `price_basis=ebay_best_offer_ask`
  and flagged in the `#ebay-checker` summary.

---

## 2026-11-11 — `tools/email_sales.py`: the monthly email pull, in the repo

The operator's 1st-of-the-month reminder asks for a Gmail Takeout `.mbox` of
eBay's sale, shipping-label and order emails. `python -m
ebayscout.tools.email_sales <mbox>` turns it into JSON: one row per item sold
(sale price, shipping the buyer paid, the label's postage on a package's
first item, item number and full title from the label), the purchase orders
(totals and a 1600 px photo URL), and an `ambiguous` list for two sales in one
order whose cut-off titles match. It reads no buyer names or addresses into
the output and writes nothing; the rows are checked and merged into the
Logger's `sales`, `purchases` and `price_log` tabs by hand. October's export
(38 emails) was the first run: 14 new `sales` rows, 9 `price_log` sold rows,
photos on the 10 October purchases. Never commit an `.mbox`.

---

## 2026-11-11 — `/crawl titles`: the titles of lots already handed over

Most of the operator's clicks on handed-over lots are "Not a button": coats,
baby clothes, enamel logo pins that the clothing category and
`EXCLUDED_KEYWORDS` miss (Fanatics lists under sports memorabilia). A filter
is to be trained on the operator's answers, by the photo and the title only,
never by seller (operator, 2026-11-11); it lives in buttonmatcher
(`tools/ebay_triage.py`, its HANDOFF of the same date). The answers kept the
photo and no title, so the older titles are looked up again here.

- **`/crawl titles`** (`title_recovery.py`, `/internal/titles`): reads the
  hand-off lines buttonmatcher logs (`EBAY_LOT: <item id> -> Scout job
  <job_id>`), which the operator saves from Cloud Logging into
  `ebay_scout/title_jobs.txt`, asks eBay for each item that still exists
  (`ebay_client.get_item`, one call an item), and writes
  `ebay_scout/titles.json` (`{job_id: {item_id, title, condition}}`), with
  one summary line in `#ebay-checker`.
- It only looks up: no search, no photo, no CLIP, nothing handed to
  buttonmatcher, nothing marked seen, nothing written to the Logger. The
  seller is not written.
- A listing that has ended gives no title.
- The commands, start to finish, are in the docstring of buttonmatcher's
  `tools/ebay_triage.py`.

Not changed: what is handed over. The filter itself is not built; when it
is, it closes lots in buttonmatcher, after the photo is read.

---

## 2026-11-08 — every handed-over lot logged, with its seller

The operator, comparing kling24toys' new listings with their own, found the
Logger could not say who listed a lot: the seller went to buttonmatcher in the
handoff and was only shown in Slack, and price_log had rows only for Scout
lots someone finished (11-03 to 11-07: about 5 of 13 button lots). The GCS
scan_log, which kept both, is no longer written.

- **price_log gains `seller` and `condition`** (columns U and V, after
  `run_id`; `price_log.py` and its test, shared). An existing tab's header is
  extended in place on the first open; no column moves, so the
  price_analysis formulas and the shipping backfill read what they did.
- **A row per lot at handoff**: `_handoff_lot_to_buttonmatcher` returns
  `yolo_test.handoff_record` once buttonmatcher has taken the lot, and
  `_run_crawl` appends those rows (`price_log.handoff_row`, source `handoff`,
  no year, slogan or price per button, so never in an average) in batches of
  50 (`_HANDOFF_ROW_BATCH`): the daily feed and `/crawl` alike. run_id
  `handoff-<daily|crawl>-<job_id>`, the job_id of buttonmatcher's match_log
  and confirm_log rows. A lost write is posted to `#ebay-checker`.
- **`condition`** now rides the handoff to buttonmatcher, whose finished
  Scout rows carry it and the seller (`ebay_handoff.listing_record`).
- **`/crawl seller` rows** carry the seller and condition too.

"What has kling24toys listed since a date" is a filter on price_log: seller
= kling24toys, source handoff or seller, ts after the date.

**Relisted lots are recognised, not run again** (same day; `relists.py`).
Sellers relist a lot every week under a new item number, so the seen-list
missed it and the operator counted and confirmed the same buttons again
(rmn-vintage's Tire Out Akron 10-17/10-30/11-06, westmidwest1's Cincinnati,
Ho Ho 10-23/11-01/11-07). Before the hand-off, `_run_crawl` matches each lot
against the confirmed lots in price_log (button rows with year and slogan,
not superseded; one batch_get per run, `_relist_index`):

- **same photo**: eBay's picture id (`/images/g/<id>/`, `:g:<id>` in the
  listing URL) survives a relist that reuses the photo; works on every
  existing row, since scan rows keep the listing URL; or
- **same seller and title**, less a trailing stock code (`P117`, `#45`):
  needs the new seller column, so it starts matching once a lot carrying a
  seller has been confirmed.

A match is marked seen and not handed over; it writes one price_log row,
source `relist`, run_id `relist-of-<earlier item>` (its buttons are that
item's rows, not written again, so a relisted lot counts once in the
averages), and the day's `#ebay-checker` line lists each with links to both
listings. A lot handed over and never finished has nothing to reuse and is
handed over again. Off: `EBAYSCOUT_SKIP_RELISTS=0`. Risk: one seller using
one title for different lots; the Slack list is where that shows.

---

## 2026-10-25 (cleanup) — the Gemini pipeline's code removed

The pipeline retired earlier the same day (the entry below); this removes its
code, in step with buttonmatcher (its HANDOFF, "2026-10-25 (cleanup)").

- **One path for lots:** the daily feed and `/crawl` hand every lot to
  buttonmatcher (`_handoff_lot_to_buttonmatcher`). The `EBAYSCOUT_YOLO_TEST`
  switch is gone with the branch it chose (`yolo_test.enabled()`), so the env
  var does nothing now; leave it or remove it.
- **`/crawl catchup` is retired.** It fed still-listed lots to the Gem so
  they got the price_log listing row they never had; it answers that it is
  retired now. buttonmatcher writes the listing rows of every lot handed to it
  (`_log_scout_listing`), so nothing new needs catching up.
- **Removed from `main.py`** (about 1,060 lines): `process_pipeline_lot`,
  `_feed_lot_to_pipeline`, `/internal/catchup`, the pending-context and
  staging helpers, the pipeline flags (carpet guard, anchor gate, DB-direct),
  the `slogan_years` build and the price_log writer only the pipeline used.
  `/crawl seller`, `/crawl shipping` and `/crawl purchases` keep using
  `price_log.py` through their own code.
- **Modules removed:** `detect_pipeline.py` (the copy of buttonmatcher's
  detector), `detect_color.py`, `detect_gate.py`, `gemini_geometry.py`,
  `gemini_resolve.py`, `pipeline_ingest.py`, `label_harvest.py`,
  `crop_vectors.py`, `catchup.py`, and their tests. `pipeline_classify.py`
  keeps the two helpers the frozen CLIP scan's alerts use
  (`lot_value_and_deal`, `lookalike_note`); `seen_items.py`, `config.py`,
  `clip_matcher.py` (the bowl-year map, `entry_id_for`, `vec_sink`) and
  `notifier.py` (`send_undervalued_alert`) lost their pipeline parts.
  `image_proc.py` still uses `detect_mask.py` and `detect_scale.py`, so those
  stay shared.
- **`tests/test_buttonmatcher_parity.py`** drops the bowl-year resolver
  checks (front A26) and the detector comparison (front B31): ebayscout runs
  neither. The scoring constants, rerank weights, placeholder and un-fold
  pins stay.
- **Shared files** (`CLAUDE.md`): `bank_cache`, `confusable_slogans`,
  `detect_mask`, `detect_scale`, `edition_twins`, `match_logging`,
  `price_log`, `sheet_retry` and the shared docs, all still byte-identical.

Tests: the CI set (`pytest ebayscout/tests`, ignoring `test_clip_matcher.py`
and `test_seen_items.py`, which need torch and google-cloud), 663 passed and
3 skipped; 947 before, the difference being the tests of the removed code.
The two ignored modules reference none of it.

---

## 2026-10-25 — the Gemini pipeline is retired; lots go to buttonmatcher

The operator retired the Gemini pipeline and turned the watchers off. The
YOLO week's handoff has carried every lot since 2026-10-15 (`#ebay-checker`:
"handed N/N lot(s) to buttonmatcher, no Gemini" every day), so:

- `yolo_test.enabled()` is on by default; `EBAYSCOUT_YOLO_TEST=0` would only
  upload photos for a Gem nobody runs. (The switch went with the code, in the
  cleanup entry above.)
- `/pipeline/notify` (it took the watcher's shared secret from the internet),
  `/internal/pipeline` and `/internal/pipelinetest` are removed.
  `process_pipeline_lot` and the rest of the Gemini path stay until the code
  is removed. `docs/archive/PIPELINE_WATCHER_CONTRACT.md` is the record.
- `clip_matcher.init()` reads buttonmatcher's CLIP banks from their `.npz`
  twins when they match the `.pt` in the bucket (`bank_cache.py`, shared,
  phase 1): `torch.load(weights_only=True)` does not stop a planted `.pt`
  running code on the pinned torch (CVE-2025-32434, CVE-2026-24747). Phase 2
  (both repos) drops the `.pt`. buttonmatcher's HANDOFF, 2026-10-25.

The operator rotates `PIPELINE_SHARED_SECRET` (the Chromebook held it); this
service's handoff to buttonmatcher still sends it, so both services take the
new value.

---

## 2026-10-18 — the image starts FROM buttonmatcher's shared base

Artifact Registry is the largest steady cost left (7.8 GB, about $0.73 a
month), and most of it was one stack stored again for every kept image version,
in two repositories. buttonmatcher's PR #260 (merged 2026-10-18) builds one base
image, `button-base:20261018`; this change moves the service onto it
(DECISIONS.md #34).

**What changed:**
- `ebayscout/Dockerfile`: `FROM button-base:20261018`, `COPY ebayscout/`, then
  `check_base_pins.py`, which fails the build unless the base has every pin in
  `requirements.txt` at exactly that version. Nothing is installed here.
- `ebayscout/cloudbuild.yaml`: the image goes to the `gcr.io` repository
  (`us-docker.pkg.dev/$PROJECT_ID/gcr.io/ebayscout`), next to the base, instead
  of `buttons`. Deploy flags unchanged. The repository's keep-3 cleanup policy
  covers the new image too.
- `ebayscout/requirements.txt`: `urllib3` 2.8.0 and CLIP pinned to `d05afc4`,
  the base's. buttonmatcher took both on 2026-10-18; the commit is the one every
  build has installed since 2026-03-25. Every other pin was already the base's.
- `check_base_pins.py`, with `tests/test_check_base_pins.py`.

**Packages that change for this service:** the ones it doesn't pin itself now
come at buttonmatcher's lockfile versions, which buttonmatcher runs in production
(`cryptography` 48.0.1, for one; each build used to take the newest). The base
also holds buttonmatcher-only packages (onnxruntime, the OCR wheel, the ONNX
encoder); nothing here imports them.

**A change to `requirements.txt` now needs a new base first** (`CLAUDE.md`).
Until there is one, the build fails and the running service keeps its image.

**Rollout:**
1. Merge once buttonmatcher's first deploy on the base has checked out (startup
   log, `/health`, one real lot).
2. The trigger builds and deploys as before (`gcloud builds list --limit=3`).
   Then `/health` returns 200 and the next 9 AM scan runs as usual.
3. After that scan, delete the old images in `buttons` (the service's earlier
   revisions point at them, so rolling back past this deploy stops working).

**Checked in the web session:** the CI suite (924 passed, 3 skipped for
`google.cloud`, as in CI), with `tests/test_check_base_pins.py`'s 7, and pyflakes
on the new files. In local Docker, on a stand-in base with this file's
pins (PyTorch, torchvision and CLIP as metadata records, since the sandbox
cannot download them): the build passes and keeps the gunicorn `CMD`; with
`urllib3==2.7.0` it fails with the message. Against real installs, the check
also catches a different CLIP commit and a missing package.

**Outcome (2026-10-18):** merged as #130 (`cf4cc90`). The trigger built and
deployed in about 2½ minutes (the pin check passed and the push to `gcr.io`
worked), `/health` returned 200, and the 9 AM scan handed 3/3 lots to
buttonmatcher. That is the YOLO week, so this service's own CLIP path has not
run on the base yet; it loads the same weights file buttonmatcher does. The
`buttons` repository was deleted the same day (2.3 GiB, three images from
2026-10-16), so rolling back to an earlier revision no longer works. Artifact
Registry for both services is now the one `gcr.io` repository: 1.1 GiB on
2026-10-20, against 7.8 GB in two repositories the week before.

---

## 2026-10-15 — The YOLO week: eBay lots through buttonmatcher, no Gemini

The operator: a one-week test of ebayscout with every photo through the full
buttonmatcher process (learned detector, CLIP + OCR, confirm cards) instead
of the Gem. **On with `EBAYSCOUT_YOLO_TEST=1`** (config-only):

```
gcloud run services update ebay-scout --region=us-east1 --update-env-vars EBAYSCOUT_YOLO_TEST=1
gcloud run services update ebay-scout --region=us-east1 --remove-env-vars EBAYSCOUT_YOLO_TEST
```

- **When on**, the daily feed and `/crawl` hand each lot to buttonmatcher
  (`_handoff_lot_to_buttonmatcher` → `POST <BUTTONMATCHER_URL>/internal/ebay_scout_lot`,
  header `X-Pipeline-Secret` = `PIPELINE_SHARED_SECRET`, the secret the watcher
  already uses with both services; body: picture URL + listing). buttonmatcher
  posts the photo with the title, price and link to #inventory-bot and runs
  it as an automatic Scout lot: count prompt (asking price filled in), the
  learned detector, CLIP + OCR, confirm cards, Scout valuation. See
  buttonmatcher's `ebay_handoff.py`. A lot is marked seen here only on 200.
- `BUTTONMATCHER_URL` defaults to
  `https://button-inventory-404960106109.us-east1.run.app` (`yolo_test.py`).
- **Logs:** buttonmatcher writes the Logger rows: match_log, confirm_log and
  label sidecars as for any Scout lot, and, when the lot is finished, the
  price_log listing rows this service's scan used to write (same shared
  `price_log.listing_rows`, price per button = asking ÷ the operator's count,
  auctions kept out of the averages by the `buying_options` / `bid_count`
  passed in the handoff). Not written while on: the GCS `scan_log` rows and
  reference staging.
- **First version, same day:** ebayscout ran the detector + CLIP itself and
  posted gated cards in #ebay-checker. It had no OCR, no auto-confirm rules
  and no confirm cards (CLIP confirmed 3 of 41 buttons on the first three
  lots), so it was replaced by the handoff. Those three cards' buttons no
  longer do anything.

---

## 2026-10-14 — Logger down to four eBay tabs

The operator asked for four eBay tabs in the Logger workbook: `price_log`,
`price_analysis`, `purchases`, `sales` (`match_log` / `confirm_log` are the
matchers' logs and stay).
- **`price_analysis`** (shared `price_log.py`, ported to buttonmatcher): one
  tab holds both formula tables, the per-year + slogan average at A1 and the
  per-item listed-vs-sold price at M1. `open_price_sheet` creates it if it is
  missing and no longer recreates `price_avg` / `price_by_item`, which were
  deleted from the sheet after this deployed.
- **`/crawl seller <username>`** (`seller_listings.py`) appends to `price_log`
  instead of replacing a `seller_<username>` tab: kind `listing`, source
  `seller`, one row per lot with the lot price and shipping, no year or slogan
  (so never in an average), run_id `seller-<username>-<pulled_at>`.
  Calculated shipping goes in blank, as on a scan row. The 139 kling24toys rows
  of 2026-10-03 were moved into `price_log` the same way.
- **`purchases`** (`purchases.py`) gained `photo`, `photo_url`,
  `identified_buttons` and `photo_check`, folded in from the `purchase_photos`
  tab. A pull never fills them and never blanks them: a refreshed row keeps
  the tab's values (before, a pull dropped every column it did not know), and
  `photo` is rewritten as `=IMAGE(photo_url)` on each write.
- `sales` is filled by hand and unchanged.

---

## 2026-10-13 — price_log listing rows carry the listing's shipping

The search summary's `shippingOptions` was dropped at `_listing_from_summary`,
so every `price_log` listing row had a blank `shipping`. Now
`ebay_client.shipping_cost` keeps the cheapest quoted option (0.0 for free,
None for calculated shipping, which eBay doesn't price without a buyer
location), and it rides summary → pending ctx (`shipping`) → pipeline listing
(`shipping_cost`) → scan_log record (`shipping`) → `price_log.listing_rows`.
Why: buttonmatcher's `/scout sold` fills a sale's blank shipping from the
item's listing row (shared `price_log.log_sale`), because a sold item's page
no longer shows it.

**`/crawl shipping`, once after this deploys** (`shipping_backfill.py`): fills
the rows written before. One Trading API `GetItem` per item number whose
listing rows have blank shipping (~900 the first time, of 5,000 calls a day; a
few minutes, no photos, no Gemini), since Browse returns only live listings and
GetItem still answers for items ended up to ~90 days ago (price_log began
2026-09-30). Only listing rows, only blank cells; calculated shipping and items
eBay no longer returns stay blank and are counted in the Slack line. Rerunnable:
filled cells are skipped. An error mentioning the token stops the run.

---

## 2026-10-12 — purchases tab: each line's shipping, and refunds after checkout

The operator pulled eBay's data export of the account (Purchase History,
2025-10-02 to 2026-10-03, 87 line items) and it was reconciled with the
`purchases` tab. Two columns came out of it (`purchases.py`):
- **`line_shipping`**, every line: the line's share of the order's shipping by
  price × quantity, the split eBay's export uses (greek4sale's $6.00 →
  $3.76 / $0.84 / $1.40, matched to the cent). It is what a lot's cost needs
  when one order holds several lots. Lines add back up to the order's shipping.
- **`order_adjustment`**, first line only like the rest of the order money:
  total − (subtotal + shipping + tax). 0 on 13 of the 15 live orders; −9.36 on
  zoidbergfan01's and −10.70 on redma_5081's, both combined-shipping refunds.

**The 2026-10-04 check answered:** the $12.84 order did NOT show $0 shipping on
the order-level figure. `ShippingServiceCost` and the tax stay as charged at
checkout; only `Total` moves when a seller refunds shipping. `order_total` is
what was paid; `order_adjustment` says how much the parts overstate it.

**Backfill (done by hand in the sheet, 2026-10-12):** the tab only reached back
to 2026-07-07 (GetOrders' 90 days). The export's 63 older line items were added,
`order_status` = `eBay data export`, `line_item_id` = `<item>-export-<UTC time>`
(unique, so a merge keeps them), no order id or tax. Their shipping is the
export's per-line split, in `order_shipping`; with no order id each line keeps
its own. 23 `sold` rows with source `purchase` went into `price_log` for the 22
purchases whose title names one inventory slogan. A later `/scout sold` of the
same item supersedes them (the supersede rule matches kind + ebay_id, not
source).

The next pull (Monday, or `/crawl purchases`) relays the tab under the new
header; rows older than 90 days get both new columns blank. **After that pull,**
copy each `eBay data export` row's `order_shipping` into its `line_shipping`
(it is already the per-line split), so the backfill reads like the live rows.

---

## 2026-10-08 — shared logging: OCR columns and the audit's auto_rule (no behaviour change)

buttonmatcher went Gemini-free on its slash commands (its HANDOFF,
2026-10-08): the learned detector cuts the crops and scene-text OCR
(`ocr_reader.py`, buttonmatcher-only) is a second reader beside CLIP; a crop
confirms when OCR's slogan is CLIP's #1. Its Gemini pipeline is unchanged and
logs the OCR reading beside Gemini's.

Here only the shared `match_logging.py` changed (PRs #119, #120),
byte-identical with buttonmatcher's:
- **match_log CS..CW** (`ocr_text`, `ocr_slogan`, `ocr_score`, `ocr_agree`,
  `ocr_year`), now 101 columns.
- **confirm_log X** `auto_rule` (the rule an audit-held crop would have
  confirmed under), now 24 columns.

ebayscout passes no OCR reading and writes no audit rows, so every one of
these cells is blank on its rows. Following the strategic goal, OCR comes here
only after buttonmatcher's week of live grading proves the rule (no human lane
here, so precision has to be higher before it can stand alone).

---

## 2026-10-04 (later) — purchases tab: the shipping and tax each order charged

**The first live pull worked** (10:07 ET): 24 line items from 15 orders, the
full 90 days, posted in `#ebay-checker`. The token and the call are fine.

**It got shipping wrong on combined orders, so the columns changed:**
- Each line's `shipping` was eBay's `ActualShippingCost`: the listing's own
  shipping before a combined-shipping discount. One order showed $8.75 shipping
  on a $12.84 total (a $12 item plus 7% tax: no shipping was charged).
- `order_total` repeated on every line of an order, so summing it overcounted.
- **Now:** `order_subtotal`, `order_shipping`, `order_tax`, `order_total`, from
  the order-level figures (`Subtotal`, `ShippingServiceSelected/ShippingServiceCost`,
  each line's `eBayCollectAndRemitTaxes` or `Taxes` `TotalTaxAmount`, else the
  order's `SalesTax`), on the order's **first line only**. `item_price` stays
  on every line.
- **The old tab is relaid** by its own header row: `shipping` is dropped, the
  repeated total kept once. Kept rows are now read unformatted; before, a
  re-written price went back as text and would not sum.

**Not verified live yet.** The order-level field names come from eBay's
documented response. Check after the first pull on this code: each order's
subtotal + shipping + tax should equal its total, and the $12.84 order should
show $0 shipping.

**Run `/crawl purchases` once after this deploys, before Monday's scan.**
Monday's 90-day window no longer reaches the 2026-07-07 order. Its rows would
keep the old figures: the total once, no shipping or tax.

---

## 2026-10-04 — `/crawl purchases`: the operator's own eBay purchases

**What it does:** `/crawl purchases [days]` pulls the operator's eBay purchases
into a `purchases` tab of the Logger workbook, one row per line item: date,
seller, item number, title, quantity, price, shipping, order total and status.
- **The call:** Trading API `GetOrders` with `OrderRole=Buyer`.
- **90-day limit:** eBay returns at most the last **90 days**. So the tab is
  **merged** by line-item id rather than replaced: rows eBay no longer returns
  stay. Pull at least every 90 days and the history stays complete.
- **When it runs:**
  - **On demand:** `/crawl purchases`.
  - **Mondays:** by itself at the end of the 9 AM daily scan, pulling the full
    90 days. The operator asked for this on 2026-10-04 ("I don't need it
    daily").
  - It adds no schedule of its own.
- **Monday run details:**
  - It is checked in UTC at the start of `/run-scan`.
  - It runs only on a plain, live scheduled scan: a dry run or a manual variant
    (`?year_crawl`, `?limit`, …) skips it.
  - Until the token exists it stays quiet: a log line, no Slack.
- **Cost:** like `/crawl seller`, a few API pages and one sheet write. No
  photos, no Gemini.

**Needs a new secret, `EBAY_USER_TOKEN`:** a user token for the buying account
(DEPLOY.md §3b), because purchases are private and the app token can't read
them. Until the secret exists, the command posts in Slack that it isn't set up,
and nothing else changes.

**Files:**
- `purchases.py`
- `ebay_client.get_purchases`
- `config.EBAY_TRADING_URL`
- `main.py`: `_start_purchases_pull`, `/internal/purchases`, `_pull_purchases`
  (shared by the command and the Monday run), and the Monday hook in `run_scan`
- `tests/test_purchases.py` and its runner

**Not verified against live eBay.** The session container can't reach eBay. The
tests use GetOrders XML written from eBay's documented response shape. The
operator's first pull is the real check. If a column comes back blank, compare
the field names in `purchases.parse_page` with a real response.

**Not wired into `price_log` or the Inventory sheet.** What the purchases feed
(cost per button, inventory counts) is the operator's call; it isn't made yet.

---

## 2026-10-03 (night) — bulk listing upload recorded: `EBAY_BULK_LISTING.md`

The operator listed 73 buttons/sets on eBay with one Seller Hub bulk upload. The
file that worked is `listing_uploads/2026-10-03_penn-state-button-listings.csv`.
**`EBAY_BULK_LISTING.md`** records the template's working field values, the
operator's listing rules, and the five failed uploads before it. Read it before
building the next batch. In short:
- `Draft` is not an action. Test with `VerifyAdd`.
- Account shipping isn't applied, so shipping must be spelled out in the file.
- Ground Advantage's code is `USPSParcel`.
- The "Fifty Cent" combined-shipping rule is applied in Seller Hub, not in the file.
- **Allow offers:** set `BestOfferEnabled` = `1`. This batch left it blank and the
  operator turned offers on by hand.
- **Photos (§9):** 70 listings got photos with one bulk `Revise`:
  - Set photos plus button crops from the season photos, hosted in a
    shared Drive folder.
  - Link format: `lh3.googleusercontent.com/d/<id>`.
  - The logo must be a Drive copy too: eBay rejects a mix of eBay-hosted
    and self-hosted photos (`20004`).

No service code changed.

---

## 2026-10-03 (evening) — search coverage: five gaps closed, plus `/crawl catchup`

A review of the daily and `/crawl` searches against real titles (kling24toys's
whole store, the operator's sold screenshots) found five gaps. All five are built;
tests are `tests/test_search_coverage.py` and `tests/test_catchup.py` (+ runners).

1. **eBay's total is logged.** Every query's log line now reads
   `→ N unique listings (eBay total T; P page(s) of L)`, so the Cloud Run log
   shows whether a window overflows. Nothing else reads it yet.
2. **Plurals are searched.** `buttons` and `pins` are their own phrases in both
   paths (`SEARCH_BUTTON_TYPES`). Whether eBay folds plurals is unverified;
   kling24toys has four bank sets titled only "BUTTONS/PINS". If eBay folds
   them, the dedup drops the repeats: more Browse calls, no extra Gemini read.
3. **`Mellon Bank {button, pin, buttons, pins}`** joins the daily queries, for
   titles that name only the bank. Some Mellon Bank employee lapel pins will be
   read once each (then seen). Daily: 13 → 23 queries; `/crawl`: 12 → 18.
4. **The apparel filter matches whole words** (`utils.title_has_excluded_keyword`),
   plural allowed: "vest" no longer drops "Harvest", "map" no longer "Mapleton".
   `EXCLUDED_KEYWORD_EXCEPTIONS` removes "yellow jacket" (the 1979 "Sting the
   Yellow Jackets" button) and "new jersey" (Rutgers titles) first. "tshirt" was
   added, since whole words no longer find "shirt" inside it. "christmas" stays:
   dropping it would send Penn State holiday lapel pins to Gemini.
5. **`/crawl` pages.** Up to `CRAWL_MAX_PAGES` (5) newest-first pages of 200 per
   query, so `/crawl 1000` can reach past the newest window. A page that fails
   ends the paging and keeps what was read. The daily scan still reads one page.
   The old comment said eBay rejects deep offsets for app tokens; eBay documents
   offsets to 10,000, and this is the first production use beyond page 1.

**`/crawl catchup [N]`** (`catchup.py`, `main._run_catchup`): still-listed lots
whose LAST seen mark predates `PRICE_LOG_START` (2026-09-30) and that have no
listing row in `price_log` get re-fed once, for their price rows.
- Bare `/crawl catchup` **feeds nothing**: Browse calls plus one sheet read, and
  a Slack line saying how many qualify. `/crawl catchup <N>` feeds up to N
  (cap 1000), **one Gemini read each**. Nothing schedules it.
- A catch-up lot writes scan_log (`"catchup": true`) and price_log only. No deal
  alert, no crop staged into `reference/_staging`, no label sidecar, crop vectors
  or match/confirm rows — each already exists from the lot's first pass.
- Fed lots are marked seen **at feed time** (checkpointed every 25), unlike
  `/crawl`, so a second run can't feed them twice. A lot the Gem never answers
  is not retried.

Not built (named in the review): `PSU` / `Nittany Lions` prefixes on `/crawl`,
the PSU category restriction, misspellings like "BUTON".

---

## 2026-10-03 (later) — no seller is excluded from the scan any more

The operator asked for it ("we want the data"): `EXCLUDED_SELLERS` kept
kling24toys, gertb2002 and wearepinstate out of the daily scan and `/crawl`, so
their lots never reached `scan_log` or the `price_log` listing rows, and the
listing averages left them out. The list is now empty.

- Their lots are fed into the Gemini pipeline like anyone else's, and they can
  raise deal alerts (a needed button, or value over asking) the same way.
- Apparel is still dropped by `EXCLUDED_KEYWORDS` and the Clothing category.
- **Cost:** a few more lots per day for Gemini and CLIP. The daily search still
  reads only the newest 100 per query and skips seen lots, so the first run
  takes only these sellers' lots in those windows, not their whole stores.
  Older listings are not picked up; `/crawl seller <username>` reads a full
  price list without Gemini.
- Pinned by `test_no_seller_is_excluded_from_the_scan`.

---

## 2026-10-03 — `/crawl seller <username>`: another seller's prices, on demand

The operator is pricing a batch of their own listings (season sets and bowl
buttons) and wants to be competitive with kling24toys. **`/crawl seller
kling24toys`** pulls that seller's Penn State listings from the Browse API (the
`sellers:{…}` filter, queries "penn state" / "psu" / "nittany", up to 5 pages of
200 each) and writes them to a **`seller_kling24toys`** tab in the Logger workbook:
item number, title, price, shipping, format, bids, condition, URL. Each pull
replaces the tab. A line in `#ebay-checker` says how many it found, or why it
failed.

- **Cost:** a handful of Browse calls and one sheet write. No photos, no Gemini,
  no CLIP, nothing marked seen. It runs only when typed: nothing schedules it and
  the daily scan never calls it (`test_nothing_but_the_command_pulls_a_seller`),
  in keeping with "no checks beyond the 9 AM scan".
- **EXCLUDED_SELLERS is not applied.** kling24toys is excluded from deal alerts;
  reading its prices is a different job. Apparel keywords and excluded
  categories are still dropped.
- **Matching titles to buttons is left to the sheet**, not done here. The
  comparison is a one-off pricing job, and a seller's own title wording is
  easier to read by hand than to guess at in code.
- Code: `seller_listings.py` (pure: command parsing, Browse params, row shape,
  the tab write), `ebay_client.find_seller_listings`, `main._start_seller_pull`
  → `/internal/seller` (the work runs inside its own request, like `/crawl`).
  Tests: `tests/test_seller_listings.py` (+ runner).

---

## 2026-10-02 — strategic goal: replace Gemini (YOLO + CLIP is the whole pipeline)

**Operator, 2026-10-02: Gemini is to be removed entirely.** The end state for
both services is buttonmatcher's learned YOLO detector finding and cropping
every button, and CLIP plus the reference library naming it, with no Gem call.
This supersedes `STRATEGIC_REVIEW_2026-09.md`'s advice to keep detection
Gemini-guided; the shared strategy docs now say so. The detector counts 98.0%
of 254 operator-reviewed buttonmatcher lots exactly, and Gemini counts 85.4%.

**Nothing changes here yet.** The rollout runs in buttonmatcher first. Its
`HANDOFF.md` entry "2026-10-02 (evening)" has the step list and what replaces
each of Gemini's jobs. ebayscout follows each step only after buttonmatcher has
proved it, because this service has no human lane: a wrong auto here is never
reviewed, and its surest crops auto-stage into the reference set. Do not add
new dependence on Gemini (new Gem prompt fields, new Gemini-only guards)
without asking the operator.

---

## 2026-09-30 — button prices, listed and sold (with buttonmatcher's /scout sold)

Branch `ccr-e3b3d859-dga8r8` in both repos. The goal: an average **listing** price
per button from the scans, and an average **sold** price from the sales the
operator logs with buttonmatcher's `/scout sold`, joined on the eBay item number.

**Per-lot price.** Each pipeline lot's `scan_log/YYYY-MM.jsonl` row now carries
`buttons_detected` (every crop, named or not, minus the carpet guard's
`off_board` phantoms; on this path `crops_scored` has only ever counted the
confirmed crops), `price_per_button` (`asking / buttons_detected`, null with no
price or no buttons; shipping not included), `buttons` (every confirmed button
with its count; `top_matches` keeps five), and now `buying_options` /
`bid_count`, which this path never recorded. Pure logic:
`scan_log.button_price_fields`. The frozen legacy CLIP scan writes none of it.
`tools/market_report.py` averages it per button and leaves auctions out,
because an auction's price at scan time is a bid.

**The sheet: `price_log.py`, a new SHARED byte-identical file** (added to
CLAUDE.md's list, with `tests/test_price_log.py`). Three tabs in the Logger
workbook (`LOGGER_ID`), created at startup when missing:
- `price_log` holds one row per identified button per lot: kind (`listing` from
  this service's scans, `sold` from `/scout sold`), source, `ebay_id` (the item
  number, the join key), year, slogan, `n_in_lot`, `buttons_detected`,
  `lot_price`, `shipping`, `price_per_button`, allocation, `sale_format`, bids,
  `sale_date`, `price_basis`, `superseded`, title, URL and run id. Rows are
  written RAW. The logger fails open, and a `price_log` tab with a different
  header disables it rather than writing under the wrong columns.
- `price_avg` is a `QUERY` pivot. Per year + slogan, it shows the average price
  per button and the lot count, listing beside sold. Auction listings are left
  out of the listing average; superseded rows are left out of both.
- `price_by_item` shows each item's lot price as listed beside its sold price.

Neither formula tab is ever rewritten, and **neither formula has been run in a
real sheet**. If one shows an error, fix it in the sheet, since it's written
only once. Logging a sale again for the same item marks the earlier rows
superseded, so it counts once.

**No sold-price checks run here.** An auction tracker was built the same day
(a watch list, then eBay lookups near each close). It was cut back to a
once-a-day pass, then removed at the operator's request: the 9 AM scan does its
usual work and nothing more, and sales are logged by hand with `/scout sold`.
`tests/test_price_log_wiring.py` pins that none of it comes back quietly.

**Operator, after merge + deploy:** nothing to set up. buttonmatcher needs
nothing new in Slack either: `/scout sold` is text on the existing `/scout`
command.

## 2026-09-27 — CI on production pins; no-overwrite copies; stop list retired

Branch `claude/bot-context-window-check-liwewp` (buttonmatcher has a companion
for the first two).

- **CI installs production's pins.** The workflow reads numpy, OpenCV, Pillow,
  requests, slack-sdk and gspread straight out of `ebayscout/requirements.txt`
  (CI had been testing numpy 2.x / OpenCV 5.0 against a 1.26.4 / 4.11 deploy),
  and fails if a pin disappears.
- **Staging copies never overwrite.** `_copy_to_new_name` passes
  `if_generation_match=0`, so GCS answers 412 instead of replacing a crop and
  the next name is tried.
- **The STOP list is gone.** buttonmatcher retired `stop` on 2026-09-26, but
  this service kept honouring `reference/_staging_policy.json`, which froze the
  slogans it named out of ebayscout staging for good. See DECISIONS.md #32's
  update. The blob is now read by nothing; delete it whenever
  (`gcloud storage rm gs://<bucket>/reference/_staging_policy.json`) — optional.
- **Docs pass (later the same day).** The ten docs shared with buttonmatcher are
  byte-identical again (buttonmatcher took this repo's 09-17 `gcloud storage`
  edits; this repo took buttonmatcher's LOGGER_FRONTS A10/A18/A21 corrections,
  the REFERENCE_SCORING_REVIEW status banner and AUTOMATION_VISION's updated
  ship-safety rules). `CRAWL_TRIGGER.md` and the operator block below used a
  personal identity token for `/run-scan`, refused since 09-26; both now send
  `X-Pipeline-Secret` like DEPLOY.md. `edition_twins.py` /
  `confusable_slogans.py` docstrings no longer say callers fail open
  (buttonmatcher's auto gate now fails closed); this service calls neither
  `should_demote`. CLAUDE.md's shared-file list gained `edition_twins.py` and the
  `detect_*` helpers.

---

## 2026-09-26 (later) — security pass: every public route now checks auth

A stress test of both services (fuzzing, hostile images, route review,
`pip-audit`) found these; all patched with tests that fail on the old code.
Branch `claude/bot-context-window-check-liwewp`.

- **`/run-scan` checked nothing.** The service is public (Slack and eBay call
  it), so anyone could POST `?year_crawl=1&ignore_seen=1`. It now takes Cloud
  Scheduler's OIDC token or the `X-Pipeline-Secret` header. The live job signs
  as a dedicated account, `ebay-scout-scheduler@…` (checked 2026-09-27 with the
  `gcloud scheduler jobs describe` command in `DEPLOY.md`), which is now
  `config.SCHEDULER_SA_EMAIL`; the first cut trusted only the runtime account
  and would have 403'd the 9 AM scan. `test_the_live_scheduler_job_is_accepted`
  pins the job's reported values. Manual curls now use the secret header.
- **`/test-clip` checked nothing** and fetched any URL, unbounded, then ran
  CLIP. Now `X-Pipeline-Secret` only, through `download_image`, which stops at
  25 MB (the scan's downloads too).
- **Internal routes admitted any 127.0.0.1 caller.** Removed; every self-call
  already sends the secret. Secrets compare in constant time.
- **Listing titles went into Slack verbatim** — `> <!channel>` in a title
  pinged the channel. `notifier._esc` escapes titles and seller names.
- **`torch.load(weights_only=False)`** on the bucket caches → `True`, as
  buttonmatcher always had.
- **`pipeline_ingest`** (shared, byte-identical): NaN/inf/absurd numbers are
  dropped instead of crashing the lot. **`parse_price`** reads `inf`/`nan` as 0.
- **Pins:** Pillow 12.3.0, urllib3 2.7.0, idna 3.15. torch 2.2.2 still has
  advisories, mostly unreachable here; upgrading it moves CLIP numerics, so it
  is deferred to its own calibrated change.

`DEPLOY.md` said `--no-allow-unauthenticated`; that cannot work with Slack and
eBay calling the service, and now says so.

---

## 2026-09-26 (later) — cost review: the ID "secrets" become plain env vars

Branch `claude/save-money-ideas-rearde`, both repos. September's bill through
~09-25 is $3.93: Artifact Registry $1.82, Cloud Storage $1.38, Secret Manager
$0.74. Cloud Run's $2.13 is fully covered by its free tier.

**Code.** Secret Manager bills every stored version past the free six (~$0.06 a
month each). `CHANNEL_ID_EBAY`, `SPREADSHEET_ID` and `LOGGER_ID` are a channel
ID and two sheet keys, not credentials, so `_get_secret` now returns a
same-named Cloud Run env var when one is set and falls back to Secret Manager
otherwise (`_PLAIN_ENV_IDS`, `tests/test_plain_env_ids.py`). Tokens and API keys
still come only from Secret Manager. The values live on the service config,
never in this repo (it is public). buttonmatcher does the same for its five.

**Operator, after both merges have deployed, in this order:**
1. Copy the values onto the services, straight from Secret Manager:
   ```bash
   v() { gcloud secrets versions access latest --secret="$1"; }
   gcloud run services update button-inventory --region=us-east1 \
     --update-env-vars="CHANNEL_ID_BOT=$(v CHANNEL_ID_BOT),CHANNEL_ID_BUY=$(v CHANNEL_ID_BUY),CHANNEL_ID_DEBUG=$(v CHANNEL_ID_DEBUG),SPREADSHEET_ID=$(v SPREADSHEET_ID),LOGGER_ID=$(v LOGGER_ID)"
   gcloud run services update ebay-scout --region=us-east1 \
     --update-env-vars="CHANNEL_ID_EBAY=$(v CHANNEL_ID_EBAY),SPREADSHEET_ID=$(v SPREADSHEET_ID),LOGGER_ID=$(v LOGGER_ID)"
   ```
2. Check that both services list them with values, then delete the six
   secrets. Deleting one before its env var is set breaks the next cold start:
   the fallback read fails and the import raises.

**Found, not code (operator actions; check whether they were done):**
- Cloud Storage is 91% Class A operations: 126,062 in ~25 days on a
  multi-region `US` bucket, which pays $0.01 per 1,000 and gets no free tier.
  The data itself is 1.4 GB. Neither service polls the bucket; the Chromebook
  watcher's `pipeline/input/` poll is the likely source.
  **Done (checked 2026-10-08):** the bucket is now single-region `US-EAST1`
  (`gcloud storage buckets describe` → `US-EAST1 region`; the operator moved it
  in late September, keeping the name). Class A there is $0.005 per 1,000, and
  Standard storage in us-east1 gets 5,000 free a month, so the poll now costs
  about $0.70 a month. The operator declined a code change for it (an idle-poll
  backoff or a Pub/Sub notification feed): not worth it at ~$9 a year, and the
  watcher goes when Gemini does. October's bill is the first clean month to
  confirm against.
- Artifact Registry grew 117% in September: every merge stores a full image and
  nothing appears to delete old ones (a keep-3-newest cleanup policy was
  recommended).
- Unused secrets: `GEMINI_API`, `DRIVE_SA_JSON`, `DRIVE_FOLDER_ID`, `BUCKET_NAME`.

---

## 2026-09-26 — glare-mat detection fix (shared with buttonmatcher)

PR #104 (merged): `detect_pipeline.py` got buttonmatcher's `detect.py` fix. A
white mat under a blue glare cast reads S≈74, inside `lower_blue`'s S≥70, so
the saturated-mask fallback adopted the mat as "buttons". New fallback variant
`blue_strict` (saturation floor = background S + 40), tried only when the
background is bright (`bg_mean_v > 170`); ungated it regressed five cast/navy
fixtures. The fixture (`tinted_white_frame_12.jpg`) and its regression test
live in buttonmatcher. `diff` the two detectors before touching either.

Everything else from that session was buttonmatcher-only (reference curation
now runs itself: `/reference refresh`, toss-ups retired, `stop` / `reindex`
retired) — see buttonmatcher's `HANDOFF.md`, 2026-09-26. The value rule and
`/reference` do not exist in this service.

---

## 2026-09-24 — carpet guard + shared-file sync (buttonmatcher's large-lot work)

buttonmatcher's 128-crop Mellon lot showed that crops cut at Gemini points can
land on bare carpet and still resolve (anchored by construction). ebayscout now
stamps `off_board` on any Gemini-positioned crop whose button-mask fill is
< 0.30: AUTO refused and DB-direct skipped, so a phantom never adds value to a
deal. Kill switch `BUTTONMATCHER_CARPET_GUARD=0`. `gemini_geometry.py` and
`pipeline_ingest.py` are byte-identical with buttonmatcher again;
`pipeline_ingest` now carries the pure split/merge helpers, but **ebayscout
does not split large lots yet** (buttonmatcher does; see its
`GEMINI_PIPELINE.md` → *Large lots*). The revised Gem prompt of record lives
in buttonmatcher's `GEMINI_PIPELINE.md`.

---

## 2026-07-09 — where the live work actually is

> **2026-09-14 — read `../STRATEGIC_REVIEW_2026-09.md` (repo root) first.** A
> full review of both repos: verdict, direction check against the automation
> program, ten ranked defects (SR-01…SR-10) with fix shapes, a 90-day plan,
> and the records that were stale (all corrected).

> **2026-09-15 — `../REFERENCE_SCORING_REVIEW.md`:** the reference-library
> review; ebayscout's items are RS-03 (intake dedup) and RS-04 (lot id in
> staged crop names).

> **2026-09-18 — the Gemini coordinate scale is PER AXIS**, and
> `pipeline_ingest.py` was a shared file nobody had written down. Fixed in
> both repos; see the 2026-09-18 entry below and `../tested_hypothesis.md`
> §4.5a.

### 2026-09-18 — crop vectors kept, and staged crops finally say where they came from

§10 of `REFERENCE_SCORING_REVIEW.md` (shared, read §10.7 first) replaces the
composite quality score with a measure taken on real confirmed crops: does this
reference photo make a real crop of that button rank #1? That needs the crop's
CLIP embedding, which this service computes for every crop of every lot,
multiplies against the reference and text banks, and drops one line later.

ebayscout's half, all of §10.5 step 1:

- **`crop_vectors.py` is a new shared, byte-identical file** (added to
  `CLAUDE.md`'s list, along with `label_harvest.py`, which was in the same
  position — shared in practice since July, missing from the list). Pure stdlib:
  the sidecar's naming and payload contract, the staged-crop name and its parsers,
  and the `BUTTONMATCHER_CROP_VECTORS` kill switch.
- `clip_matcher.match_crops_with_diagnostics` takes a `vec_sink` and fills it from
  the encode it already runs — no second pass, so a crawl costs one array copy.
  The pipeline writes `pipeline/embeddings/<job_id>.npz` beside the lot's
  `pipeline/labels/` sidecar (`seen_items.write_crop_vectors`, numpy imported in
  the function as every heavy import here is).
- **RS-04, and it mattered most here.** Staged crops are now
  `<ms>__lot-<job_id>__crop-<n>.jpg`. They were `<ms>.jpg` — this service is the
  larger source of staged crops, ~92% of the review queue, so buttonmatcher's
  "+N more from this lot" collapse was blind on almost the whole queue and six
  crops of one photo read as six independent candidates. The crop number comes
  from the manifest and falls back to the temp blob's own name, so a manifest in
  flight across the deploy still keys its crops; a crop that cannot be keyed
  still stages, because losing the join costs a measurement and an unstaged crop
  is gone.

No thresholds moved and no decision changed. The curation flow, the backfill, the
value function and its shadow all live in buttonmatcher — this repo only supplies
vectors and correctly-named crops.

**Not run:** nothing against Cloud Run, GCS, Slack or CLIP. 433 pure tests pass
in a web session (34 new); `detect_color` (cv2) and `goal_tracker_repair`
(openpyxl) are CI's.

### 2026-09-18 — per-axis Gemini coordinate scale (shared-file fix, landed here too)

A buttonmatcher pipeline lot posted **22 buttons for a photo of 13**, with ten
phantom crops auto-confirmed and every real button demoted to a manual card.
Cause: Gemini answered with `x` in percent and `y` on its native 0-1000 scale
**in one response**, and `pipeline_ingest`'s scale check was whole-response, so
it rescaled both axes and fixed `y` by crushing `x` into a strip down the left
edge of the frame.

**This was live here too.** `pipeline_ingest.py` is byte-identical across the
two repos — it just was not in `CLAUDE.md`'s shared-files list, which is why
nobody was looking. Scale is now decided per axis; `coord_scale` gains `mixed`
and `coord_scale_x`/`_y` carry the detail. The live response is a verbatim
fixture in `tests/test_pipeline_ingest.py` (30 tests). Pure-python suites here
pass, `test_buttonmatcher_parity` included.

ebayscout has no human review lane, so the buttonmatcher-side consequence (a
phantom auto-confirm writing an inventory count with no click) has no analogue
here — but the same bad coordinates would have mis-cropped buttons feeding the
deal alert, which is its own silent wrong answer.

Full write-up: `../tested_hypothesis.md` §4.5a (byte-shared). Gem-prompt
changes: buttonmatcher `GEMINI_PIPELINE.md`. `CLAUDE.md`'s shared-files list now
names `pipeline_ingest.py`, `gemini_geometry.py` and `gemini_resolve.py`, with
a note that the last one legitimately differs by one import hunk.

### 2026-09-14 — WS1 of the review is implemented

The review's first workstream, in both repos. **Reviewed by reading and covered
by tests; nothing here has run against Cloud Run, GCS or Sheets** — no web
session can. What this repo carries:

| | What changed | Where |
|---|---|---|
| **SR-02** | One writer for `seen_items.json`. The legacy CLIP scan loaded the dict once and uploaded it back wholesale, erasing any pipeline confirmation that landed in between — the lot was re-fed and re-alerted. Both writers now reload-apply-save under `_seen_lock`. | `main.py` |
| **SR-04** | The scan log is partitioned: `ebay_scout/scan_log/YYYY-MM.jsonl`. Every lot used to download and re-upload the entire log to add one line. The month comes from the record's own `ts`. The readers take a file, a directory, or both. | `scan_log.py`, `seen_items.py`, `tools/` |
| **SR-07** | `ENABLE_UNDERVALUED_ALERTS` is read. It said `False` and nothing consulted it while the alerts fired; it now says what the service does (`True`) and switching it off works. | `config.py`, `main.py` |
| **SR-08** | The dead `/scout` handlers are gone (230 lines, no caller since PR #17). The legacy CLIP-only scan is **frozen**, not deleted — DECISIONS.md #33. | `main.py` |
| **SR-11** | GitHub Actions runs every `ebayscout/tests/run_*.py` — `test_buttonmatcher_parity` included — on push and PR. torch stays out. | `.github/workflows/tests.yml` |
| **SR-12** | This file's title date, the Cloud Scheduler item (now an explicit unverified ask), `CLAUDE.md`'s `/scout` claim, DECISIONS.md's undervalued row, and the shared roadmap/brief corrections. | docs |

buttonmatcher carries SR-01 (the Bot Writes tail flushed in-request), SR-03
(the confirm loop chunked across requests), SR-06 (the write ledger reseeded
from Bot Writes) and SR-10.

**SR-05 is now DONE (2026-09-20):** the correction affordance the Stage-D
gate needs, built in buttonmatcher (this service has no human lane). It had
never existed, so A10 sat at zero against ~3,988 auto-path confirmations and
read as a discipline problem; A10 moves BLOCKED → OPEN, stage 1 until rows
land.

**SR-05's second half shipped too (2026-09-20):** the 1-in-N audit sample, also
in buttonmatcher — a hash picks 1 pipeline lot in 10, withholds every
auto-confirm on it (`gemini_auto` and the A18 ladder), and grades the
operator's answer against what the auto would have written (`audit_shadow` vs
`audit_hit` / `audit_miss`). It skips lots of 15+ buttons, so the number is
SMALL-LOT auto precision — A10 can close on it, E4 spans both lot shapes and
cannot. **What lands in THIS repo** is the workbook side:
`tools/build_goal_trackers.py` gained two A10 cells (sampled autos, sampled
precision) and two E2 cells (the per-shape `auto_overridden` override rate),
and now excludes `audit_*` from every denominator that says "confirmations" —
otherwise turning the sampler on would have inflated E4's own ≥300 gate. That
pass also fixed A25's share, whose denominator was a raw COUNTA of confirm_log.
**The workbook needs a repair run** for the new cells: rebuild the Apps Script
and paste it, and the REPAIR tab must then read **build `1af63410`** (it was
`c302a789`). The new rows are A10 +2 and E2 +3, and `LIVE_ROW_BUDGET` moved
with them, so the repair relays those two tabs out rather than writing over
their PROGRESS LOG.

**Also corrected (2026-09-20):** E2's gate said `auto_overridden` "has no UI
affordance, so it cannot be the tripwire". It has had one since 2026-07-19
(✏️ Fix count → `count_source="auto_overridden"`); the claim was written
2026-07-18, was true for a day, and was copied into the 2026-09-07 restatement
with the "yet" dropped. What it lacked was a reader, which E2's tab now has.
It is a floor, not a rate — the one-tap default lets an unchecked count through
as `auto` — so it trips the rollback but cannot close the gate. Nothing in this
service writes that column (no human lane); it is buttonmatcher's upload path.

**Watch on the first live feed after deploy:**
1. `>>> SCAN LOG: Appended 1 records to ebay_scout/scan_log/2026-09.jsonl` —
   the partition, not the old blob.
2. `gcloud storage ls gs://…/ebay_scout/scan_log/` shows one object per month.
   The old `scan_log.jsonl` is untouched history; `gcloud storage du` it
   (review ask #2) and decide whether to split it or leave it.
3. Deal alerts still post; an undervalued one still posts unless you set
   `ENABLE_UNDERVALUED_ALERTS=False`.

The dated entries below end at 2026-06-20; the active work stream since then
is the **detection/matching automation program**, tracked in repo-root docs
shared byte-identical with buttonmatcher:

- **`AUTOMATION_ROADMAP.md`** — live phase status (start here).
- **`AUTOMATION_VISION.md`** — the strategy (mask blindness, measurement
  doctrine, the Stage A→D rollout staircase).
- **`tested_hypothesis.md`** — consolidated confirmed/refuted hypotheses;
  check it before re-proposing anything.
- **`LOGGER_FRONTS.md`** — the register of every front we measure with the
  Logger (instrument, gate, standing), spanning the four docs above. The
  Progress Trackers workbook is generated from it.
- `docs/archive/HOUGH_AND_LOGGING_UPDATES.md` is historical (frozen); `match_logging.py`
  is the canonical log schema.

buybot was decommissioned 2026-07-05 — shared files sync across
buttonmatcher + ebayscout only.

---

## 2026-06-20 — daily scan promoted to the Gemini pipeline; `/crawl` stays a manual one-off (PR #37, MERGED + deployed)

Branch `claude/crawl-unify-with-daily-pull` (PR #37, merged into `main`).

> ⚠️ **Hotfix follow-up (2026-06-21, PR #39):** as first deployed, the daily feed
> crashed every run — `FEED[daily]: search failed: name 'ebay_client' is not
> defined`. `_collect_ebay_listings` used `ebay_client` without the lazy
> `from . import ebay_client` the other callers use. Fixed in **PR #39** (also
> clears the same latent break on the CLIP daily path). **Daily feed only works
> once #39 is merged + deployed.**

**The 9am daily `/run-scan` now FEEDS THE GEMINI PIPELINE by default** (detection →
Gemini → CLIP via `process_pipeline_lot`) instead of the legacy CLIP-only scan.
The daily scan is the automated default going forward; `/crawl <N>` is the manual
one-off. Key points:

- `_run_crawl(n, source, ignore_seen, dry_run)` is the shared feed. `source`
  selects the search and tags lots (pipeline detection mode + `scan_log.command`
  + Slack label): `"daily"` → the daily pull (`_collect_ebay_listings`:
  `EBAY_SEARCH_QUERIES` + PSU restricted to Sports-Mem); `"/crawl"` → its own
  `CRAWL500_QUERIES`. **The two query sets stay SEPARATE on purpose** (a
  unification attempt was reverted at the user's request — see
  `SEARCH_TERMS_AUTO_VS_CRAWL.md` and DECISIONS #30).
- `run_scan()` default pass → `_run_crawl(config.DAILY_PIPELINE_N, source="daily",
  …)`, honoring `?ignore_seen` / `?dry_run` / `?limit` and `config.DRY_RUN`. The
  `year_crawl` / `era_crawl` / `hunt_ids` market-DB variants stay on the CLIP path.
- New config: **`DAILY_PIPELINE_FEED`** (env, default ON — set `0` to revert the
  daily run to the CLIP scan with no redeploy, e.g. if the watcher workers are
  down) and **`DAILY_PIPELINE_N=1000`** (seen-aware → daily increments are just
  the day's new listings; caps the first run).

**Operator state / next steps:**
- Cloud Scheduler job `ebay-scout-daily` (us-east1) was **resumed** (was PAUSED).
  ⚠️ **UNVERIFIABLE FROM HERE, AND STILL OPEN AS AN ASK (review ask #1).** When
  this was written its `attemptDeadline` was **180s** — a large feed cannot
  finish in 3 min, so Scheduler marks the run failed and retries (the
  `_scan_lock` makes a retry a 409 no-op, so no double-run, but the logs show
  failures). No web session can read Cloud Scheduler, so nobody has been able
  to confirm whether it was bumped. **Operator: run the check and replace this
  bullet with the answer either way.**
  ```
  gcloud scheduler jobs describe ebay-scout-daily --location=us-east1 \
      --format='value(attemptDeadline)'
  # if it is not 1800s:
  gcloud scheduler jobs update http ebay-scout-daily --location=us-east1 \
      --attempt-deadline=1800s
  ```
  Today's feeds are small (2–32 lots/day) so it has not bitten; a backlog day
  or a `?limit` chunk run is when it would.
- First daily run size depends on the shared first-run marker
  (`gs://60d488c5-9c8e-4acc-aac-button-data/ebay_scout/ondemand2_state.json`): if a
  prior `/crawl` already tripped it → small incremental; if unset → feeds up to
  1000 in one synchronous request (preview with `POST /run-scan?dry_run=1`).
- The feed is async: deals post as the two Chromebook watcher workers process each
  lot; if workers are down, lots queue (nothing lost; `DAILY_PIPELINE_FEED=0` is
  the escape hatch). Both workers (0 and 1) must be running.



Branch `claude/buttonmatcher-gemini-ebayscout-vs0f83` (PR #32).

**`/crawl <N>` replaces both `/crawl10` and `/crawl500`.** One Slack slash command
now takes the lot count instead of two fixed-size endpoints:
- `@app.command("/crawl")` parses `N` from the command text, validates
  `1 … CRAWL_MAX_LOTS_CAP` (=`1000`; junk / out-of-range gets a usage message and
  no run), and kicks `/internal/crawl?n=N`.
- `_run_crawl(n)` (was `_run_crawl500`) runs the same on-demand2 **seen-aware**
  search (Citizens/Mellon/Central-Counties), capped at the caller's `N`; the
  first-run marker still lets the first run include already-seen lots, later runs
  feed only unseen. `_run_crawl10` and the `/crawl10`/`/crawl500` handlers +
  `/internal/crawl10`/`/internal/crawl500` routes were removed; `CRAWL10_*` config
  dropped (`CRAWL500_QUERIES/BANKS` kept as the search list).
- `/crawl 10` is the small validation run (seen-aware now, unlike the old
  repeatable `/crawl10`); `/crawl 800` (≤1000) is the big paid run.
- Operator step: register the `/crawl` slash command in Slack (Request URL =
  existing `/slack/events`); the old `/crawl10`/`/crawl500` commands can be removed.

**Two-worker Gem pipeline is live.** Run one `watcher.py` per Gemini account
(crc32 sharding by `worker_index`/`worker_count`), each with its own Chrome profile
(`user_data_dir`) pre-authenticated to that account. Full schema + the Google
"browser not secure" login workaround + the Gem JSON-validity rule (single quotes
inside slogans, never raw `"`) are in **`docs/archive/PIPELINE_WATCHER_CONTRACT.md`**.

Related buttonmatcher work this session: `/reference` 404-race fix (concurrency
guard + tolerant promotion) and the revert to manual review (`REF_FLOOR=2`).

---

## 2026-06-05 — buttonmatcher scoring/logging + green/auto gate + `/crawl500`

Branch `claude/ebay-scout-auto-ondemand-I8AOS`. Major convergence onto
buttonmatcher's pipeline plus a new on-demand search (full rationale: **DECISIONS
#28**).

Shipped:

1. **Exact scoring parity** with buttonmatcher (`ALPHA=BETA=0.5`, single `>0.9`
   boost, `<0.3` penalty, capped rarity tiebreaker, dual-signal year selection).
   New pure-python `scoring.py` (tiers + rarity); `clip_matcher.init()` builds the
   `word_freq` table.
2. **Green/auto-only confirmation.** A crop counts only when AUTO (`≥0.85`) or
   GREEN (`≥0.82` / gap `≥0.12`). Needed = a confirmed button with
   `amount_needed>0`. Daily tallies now `alerted / confirmed_not_needed / rejected`.
   Decision logic refactored into shared `_evaluate_listing` (used by the daily
   scan and `/crawl500`).
3. **buttonmatcher logging, per event.** `match_logging.py` copied verbatim
   (+ a 429 retry); writes `match_log`/`confirm_log` to the shared `LOGGER_ID`
   workbook as `service="ebayscout"`. One row per crop + one per auto/green
   confirmation, **flushed per image / per confirmation** so a throttle/crash
   never loses work. `image_proc.detect_and_crop(return_diag=True)` feeds the
   detection diag; `clip_matcher.match_crops_with_diagnostics` produces the
   restricted + shadow leaderboards.
4. **`/crawl500`** Slack slash command → new `/slack/events` Bolt route → kicks
   `/internal/crawl500` via `SERVICE_URL` + `X-Internal-Secret`. Fixed
   Citizens/Mellon/Central-Counties × button/pin/badge/pinback search (12
   OR-expanded queries), **cap 500**, **no seller exclusion**, first-run re-scans
   seen (`ONDEMAND2_STATE_BLOB`). Secrets reused: `SIGNING_SECRET_ES`,
   `CHANNEL_ID_EBAY`, `LOGGER_ID` (all already in Secret Manager).

Tests run in-session (no torch/slack/gcs here): `pytest ebayscout/tests/` minus
the 4 modules needing those libs → **178 passed, 3 skipped** (the skips are the
GCS-mocked `/crawl500` state tests, CI-only). New: `test_scoring.py`,
`test_match_logging.py`, `test_crawl500.py`. All modules `py_compile`-clean.
Matcher/CLIP/notifier/sheets/seen tests still need CI.

**Next / verify in prod:**
- Deploy (`cloudbuild.yaml` now sets `SERVICE_URL`); confirm `SIGNING_SECRET_ES`
  is live and point the `/crawl500` Slack command Request URL at
  `https://ebay-scout-404960106109.us-east1.run.app/slack/events`.
- Smoke: run `/crawl500`, confirm rows land in the `LOGGER_ID` workbook's
  `match_log`/`confirm_log` (tagged `ebayscout` / `/crawl500`), the summary posts,
  `ondemand2_state.json` flips after run 1, and run 2 skips seen lots.
- Watch the first daily `/run-scan` under the stricter green/auto gate (expect
  fewer, higher-precision alerts).
- **Cost:** `/crawl500` is a heavy paid run (≤500 eBay+CLIP lots; first run also
  re-scans seen) — treat like `?year_crawl=1`.

## 2026-05-30 — Backfill log analysis + chunk/dedup/audit

Analyzed the May 29–30 dry-run backfill (rev 00031, **pre-#12**) from the Cloud
Run stdout export + the 72-record daily `scan_log.jsonl`. Key findings:

- **Headline was ~20% inflated by cross-pass duplicates**: 1024 rows were only
  **814 unique listings → 405 needed** (not 469). `ignore_seen` skipped dedup.
- **15.5h runtime = a CPU-starvation cliff**: 750 listings processed in ~25 min
  at full CPU, then ~274 over 15h. `/run-scan` is synchronous but
  `gunicorn timeout=0` lets the worker outlive Cloud Run's request window; past
  it, CPU is throttled and the tail crawls. **Big backfills must be chunked.**
- **~48% of needed hits are < 0.60** (ride the title-year corroboration floor) —
  left as-is; user chose to **stay recall-biased** (no threshold change).
- **Reference over-matching**: "Penn State Pins To Win" tops crops in 17/72
  listings; 7 listings fully degenerate; some 0.00 (coverage gaps, CCB era).
- Placeholder "Slogan Unknown" was 49/405 needed hits — **#12 fixes this**; ship it.

Shipped this session (branch `claude/scan-logs-analysis-4U2Q9`):

1. **`utils.dedup_listings`** + applied in `_run_daily_scan` before the loop
   (drops cross-pass dup item_ids; logs the count).
2. **Chunk mode `/run-scan?limit=N`** — resumable, forward-only; processes ≤N
   unseen per call so each stays inside the CPU window. Returns `remaining` in
   the JSON (re-issue until 0). Must run **live** (dry-run writes no seen cursor).
   This is the unblocker for the live shopping-list backfill (next step #3).
3. **`ebayscout/tools/audit_reference_coverage.py`** — `--scan-log` (pure-Python
   attractor/degenerate/zero-score audit; runs anywhere) and `--coverage`
   (needed-vs-reference gap list; needs torch+GCS+Sheets → Cloud/CI).

Tests: `python -m pytest ebayscout/tests/test_main.py ebayscout/tests/test_audit.py -q`
→ **85 passing** in-session (added dedup + audit-core tests). Matcher/CLIP tests
still need CI.

---

## TL;DR — current state

- The bot was reframed from a (broken) **auto lot-valuer** into a recall-biased
  **"needed-button detector"**: the scan flags eBay listings that plausibly
  contain a button still needed (`amount_needed > 0` in the Google Sheet) and
  says *"review with `/scout`"*; the human values it manually.
- **Manual `/scout`** works now (was stuck in a "still loading" loop): a slash
  command wakes CLIP, uploads self-heal, the heavy analysis runs **inside an
  in-flight HTTP request** (Cloud Run throttles background threads to ~0%), and
  there's a confirm-count+era step plus a "was the era right? ✅/❌" feedback button.
- **Matching is year/era/decade-aware**: when the year is known (title, search
  query, or confirmed era) matching is restricted to that year/era → far less
  year-confusion.
- **On-demand crawls** beyond the daily scan: `?year_crawl=1` (exact needed
  years), `?era_crawl=1` (Mellon+Citizens banks), plus `?ignore_seen=1` /
  `?dry_run=1` switches. Central Counties stays in the always-on daily scan
  (rarest era).
- A full **dry-run backlog crawl finished**: **1,024 listings → 469 needed
  candidates** at threshold 0.60. Digest posted to Slack `#ebay-checker`.

## PRs (this session)

| PR | Content | State |
|----|---------|-------|
| #7  | `/scout` wake + upload self-heal; reframe scan as needed-button detector; multi-photo, top-K, title-year, scan-log groundwork | merged |
| #8  | `?ignore_seen` backfill switch + `?dry_run` + Slack preview digest | merged |
| #9  | Year-aware matching (`restrict_years`) + `?year_crawl=1` needed-year crawl | merged |
| #10 | Manual analysis moved into an in-flight request (fix ~19-min throttle); `CLAUDE.md` budget constraints; throttle-guide hardening | merged |
| #11 | `/scout` confirm count+era + era feedback buttons; era-tagged searches + `?era_crawl=1` | merged |
| **#12** | Demote "Slogan Unknown" from scan alerts; remove the 12-button cap (multi-scale Hough, sub-batched encode); `scan_log` checkpoint every 50; decade-aware restriction; **this handoff** | **open — merge to ship** |

> Always re-query the GitHub API for PR state before acting on it; don't trust
> this table blindly.

## How it works now (quick map)

- `main.py` — Flask + Slack Bolt. Routes: `/slack/events` (events, slash
  commands, interactivity), `/run-scan` (daily + crawls; params `dry_run`,
  `ignore_seen`, `year_crawl`, `era_crawl`), `/internal/manual-analysis`
  (in-flight `/scout` work), `/health`, `/test-clip`, `/ebay/account-deletion`.
- `_run_daily_scan` — fetch listings (general / year-crawl / era-crawl), per
  listing detect→match→needed-check→alert; checkpoints `seen_items.json` **and**
  `scan_log.jsonl` every 50.
- `clip_matcher.py` — CLIP ViT-B/32 (full-precision eager CPU); `match_crops_batch`
  (top_k, `restrict_years`, sub-batched); `guess_lot_era`.
- `image_proc.py` — `detect_and_crop`: scan mode = multi-scale Hough, uncapped
  (safety ceiling `MAX_CROPS_PER_PHOTO`, raised by title count); count mode
  (manual) unchanged.
- `utils.py` — pure, unit-tested helpers (`extract_years`, `extract_decades`,
  `needed_years`, `build_year_queries`, `build_era_queries`, `era_year_set`,
  `parse_confirmation`, `is_non_alerting_slogan`, `extract_lot_count`, …).
- `config.py` — all tunables. `sheets_client.py` (buy rules), `ebay_client.py`
  (Browse API), `notifier.py` (Slack), `seen_items.py` (GCS dedup + scan log).

## Hard constraints (see CLAUDE.md — do not violate)

- **Scale-to-zero. `--no-cpu-throttling` and `--min-instances=1` are OFF
  BUDGET.** Keep CPU for heavy work by running it inside an in-flight request.
- Keep `--max-instances=1` (single-container `pending_scans`).
- Never re-introduce `quantize_dynamic` on CLIP (#12 in DECISIONS — zeroed scores).
- Remote session has **no GCP access** (can't read Cloud Run logs / GCS). Slack
  `#ebay-checker` is the shared output surface. Full ML stack isn't installed —
  only pure-Python tests run in-session.
- Re-query GitHub API before stating PR state. Don't suggest deploy/merge actions
  while a scan is running (a redeploy kills the in-flight run).

## Known issues / gaps

- **Reference-data coverage gaps**: some real CCB/CCNB pins score `0.00` →
  rejected (e.g. 1983/86/87 "We Won The War", "No Bull") — those (year, slogan)
  pairs likely aren't in `vectors.pt`/`text_features`. Audit reference coverage,
  especially the rarest CCB era.
- **Cross-pass duplicates**: `all_listings` isn't deduped across the non-PSU and
  PSU passes (each dedups internally), and `ignore_seen` bypasses the loop dedup
  → some listings processed/listed twice (inflates the 1,024 / 469 counts).
  Cheap fix: dedup `all_listings` by `item_id` before processing.
- **Threshold tuning**: 469/1,024 candidates at 0.60 is high. ~51% of needed
  hits were < 0.60 (let through by title-year corroboration dropping the bar to
  0.45) — consider raising that corroboration floor (~0.55). Tune from the digest
  scores.
- **Dense-lot recall**: PR #12 uncaps + goes multi-scale, but truly tiny buttons
  in 100+ photos may still be missed; `HOUGH_RADIUS_SCALES` / `IMAGE_MAX_DIM` can
  be pushed if logs show misses.
- **`/scout` era classifier is unvalidated** — heavily logged (`ERA:` lines) so
  it can be evaluated from real use; it's an overridable suggestion only.

## Next steps (ordered)

1. **Merge #12 and let it deploy** (only after the running crawl is fully done —
   a redeploy kills in-flight runs).
2. **Slack one-time setup** (DEPLOY.md): register the `/scout` slash command and
   enable **Interactivity** (Request URL `…/slack/events`), then reinstall — the
   era feedback buttons need Interactivity.
3. **Produce the shopping-list product**: run a **live** backlog
   (`?ignore_seen=1`, no dry-run) on the new code so `scan_log.jsonl` is written
   (every 50, durable) → export a deduped, ranked CSV/sheet: score · year ·
   needed slogan(s) · asking price · seller · eBay link. (The just-finished run
   was dry-run on old code, so no `scan_log.jsonl` exists; the digest shows only
   the top 25 of 469.)
4. **Tune `NEEDED_MATCH_THRESHOLD`** from the digest/scan-log score distribution;
   consider the title-year corroboration floor.
5. **Dedup `all_listings`** by `item_id` (the cross-pass duplicate fix).
6. **Audit reference-data coverage** for missing CCB/CCNB (and other) slogans
   that score 0.00.
7. Going forward: **daily scans only** (cheap, forward-only) unless intentionally
   running another big crawl. Daily scans use the better criteria once #12 is in.

## Verifying / running (operator)

```bash
SERVICE_URL=$(gcloud run services describe ebay-scout --region=us-east1 --format='value(status.url)')
# A personal identity token is refused since 2026-09-26; use the shared secret
# (DEPLOY.md, "Smoke Test").
TOKEN="X-Pipeline-Secret: $(gcloud secrets versions access latest --secret=PIPELINE_SHARED_SECRET)"

# Preview a crawl (posts a Slack digest; with #12, also persists scan_log every 50)
curl -X POST "${SERVICE_URL}/run-scan?year_crawl=1&dry_run=1&ignore_seen=1" -H "$TOKEN"
# Live backlog for the shopping list (writes scan_log.jsonl)
curl -X POST "${SERVICE_URL}/run-scan?ignore_seen=1" -H "$TOKEN"            # daily-set live backfill
curl -X POST "${SERVICE_URL}/run-scan?year_crawl=1&ignore_seen=1" -H "$TOKEN"

# Read progress/needed-year facts (read-only; safe during a run)
gcloud logging read 'resource.type=cloud_run_revision AND resource.labels.service_name="ebay-scout" AND (textPayload:"Year crawl over" OR textPayload:"YEAR-CRAWL" OR textPayload:"scan complete")' --freshness=2d --order=asc --format='value(timestamp,textPayload)'
```

Pure tests (run in-session): `cd ebayscout && python -m pytest tests/test_main.py -q`
(74 passing). Matcher/notifier/clip tests need the full stack (CI).
