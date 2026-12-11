# eBay Button Scout — Deployment Guide

> **Status (2026-11-10):** the deploy, secrets, scheduler and Cloud Build
> sections below are current. These parts are not, and are marked where they
> appear: the manual-upload flow and the `/scout` slash command (removed,
> PR #17, 2026-06-03; only `/crawl` exists), the `?ignore_seen` / `?year_crawl`
> / `?era_crawl` / needed-year material (the **frozen legacy CLIP scan**, reached
> only with `DAILY_PIPELINE_FEED=0` or those query flags), and every mention of
> `/pipeline/notify` and the watcher (retired 2026-10-25). Today the daily
> `POST /run-scan` hands each unseen lot to buttonmatcher
> (`ebayscout/HANDOFF.md`, "Where things stand").

A Cloud Run **Service** (gunicorn + Flask, entry point `ebayscout/main.py`)
that scans eBay + Etsy for Penn State football button lots and posts Slack
alerts for undervalued lots and listings containing buttons you still need.

The daily scan is triggered by **Cloud Scheduler → `POST /run-scan`**. The same
service also handles Slack file-upload events (`/slack/events`) and the eBay
Marketplace Account Deletion endpoint (`/ebay/account-deletion`).

Estimated cost: **~$1/month** (Cloud Run + Cloud Scheduler).

> **eBay API note:** This bot uses the eBay **Browse API**. The legacy Finding
> and Shopping APIs were decommissioned by eBay on **2025-02-05** and no longer
> work. The Browse API requires an OAuth application token built from your
> **App ID (client id)** + **Cert ID (client secret)** — see below.

> **Storage CLI note:** every bucket command here uses `gcloud storage`, not
> `gsutil`. Google drops `gsutil` from the default Cloud CLI bundle after
> **March 2027**; `gcloud storage` is the supported replacement and shares the
> `gcloud` credentials the rest of this guide sets up.

---

## Prerequisites

### 1. eBay Developer Account (free)
1. Register at https://developer.ebay.com
2. Sign in → **My Account → Application Keys**
3. Create a **Production** app (or use an existing one)
4. Copy the **App ID (Client ID)** → secret `EBAY_APP_ID`
5. Copy the **Cert ID (Client Secret)** → secret `EBAY_CERT_ID`

> The Browse API uses the OAuth **client-credentials** grant: the bot exchanges
> the App ID + Cert ID for a short-lived application access token at runtime
> (scope `https://api.ebay.com/oauth/api_scope`). No user login or refresh
> token is involved. The default application scope is sufficient for
> `item_summary/search`.

### 2. Slack App
1. Go to https://api.slack.com/apps → **Create New App → From Scratch**
2. Name: `eBay Scout`  Workspace: your workspace
3. Go to **OAuth & Permissions → Scopes → Bot Token Scopes** → add `chat:write`
4. **Install to Workspace** → copy the **Bot User OAuth Token** (`xoxb-...`)
5. Invite the bot to your `#ebay-scout` channel: `/invite @eBay Scout`

> **Removed (PR #17, 2026-06-03):** the manual-upload flow, `/scout`, the
> `file_shared` / `message.channels` subscriptions and the era buttons below no
> longer exist in this service; they live in buttonmatcher. Only `/crawl`
> (`@app.command("/crawl")`) is registered here. Kept as history.

The manual-upload flow also needed the Events API and a slash command pointed at
the same `/slack/events` endpoint (Slack Bolt routes both through it). The flow
is two steps: upload a photo → reply `$price | source` → the bot replies
*"Found ~N buttons, era looks like X — reply `go` or correct count/era"* → reply
`go` (or e.g. `mellon 42`) → lot valuation. Era detection is heavily logged
(`ERA:` lines) for tuning.

6. **Event Subscriptions → Enable Events**
   - Request URL: `https://ebay-scout-404960106109.us-east1.run.app/slack/events`
   - **Subscribe to bot events:** add `file_shared` and `message.channels`
     (the file upload event and the price/source reply).
7. **Slash Commands → Create New Command**
   - Command: `/scout`
   - Request URL: `https://ebay-scout-404960106109.us-east1.run.app/slack/events`
   - Short description: `Wake eBay Scout for manual photo analysis`
8. **Interactivity & Shortcuts → Enable**
   - Request URL: `https://ebay-scout-404960106109.us-east1.run.app/slack/events`
   - Powers the "Did I identify the era correctly? ✅/❌" buttons on results.
9. **Reinstall to Workspace** (Slack requires a reinstall whenever event
   subscriptions, slash commands, or interactivity change).

> **Why `/scout` existed (removed; history).** CLIP (~30-60s to load) hydrates in a background
> thread, but Cloud Run throttles CPU to ~0% between requests, so on a cold/idle
> container that thread can stall and uploads would otherwise sit on "waking
> up". Running `/scout` forces a synchronous load *inside* a request (where CPU
> is guaranteed). Uploading a photo also auto-triggers the same wake, so `/scout`
> is a convenience, not a hard requirement.

### 3. GCP Secrets (add to existing Secret Manager)
```bash
# New secrets — EBAY_BOT_TOKEN, SIGNING_SECRET_ES
# already created via the GCP Console.

# eBay Browse API credentials (both required):
echo -n "YOUR_EBAY_APP_ID"  | gcloud secrets create EBAY_APP_ID  --data-file=-
echo -n "YOUR_EBAY_CERT_ID" | gcloud secrets create EBAY_CERT_ID --data-file=-

# The following already exist (created for the original buybot, since decommissioned) — no action needed:
# GOOGLE_SHEETS_JSON
```

> **IDs are plain env vars, not secrets.** `CHANNEL_ID_EBAY`, `SPREADSHEET_ID`
> and `LOGGER_ID` are a Slack channel ID and two Google Sheet keys. Secret
> Manager bills every version past the free six, so they are set on the service
> (`gcloud run services update ebay-scout --region=us-east1
> --update-env-vars=CHANNEL_ID_EBAY=…,SPREADSHEET_ID=…,LOGGER_ID=…`) and
> `_get_secret` reads them ahead of Secret Manager. Keep the values out of this
> repo, which is public. `cloudbuild.yaml` deploys with `--update-env-vars`,
> which leaves them in place.

> **Note:** `SIGNING_SECRET_ES` is not used by the batch job (it's only
> needed for a Slack server that receives and verifies incoming events).
> It's safe to leave it in Secret Manager for future use.

### 3b. `EBAY_USER_TOKEN` (only for `/crawl purchases`)

`/crawl purchases` reads the operator's own eBay purchases. The app token above
can't see them, because purchases are private. It needs a **user token** for the
eBay account that does the buying.

1. developer.ebay.com → **Application Keys** → the **Production** keyset →
   **User Tokens** (the link next to the App ID).
2. Under **Get a Token from eBay via Your Application**, choose
   **Auth'n'Auth**. If the page asks, create an RuName first.
3. **Sign in to Production** with the buying account, agree, and copy the
   token it shows. An Auth'n'Auth token lasts **18 months**.
4. Store it without leaving it in shell history, and let the service read it:

```bash
read -rs TOKEN   # paste, then Enter
printf %s "$TOKEN" | gcloud secrets create EBAY_USER_TOKEN --data-file=-
unset TOKEN

# The Cloud Run runtime account. If this prints nothing, the service runs as the
# default compute account, PROJECT_NUMBER-compute@developer.gserviceaccount.com.
SA=$(gcloud run services describe ebay-scout --region=us-east1 \
      --format='value(spec.template.spec.serviceAccountName)')
gcloud secrets add-iam-policy-binding EBAY_USER_TOKEN \
  --member="serviceAccount:${SA}" --role="roles/secretmanager.secretAccessor"
```

**No redeploy is needed.** `_get_secret` reads the latest version on every
pull.

**Renewing:** when the token expires, the pull fails with eBay's auth error
(931/932). Make a new token the same way and
`gcloud secrets versions add EBAY_USER_TOKEN --data-file=-`.

**Keep it only in Secret Manager.** The token can act on the eBay account, so
never put it in Slack or this repo. An OAuth user access token (`v^1.1#…`) also
works, since `purchases.py` sends that kind in the `X-EBAY-API-IAF-TOKEN`
header, but it expires in two hours.

### 4. Service Account
```bash
PROJECT_ID="your-project-id"

gcloud iam service-accounts create ebay-scout-sa \
  --display-name="eBay Scout Job SA"

SA="ebay-scout-sa@${PROJECT_ID}.iam.gserviceaccount.com"

# GCS access (read vectors, read/write seen_items.json)
gcloud storage buckets add-iam-policy-binding \
  gs://60d488c5-9c8e-4acc-aac-button-data \
  --member="serviceAccount:${SA}" \
  --role="roles/storage.objectAdmin"

# Secret Manager access
for SECRET in EBAY_APP_ID EBAY_CERT_ID EBAY_BOT_TOKEN GOOGLE_SHEETS_JSON; do
  gcloud secrets add-iam-policy-binding ${SECRET} \
    --member="serviceAccount:${SA}" \
    --role="roles/secretmanager.secretAccessor"
done
```

---

## Artifact Registry

The image goes to the `gcr.io` repository (multi-region `us`), next to
buttonmatcher's images and the shared base image both services start FROM
(`button-base:<tag>`, built by hand from buttonmatcher's `base/Dockerfile`).
The base has to exist before this service builds (DECISIONS.md #34). The
`buttons` repository in us-east1 held this service's images until 2026-10-18,
when it was deleted.

---

## First Build

Build and push the image manually for the first deploy (Cloud Build trigger
handles subsequent deploys automatically):
```bash
cd /path/to/ebayscout   # repo root (doc originally said buybot — that repo is decommissioned)

docker build \
  -f ebayscout/Dockerfile \
  -t us-docker.pkg.dev/${PROJECT_ID}/gcr.io/ebayscout:latest \
  .

gcloud auth configure-docker us-docker.pkg.dev

docker push us-docker.pkg.dev/${PROJECT_ID}/gcr.io/ebayscout:latest
```

---

## Create the Cloud Run Service
```bash
gcloud run deploy ebay-scout \
  --image=us-docker.pkg.dev/${PROJECT_ID}/gcr.io/ebayscout:latest \
  --region=us-east1 \
  --memory=4Gi \
  --cpu=2 \
  --timeout=1800 \
  --allow-unauthenticated \
  --service-account=${SA}
```

> **The service is public, and the app does the auth (2026-09-26).** Slack
> (`/slack/events`) and eBay (`/ebay/account-deletion`) call it directly and
> cannot present Google credentials, so `--no-allow-unauthenticated` (what this
> page used to say) would break both. Every other route checks for itself:
> `/run-scan` takes Cloud Scheduler's OIDC token or the `X-Pipeline-Secret`
> header, `/test-clip` takes `X-Pipeline-Secret`, and the `/internal/*` routes
> take only the per-process secret (`/pipeline/notify` is removed). Until 2026-09-26
> `/run-scan` and `/test-clip` checked nothing.

> **`--timeout=1800` matters.** `/run-scan` **and** `/internal/crawl`
> (`/crawl <N>`'s run; `/internal/manual-analysis` is removed)
> run their work **synchronously** inside the request and return 200 only when
> finished — this is what keeps Cloud Run's CPU allocated for the whole encode
> (a background thread gets throttled to ~0%). The request timeout (max 3600s)
> must comfortably exceed the work.

> **`SERVICE_BASE_URL`** (`config.py`, env-overridable) must match this service's
> own URL — the eBay account-deletion endpoint URL is built from it
> (`config.EBAY_DELETION_ENDPOINT`). (It once also served the manual-upload flow's
> self-POST to `/internal/manual-analysis`, which is removed; `/crawl` reaches
> `/internal/crawl` through `SERVICE_URL`.) The default is
> the current URL; if you rename/relocate the service, set the `SERVICE_BASE_URL`
> env var on the deploy.

> Subsequent deploys are handled automatically by the Cloud Build trigger
> (see below) — you only run this manually for the first deploy.

> **Budget constraint — the service stays scale-to-zero.** `--no-cpu-throttling`
> and `--min-instances=1` (an always-on warm instance) are **off budget — do not
> add them.** The first upload after idle costs a ~60s CLIP wake, which is
> handled by `/scout` and the self-healing upload flow. The right way to keep CPU
> allocated for heavy work is to run it **inside an in-flight HTTP request** (as
> `/run-scan` does), not by paying for always-on CPU. Keep `--max-instances=1` —
> manual `pending_scans` state lives in a single container's memory.

---

## Create the Cloud Scheduler Trigger (daily 9 AM ET)
The scheduler calls the service's `/run-scan` endpoint, which runs the daily
hand-off to buttonmatcher synchronously and returns 200 when it finishes
(`DAILY_PIPELINE_FEED=1`, the default; `0` runs the frozen CLIP scan).
```bash
SERVICE_URL=$(gcloud run services describe ebay-scout \
  --region=us-east1 --format='value(status.url)')

# Grant Scheduler permission to invoke the service
gcloud run services add-iam-policy-binding ebay-scout \
  --member="serviceAccount:${SA}" \
  --role="roles/run.invoker" \
  --region=us-east1

gcloud scheduler jobs create http ebay-scout-daily \
  --location=us-east1 \
  --schedule="0 9 * * *" \
  --time-zone="America/New_York" \
  --uri="${SERVICE_URL}/run-scan" \
  --http-method=POST \
  --attempt-deadline=1800s \
  --oidc-service-account-email=${SA} \
  --oidc-token-audience="${SERVICE_URL}"
```

> **The token is checked in the app.** `/run-scan` accepts a Google-signed token
> only from `config.SCHEDULER_SA_EMAIL` — the live job's dedicated account,
> `ebay-scout-scheduler@…`, read off the job on 2026-09-27 — or this service's
> own runtime account, and only when addressed to this service. The
> `SCHEDULER_SA_EMAIL` env var (comma-separated) replaces both. If the job is
> ever recreated under another account, update one of them **before** that
> deploy, or the daily scan gets 403. The token's
> audience must be this service's URL (the URL the job calls, or `SERVICE_URL`);
> set `SCHEDULER_AUDIENCE` if the job was created with another. Check both with
> `gcloud scheduler jobs describe ebay-scout-daily --location=us-east1
> --format='value(httpTarget.oidcToken.serviceAccountEmail,httpTarget.oidcToken.audience,httpTarget.uri)'`.

> `--attempt-deadline=1800s` (the max for HTTP targets) gives the synchronous
> scan time to finish before Scheduler considers the attempt failed. If a scan
> ever exceeds it, Scheduler may retry — but `/run-scan` holds a lock and
> returns 409 to an overlapping trigger, so a retry can't start a second
> concurrent scan.

---

## Website Sets Sync (every 6 hours + daily scan + `/crawl sets`)

`POST /sync-sets` keeps a **dedicated Google Sheet's** `Website Sets` tab
(`WEBSITE_SETS_SHEET_ID`) in step with active `wearepinstate` season-set
listings (`ebayscout/website_sets.py`). Keeping it in its own workbook ensures
nothing near your private Inventory buy prices or notes (`SPREADSHEET_ID`) is
ever shared or exposed. It does not load CLIP, preserves manual off-eBay rows
(any row with a blank `eBay URL`, or `Last checked` set to `manual`), and
leaves the tab unchanged on any eBay error or zero-match response.

### Setup
1. Create a dedicated Google Sheet owned by your Google account (so your
   Sheets/Drive connectors see it automatically) with a tab named
   `Website Sets` and the 8 headers (auto-updated on the first live sync):
   `Season | Status | Lowest price | Listings | Example title | eBay URL | Last checked | Photo URL`
2. Share that sheet as **Editor** with the `client_email` inside your
   `GOOGLE_SHEETS_JSON` service account.
3. Point Cloud Run at the new sheet ID (plain env var, not a secret):

```bash
gcloud run services update ebay-scout \
  --region=us-east1 \
  --update-env-vars=WEBSITE_SETS_SHEET_ID=YOUR_DEDICATED_SHEET_ID
```

Until `WEBSITE_SETS_SHEET_ID` is set, scheduled runs skip quietly and
`/crawl sets dry` / `POST /sync-sets?dry_run=1` still work for previewing
eBay matches and skipped titles.

### Photos
On every live sync, `ebayscout` downloads the high-res (`s-l1600.jpg`) primary
photo for each season's representative listing into GCS at
`gs://60d488c5-9c8e-4acc-aac-button-data/ebay_scout/website_sets/<season>.jpg`
(skipping unchanged photos by eBay image ID), serves the `.jpg` directly at
`GET ${SERVICE_URL}/website-sets/photo/<season>.jpg`, and writes that URL into
the sheet's `Photo URL` column.

### Triggers
It runs three ways:
1. **End of every plain daily `/run-scan`** (no extra setup required once
   `WEBSITE_SETS_SHEET_ID` is set).
2. **Slack on demand:** `/crawl sets dry` (preview rows + skipped titles,
   writes nothing) and `/crawl sets` (live sync).
3. **Every 6 hours via Cloud Scheduler** (optional — uses the same scheduler
   service account and OIDC auth as `ebay-scout-daily`, quiet in Slack unless
   a season's website status/price/URL changes or an error occurs):

```bash
SERVICE_URL=$(gcloud run services describe ebay-scout \
  --region=us-east1 --format='value(status.url)')
SCHED_SA="ebay-scout-scheduler@project-60d488c5-9c8e-4acc-aac.iam.gserviceaccount.com"

# 1. Dry-run smoke test first (writes nothing; returns rows + skipped titles):
curl -X POST "${SERVICE_URL}/sync-sets?dry_run=1" \
  -H "X-Pipeline-Secret: $(gcloud secrets versions access latest --secret=PIPELINE_SHARED_SECRET)"

# 2. Schedule every 6 hours (ET):
gcloud scheduler jobs create http ebay-scout-sets-sync \
  --location=us-east1 \
  --schedule="0 */6 * * *" \
  --time-zone="America/New_York" \
  --uri="${SERVICE_URL}/sync-sets" \
  --http-method=POST \
  --attempt-deadline=300s \
  --oidc-service-account-email="${SCHED_SA}" \
  --oidc-token-audience="${SERVICE_URL}"
```

> **Manual overrides:** Add off-eBay sets (e.g. 1972/1973 partials) directly on
> the `Website Sets` tab with a blank `eBay URL` (kept until that season appears
> on eBay) or put `manual` in `Last checked` (always preserved). Override the
> seller without a code change via `WEBSITE_SETS_SELLER` env var (default
> `wearepinstate`).

---

## Cloud Build Trigger (auto-deploy on push)
1. GCP Console → **Cloud Build → Triggers → Create Trigger**
2. Settings:
   - Name: `ebayscout-job`
   - Event: Push to branch `main`
   - Included files filter: `ebayscout/**`
   - Build configuration: `ebayscout/cloudbuild.yaml`
3. Save

> **One deploy path only.** `cloudbuild.yaml` builds, pushes, and runs
> `gcloud run deploy` — this Cloud Build trigger is the single source of
> deploys. (A previous `deploy-ebayscout.yml` GitHub Action that also ran
> builds was removed to stop two concurrent builds racing on every push.)

---

## Smoke Test (before enabling the scheduler)
```bash
# Set DRY_RUN = True in ebayscout/config.py, push (auto-deploys), then
# trigger a scan manually against the running service:
SERVICE_URL=$(gcloud run services describe ebay-scout \
  --region=us-east1 --format='value(status.url)')

curl -X POST "${SERVICE_URL}/run-scan" \
  -H "X-Pipeline-Secret: $(gcloud secrets versions access latest --secret=PIPELINE_SHARED_SECRET)"

# Check logs
gcloud logging read \
  "resource.type=cloud_run_revision AND resource.labels.service_name=ebay-scout" \
  --limit=100 --format=json | jq '.[].textPayload'
```

Verify in the logs:
- An eBay OAuth token was obtained (no `EBAY AUTH` errors)
- At least one listing fetched from eBay
- CLIP matching ran without errors
- `seen_items.json` is NOT written

After a successful smoke test:
1. Set `DRY_RUN = False` in `ebayscout/config.py`
2. Push (auto-deploys)
3. `POST /run-scan` once to confirm Slack messages appear in `#ebay-scout`
4. Verify `ebay_scout/seen_items.json` appears in the GCS bucket
5. Re-run immediately — confirm no duplicate Slack messages (dedup working)

---

## One-time backfill (re-evaluate existing inventory) — FROZEN LEGACY SCAN

> **Applies only to the frozen CLIP-only scan** (`DAILY_PIPELINE_FEED=0` or
> these query flags; DECISIONS.md #33). With the default feed, `ignore_seen`
> hands every fetched lot to buttonmatcher: see `CRAWL_TRIGGER.md`. Everything
> from here to "Updating the Excluded Sellers List" is the same: `year_crawl`,
> `era_crawl`, `NEEDED_MATCH_THRESHOLD`, `seen_items.json` checkpoints.

The scan only processes listings not already in `seen_items.json`. After a
logic change (e.g. the needed-button detector), use the one-shot backfill to
re-evaluate the currently-visible inventory. Note: the Browse API returns only
the newest ~100 results per query, so this re-checks the *current* search
windows, not all of eBay's history.

```bash
SERVICE_URL=$(gcloud run services describe ebay-scout \
  --region=us-east1 --format='value(status.url)')
# The shared secret (it was the watcher's; the one mapped to the PIPELINE_SHARED_SECRET env
# var). A personal `gcloud auth print-identity-token` is refused since
# 2026-09-26: /run-scan accepts only the scheduler's account or this header.
# If the Secret Manager name differs, find it with:
#   gcloud run services describe ebay-scout --region=us-east1 --format=yaml \
#     | grep -A3 PIPELINE_SHARED_SECRET
TOKEN="X-Pipeline-Secret: $(gcloud secrets versions access latest --secret=PIPELINE_SHARED_SECRET)"

# 1. PREVIEW — re-evaluate everything visible, fire no real alerts, write
#    nothing to GCS. Posts ONE digest to the scout Slack channel listing the
#    needed-button candidates by score (✅ above / ▫️ below the threshold), so
#    you can set config.NEEDED_MATCH_THRESHOLD before going live. Per-listing
#    scores also appear in the logs (">>> TITLE: [needed/low-conf/rejected]").
curl -X POST "${SERVICE_URL}/run-scan?ignore_seen=1&dry_run=1" -H "$TOKEN"

# 2. LIVE backfill — once the threshold feels right. Posts real alerts and
#    marks everything seen, so daily scans are forward-only afterward.
curl -X POST "${SERVICE_URL}/run-scan?ignore_seen=1" -H "$TOKEN"
```

`ignore_seen` still checkpoints `seen_items.json` every 50 listings, so if the
30-min request timeout is hit the backfill resumes on the next call. The daily
Cloud Scheduler trigger sends neither parameter, so normal runs stay
forward-only. No redeploy is needed — `dry_run=1` overrides `config.DRY_RUN`
for that single request.

### Needed-year deep crawl (`?year_crawl=1`)

Adds `&year_crawl=1` to source listings from year-augmented searches for your
**needed** years (`amount_needed > 0` in the sheet) instead of the general
queries — reaching old/deep inventory the general newest-100 windows miss. Each
result is matched restricted to its search year. Same preview→live flow:

```bash
# Preview the year crawl (no alerts, nothing written; digest to Slack):
curl -X POST "${SERVICE_URL}/run-scan?year_crawl=1&dry_run=1" -H "$TOKEN"

# Live year crawl (add &ignore_seen=1 to re-check listings already seen):
curl -X POST "${SERVICE_URL}/run-scan?year_crawl=1" -H "$TOKEN"
```

Volume scales with (needed years × ~12 base terms), so it's an on-demand /
periodic job, not part of the daily scan. Cloud Scheduler never sends
`year_crawl`, so the 9am run stays on the light general queries.

### Bank-era crawl (`?era_crawl=1`)

Sources listings from the **Mellon + Citizens** bank searches, each matched
restricted to that era's year range. Broader than the year crawl (catches
multi-year lots within an era). Central Counties is **not** here — the
`"Central Counties Bank"` query stays in the always-on daily general scan,
unrestricted (CCB buttons are the rarest, so we keep maximum broad coverage).

```bash
curl -X POST "${SERVICE_URL}/run-scan?era_crawl=1&dry_run=1" -H "$TOKEN"   # preview
curl -X POST "${SERVICE_URL}/run-scan?era_crawl=1" -H "$TOKEN"             # live
```

**Recommended backlog order — tight → broad** (each marks `seen`, so the next
skips what it already caught; don't add `ignore_seen` unless you want a full
re-scan):

```bash
curl -X POST "${SERVICE_URL}/run-scan?year_crawl=1" -H "$TOKEN"   # 1. exact years (tightest)
curl -X POST "${SERVICE_URL}/run-scan?era_crawl=1"  -H "$TOKEN"   # 2. Mellon + Citizens (broad)
# 3. the daily 9am general scan covers everything else + Central Counties
```

---

## Updating the Excluded Sellers List

Edit `ebayscout/config.py`:
```python
EXCLUDED_SELLERS: list[str] = [
    "some_seller",      # empty since 2026-10-03; an excluded seller's
]                       # lots never reach scan_log or price_log
```
Push to `main` → Cloud Build automatically rebuilds and updates the job image.

---

## Monitoring

- **Cloud Logging**: GCP Console → Logging → filter `resource.type=cloud_run_job`
- **Cloud Run Job history**: GCP Console → Cloud Run → Jobs → `ebay-scout` → Executions
- **Scheduler**: GCP Console → Cloud Scheduler → `ebay-scout-daily`

If `seen_items.json` save fails, the bot posts a warning to `#ebay-scout`.
