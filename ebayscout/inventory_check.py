"""
ebayscout/inventory_check.py

Did the operator's own eBay sales come off the inventory sheet?  (2026-12-14)

The daily sold check (``sold_check.py``, end of the 9 AM ``/run-scan``) sees a
sale of one of the operator's listings.  Nothing deducts it from the Inventory
workbook: the only path that makes a count go down is buttonmatcher's
``/inventory remove``, and each of its writes leaves an ``Op=remove`` row on
the workbook's **Bot Writes** tab.  This module matches each own sale's buttons
to those rows and, for every button with no matching removal, names the write
that still has to happen: the Sheet1 row, its count now, and the count it
should become.  It writes nothing to the inventory sheet; the operator does.

Matching rules
--------------
* A sale's buttons are the lot's confirmed ``(year, slogan)`` counts from
  ``price_log`` times the copies sold this time (multi-quantity listings).
* The Sheet1 row is found by year plus the slogan with case and punctuation
  ignored (``sheets_client._normalize_key``), since the catalog and the sheet
  spell some slogans differently ("De-stripe" / "De-Stripe").
* A removal counts for a sale when it is ``Op=remove`` for that row's SloganID
  (or, on a row without one, the same year and slogan), dated no more than
  ``LOOKBACK_DAYS`` before the sale, and not already counted for an earlier
  sale.  The counted Bot Writes rows are kept (``LEDGER_BLOB``) so one removal
  never covers two sales.
* Edits typed straight into the sheet leave no Bot Writes row, so they are not
  seen here: a sale removed by hand is flagged anyway.

Pure: no gspread, GCS or Slack.  ``main._check_sold_items`` does the I/O.
"""

from __future__ import annotations

import datetime
import re

LEDGER_BLOB = "ebay_scout/inventory_check.json"
BOT_WRITES_TAB = "Bot Writes"
LOOKBACK_DAYS = 90
OP_REMOVE = "remove"

LOGGED, FLAG, NO_ROW, UNCONFIRMED = "logged", "flag", "no_row", "unconfirmed"


def _key(s) -> str:
    """Same as sheets_client._normalize_key (kept local: this module stays pure)."""
    return re.sub(r"[^\w]", "", str(s or "").lower())


def _int(raw, default=0) -> int:
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return default


def _date(raw) -> datetime.date | None:
    try:
        return datetime.date.fromisoformat(str(raw or "").strip()[:10])
    except ValueError:
        return None


def _header_map(header) -> dict:
    return {str(h).strip().lower(): i for i, h in enumerate(header or [])}


def _get(row, cols, name) -> str:
    i = cols.get(name)
    return str(row[i]).strip() if i is not None and i < len(row) else ""


def index_sheet(rows) -> dict:
    """{(year, slogan key): [row, ...]} from Sheet1's ``get_all_values()``.

    Each row: ``{"row": sheet row number, "year", "slogan", "amount", "sid"}``.
    """
    if not rows:
        return {}
    cols = _header_map(rows[0])
    out: dict = {}
    for n, r in enumerate(rows[1:], start=2):
        year, slogan = _get(r, cols, "year"), _get(r, cols, "slogan")
        if not year or not slogan:
            continue
        out.setdefault((year, _key(slogan)), []).append({
            "row": n,
            "year": year,
            "slogan": slogan,
            "amount": _int(_get(r, cols, "amount of buttons")),
            "sid": _get(r, cols, "sloganid"),
        })
    return out


def removal_writes(rows) -> list[dict]:
    """The ``Op=remove`` rows of the Bot Writes tab, oldest first.

    Each: ``{"id": "bw:<sheet row>", "date", "sid", "year", "slogan key"}``.
    """
    if not rows:
        return []
    cols = _header_map(rows[0])
    out = []
    for n, r in enumerate(rows[1:], start=2):
        if _get(r, cols, "op").lower() != OP_REMOVE:
            continue
        out.append({
            "id": f"bw:{n}",
            "date": _date(_get(r, cols, "timestamp (utc)")),
            "sid": _get(r, cols, "sloganid"),
            "year": _get(r, cols, "year"),
            "skey": _key(_get(r, cols, "slogan")),
        })
    return out


def needed_buttons(sale: dict) -> dict:
    """{(year str, slogan): copies} that one detected sale took out of stock."""
    mult = max(1, _int(sale.get("delta_sold"), 1))
    return {(str(y), s): int(n) * mult
            for (y, s), n in (sale.get("counts") or {}).items() if int(n) > 0}


