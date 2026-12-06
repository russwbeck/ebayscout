"""Tests for ebayscout/email_ingest.py (monthly Apps Script -> Cloud Run -> BigQuery)."""

import datetime
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from ebayscout import email_ingest as ei   # noqa: E402
from ebayscout import price_log as plog    # noqa: E402


def _html(*blocks):
    return "<html><body>" + "".join(f"<p>{b}</p>" for b in blocks) + "</body></html>"


def _sale_rec(title, sold, ship, order, date="Nov 09, 2026", msg_id="<s1@x>"):
    return {
        "message_id": msg_id,
        "date": "2026-11-09T17:24:00.000Z",
        "subject": f"You made the sale for {title[:50]}...",
        "html": _html(
            "Great news&mdash;your item has sold!", "Buyer Name", "1 Main St",
            title[:50] + "...", "Sold:", f"${sold:.2f}", "Shipping:", f"${ship:.2f}",
            "Order:", order, "Date sold:", date, "Buyer:", "buyer1",
            "Quantity sold:", "1",
        ),
    }


def _label_rec(items, postage, msg_id="<l1@x>"):
    blocks = ["Your shipping label is ready", "Ship to", "Buyer Name"]
    for item, title, order in items:
        blocks += [title, "Order number", order, "Item Number", item, "Buyer", "buyer1", "Qty", "1"]
    blocks += ["Order total:", "USPS Ground Advantage", f"USD {postage:.2f}",
               "Total charged to", f"USD {postage:.2f}"]
    return {
        "message_id": msg_id,
        "date": "2026-11-10T12:00:00.000Z",
        "subject": "Your shipping label is ready",
        "html": _html(*blocks),
    }


def _order_rec(msg_id="<o1@x>"):
    img = ('<img src="https://svcs.ebay.com/rover?imageUrl=https%3A%2F%2Fi.ebayimg.com'
           '%2F00%2Fs%2FMTAw%2Fz%2FABCdefGHI~jk%2F%24_1.JPG%3Fset_id%3D1">')
    return {
        "message_id": msg_id,
        "date": "2026-11-12T09:15:00.000Z",
        "subject": "Order confirmed: Penn State Bank Butt...",
        "html": _html(
            "Your offer is accepted and your order is confirmed!",
            "Your order details", "Your payment is complete.",
            "Penn State Bank Buttons - Many to choose from", "Price:",
            "$4.00 (2 x $2.00)", "Item ID:", "190862978180", "Order number:",
            "07-15314-07115", "Seller:", "someseller", img,
            "Order total:", "Subtotal (2 items)", "$4.00", "Shipping", "$5.00",
            "Total charged to", "$9.00",
        ),
    }


class _FakeBQ:
    """In-memory stand-in for BigQueryIngestClient."""

    def __init__(self, sales=None, purchases=None):
        self.tables = {}
        self.sales = list(sales or [])
        self.purchases = list(purchases or [])

    def ensure_table(self, table, schema):
        self.tables[table] = schema

    def existing_sale_keys(self):
        return {ei._sale_key(r) for r in self.sales}

    def existing_purchase_keys(self):
        return {ei._purchase_key(r) for r in self.purchases}

    def insert_rows(self, table, rows):
        if table == ei.SALES_TABLE:
            self.sales.extend(rows)
        elif table == ei.PURCHASES_TABLE:
            self.purchases.extend(rows)
        return len(rows)


class _FakePriceLogger:
    enabled = True

    def __init__(self):
        self.logged = []

    def log_sale(self, rows, ebay_id):
        self.logged.append((ebay_id, rows))
        return {"status": "written", "replaced": 0}


PINSTRIPE = "2025 Penn State Football Pinstripe Bowl Button Citizens Bank"
FIESTA = "2024 Penn State Football CFP Fiesta Bowl Button Citizens Bank Boise State"


def _price_rows_for_pinstripe():
    """Header + one identified listing row for 267802628584 + one handoff-only row."""
    header = list(plog.PRICE_HEADER)
    identified = plog.lot_rows(
        kind=plog.KIND_LISTING, source=plog.SOURCE_SCAN,
        ebay_id="267802628584",
        counts={(2025, "Pinstripe Bowl"): 1},
        prices={(2025, "Pinstripe Bowl"): 10.0},
        buttons_in_lot=1, lot_price=10.0, shipping=5.0,
        sale_format=plog.FORMAT_BUY_IT_NOW,
        title=PINSTRIPE, listing_url="https://www.ebay.com/itm/267802628584",
        run_id="scan-1", ts="2026-11-01T10:00:00+00:00",
        seller="seller1", condition="Used",
    )
    handoff_only = plog.handoff_row({
        "item_id": "v1|267802628588|0", "asking": 8.0, "shipping": 4.0,
        "buying_options": ["FIXED_PRICE"], "title": FIESTA,
        "listing_url": "https://www.ebay.com/itm/267802628588",
        "run_id": "handoff-1", "ts": "2026-11-02T10:00:00+00:00",
    })
    return [header, *identified, handoff_only]


