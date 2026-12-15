"""
ebayscout/sold_check.py

Automatic sold-status checker via Trading API ``GetItem`` (2026-12-06).

Runs at the end of the daily 9 AM ``/run-scan`` (off switch:
``EBAYSCOUT_SOLD_CHECK=0``) and on demand via ``/crawl sold``.  Reads unsettled
``ebay_id``s from ``price_log`` (all sellers, including the operator's own — a
later ``/scout sold`` or ``email_sales`` write supersedes the auto-checked row
with better data), asks Trading API ``GetItem`` for each item's current status,
and writes ``kind=sold`` rows into ``price_log`` when a sale is observed.

Why ``GetItem`` works after eBay shut down Finding/Shopping:
  Browse API returns active listings only, and Marketplace Insights is Limited
  Release.  Trading API ``GetItem`` still answers for ended items up to ~90
  days old using the existing ``EBAY_USER_TOKEN`` (5,000 calls/day).  Because
  ``ebayscout`` already collects ``ebay_id``s while listings are active, we
  don't need a sold-search API to detect sales on tracked listings.

State in GCS (``WATCH_BLOB``):
  ``{ebay_id: {"status": "active"|"sold_final"|"ended_unsold"|"gone",
               "quantity_sold": int, "last_checked": "YYYY-MM-DD"}}``
  Settled listings (``ended_unsold``, ``sold_final``, ``gone``) are never
  re-polled.  Multi-quantity listings that stay ``Active`` as copies sell are
  checked until they end, firing when ``QuantitySold`` increases.

Pure: no requests, gspread, or GCS imports.  The HTTP call lives in
``ebay_client.get_item_status`` and the orchestration in ``main._check_sold_items``.
"""

from __future__ import annotations

import datetime
import re
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

from . import price_log
from .purchases import COMPATIBILITY_LEVEL, is_oauth

COMMAND = "sold"
SOURCE = "sold_check"
BASIS_GETITEM = "ebay_getitem"
BASIS_BEST_OFFER_ASK = "ebay_best_offer_ask"

WATCH_BLOB = "ebay_scout/sold_watch.json"
MAX_AGE_DAYS = 90          # Trading API GetItem retains ended listings ~90 days
MAX_CHECKS_PER_RUN = 1500  # well under Trading API's 5,000 calls/day limit
MAX_SLACK_LINES = 15       # keep the #ebay-checker summary readable

_NS = {"e": "urn:ebay:apis:eBLBaseComponents"}

# price_log columns read in one batch_get (in order).
COLUMNS = (
    "ts", "kind", "source", "ebay_id", "year", "slogan", "n_in_lot",
    "buttons_detected", "shipping", "superseded", "title", "listing_url",
    "run_id", "seller", "condition",
)

_SETTLED_STATUSES = frozenset({"ended_unsold", "sold_final", "gone"})
_RELIST_PREFIX = "relist-of-"


class ItemUnavailable(RuntimeError):
    """eBay answered GetItem with Ack=Failure (ended >90d ago, removed, or bad token)."""


def parse_command(text) -> bool:
    """True for ``/crawl sold``; anything else keeps its meaning."""
    return bool(re.match(r"(?i)^\s*sold\s*$", text or ""))


def request_headers(token: str) -> dict:
    headers = {
        "X-EBAY-API-CALL-NAME": "GetItem",
        "X-EBAY-API-SITEID": "0",
        "X-EBAY-API-COMPATIBILITY-LEVEL": COMPATIBILITY_LEVEL,
        "Content-Type": "text/xml",
    }
    if is_oauth(token):
        headers["X-EBAY-API-IAF-TOKEN"] = token
    return headers


def request_xml(token: str, item_id: str) -> str:
    creds = ("" if is_oauth(token) else
             f"<RequesterCredentials><eBayAuthToken>{escape(token)}</eBayAuthToken>"
             f"</RequesterCredentials>")
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<GetItemRequest xmlns="urn:ebay:apis:eBLBaseComponents">'
        f"{creds}"
        f"<ItemID>{escape(str(item_id))}</ItemID>"
        "<IncludeItemSpecifics>false</IncludeItemSpecifics>"
        "</GetItemRequest>"
    )


def _text(node, path: str) -> str:
    found = node.find(path, _NS) if node is not None else None
    return (found.text or "").strip() if found is not None and found.text else ""


def _parse_float(raw: str) -> float | None:
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _parse_int(raw: str, default: int = 0) -> int:
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


