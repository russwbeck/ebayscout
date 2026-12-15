"""Pure unit tests for ebayscout.sold_check (no network, no GCP)."""

import datetime
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from ebayscout import price_log, sold_check as sc


def _item_xml(
    *,
    title="1982 Penn State Beat Pitt Button",
    seller="ronnyo",
    condition="Used",
    listing_type="FixedPriceItem",
    status="Completed",
    quantity="1",
    qty_sold="1",
    price="7.99",
    bids="0",
    sold_as_bin="false",
    bo_enabled="false",
    bo_count="0",
    end_time="2026-12-01T16:15:09.000Z",
    url="https://www.ebay.com/itm/327393880330",
    pic="https://i.ebayimg.com/images/g/abc/s-l1600.jpg",
    shipping_xml="<ShippingDetails><ShippingType>Flat</ShippingType>"
                 "<ShippingServiceOptions><ShippingServiceCost>4.50</ShippingServiceCost>"
                 "</ShippingServiceOptions></ShippingDetails>",
):
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<GetItemResponse xmlns="urn:ebay:apis:eBLBaseComponents">'
        "<Ack>Success</Ack>"
        "<Item>"
        f"<Title>{title}</Title>"
        f"<Seller><UserID>{seller}</UserID></Seller>"
        f"<ConditionDisplayName>{condition}</ConditionDisplayName>"
        f"<ListingType>{listing_type}</ListingType>"
        f"<Quantity>{quantity}</Quantity>"
        "<SellingStatus>"
        f"<ListingStatus>{status}</ListingStatus>"
        f"<QuantitySold>{qty_sold}</QuantitySold>"
        f"<CurrentPrice currencyID=\"USD\">{price}</CurrentPrice>"
        f"<BidCount>{bids}</BidCount>"
        f"<SoldAsBin>{sold_as_bin}</SoldAsBin>"
        "</SellingStatus>"
        "<BestOfferDetails>"
        f"<BestOfferEnabled>{bo_enabled}</BestOfferEnabled>"
        f"<BestOfferCount>{bo_count}</BestOfferCount>"
        "</BestOfferDetails>"
        "<ListingDetails>"
        f"<EndTime>{end_time}</EndTime>"
        f"<ViewItemURL>{url}</ViewItemURL>"
        "</ListingDetails>"
        f"<PictureDetails><PictureURL>{pic}</PictureURL></PictureDetails>"
        f"{shipping_xml}"
        "</Item></GetItemResponse>"
    )


def _cols_from_rows(rows):
    """Build batch_get-shaped column lists matching sc.COLUMNS from full price_log rows."""
    header = price_log.PRICE_HEADER
    out = []
    for col_name in sc.COLUMNS:
        idx = header.index(col_name)
        col = [[col_name]]
        for r in rows:
            val = r[idx] if idx < len(r) else ""
            col.append([val] if val != "" else [])
        out.append(col)
    return out


def _make_row(**overrides):
    base = {
        "ts": "2026-11-20T12:00:00+00:00",
        "kind": price_log.KIND_LISTING,
        "source": price_log.SOURCE_SCAN,
        "ebay_id": "327393880330",
        "year": "",
        "slogan": "",
        "n_in_lot": "",
        "buttons_detected": "",
        "lot_price": 10.0,
        "shipping": 4.5,
        "price_per_button": "",
        "allocation": "",
        "sale_format": price_log.FORMAT_BUY_IT_NOW,
        "bids": "",
        "sale_date": "",
        "price_basis": price_log.BASIS_ASKING,
        "superseded": "no",
        "title": "Penn State Button",
        "listing_url": "https://www.ebay.com/itm/327393880330",
        "run_id": "run-1",
        "seller": "ronnyo",
        "condition": "Used",
    }
    base.update(overrides)
    return [base[c] for c in price_log.PRICE_HEADER]


def test_parse_command():
    assert sc.parse_command("sold") is True
    assert sc.parse_command("  SOLD ") is True
    assert sc.parse_command("800") is False
    assert sc.parse_command("shipping") is False
    assert sc.parse_command("seller kling24toys") is False
    assert sc.parse_command("sold 50") is False
    assert sc.parse_command("") is False


