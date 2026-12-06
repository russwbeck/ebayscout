"""
ebayscout/email_ingest.py

Monthly eBay email ingest: receives eBay sale, shipping-label and purchase
emails pushed by the operator's Google Apps Script trigger (replacing manual
Gmail Takeout exports), parses them with ``ebayscout.tools.email_sales``,
writes idempotently to BigQuery (``button_logs.email_sales`` and
``button_logs.email_purchases``), links unambiguous sales whose ``ebay_id`` is
already identified in ``price_log``, and formats a Slack summary for review.

Uses BigQuery's REST API directly via ``google.auth`` + ``urllib.request``
(same pattern as ``match_logging.BigQueryWorksheet``), so no extra Python
package or shared base-image rebuild is needed.

Buyer names and addresses are never parsed or stored.
"""

from __future__ import annotations

import datetime
import os

from . import match_logging
from . import price_log
from .tools import email_sales


SALES_TABLE = "email_sales"
PURCHASES_TABLE = "email_purchases"
SOURCE_EMAIL_SALE = "email_sale"

SALES_SCHEMA = [
    {"name": "pulled_at", "type": "STRING", "mode": "REQUIRED"},
    {"name": "month", "type": "STRING", "mode": "NULLABLE"},
    {"name": "sale_date", "type": "STRING", "mode": "NULLABLE"},
    {"name": "order_id", "type": "STRING", "mode": "NULLABLE"},
    {"name": "ebay_id", "type": "STRING", "mode": "NULLABLE"},
    {"name": "title", "type": "STRING", "mode": "NULLABLE"},
    {"name": "quantity", "type": "INT64", "mode": "NULLABLE"},
    {"name": "sold_price", "type": "FLOAT64", "mode": "NULLABLE"},
    {"name": "buyer_shipping", "type": "FLOAT64", "mode": "NULLABLE"},
    {"name": "postage", "type": "FLOAT64", "mode": "NULLABLE"},
    {"name": "has_label", "type": "BOOL", "mode": "NULLABLE"},
    {"name": "ambiguous", "type": "BOOL", "mode": "NULLABLE"},
]

PURCHASES_SCHEMA = [
    {"name": "pulled_at", "type": "STRING", "mode": "REQUIRED"},
    {"name": "month", "type": "STRING", "mode": "NULLABLE"},
    {"name": "order_date", "type": "STRING", "mode": "NULLABLE"},
    {"name": "order_id", "type": "STRING", "mode": "NULLABLE"},
    {"name": "ebay_id", "type": "STRING", "mode": "NULLABLE"},
    {"name": "title", "type": "STRING", "mode": "NULLABLE"},
    {"name": "seller", "type": "STRING", "mode": "NULLABLE"},
    {"name": "quantity", "type": "INT64", "mode": "NULLABLE"},
    {"name": "item_price", "type": "FLOAT64", "mode": "NULLABLE"},
    {"name": "order_subtotal", "type": "FLOAT64", "mode": "NULLABLE"},
    {"name": "order_shipping", "type": "FLOAT64", "mode": "NULLABLE"},
    {"name": "order_tax", "type": "FLOAT64", "mode": "NULLABLE"},
    {"name": "order_total", "type": "FLOAT64", "mode": "NULLABLE"},
    {"name": "photo_url", "type": "STRING", "mode": "NULLABLE"},
]

_BQ_BASE = match_logging._BQ_BASE
_BQ_SCOPE = match_logging._BQ_SCOPE
_BQ_STREAM_CHUNK = 500


# --- BigQuery REST client (stdlib + google.auth, no extra package) ------------