def _parse_shipping(item) -> float | None:
    """Cheapest flat domestic shipping from a GetItem Item element, or None."""
    details = item.find("e:ShippingDetails", _NS) if item is not None else None
    if details is None:
        return None
    if _text(details, "e:ShippingType").startswith("Calculated"):
        return None
    costs = []
    for opt in details.findall("e:ShippingServiceOptions", _NS):
        if _text(opt, "e:FreeShipping").lower() == "true":
            costs.append(0.0)
            continue
        val = _parse_float(_text(opt, "e:ShippingServiceCost"))
        if val is not None:
            costs.append(val)
    return min(costs) if costs else None


def parse_item_status(xml_text: str) -> dict:
    """Extract sold/ended/price metadata from a Trading API GetItem response.

    Raises ItemUnavailable on Ack=Failure.
    """
    root = ET.fromstring(xml_text)
    if _text(root, "e:Ack") == "Failure":
        errors = [
            f"{_text(e, 'e:ErrorCode')} {_text(e, 'e:ShortMessage')}".strip()
            for e in root.findall("e:Errors", _NS)
            if _text(e, "e:SeverityCode") != "Warning"
        ]
        raise ItemUnavailable("; ".join(errors) or "GetItem failed")
    item = root.find("e:Item", _NS)
    if item is None:
        raise ItemUnavailable("GetItem returned no Item element")

    return {
        "title": _text(item, "e:Title"),
        "seller": _text(item, "e:Seller/e:UserID"),
        "condition": _text(item, "e:ConditionDisplayName"),
        "listing_type": _text(item, "e:ListingType"),
        "listing_status": _text(item, "e:SellingStatus/e:ListingStatus"),
        "quantity": _parse_int(_text(item, "e:Quantity"), 1),
        "quantity_sold": _parse_int(_text(item, "e:SellingStatus/e:QuantitySold"), 0),
        "current_price": _parse_float(_text(item, "e:SellingStatus/e:CurrentPrice")),
        "bid_count": _parse_int(_text(item, "e:SellingStatus/e:BidCount"), 0),
        "sold_as_bin": _text(item, "e:SellingStatus/e:SoldAsBin").lower() == "true",
        "best_offer_enabled": (
            _text(item, "e:BestOfferDetails/e:BestOfferEnabled").lower() == "true"
        ),
        "best_offer_count": _parse_int(
            _text(item, "e:BestOfferDetails/e:BestOfferCount"), 0
        ),
        "end_time": _text(item, "e:ListingDetails/e:EndTime"),
        "listing_url": _text(item, "e:ListingDetails/e:ViewItemURL"),
        "picture_url": _text(item, "e:PictureDetails/e:PictureURL"),
        "shipping": _parse_shipping(item),
    }


def ranges() -> list[str]:
    """A1 column ranges for one price_log batch_get, in COLUMNS order."""
    return [f"{price_log.col(c)}:{price_log.col(c)}" for c in COLUMNS]


def _cell(cols, name: str, i: int) -> str:
    col = cols[COLUMNS.index(name)] or []
    row = col[i] if i < len(col) else []
    return str(row[0]).strip() if row else ""


def _iso_date(raw: str) -> str:
    s = str(raw or "").strip()[:10]
    try:
        datetime.date.fromisoformat(s)
        return s
    except ValueError:
        return ""


def _year_val(raw: str):
    s = str(raw or "").strip()
    return int(s) if s.isdigit() else s