def test_request_auth_headers_and_xml():
    h_auth = sc.request_headers("AgAAAA_legacy_token")
    assert h_auth["X-EBAY-API-CALL-NAME"] == "GetItem"
    assert "X-EBAY-API-IAF-TOKEN" not in h_auth
    xml_auth = sc.request_xml("AgAAAA_legacy_token", "327393880330")
    assert "<eBayAuthToken>AgAAAA_legacy_token</eBayAuthToken>" in xml_auth
    assert "<ItemID>327393880330</ItemID>" in xml_auth

    h_oauth = sc.request_headers("v^1.1#i^1#oauth_token")
    assert h_oauth["X-EBAY-API-IAF-TOKEN"] == "v^1.1#i^1#oauth_token"
    xml_oauth = sc.request_xml("v^1.1#i^1#oauth_token", "327393880330")
    assert "RequesterCredentials" not in xml_oauth


def test_parse_item_status_success_and_failure():
    st = sc.parse_item_status(_item_xml())
    assert st["title"] == "1982 Penn State Beat Pitt Button"
    assert st["seller"] == "ronnyo"
    assert st["listing_status"] == "Completed"
    assert st["quantity_sold"] == 1
    assert st["current_price"] == 7.99
    assert st["shipping"] == 4.50
    assert st["picture_url"].startswith("https://i.ebayimg.com/")

    free_xml = _item_xml(
        shipping_xml="<ShippingDetails><ShippingType>Flat</ShippingType>"
                     "<ShippingServiceOptions><FreeShipping>true</FreeShipping>"
                     "</ShippingServiceOptions></ShippingDetails>"
    )
    assert sc.parse_item_status(free_xml)["shipping"] == 0.0

    calc_xml = _item_xml(
        shipping_xml="<ShippingDetails><ShippingType>Calculated</ShippingType></ShippingDetails>"
    )
    assert sc.parse_item_status(calc_xml)["shipping"] is None

    fail_xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<GetItemResponse xmlns="urn:ebay:apis:eBLBaseComponents">'
        "<Ack>Failure</Ack>"
        "<Errors><ErrorCode>17</ErrorCode><ShortMessage>Cannot be accessed</ShortMessage>"
        "<SeverityCode>Error</SeverityCode></Errors>"
        "</GetItemResponse>"
    )
    try:
        sc.parse_item_status(fail_xml)
        assert False, "expected ItemUnavailable"
    except sc.ItemUnavailable as exc:
        assert "17" in str(exc)


def test_extract_candidates_includes_own_sales_inherits_relists_and_skips_settled():
    today = datetime.date(2026, 12, 6)
    rows = [
        # Confirmed lot (own seller included!)
        _make_row(ebay_id="100000000001", year=1982, slogan="Beat Pitt",
                  n_in_lot=1, buttons_detected=2, seller="wearepinstate"),
        _make_row(ebay_id="100000000001", year=1982, slogan="Skin The Cats",
                  n_in_lot=1, buttons_detected=2, seller="wearepinstate"),
        # Relist of 100000000001 — should inherit its buttons
        _make_row(ebay_id="100000000002", source="relist",
                  run_id="relist-of-100000000001", seller="wearepinstate"),
        # Already has human /scout sold — must NOT be overwritten
        _make_row(ebay_id="100000000003", year=1986, slogan="Beat Miami", n_in_lot=1),
        _make_row(ebay_id="100000000003", kind=price_log.KIND_SOLD,
                  source=price_log.SOURCE_SCOUT_SOLD, year=1986, slogan="Beat Miami"),
        # Settled in watch_state as ended_unsold — skipped
        _make_row(ebay_id="100000000004"),
        # Stale (>90 days old) and not active — skipped
        _make_row(ebay_id="100000000005", ts="2026-08-01T12:00:00+00:00"),
        # Unconfirmed handoff lot — included
        _make_row(ebay_id="100000000006", source=price_log.SOURCE_HANDOFF),
    ]
    watch = {
        "100000000001": {"status": "active", "quantity_sold": 0, "last_checked": "2026-12-05"},
        "100000000004": {"status": "ended_unsold", "quantity_sold": 0, "last_checked": "2026-12-01"},
    }
    cands = sc.extract_candidates(_cols_from_rows(rows), watch, today)
    ids = [eid for eid, _ in cands]
    # Never-checked items come before 2026-12-05
    assert ids == ["100000000002", "100000000006", "100000000001"]

    by_id = dict(cands)
    assert by_id["100000000002"]["counts"] == {(1982, "Beat Pitt"): 1, (1982, "Skin The Cats"): 1}
    assert by_id["100000000002"]["buttons_detected"] == 2
    assert by_id["100000000006"]["counts"] == {}