def test_run_ingest_writes_bq_links_known_lot_and_is_idempotent():
    msgs = [
        _sale_rec(PINSTRIPE, 8.50, 5.00, "07-1", msg_id="<a@x>"),
        _sale_rec(FIESTA, 5.10, 0.50, "07-1", msg_id="<b@x>"),
        _label_rec([("267802628584", PINSTRIPE, "07-1"),
                    ("267802628588", FIESTA, "07-1")], 5.72),
        _order_rec(),
    ]
    bq = _FakeBQ()
    pl = _FakePriceLogger()
    now = datetime.datetime(2026, 12, 1, 13, 0, 0, tzinfo=datetime.timezone.utc)

    res = ei.run_ingest(
        msgs, month="2026-11", dry_run=False,
        bq_client=bq, price_rows=_price_rows_for_pinstripe(),
        price_logger=pl, now=now,
    )

    assert res["status"] == "ok"
    assert res["sales_parsed"] == 2
    assert res["sales_new"] == 2
    assert res["sales_written_bq"] == 2
    assert res["purchases_parsed"] == 1
    assert res["purchases_written_bq"] == 1
    assert res["price_log_linked"] == 1
    assert len(res["unmatched_sales"]) == 1
    assert res["unmatched_sales"][0]["ebay_id"] == "267802628588"
    assert len(pl.logged) == 1
    eid, rows = pl.logged[0]
    assert eid == "267802628584"
    assert rows[0][plog.PRICE_HEADER.index("kind")] == plog.KIND_SOLD
    assert rows[0][plog.PRICE_HEADER.index("source")] == ei.SOURCE_EMAIL_SALE
    assert rows[0][plog.PRICE_HEADER.index("price_per_button")] == 8.50
    assert bq.purchases[0]["order_date"] == "2026-11-12"
    assert bq.purchases[0]["photo_url"].endswith("/s-l1600.jpg")

    # Re-running the same month writes 0 duplicate rows to BigQuery.
    res2 = ei.run_ingest(
        msgs, month="2026-11", dry_run=False,
        bq_client=bq, price_rows=_price_rows_for_pinstripe(),
        price_logger=pl, now=now,
    )
    assert res2["sales_new"] == 0
    assert res2["sales_written_bq"] == 0
    assert res2["purchases_new"] == 0
    assert res2["purchases_written_bq"] == 0


def test_dry_run_writes_nothing_to_bq_or_price_log():
    msgs = [
        _sale_rec(PINSTRIPE, 8.50, 5.00, "07-1", msg_id="<a@x>"),
        _label_rec([("267802628584", PINSTRIPE, "07-1")], 5.72),
        _order_rec(),
    ]
    bq = _FakeBQ()
    pl = _FakePriceLogger()

    res = ei.run_ingest(
        msgs, month="2026-11", dry_run=True,
        bq_client=bq, price_rows=_price_rows_for_pinstripe(),
        price_logger=pl,
    )
    assert res["dry_run"] is True
    assert res["sales_written_bq"] == 0
    assert res["purchases_written_bq"] == 0
    assert bq.sales == [] and bq.purchases == []
    assert pl.logged == []
    assert res["price_log_linked"] == 1
    assert res["linked_sales"][0]["status"] == "dry_run"


def test_ambiguous_sales_are_flagged_and_not_auto_linked():
    a = "1978 Penn State Football Button Central Counties Bank Pin Annihilate Ohio State"
    b = "1978 Penn State Football Button Central Counties Bank Pin Pounce On Pitt"
    msgs = [
        _sale_rec(a, 4.25, 6.00, "20-1", msg_id="<a@x>"),
        _sale_rec(b, 4.25, 0.50, "20-1", msg_id="<b@x>"),
        _label_rec([("111111111111", a, "20-1"), ("222222222222", b, "20-1")], 5.34),
    ]
    bq = _FakeBQ()
    pl = _FakePriceLogger()

    res = ei.run_ingest(msgs, month="2026-11", bq_client=bq, price_logger=pl)
    assert len(res["ambiguous"]) == 1
    assert all(r["ambiguous"] is True for r in bq.sales)
    assert pl.logged == []
    text = ei.summary_text(res)
    assert "Ambiguous sales (1)" in text


def test_bq_client_creates_missing_table_and_streams_rows():
    calls = []

    def fake_http(method, url, token, payload=None, timeout=60):
        calls.append((method, url, payload))
        if method == "GET" and url.endswith("/tables/email_sales"):
            raise RuntimeError("[404] BigQuery GET failed: notFound")
        if method == "POST" and url.endswith("/tables"):
            return {"id": "proj:button_logs.email_sales"}
        if method == "POST" and url.endswith("/insertAll"):
            return {}
        raise AssertionError(f"unexpected {method} {url}")

    client = ei.BigQueryIngestClient("proj", "button_logs",
                                     token_fn=lambda: "tok", http_fn=fake_http)
    client.ensure_table(ei.SALES_TABLE, ei.SALES_SCHEMA)
    written = client.insert_rows(ei.SALES_TABLE, [{"pulled_at": "2026-12-01T00:00:00Z"}])
    assert written == 1
    assert calls[0][0] == "GET"
    assert calls[1][0] == "POST" and calls[1][1].endswith("/tables")
    assert calls[2][0] == "POST" and calls[2][1].endswith("/insertAll")