def extract_candidates(
    cols,
    watch_state: dict | None = None,
    today: datetime.date | None = None,
    max_checks: int = MAX_CHECKS_PER_RUN,
) -> list[tuple[str, dict]]:
    """Return [(ebay_id, candidate), ...] for price_log listings to check.

    - Reads all sellers' listings (including the operator's own).
    - Preserves confirmed button counts from non-superseded listing rows,
      inheriting buttons across ``relist-of-<earlier_id>`` links.
    - Skips items already settled in ``watch_state`` (``ended_unsold``,
      ``sold_final``, ``gone``), items already logged as sold by a better
      source (e.g. ``scout_sold``, ``purchase``) unless still known active,
      and items whose latest listing timestamp is older than MAX_AGE_DAYS.
    - Orders never-checked items first, then oldest-checked, capped at
      ``max_checks`` so a single run stays safely under eBay's daily quota.
    """
    watch = watch_state or {}
    today = today or datetime.date.today()
    n_rows = max((len(c or []) for c in (cols or [])), default=0)

    items: dict[str, dict] = {}
    better_sold: set[str] = set()
    auto_sold: set[str] = set()

    for i in range(1, n_rows):
        sup = _cell(cols, "superseded", i).lower()
        if sup == "yes":
            continue
        eid = price_log.ebay_item_number(_cell(cols, "ebay_id", i))
        if not eid:
            continue
        kind = _cell(cols, "kind", i)
        source = _cell(cols, "source", i)

        if kind == price_log.KIND_SOLD:
            if source == SOURCE:
                auto_sold.add(eid)
            else:
                better_sold.add(eid)
            continue

        if kind != price_log.KIND_LISTING:
            continue

        entry = items.setdefault(eid, {
            "latest_date": "",
            "counts": {},
            "buttons_detected": None,
            "shipping": None,
            "title": "",
            "listing_url": "",
            "seller": "",
            "condition": "",
            "relist_of": "",
        })

        d = _iso_date(_cell(cols, "ts", i))
        if d and d > entry["latest_date"]:
            entry["latest_date"] = d

        year = _cell(cols, "year", i)
        slogan = _cell(cols, "slogan", i)
        if year and slogan:
            key = (_year_val(year), slogan)
            n_in_lot = _parse_int(_cell(cols, "n_in_lot", i), 1) or 1
            entry["counts"][key] = max(entry["counts"].get(key, 0), n_in_lot)
            bd = _parse_int(_cell(cols, "buttons_detected", i), 0)
            if bd > 0:
                entry["buttons_detected"] = max(entry["buttons_detected"] or 0, bd)

        ship = _parse_float(_cell(cols, "shipping", i))
        if ship is not None:
            entry["shipping"] = ship
        for field in ("title", "listing_url", "seller", "condition"):
            val = _cell(cols, field, i)
            if val:
                entry[field] = val

        run_id = _cell(cols, "run_id", i)
        if source == "relist" and run_id.startswith(_RELIST_PREFIX):
            ref = price_log.ebay_item_number(run_id[len(_RELIST_PREFIX):])
            if ref:
                entry["relist_of"] = ref

    # Inherit confirmed buttons along relist chains (bounded against cycles).
    for eid, entry in items.items():
        if entry["counts"] or not entry["relist_of"]:
            continue
        seen_chain = {eid}
        cur = entry["relist_of"]
        while cur and cur not in seen_chain:
            seen_chain.add(cur)
            parent = items.get(cur)
            if not parent:
                break
            if parent["counts"]:
                entry["counts"] = dict(parent["counts"])
                entry["buttons_detected"] = parent["buttons_detected"]
                break
            cur = parent["relist_of"]

    eligible: list[tuple[str, str, dict]] = []
    for eid, entry in items.items():
        st = watch.get(eid) or {}
        if st.get("status") in _SETTLED_STATUSES:
            continue
        # Never overwrite a human/better sale (e.g. /scout sold, purchase).
        if eid in better_sold:
            continue
        # Skip stale listings beyond GetItem's 90-day retention unless already
        # confirmed active in watch_state.
        if entry["latest_date"] and st.get("status") != "active":
            age = (today - datetime.date.fromisoformat(entry["latest_date"])).days
            if age > MAX_AGE_DAYS:
                continue
        entry["has_auto_sold"] = eid in auto_sold
        last_checked = str(st.get("last_checked") or "")
        eligible.append((last_checked, eid, entry))

    eligible.sort(key=lambda t: (t[0], t[1]))
    return [(eid, entry) for _, eid, entry in eligible[:max_checks]]


def sale_format_and_basis(status: dict) -> tuple[str, str]:
    """Return ``(sale_format, price_basis)`` from a parsed GetItem status."""
    ltype = (status.get("listing_type") or "").lower()
    if ltype == "chinese":
        if status.get("sold_as_bin"):
            return price_log.FORMAT_BUY_IT_NOW, BASIS_GETITEM
        return price_log.FORMAT_AUCTION, BASIS_GETITEM
    if status.get("best_offer_enabled") and (status.get("best_offer_count") or 0) > 0:
        return price_log.FORMAT_BEST_OFFER, BASIS_BEST_OFFER_ASK
    return price_log.FORMAT_BUY_IT_NOW, BASIS_GETITEM