def test_resolve_sale_date_handles_future_gtc_endtime():
    today = datetime.date(2026, 12, 6)
    assert sc.resolve_sale_date("2026-10-09T16:15:09.000Z", today) == "2026-10-09"
    assert sc.resolve_sale_date("2027-01-04T00:05:12.000Z", today) == "2026-12-06"
    assert sc.resolve_sale_date("", today) == "2026-12-06"


def test_evaluate_confirmed_sale_splits_buttons_and_settles():
    today = datetime.date(2026, 12, 6)
    cand = {
        "counts": {(1982, "Beat Pitt"): 1, (1982, "Skin The Cats"): 1},
        "buttons_detected": 2,
        "shipping": 4.0,
        "title": "2 PSU Buttons",
        "listing_url": "https://www.ebay.com/itm/327393880330",
        "seller": "ronnyo",
        "condition": "Used",
    }
    status = sc.parse_item_status(_item_xml(price="12.00", status="Completed", qty_sold="1"))
    action, rows, new_state, info = sc.evaluate_item(
        "327393880330", cand, status, None, today, ts="2026-12-06T14:00:00+00:00"
    )
    assert action == "sold"
    assert new_state == {"status": "sold_final", "quantity_sold": 1, "last_checked": "2026-12-06"}
    assert len(rows) == 2
    idx = {c: i for i, c in enumerate(price_log.PRICE_HEADER)}
    for r in rows:
        assert len(r) == len(price_log.PRICE_HEADER)
        assert r[idx["kind"]] == price_log.KIND_SOLD
        assert r[idx["source"]] == sc.SOURCE
        assert r[idx["lot_price"]] == 12.0
        assert r[idx["price_per_button"]] == 6.0
        assert r[idx["sale_format"]] == price_log.FORMAT_BUY_IT_NOW
        assert r[idx["price_basis"]] == sc.BASIS_GETITEM
        assert r[idx["sale_date"]] == "2026-12-01"
    assert info["confirmed"] is True and info["buttons"] == 2


def test_evaluate_unconfirmed_best_offer_and_auction():
    today = datetime.date(2026, 12, 6)
    cand = {"counts": {}, "buttons_detected": None, "shipping": 3.5, "title": "Lot",
            "listing_url": "", "seller": "s1", "condition": "Used"}

    # Best Offer accepted (BestOfferCount > 0)
    bo_status = sc.parse_item_status(_item_xml(
        price="25.00", bo_enabled="true", bo_count="2", status="Completed", qty_sold="1"
    ))
    action, rows, _, info = sc.evaluate_item("111222333444", cand, bo_status, None, today)
    assert action == "sold" and len(rows) == 1
    idx = {c: i for i, c in enumerate(price_log.PRICE_HEADER)}
    assert len(rows[0]) == len(price_log.PRICE_HEADER)
    assert rows[0][idx["year"]] == ""
    assert rows[0][idx["price_per_button"]] == ""
    assert rows[0][idx["sale_format"]] == price_log.FORMAT_BEST_OFFER
    assert rows[0][idx["price_basis"]] == sc.BASIS_BEST_OFFER_ASK
    assert info["confirmed"] is False

    # Auction win
    auc_status = sc.parse_item_status(_item_xml(
        listing_type="Chinese", price="18.50", bids="5", status="Completed", qty_sold="1"
    ))
    _, auc_rows, _, _ = sc.evaluate_item("111222333445", cand, auc_status, None, today)
    assert auc_rows[0][idx["sale_format"]] == price_log.FORMAT_AUCTION
    assert auc_rows[0][idx["bids"]] == 5


def test_evaluate_multi_quantity_active_and_ended_unsold():
    today = datetime.date(2026, 12, 6)
    cand = {"counts": {}, "buttons_detected": None, "shipping": 0.0, "title": "2026 Set",
            "listing_url": "", "seller": "kling24toys", "condition": "New"}

    # First check: Active with QuantitySold=4 -> fires, stays active
    st4 = sc.parse_item_status(_item_xml(
        status="Active", quantity="10", qty_sold="4", price="37.00",
        end_time="2026-12-13T12:46:35.000Z"
    ))
    action, rows, state4, info = sc.evaluate_item("128192451289", cand, st4, None, today)
    assert action == "sold" and len(rows) == 1
    assert state4 == {"status": "active", "quantity_sold": 4, "last_checked": "2026-12-06"}
    assert info["quantity_sold"] == 4 and info["delta_sold"] == 4

    # Second check: still QuantitySold=4 -> does NOT re-fire
    action2, rows2, state4b, _ = sc.evaluate_item("128192451289", cand, st4, state4, today)
    assert action2 == "active" and rows2 == [] and state4b["quantity_sold"] == 4

    # Third check: QuantitySold=5 -> fires again
    st5 = sc.parse_item_status(_item_xml(
        status="Active", quantity="10", qty_sold="5", price="37.00",
        end_time="2026-12-13T12:46:35.000Z"
    ))
    action3, rows3, state5, info3 = sc.evaluate_item("128192451289", cand, st5, state4, today)
    assert action3 == "sold" and len(rows3) == 1
    assert state5["quantity_sold"] == 5 and info3["delta_sold"] == 1

    # Ended unsold
    unsold = sc.parse_item_status(_item_xml(status="Completed", qty_sold="0"))
    u_action, u_rows, u_state, u_info = sc.evaluate_item("860045767004", cand, unsold, None, today)
    assert u_action == "ended_unsold" and u_rows == [] and u_info is None
    assert u_state["status"] == "ended_unsold"