class BigQueryIngestClient:
    """Minimal BigQuery REST client for idempotent email_sales / email_purchases
    writes.  Tables are created on demand if they do not exist yet."""

    def __init__(self, project: str, dataset: str, *, token_fn=None, http_fn=None):
        self.project = str(project).strip()
        self.dataset = str(dataset).strip()
        self._token_fn = token_fn
        self._http_fn = http_fn or match_logging._bq_http_json
        self._creds = None

    def _token(self) -> str:
        if self._token_fn is not None:
            return self._token_fn()
        import google.auth
        from google.auth.transport.requests import Request
        if self._creds is None:
            self._creds, _ = google.auth.default(scopes=[_BQ_SCOPE])
        if not self._creds.valid:
            self._creds.refresh(Request())
        return self._creds.token

    def ensure_table(self, table: str, schema: list[dict]) -> None:
        """Create ``table`` in ``self.dataset`` if it does not already exist."""
        url = (f"{_BQ_BASE}/projects/{self.project}/datasets/{self.dataset}"
               f"/tables/{table}")
        token = self._token()
        try:
            self._http_fn("GET", url, token, None, 30)
            return
        except RuntimeError as exc:
            if "[404]" not in str(exc):
                raise
        create_url = f"{_BQ_BASE}/projects/{self.project}/datasets/{self.dataset}/tables"
        body = {
            "tableReference": {
                "projectId": self.project,
                "datasetId": self.dataset,
                "tableId": table,
            },
            "schema": {"fields": schema},
        }
        try:
            self._http_fn("POST", create_url, token, body, 30)
        except RuntimeError as exc:
            if "[409]" not in str(exc):   # already created concurrently
                raise

    def query_rows(self, sql: str) -> list[list[str]]:
        """Run a Standard SQL query and return rows as lists of strings."""
        token = self._token()
        url = f"{_BQ_BASE}/projects/{self.project}/queries"
        resp = self._http_fn("POST", url, token, {
            "query": sql,
            "useLegacySql": False,
            "maxResults": 10000,
            "timeoutMs": 60000,
        }, 120)
        job_id = (resp.get("jobReference") or {}).get("jobId")
        location = (resp.get("jobReference") or {}).get("location")
        out: list[list[str]] = []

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
            qurl = (f"{_BQ_BASE}/projects/{self.project}/queries/{job_id}"
                    f"?pageToken={page_token}&maxResults=10000")
            if location:
                qurl += f"&location={location}"
            page = self._http_fn("GET", qurl, token, None, 120)
            _collect(page)
            page_token = page.get("pageToken")
        return out

    def existing_sale_keys(self) -> set[tuple[str, str, str, str]]:
        """Keys already in ``email_sales``: ``(order_id, ebay_id, sale_date, title)``."""
        sql = (
            f"SELECT COALESCE(order_id, ''), COALESCE(ebay_id, ''), "
            f"COALESCE(sale_date, ''), COALESCE(title, '') "
            f"FROM `{self.project}.{self.dataset}.{SALES_TABLE}`"
        )
        return {(r[0], r[1], r[2], r[3]) for r in self.query_rows(sql) if len(r) >= 4}

    def existing_purchase_keys(self) -> set[tuple[str, str]]:
        """Keys already in ``email_purchases``: ``(order_id, ebay_id)``."""
        sql = (
            f"SELECT COALESCE(order_id, ''), COALESCE(ebay_id, '') "
            f"FROM `{self.project}.{self.dataset}.{PURCHASES_TABLE}`"
        )
        return {(r[0], r[1]) for r in self.query_rows(sql) if len(r) >= 2}

    def insert_rows(self, table: str, rows: list[dict]) -> int:
        """Stream ``rows`` (dicts matching the table schema) via insertAll."""
        if not rows:
            return 0
        url = (f"{_BQ_BASE}/projects/{self.project}/datasets/{self.dataset}"
               f"/tables/{table}/insertAll")
        token = self._token()
        for i in range(0, len(rows), _BQ_STREAM_CHUNK):
            chunk = rows[i:i + _BQ_STREAM_CHUNK]
            body = {
                "kind": "bigquery#tableDataInsertAllRequest",
                "rows": [{"json": r} for r in chunk],
            }
            resp = self._http_fn("POST", url, token, body, 60)
            errs = resp.get("insertErrors") or []
            if errs:
                raise RuntimeError(
                    f"BigQuery insertAll ({table}) rejected {len(errs)} row(s): {errs[0]}")
        return len(rows)


def open_bq_client(project: str | None = None,
                   dataset: str | None = None) -> BigQueryIngestClient:
    """Build a ``BigQueryIngestClient`` from ADC + ``BUTTONMATCHER_BQ_*`` env vars."""
    import google.auth
    from google.auth.transport.requests import Request

    ds = (dataset or match_logging.bq_dataset()).strip()
    proj = (project or os.environ.get("BUTTONMATCHER_BQ_PROJECT", "")).strip()
    creds, adc_proj = google.auth.default(scopes=[_BQ_SCOPE])
    creds.refresh(Request())
    if not proj:
        proj = (adc_proj or "").strip()
    if not proj:
        raise RuntimeError("Could not determine GCP project for BigQuery ingest.")
    client = BigQueryIngestClient(proj, ds)
    client._creds = creds
    return client