def resolve_sale_date(end_time: str, today: datetime.date) -> str:
    """Sale date (YYYY-MM-DD).

    On Good 'Til Cancelled fixed-price listings that sell (or stay active with
    multiple quantity), eBay often leaves EndTime as the future scheduled
    renewal date.  When EndTime is blank or in the future, use ``today`` (the
    date the daily check observed the sale).
    """
    end_d = _iso_date(end_time)
    if end_d and datetime.date.fromisoformat(end_d) <= today:
        return end_d
    return today.isoformat()


def build_sale_rows(
    eid: str,
    candidate: dict,
    status: dict,
    today: datetime.date,
    ts: str | None = None,
) -> list[list]:
    """Build price_log ``kind=sold`` rows for one detected sale.

    Confirmed lots get one row per identified button (even split via
    ``price_log.split_sale``).  Unconfirmed lots (handoff/seller rows only)
    get a single lot-level sold row with blank year/slogan/price_per_button so
    they show up in ``price_by_item`` without polluting ``price_avg``.
    """
    lot_price = status.get("current_price")
    if lot_price is None or lot_price <= 0:
        return []

    sale_format, price_basis = sale_format_and_basis(status)
    sale_date = resolve_sale_date(status.get("end_time") or "", today)
    shipping = (
        status["shipping"] if status.get("shipping") is not None
        else candidate.get("shipping")
    )
    bids = (status.get("bid_count")
            if sale_format == price_log.FORMAT_AUCTION else None)
    title = status.get("title") or candidate.get("title") or ""
    url = status.get("listing_url") or candidate.get("listing_url") or f"https://www.ebay.com/itm/{eid}"
    seller = status.get("seller") or candidate.get("seller") or ""
    condition = status.get("condition") or candidate.get("condition") or ""
    qty_sold = int(status.get("quantity_sold") or 1)
    run_id = f"sold-check-{today.isoformat()}-q{qty_sold}"
    ts_val = ts or datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")

    counts = candidate.get("counts") or {}
    if counts:
        buttons_in_lot = max(
            int(candidate.get("buttons_detected") or 0),
            sum(counts.values()),
        )
        prices = price_log.split_sale(lot_price, buttons_in_lot, counts)
        return price_log.lot_rows(
            kind=price_log.KIND_SOLD,
            source=SOURCE,
            ebay_id=eid,
            counts=counts,
            prices=prices,
            buttons_in_lot=buttons_in_lot,
            lot_price=lot_price,
            shipping=shipping,
            allocation="even",
            sale_format=sale_format,
            bids=bids,
            sale_date=sale_date,
            price_basis=price_basis,
            title=title,
            listing_url=url,
            run_id=run_id,
            ts=ts_val,
            seller=seller,
            condition=condition,
        )

    # Unconfirmed lot: one lot-level sold row (matches handoff_row shape).
    return [[
        ts_val,
        price_log.KIND_SOLD,
        SOURCE,
        eid,
        "", "", "", "",                     # year, slogan, n_in_lot, buttons_detected
        lot_price,
        "" if shipping is None else shipping,
        "", "",                             # price_per_button, allocation
        sale_format,
        "" if bids is None else bids,
        sale_date,
        price_basis,
        "no",
        title,
        url,
        run_id,
        seller,
        condition,
    ]]


def evaluate_item(
    eid: str,
    candidate: dict,
    status: dict,
    prev_state: dict | None,
    today: datetime.date,
    ts: str | None = None,
) -> tuple[str, list[list], dict, dict | None]:
    """Decide what happened to ``eid`` since ``prev_state``.

    Returns ``(action, rows, new_state, sale_info)`` where ``action`` is one of
    ``"sold"``, ``"ended_unsold"``, or ``"active"``.
    """
    prev = prev_state or {}
    prev_sold = int(prev.get("quantity_sold") or 0)
    cur_sold = int(status.get("quantity_sold") or 0)
    is_active = (status.get("listing_status") or "") == "Active"
    today_str = today.isoformat()

    if cur_sold > prev_sold:
        rows = build_sale_rows(eid, candidate, status, today, ts=ts)
        sale_format, price_basis = sale_format_and_basis(status)
        new_state = {
            "status": "active" if is_active else "sold_final",
            "quantity_sold": cur_sold,
            "last_checked": today_str,
        }
        info = {
            "ebay_id": eid,
            "title": status.get("title") or candidate.get("title") or eid,
            "url": (status.get("listing_url") or candidate.get("listing_url")
                    or f"https://www.ebay.com/itm/{eid}"),
            "price": status.get("current_price"),
            "seller": status.get("seller") or candidate.get("seller") or "",
            "sale_format": sale_format,
            "price_basis": price_basis,
            "confirmed": bool(candidate.get("counts")),
            "buttons": sum((candidate.get("counts") or {}).values()),
            "quantity_sold": cur_sold,
            "delta_sold": cur_sold - prev_sold,
            # for own_sale_payloads: the operator's own sale goes to the app
            "picture_url": status.get("picture_url") or "",
            "shipping": status.get("shipping"),
            "condition": status.get("condition") or candidate.get("condition") or "",
            "date": resolve_sale_date(status.get("end_time") or "", today),
        }
        return "sold", rows, new_state, info

    if not is_active and cur_sold == 0:
        return "ended_unsold", [], {
            "status": "ended_unsold",
            "quantity_sold": 0,
            "last_checked": today_str,
        }, None

    # Still active with no new sales, or ended with same quantity already logged.
    return "active", [], {
        "status": "active" if is_active else "sold_final",
        "quantity_sold": max(cur_sold, prev_sold),
        "last_checked": today_str,
    }, None