def test_summary_text():
    assert "failed: boom" in sc.summary_text(0, [], 0, 0, 0, error="boom")
    assert "no unsettled" in sc.summary_text(0, [], 0, 0, 0, scheduled=True)
    msg = sc.summary_text(
        10,
        [{
            "ebay_id": "327393880330",
            "title": "Penn State Pin",
            "url": "https://www.ebay.com/itm/327393880330",
            "price": 7.99,
            "seller": "ronnyo",
            "sale_format": "best_offer",
            "price_basis": sc.BASIS_BEST_OFFER_ASK,
            "confirmed": True,
            "buttons": 1,
            "quantity_sold": 1,
        }],
        ended_unsold=3,
        active=6,
        unavailable=0,
        scheduled=True,
    )
    assert "Daily sold check: checked 10" in msg
    assert "*1 sold*" in msg
    assert "$7.99" in msg
    assert "[1 btn]" in msg
    assert "Best Offer (price may be ask)" in msg


def test_main_wiring_contains_sold_check():
    main_path = os.path.join(ROOT, "ebayscout", "main.py")
    src = open(main_path, encoding="utf-8").read()
    assert "sold_check.parse_command(raw)" in src
    assert '"/internal/sold"' in src
    assert "_check_sold_items(scheduled=True)" in src
    assert "config.SOLD_CHECK_ENABLED" in src


def test_own_sale_goes_to_the_app_one_lot_per_copy():
    """The operator's own sale (2026-12-15) becomes app lots to confirm by
    hand; anyone else's sale does not."""
    info = {"ebay_id": "327393880330", "title": "Season set", "url": "u",
            "price": 12.0, "seller": "WeArePinState", "quantity_sold": 3,
            "delta_sold": 2, "picture_url": "https://i.ebayimg.com/x.jpg",
            "shipping": 4.0, "condition": "Used", "date": "2026-12-05"}
    own = frozenset({"wearepinstate", "pinstate"})
    payloads = sc.own_sale_payloads(info, own)
    assert [p["copy"] for p in payloads] == [2, 3]
    assert payloads[0]["image_url"] == "https://i.ebayimg.com/x.jpg"
    assert payloads[0]["price"] == 12.0 and payloads[0]["date"] == "2026-12-05"
    assert sc.own_sale_payloads({**info, "seller": "ronnyo"}, own) == []
    assert sc.own_sale_payloads({**info, "picture_url": ""}, own) == []
    single = sc.own_sale_payloads({**info, "quantity_sold": 1, "delta_sold": 1}, own)
    assert [p["copy"] for p in single] == [1]


def test_a_sale_carries_what_the_app_lot_needs():
    today = datetime.date(2026, 12, 6)
    status = sc.parse_item_status(_item_xml(price="12.00", status="Completed", qty_sold="1"))
    status["picture_url"] = "https://i.ebayimg.com/x.jpg"
    _, _, _, info = sc.evaluate_item("327393880330", {"counts": {}}, status, None, today)
    assert info["picture_url"] == "https://i.ebayimg.com/x.jpg"
    assert info["date"] == "2026-12-01"
    assert "shipping" in info and "condition" in info


def test_main_hands_own_sales_to_the_app():
    src = open(os.path.join(ROOT, "ebayscout", "main.py"), encoding="utf-8").read()
    assert "sc.own_sale_payloads(info, config.OWN_SELLERS)" in src
    assert "_send_own_sales_to_app(own_new)" in src
    assert "sc.OWN_SOLD_PENDING_BLOB" in src