def check_sales(sales, sheet_rows, bot_writes_rows, consumed=()) -> tuple[list, set]:
    """Match each own sale's buttons to Bot Writes removals.

    Returns ``(results, newly_consumed)``.  One result per sale:
    ``{"sale": sale, "status": UNCONFIRMED}`` or
    ``{"sale": sale, "lines": [line, ...]}`` where a line is
    ``{"status": LOGGED|FLAG|NO_ROW, "year", "slogan", "n", "found", "row",
    "old", "new", "ambiguous"}``.
    """
    sheet = index_sheet(sheet_rows)
    writes = removal_writes(bot_writes_rows)
    used = set(consumed)
    newly: set = set()
    results = []

    for sale in sales:
        need = needed_buttons(sale)
        if not need:
            results.append({"sale": sale, "status": UNCONFIRMED})
            continue
        sale_d = _date(sale.get("sale_date")) or datetime.date.today()
        earliest = sale_d - datetime.timedelta(days=LOOKBACK_DAYS)
        lines = []
        for (year, slogan), n in sorted(need.items()):
            skey = _key(slogan)
            matches = sheet.get((year, skey)) or []
            row = matches[0] if matches else None
            found = 0
            for w in writes:
                if found >= n:
                    break
                if w["id"] in used or (w["date"] and w["date"] < earliest):
                    continue
                if row and row["sid"]:
                    hit = w["sid"] == row["sid"]
                else:
                    hit = w["year"] == year and w["skey"] == skey
                if hit:
                    used.add(w["id"])
                    newly.add(w["id"])
                    found += 1
            missing = n - found
            line = {"year": year, "slogan": row["slogan"] if row else slogan,
                    "n": n, "found": found, "ambiguous": len(matches) > 1,
                    "row": row["row"] if row else None,
                    "old": row["amount"] if row else None,
                    "new": max(0, row["amount"] - missing) if row else None}
            line["status"] = (LOGGED if missing <= 0 else
                              FLAG if row else NO_ROW)
            lines.append(line)
        results.append({"sale": sale, "lines": lines})
    return results, newly


def _link(sale) -> str:
    title = (sale.get("title") or sale.get("ebay_id") or "").replace("<", "") \
        .replace(">", "").replace("|", " ")
    if len(title) > 60:
        title = title[:57] + "…"
    return f"<{sale.get('url')}|{title}>"


def flag_text(results) -> str:
    """Slack text: every own sale with a removal still to write; "" when none."""
    flagged, logged = [], 0
    for res in results:
        sale = res["sale"]
        when = f" (sold {sale.get('sale_date')})" if sale.get("sale_date") else ""
        if res.get("status") == UNCONFIRMED:
            flagged.append(f"• {_link(sale)}{when}: lot not confirmed, so its buttons "
                           f"are unknown. Confirm it (`/scout sold`) and remove them.")
            continue
        todo = [ln for ln in res["lines"] if ln["status"] != LOGGED]
        if not todo:
            logged += 1
            continue
        parts = [f"• {_link(sale)}{when}:"]
        for ln in todo:
            miss = ln["n"] - ln["found"]
            what = f"{ln['year']} _{ln['slogan']}_"
            seen = f" ({ln['found']} of {ln['n']} logged)" if ln["found"] else ""
            if ln["status"] == NO_ROW:
                parts.append(f"   – remove {miss} × {what}{seen}: no Sheet1 row "
                             f"for this year and slogan")
                continue
            short = (f" ⚠️ row holds only {ln['old']}" if ln["old"] < miss else "")
            dup = " ⚠️ more than one row has this slogan" if ln["ambiguous"] else ""
            parts.append(f"   – remove {miss} × {what}{seen} → Sheet1 row "
                         f"{ln['row']}: *{ln['old']} → {ln['new']}*{short}{dup}")
        flagged.append("\n".join(parts))
    if not flagged:
        return (f"🧾 Inventory check: all {logged} of your sale(s) already removed."
                if logged else "")
    head = (f"🧾 *Inventory check:* {len(flagged)} of your sale(s) have no "
            f"matching inventory removal" +
            (f" ({logged} already removed)" if logged else "") +
            ". Writes still needed:")
    return "\n".join([head] + flagged)