OWN_SOLD_PENDING_BLOB = "ebay_scout/own_sold_to_app.json"
APP_SOLD_ENDPOINT = "/internal/app_sold_lot"


def is_own_seller(seller, own_sellers) -> bool:
    """True when ``seller`` is one of the operator's own eBay accounts."""
    return bool(seller) and str(seller).strip().lower() in own_sellers


def own_sale_payloads(info: dict, own_sellers) -> list[dict]:
    """Bodies for buttonmatcher's /internal/app_sold_lot, one per copy sold
    since the last check, when the sale is the operator's own (2026-12-15):
    each copy is its own lot to confirm by hand and take off the inventory.
    Empty for anyone else's sale, or with no photo to build the lot from."""
    if not info or not is_own_seller(info.get("seller"), own_sellers):
        return []
    if not info.get("picture_url"):
        return []
    cur = int(info.get("quantity_sold") or 0)
    delta = max(1, int(info.get("delta_sold") or 1))
    return [{
        "image_url": info["picture_url"],
        "item_id": info.get("ebay_id"),
        "title": info.get("title"),
        "url": info.get("url"),
        "price": info.get("price"),
        "shipping": info.get("shipping"),
        "seller": info.get("seller"),
        "condition": info.get("condition"),
        "date": info.get("date"),
        "copy": n,
    } for n in range(max(1, cur - delta + 1), max(1, cur) + 1)]


def summary_text(
    checked: int,
    sales: list[dict],
    ended_unsold: int,
    active: int,
    unavailable: int,
    error: str | None = None,
    scheduled: bool = False,
) -> str:
    """Slack summary line(s) for #ebay-checker."""
    prefix = "Daily sold check" if scheduled else "Sold check"
    if error:
        return f"⚠️ {prefix} failed: {error}"
    if not checked:
        return f"🏷️ {prefix}: no unsettled `price_log` listings to check."

    head = (
        f"🏷️ {prefix}: checked {checked} listing(s) — "
        f"*{len(sales)} sold*, {ended_unsold} ended unsold, {active} active"
        + (f", {unavailable} unavailable" if unavailable else "")
        + "."
    )
    if not sales:
        return head

    lines = [head]
    for s in sales[:MAX_SLACK_LINES]:
        price_str = f"${s['price']:.2f}" if isinstance(s.get("price"), (int, float)) else "$?"
        title = (s.get("title") or s["ebay_id"]).replace("<", "").replace(">", "").replace("|", " ")
        if len(title) > 70:
            title = title[:67] + "…"
        seller = f", {s['seller']}" if s.get("seller") else ""
        qty = f" ×{s['quantity_sold']}" if (s.get("quantity_sold") or 1) > 1 else ""
        tag = f" [{s['buttons']} btn]" if s.get("confirmed") else " [unconfirmed]"
        bo = " ⚠️ Best Offer (price may be ask)" if s.get("price_basis") == BASIS_BEST_OFFER_ASK else ""
        lines.append(
            f"• <{s['url']}|{title}> — {price_str}{qty} ({s['sale_format']}{seller}){tag}{bo}"
        )
    if len(sales) > MAX_SLACK_LINES:
        lines.append(f"… and {len(sales) - MAX_SLACK_LINES} more logged to `price_log`.")
    return "\n".join(lines)