# --- row shaping --------------------------------------------------------------

def _sale_key(row: dict) -> tuple[str, str, str, str]:
    return (
        str(row.get("order_id") or ""),
        str(row.get("ebay_id") or ""),
        str(row.get("sale_date") or ""),
        str(row.get("title") or ""),
    )


def _purchase_key(row: dict) -> tuple[str, str]:
    return (str(row.get("order_id") or ""), str(row.get("ebay_id") or ""))


def build_sale_rows(sales: list[dict], ambiguous: list[dict],
                    pulled_at: str, month: str) -> list[dict]:
    """Shape joined ``email_sales.join_sales`` rows for ``button_logs.email_sales``."""
    amb_keys = {(a.get("order") or "", a.get("title") or "") for a in (ambiguous or [])}
    out = []
    for s in sales or []:
        order_id = str(s.get("order") or "")
        title = str(s.get("title") or "")
        is_amb = any(order_id == ao and title.startswith(at[:40])
                     for ao, at in amb_keys if at)
        out.append({
            "pulled_at": pulled_at,
            "month": month or "",
            "sale_date": str(s.get("date") or ""),
            "order_id": order_id,
            "ebay_id": str(s.get("item") or ""),
            "title": title,
            "quantity": int(s.get("quantity") or 1),
            "sold_price": s.get("sold"),
            "buyer_shipping": s.get("shipping"),
            "postage": s.get("postage"),
            "has_label": bool(s.get("label")),
            "ambiguous": bool(is_amb),
        })
    return out


def build_purchase_rows(orders: list[dict], pulled_at: str, month: str) -> list[dict]:
    """Flatten ``email_sales.parse_order`` results into one row per purchased item.
    Order-level totals go on the order's first item only so columns sum cleanly."""
    out = []
    for order in orders or []:
        order_date = str(order.get("date") or "")
        photo_url = str(order.get("photo_url") or "")
        for idx, item in enumerate(order.get("items") or []):
            first = idx == 0
            out.append({
                "pulled_at": pulled_at,
                "month": month or "",
                "order_date": order_date,
                "order_id": str(item.get("order") or ""),
                "ebay_id": str(item.get("item") or ""),
                "title": str(item.get("title") or ""),
                "seller": str(item.get("seller") or ""),
                "quantity": int(item.get("quantity") or 1),
                "item_price": item.get("price"),
                "order_subtotal": order.get("subtotal") if first else None,
                "order_shipping": order.get("shipping") if first else None,
                "order_tax": order.get("tax") if first else None,
                "order_total": order.get("total") if first else None,
                "photo_url": photo_url if first else "",
            })
    return out


# --- price_log linking --------------------------------------------------------

def lookup_known_lots(price_rows: list[list]) -> dict[str, dict]:
    """Map ``ebay_id`` -> identified button counts from ``price_log`` listing rows.

    Reads ``ws.get_all_values()`` (row 0 is the header).  Only non-superseded
    ``kind == "listing"`` rows that carry both ``year`` and ``slogan`` count
    (ignoring ``handoff`` / ``seller`` / ``relist`` placeholder rows).  When an
    ``ebay_id`` was scanned more than once, the latest ``run_id`` wins so the
    button counts match the most recent identification.
    """
    if not price_rows or len(price_rows) < 2:
        return {}
    header = [str(c).strip() for c in price_rows[0]]

    def _idx(name: str) -> int | None:
        try:
            return header.index(name)
        except ValueError:
            return None

    i_kind = _idx("kind")
    i_eid = _idx("ebay_id")
    i_year = _idx("year")
    i_slogan = _idx("slogan")
    i_n = _idx("n_in_lot")
    i_det = _idx("buttons_detected")
    i_sup = _idx("superseded")
    i_title = _idx("title")
    i_url = _idx("listing_url")
    i_run = _idx("run_id")
    i_fmt = _idx("sale_format")
    i_seller = _idx("seller")
    i_cond = _idx("condition")

    if None in (i_kind, i_eid, i_year, i_slogan):
        return {}

    def _cell(row, idx):
        return str(row[idx]).strip() if idx is not None and idx < len(row) else ""

    # Group by (ebay_id, run_id) in file order; keep the last run_id seen per ebay_id.
    by_eid_run: dict[str, dict[str, dict]] = {}
    last_run: dict[str, str] = {}
    for row in price_rows[1:]:
        if _cell(row, i_kind) != price_log.KIND_LISTING:
            continue
        if _cell(row, i_sup).lower() == "yes":
            continue
        eid = price_log.ebay_item_number(_cell(row, i_eid))
        year = _cell(row, i_year)
        slogan = _cell(row, i_slogan)
        if not eid or not year or not slogan:
            continue
        run_id = _cell(row, i_run)
        n_raw = _cell(row, i_n)
        n = int(n_raw) if n_raw.isdigit() and int(n_raw) > 0 else 1
        det_raw = _cell(row, i_det)
        det = int(det_raw) if det_raw.isdigit() else 0

        lot = by_eid_run.setdefault(eid, {}).setdefault(run_id, {
            "counts": {},
            "buttons_detected": det,
            "title": _cell(row, i_title),
            "listing_url": _cell(row, i_url),
            "sale_format": _cell(row, i_fmt) or price_log.FORMAT_OTHER,
            "seller": _cell(row, i_seller),
            "condition": _cell(row, i_cond),
        })
        key = (price_log._year(year), slogan)
        lot["counts"][key] = lot["counts"].get(key, 0) + n
        if det > lot["buttons_detected"]:
            lot["buttons_detected"] = det
        last_run[eid] = run_id

    return {eid: by_eid_run[eid][run_id] for eid, run_id in last_run.items()}


