"""Pure unit tests for ebayscout.inventory_check (no network, no GCP)."""

import datetime
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from ebayscout import inventory_check as ic, sold_check as sc

SHEET = [
    ["YEAR", "Slogan", "Amount of Buttons", "Max Price Single", "Max Price Year",
     "Notes", "Amount Needed", "Type", "Game Date", "SloganID"],
    ["2025", "Lions De-Stripe Tigers", "11", "$2.50", "$5.00", "", "0", "Football", "", "657"],
    ["2025", "Creamed Corn", "10", "$0.50", "$5.00", "", "0", "Football", "", "655"],
    ["2025", "Our cat is bigger than yours", "1", "$0.50", "$5.00", "", "0", "Football", "", "646"],
]

BW_HEADER = ["Timestamp (UTC)", "Mode", "Source", "Op", "Match", "Sheet Row", "Year",
             "Slogan", "SloganID", "Type", "Old Count", "New Count", "Channel",
             "Thread", "Crop", "Note"]


def _bw(ts, op, sid, slogan="x", year="2025"):
    return [ts, op, "pick", op, "id", "661", year, slogan, sid, "Football",
            "11", "10", "C0", "", "1", ""]


def _sale(counts, sale_date="2026-12-13", delta=1, eid="111"):
    return {"ebay_id": eid, "title": "Pinstripe lot", "url": f"https://www.ebay.com/itm/{eid}",
            "seller": "wearepinstate", "counts": counts, "sale_date": sale_date,
            "delta_sold": delta}


def test_sale_with_no_removal_is_flagged_with_the_write():
    bw = [BW_HEADER, _bw("2026-11-07 14:30:48", "update", "657")]  # an add, not a removal
    res, newly = ic.check_sales([_sale({(2025, "Lions De-stripe Tigers"): 1})], SHEET, bw)
    line = res[0]["lines"][0]
    assert line["status"] == ic.FLAG and not newly
    assert (line["row"], line["old"], line["new"]) == (2, 11, 10)
    text = ic.flag_text(res)
    assert "Sheet1 row 2: *11 → 10*" in text and "Lions De-Stripe Tigers" in text


def test_matching_removal_clears_the_sale_and_is_consumed_once():
    bw = [BW_HEADER, _bw("2026-12-13 15:00:00", "remove", "657")]
    sales = [_sale({(2025, "Lions De-stripe Tigers"): 1}, eid="1"),
             _sale({(2025, "Lions De-stripe Tigers"): 1}, eid="2")]
    res, newly = ic.check_sales(sales, SHEET, bw)
    assert res[0]["lines"][0]["status"] == ic.LOGGED
    assert res[1]["lines"][0]["status"] == ic.FLAG     # one removal covers one sale
    assert newly == {"bw:2"}
    # Next day the ledger keeps that removal from covering another sale.
    res2, _ = ic.check_sales([_sale({(2025, "Lions De-stripe Tigers"): 1})], SHEET, bw,
                             consumed=newly)
    assert res2[0]["lines"][0]["status"] == ic.FLAG


def test_removal_older_than_lookback_does_not_count():
    old = (datetime.date(2026, 12, 13) - datetime.timedelta(days=ic.LOOKBACK_DAYS + 1))
    bw = [BW_HEADER, _bw(f"{old} 10:00:00", "remove", "657")]
    res, _ = ic.check_sales([_sale({(2025, "Lions De-stripe Tigers"): 1})], SHEET, bw)
    assert res[0]["lines"][0]["status"] == ic.FLAG


def test_partial_and_multi_quantity():
    bw = [BW_HEADER, _bw("2026-12-12 10:00:00", "remove", "655")]
    res, _ = ic.check_sales([_sale({(2025, "Creamed Corn"): 1}, delta=3)], SHEET, bw)
    ln = res[0]["lines"][0]
    assert (ln["n"], ln["found"], ln["new"]) == (3, 1, 8)
    assert "(1 of 3 logged)" in ic.flag_text(res)


def test_count_floor_and_short_warning():
    res, _ = ic.check_sales([_sale({(2025, "Our cat is bigger than yours"): 2})], SHEET, [BW_HEADER])
    ln = res[0]["lines"][0]
    assert ln["new"] == 0
    assert "row holds only 1" in ic.flag_text(res)


def test_unconfirmed_and_missing_row():
    res, _ = ic.check_sales([_sale({}), _sale({(1950, "Nope"): 1})], SHEET, [BW_HEADER])
    assert res[0]["status"] == ic.UNCONFIRMED
    assert res[1]["lines"][0]["status"] == ic.NO_ROW
    text = ic.flag_text(res)
    assert "lot not confirmed" in text and "no Sheet1 row" in text


def test_all_removed_says_so_and_empty_is_silent():
    bw = [BW_HEADER, _bw("2026-12-13 15:00:00", "remove", "657")]
    res, _ = ic.check_sales([_sale({(2025, "Lions De-stripe Tigers"): 1})], SHEET, bw)
    assert ic.flag_text(res).startswith("🧾 Inventory check: all 1")
    assert ic.flag_text([]) == ""


def test_sold_check_sale_info_carries_counts_and_date():
    cand = {"counts": {(2025, "Lions De-stripe Tigers"): 1}, "buttons_detected": 1}
    status = {"listing_status": "Completed", "quantity_sold": 1, "current_price": 5.0,
              "end_time": "2026-12-12T16:00:00.000Z", "listing_type": "FixedPriceItem",
              "seller": "wearepinstate"}
    action, _, _, info = sc.evaluate_item("123", cand, status, None, datetime.date(2026, 12, 13))
    assert action == "sold"
    assert info["counts"] == cand["counts"] and info["sale_date"] == "2026-12-12"
