# Monthly eBay Email Ingest (Apps Script → Cloud Run → BigQuery)

Replaces the 1st-of-the-month manual Gmail Takeout `.mbox` export. A Google Apps Script running inside your Gmail account searches for the previous month's eBay sale, shipping-label, and order-confirmation emails and POSTs them to `ebay-scout`'s `POST /email-ingest` endpoint on Cloud Run.

## What `POST /email-ingest` does

1. Authenticates the request with `X-Pipeline-Secret` (the same `PIPELINE_SHARED_SECRET` already mounted on `ebay-scout`).
2. Parses the emails deterministically with `ebayscout/tools/email_sales.py` (no hosted LLM; buyer names/addresses are never read or stored).
3. Creates `button_logs.email_sales` and `button_logs.email_purchases` in BigQuery on first run (if not already present) and streams only **new** rows (deduped by `(order_id, ebay_id, sale_date, title)` for sales and `(order_id, ebay_id)` for purchases — safe to re-run).
4. Looks up each unambiguous sale's `ebay_id` in `price_log`. When that listing already has identified buttons (`year` + `slogan`), writes `kind="sold"`, `source="email_sale"` rows via `PriceLogger.log_sale` (one-sale-counts-once).
5. Posts a summary to `#ebay-checker` listing counts, any `ambiguous` pairs, and sales not yet in `price_log`.

## One-time setup (5 minutes)

1. Open [script.google.com](https://script.google.com) while signed in to the Gmail account that receives your eBay emails and click **New project** (name it e.g. `eBay Monthly Email Export`).
2. Replace the default `Code.gs` contents with [`gmail_monthly_export.gs`](./gmail_monthly_export.gs) and save.
3. Open **Project Settings** (gear icon) → **General Settings** → set the time zone to **America/New_York** (if not already).
4. Under **Script Properties**, add two properties:
   - `EBAYSCOUT_URL`: `https://ebay-scout-404960106109.us-east1.run.app`
   - `PIPELINE_SHARED_SECRET`: the current secret value from Secret Manager (in Cloud Shell: `gcloud secrets versions access latest --secret=PIPELINE_SHARED_SECRET`).
5. Back in the Editor toolbar, select **`testPreviousMonthDryRun`** and click **Run**.
   - Approve the Gmail + external request permissions on the first run.
   - Check **Execution log** for the parsed counts and unmatched list (nothing is written during a dry run).
6. Once the dry run looks right, select **`installMonthlyTrigger`** and click **Run**. This schedules `runMonthlyExport` for the **1st of every month at 8:00 AM ET**.
7. *(Optional backfill)* To ingest a past month (e.g. November 2026), run `runForMonth(2026, 11, false)` from a one-line wrapper or the Apps Script debugger.

## BigQuery IAM check

`ebay-scout`'s service account needs `roles/bigquery.dataEditor` and `roles/bigquery.jobUser` on the `button_logs` dataset (already granted if BigQuery `match_log`/`confirm_log` is live on `ebay-scout`; if not, grant them to `ebay-scout`'s runtime SA).

## Completing the Sheets → BigQuery migration for button values

Right now `match_log` and `confirm_log` are in BigQuery (`button_logs`), while `price_log` and the Inventory / buy-rules sheet still live in Google Sheets. With `button_logs.email_sales` and `button_logs.email_purchases` now landing directly in BigQuery, the recommended next steps to retire Sheets for valuation are:

1. **Move `price_log` to `button_logs.price_log`** (same `BigQueryWorksheet` pattern used for `match_log`/`confirm_log` in `match_logging.py`, replacing the `superseded` cell-update with an append-only view `QUALIFY ROW_NUMBER() OVER (PARTITION BY ebay_id, kind ORDER BY ts DESC) = 1`).
2. **Replace `price_analysis` formulas with a BigQuery view** (`button_logs.button_values`):

```sql
CREATE OR REPLACE VIEW `button_logs.button_values` AS
SELECT
  year,
  slogan,
  COUNTIF(kind = 'sold') AS sold_lots,
  ROUND(AVG(IF(kind = 'sold', SAFE_CAST(price_per_button AS FLOAT64), NULL)), 2) AS avg_sold_price,
  COUNTIF(kind = 'listing' AND sale_format != 'auction') AS listing_lots,
  ROUND(AVG(IF(kind = 'listing' AND sale_format != 'auction', SAFE_CAST(price_per_button AS FLOAT64), NULL)), 2) AS avg_listing_price
FROM `button_logs.price_log`
WHERE superseded != 'yes'
  AND year != ''
  AND slogan != ''
GROUP BY year, slogan;
```

3. **Keep buy-rules (`Max Price Single` / `Max Price Year`) as either a BigQuery table or a small Google Sheet** (if you like editing max prices by hand, a Connected Sheet on top of `button_logs.button_values` lets you view live BigQuery averages right inside Sheets without any Sheets API write quota!).