def link_sales_to_price_log(
    sale_rows: list[dict],
    known_lots: dict[str, dict],
    price_logger: price_log.PriceLogger | None,
    *,
    month: str = "",
    pulled_at: str = "",
    dry_run: bool = False,
) -> tuple[list[dict], list[dict]]:
    """For each unambiguous sale whose ``ebay_id`` is in ``known_lots``, write
    ``kind="sold"``, ``source="email_sale"`` rows to ``price_log``.

    Returns ``(linked, unmatched)`` lists of compact dicts for the summary.
    """
    linked: list[dict] = []
    unmatched: list[dict] = []
    run_id = f"email-ingest-{month}" if month else "email-ingest"

    for s in sale_rows or []:
        eid = price_log.ebay_item_number(s.get("ebay_id"))
        sold = s.get("sold_price")
        if s.get("ambiguous"):
            continue
        if not eid or eid not in known_lots or not sold or sold <= 0:
            unmatched.append({
                "ebay_id": eid,
                "order_id": s.get("order_id") or "",
                "title": s.get("title") or "",
                "sold_price": sold,
                "has_label": bool(s.get("has_label")),
            })
            continue

        lot = known_lots[eid]
        counts = lot["counts"]
        n_lot = max(lot["buttons_detected"], sum(counts.values()))
        prices = price_log.split_sale(sold, n_lot, counts)
        rows = price_log.lot_rows(
            kind=price_log.KIND_SOLD,
            source=SOURCE_EMAIL_SALE,
            ebay_id=eid,
            counts=counts,
            prices=prices,
            buttons_in_lot=n_lot,
            lot_price=sold,
            shipping=s.get("buyer_shipping"),
            allocation="even",
            sale_format=lot.get("sale_format") or price_log.FORMAT_OTHER,
            sale_date=s.get("sale_date") or "",
            price_basis=price_log.BASIS_ENTERED,
            title=s.get("title") or lot.get("title") or "",
            listing_url=lot.get("listing_url") or f"https://www.ebay.com/itm/{eid}",
            run_id=run_id,
            ts=pulled_at or None,
            seller=lot.get("seller") or "",
            condition=lot.get("condition") or "",
        )
        status = "dry_run"
        replaced = 0
        if not dry_run and price_logger is not None and price_logger.enabled:
            res = price_logger.log_sale(rows, eid)
            status = res.get("status", "failed")
            replaced = res.get("replaced", 0)
        linked.append({
            "ebay_id": eid,
            "order_id": s.get("order_id") or "",
            "title": s.get("title") or "",
            "sold_price": sold,
            "buttons": len(rows),
            "status": status,
            "replaced": replaced,
        })
    return linked, unmatched


# --- orchestrator -------------------------------------------------------------

def run_ingest(
    messages: list[dict],
    *,
    month: str = "",
    dry_run: bool = False,
    bq_client: BigQueryIngestClient | None = None,
    price_rows: list[list] | None = None,
    price_logger: price_log.PriceLogger | None = None,
    now: datetime.datetime | None = None,
) -> dict:
    """Parse ``messages``, write new rows idempotently to BigQuery, and link
    known ``ebay_id``s to ``price_log``."""
    ts = (now or datetime.datetime.now(datetime.timezone.utc)).isoformat(timespec="seconds")
    sales, labels, orders = email_sales.parse_records(messages)
    joined_sales, ambiguous = email_sales.join_sales(sales, labels)

    sale_rows = build_sale_rows(joined_sales, ambiguous, ts, month)
    purchase_rows = build_purchase_rows(orders, ts, month)

    new_sales = sale_rows
    new_purchases = purchase_rows
    bq_sales_written = 0
    bq_purchases_written = 0

    if bq_client is not None:
        if not dry_run:
            bq_client.ensure_table(SALES_TABLE, SALES_SCHEMA)
            bq_client.ensure_table(PURCHASES_TABLE, PURCHASES_SCHEMA)
            seen_sales = bq_client.existing_sale_keys()
            seen_purchases = bq_client.existing_purchase_keys()
        else:
            try:
                seen_sales = bq_client.existing_sale_keys()
            except Exception:
                seen_sales = set()
            try:
                seen_purchases = bq_client.existing_purchase_keys()
            except Exception:
                seen_purchases = set()

        new_sales = [r for r in sale_rows if _sale_key(r) not in seen_sales]
        new_purchases = [r for r in purchase_rows if _purchase_key(r) not in seen_purchases]

        if not dry_run:
            bq_sales_written = bq_client.insert_rows(SALES_TABLE, new_sales)
            bq_purchases_written = bq_client.insert_rows(PURCHASES_TABLE, new_purchases)

    known_lots = lookup_known_lots(price_rows or [])
    linked, unmatched = link_sales_to_price_log(
        sale_rows, known_lots, price_logger,
        month=month, pulled_at=ts, dry_run=dry_run,
    )

    return {
        "status": "ok",
        "month": month,
        "dry_run": dry_run,
        "messages_received": len(messages or []),
        "sales_parsed": len(sale_rows),
        "sales_new": len(new_sales),
        "sales_written_bq": bq_sales_written,
        "purchases_parsed": len(purchase_rows),
        "purchases_new": len(new_purchases),
        "purchases_written_bq": bq_purchases_written,
        "price_log_linked": len(linked),
        "ambiguous": ambiguous,
        "unmatched_sales": unmatched,
        "linked_sales": linked,
    }


def summary_text(result: dict, error: str | None = None) -> str:
    """One compact Slack message summarizing a monthly email ingest run."""
    month = result.get("month") or "ad-hoc"
    prefix = "📬 *[DRY RUN] Monthly eBay email ingest" if result.get("dry_run") else "📬 *Monthly eBay email ingest"
    if error:
        return f":warning: {prefix} ({month}) failed:* {error}"

    lines = [
        f"{prefix} ({month})*",
        (f"• *Sales:* {result.get('sales_parsed', 0)} parsed "
         f"({result.get('sales_new', 0)} new → BigQuery `{SALES_TABLE}`)"),
        (f"• *Purchases:* {result.get('purchases_parsed', 0)} items parsed "
         f"({result.get('purchases_new', 0)} new → BigQuery `{PURCHASES_TABLE}`)"),
        f"• *price_log linked:* {result.get('price_log_linked', 0)} sale(s) matched to known button lots",
    ]

    ambiguous = result.get("ambiguous") or []
    if ambiguous:
        lines.append(f":warning: *Ambiguous sales ({len(ambiguous)}):* check split by hand:")
        for a in ambiguous[:5]:
            lines.append(f"  - Order `{a.get('order', '')}`: {a.get('title', '')}")

    unmatched = result.get("unmatched_sales") or []
    if unmatched:
        lines.append(
            f"• *Needs button ID ({len(unmatched)}):* not yet in `price_log` "
            f"(or missing shipping label):"
        )
        for u in unmatched[:10]:
            eid = u.get("ebay_id") or "no-label"
            price = f"${u['sold_price']:.2f}" if isinstance(u.get("sold_price"), (int, float)) else "?"
            lines.append(f"  - `{eid}` · {price} · {u.get('title', '')[:70]}")
        if len(unmatched) > 10:
            lines.append(f"  _…and {len(unmatched) - 10} more_")

    return "\n".join(lines)
