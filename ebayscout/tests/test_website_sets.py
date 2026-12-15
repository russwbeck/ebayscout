"""Website Sets sync (ebayscout/website_sets.py): keeps the Inventory sheet's
``Website Sets`` tab in step with active eBay season-set listings from
``wearepinstate``.

website_sets.py and ebay_client.find_seller_all_listings are tested directly;
main.py imports the heavy stack, so its wiring is verified via ast.

Run: python tests/run_website_sets_tests.py
"""

import ast
import datetime
import os
import sys
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from ebayscout import config, ebay_client, website_sets as ws   # noqa: E402

PKG = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_MAIN = open(os.path.join(PKG, "main.py")).read()
_TREE = ast.parse(_MAIN)


def _fn(name):
    f = next(n for n in ast.walk(_TREE) if isinstance(n, ast.FunctionDef) and n.name == name)
    return ast.get_source_segment(_MAIN, f) or ""


def _item(
    number="267770621737",
    title="1975 Penn State Central Counties Bank Buttons Season Set Complete w/ Sugar Bowl",
    price="49.99",
    url=None,
    image_url="https://i.ebayimg.com/images/g/abc123/s-l225.jpg",
):
    item = {
        "itemId": f"v1|{number}|0",
        "title": title,
        "price": {"value": price, "currency": "USD"} if price is not None else {},
        "itemWebUrl": url if url is not None else f"https://www.ebay.com/itm/{number}",
        "seller": {"username": "wearepinstate"},
    }
    if image_url:
        item["image"] = {"imageUrl": image_url}
    return item


# --- title parsing ------------------------------------------------------------------

def test_parse_title_complete_season_set():
    assert ws.parse_title(
        "1975 Penn State Central Counties Bank Buttons Season Set Complete w/ Sugar Bowl"
    ) == ("1975", "available")
    assert ws.parse_title("2012 penn state citizens bank season set") == ("2012", "available")


def test_parse_title_partial_rules_beat_season_set():
    assert ws.parse_title("1975 Penn State Buttons Partial Season Set") == ("1975", "partial")
    assert ws.parse_title("1984 Penn State Season Set Incomplete") == ("1984", "partial")
    assert ws.parse_title("1979 Penn State Football Pins - 11 Total") == ("1979", "partial")
    assert ws.parse_title("1980 Penn State Buttons – 9 Total") == ("1980", "partial")
    assert ws.parse_title("1981 Penn State Pin: 7 Total") == ("1981", "partial")
    assert ws.parse_title("1991 Penn State Buttons Partial") == ("1991", "partial")


def test_parse_title_ignores_non_sets_and_multi_year_ranges():
    for title in (
        "",
        None,
        "1975 Penn State Beat Pitt Button",
        "Penn State Season Set Complete",
        "Penn State 1975 Season Set",
        "1975-1976 Penn State Buttons Season Set",
        "1975/76 Penn State Buttons Season Set",
        "Vintage Penn State Football Pin Lot",
    ):
        assert ws.parse_title(title) is None, repr(title)


# --- grouping & row building --------------------------------------------------------

def test_build_rows_groups_by_season_complete_wins_and_lowest_price():
    items = [
        _item("100", "1982 Penn State Buttons Season Set", "55.00"),
        _item("101", "1975 Penn State Pins - 11 Total", "25.00"),
        _item("102", "1975 Penn State Central Counties Bank Buttons Season Set Complete", "60.00"),
        _item("103", "1975 Penn State Buttons Season Set Complete #2", "50.00"),
        _item("104", "1975 Penn State Beat Pitt Single Button", "8.00"),
        _item("105", "1990 Penn State Buttons Partial Set", "18.50"),
    ]
    rows, skipped = ws.build_rows(items, "2026-12-11T15:30:00-05:00")

    assert skipped == ["1975 Penn State Beat Pitt Single Button"]
    assert [r[ws.COL_SEASON] for r in rows] == ["1975", "1982", "1990"]
    assert all(isinstance(r[ws.COL_SEASON], str) for r in rows)

    r75 = rows[0]
    assert r75[ws.COL_STATUS] == "available"
    assert r75[ws.COL_LOWEST_PRICE] == 25.0
    assert r75[ws.COL_LISTINGS] == 3
    # Representative title & URL come from the first complete listing when available wins
    assert r75[ws.COL_EXAMPLE_TITLE] == "1975 Penn State Central Counties Bank Buttons Season Set Complete"
    assert r75[ws.COL_EBAY_URL] == "https://www.ebay.com/itm/102"
    assert r75[ws.COL_LAST_CHECKED] == "2026-12-11T15:30:00-05:00"
    assert r75[ws.COL_PHOTO_URL] == "https://i.ebayimg.com/images/g/abc123/s-l1600.jpg"

    r90 = rows[2]
    assert r90[ws.COL_STATUS] == "partial"
    assert r90[ws.COL_LOWEST_PRICE] == 18.5
    assert r90[ws.COL_LISTINGS] == 1


def test_build_rows_falls_back_to_item_id_url_and_handles_missing_price():
    items = [_item("987654321", "1976 Penn State Season Set", price=None, url="")]
    rows, skipped = ws.build_rows(items, "2026-12-11T15:30:00-05:00")
    assert skipped == []
    assert rows[0][ws.COL_LOWEST_PRICE] == ""
    assert rows[0][ws.COL_EBAY_URL] == "https://www.ebay.com/itm/987654321"


# --- diffing ------------------------------------------------------------------------

def test_diff_rows_detects_sold_out_added_status_price_and_url_changes():
    existing = [
        ["1975", "available", 50.0, 1, "1975 Set", "https://www.ebay.com/itm/1", "old"],
        ["1976", "available", 45.0, 2, "1976 Set", "https://www.ebay.com/itm/2", "old"],
        ["1977", "available", 40.0, 1, "1977 Set", "https://www.ebay.com/itm/3", "old"],
        ["1978", "available", 35.0, 2, "1978 Set", "https://www.ebay.com/itm/4", "old"],
        ["1979", "available", 30.0, 2, "1979 Set", "https://www.ebay.com/itm/5", "old"],
    ]
    new = [
        # 1975 removed (sold out!)
        ["1976", "partial", 20.0, 1, "1976 Partial", "https://www.ebay.com/itm/2b", "new"],
        ["1977", "available", 42.0, 1, "1977 Set", "https://www.ebay.com/itm/3", "new"],
        ["1978", "available", 35.0, 1, "1978 Set #2", "https://www.ebay.com/itm/4b", "new"],
        ["1979", "available", 30.0, 1, "1979 Set", "https://www.ebay.com/itm/5", "new"],  # unchanged for website
        ["1980", "available", 60.0, 1, "1980 Set", "https://www.ebay.com/itm/6", "new"],
    ]
    diff = ws.diff_rows(existing, new)
    assert diff["website_needs_update"] is True
    assert diff["initial_sync"] is False
    assert [x["season"] for x in diff["removed"]] == ["1975"]
    assert [(x["season"], x["old_status"], x["new_status"]) for x in diff["status_changed"]] == [
        ("1976", "available", "partial")
    ]
    assert [(x["season"], x["old_price"], x["new_price"]) for x in diff["price_changed"]] == [
        ("1977", 40.0, 42.0)
    ]
    assert [x["season"] for x in diff["url_changed"]] == ["1978"]
    assert [x["season"] for x in diff["added"]] == ["1980"]


def test_diff_rows_no_website_update_when_only_timestamp_or_count_changes():
    existing = [["1975", "available", 50.0, 2, "1975 Set", "https://www.ebay.com/itm/1", "t1"]]
    new = [["1975", "available", 50.0, 1, "1975 Set", "https://www.ebay.com/itm/1", "t2"]]
    diff = ws.diff_rows(existing, new)
    assert diff["website_needs_update"] is False


# --- manual row preservation --------------------------------------------------------

def test_merge_with_manual_preserves_off_ebay_and_pinned_rows_but_drops_sold_out():
    existing = [
        # Off-eBay partial (blank eBay URL): stays when absent from eBay
        ["1972", "partial", "", 0, "1972 Partial (off-eBay)", "", ""],
        # Off-eBay partial that later gets listed on eBay: eBay takes over
        ["1973", "partial", "", 0, "1973 Partial (off-eBay)", "", ""],
        # Explicit manual override: stays even if eBay has a listing
        ["1974", "partial", 40.0, 0, "1974 Custom Override", "https://example.com", "manual"],
        # Sold-out eBay listing (had eBay URL, non-manual): MUST be dropped
        ["1975", "available", 50.0, 1, "1975 Sold Out Set", "https://www.ebay.com/itm/1", "2026-12-10T09:00:00-05:00"],
    ]
    ebay_rows = [
        ["1973", "available", 80.0, 1, "1973 Season Set", "https://www.ebay.com/itm/73", "2026-12-11T15:00:00-05:00"],
        ["1974", "available", 70.0, 1, "1974 Season Set", "https://www.ebay.com/itm/74", "2026-12-11T15:00:00-05:00"],
        ["1976", "available", 60.0, 1, "1976 Season Set", "https://www.ebay.com/itm/76", "2026-12-11T15:00:00-05:00"],
    ]
    merged = ws.merge_with_manual(existing, ebay_rows)
    by_year = {r[ws.COL_SEASON]: r for r in merged}

    assert list(by_year.keys()) == ["1972", "1973", "1974", "1976"]
    assert by_year["1972"][ws.COL_EXAMPLE_TITLE] == "1972 Partial (off-eBay)"
    assert by_year["1973"][ws.COL_STATUS] == "available"
    assert by_year["1973"][ws.COL_EBAY_URL] == "https://www.ebay.com/itm/73"
    assert by_year["1974"][ws.COL_EXAMPLE_TITLE] == "1974 Custom Override"
    assert "1975" not in by_year

    diff = ws.diff_rows(existing, merged)
    assert diff["website_needs_update"] is True
    assert [x["season"] for x in diff["removed"]] == ["1975"]
    assert [x["season"] for x in diff["added"]] == ["1976"]
    assert [(x["season"], x["old_status"], x["new_status"]) for x in diff["status_changed"]] == [
        ("1973", "partial", "available")
    ]


# --- commands & formatting ----------------------------------------------------------

def test_parse_command_handles_sets_and_dry_run():
    assert ws.parse_command("sets") == (True, False, None)
    assert ws.parse_command("  SETS  ") == (True, False, None)
    assert ws.parse_command("sets dry") == (True, True, None)
    assert ws.parse_command("sets dry-run") == (True, True, None)
    assert ws.parse_command("sets dry_run") == (True, True, None)
    is_sets, dry, err = ws.parse_command("sets bogus")
    assert is_sets is True and dry is False and err and "Usage" in err
    for other in ("800", "seller wearepinstate", "purchases", "setsfoo", ""):
        assert ws.parse_command(other) == (False, False, None), other


def test_now_eastern_iso_uses_eastern_offset():
    ts = ws.now_eastern_iso(datetime.datetime(2026, 12, 11, 20, 0, 0, tzinfo=datetime.timezone.utc))
    assert ts == "2026-12-11T15:00:00-05:00"


def test_summary_text_covers_live_changes_no_changes_dry_run_and_error():
    rows = [["1975", "available", 50.0, 1, "1975 Set", "https://www.ebay.com/itm/1", "t"]]
    diff_changed = ws.diff_rows([], rows)
    msg_changed = ws.summary_text("wearepinstate", rows, ["Ignored"], diff_changed)
    assert "website update needed" in msg_changed and "1975" in msg_changed

    diff_same = ws.diff_rows(rows, rows)
    msg_same = ws.summary_text("wearepinstate", rows, ["Ignored"], diff_same)
    assert "No website changes needed" in msg_same

    msg_dry = ws.summary_text("wearepinstate", rows, ["Ignored Button"], diff_changed, dry_run=True)
    assert "[DRY RUN]" in msg_dry and "Ignored Button" in msg_dry and "1975" in msg_dry

    msg_err = ws.summary_text("wearepinstate", [], [], error="401 Unauthorized")
    assert "tab unchanged" in msg_err and "401 Unauthorized" in msg_err


# --- sheet read/write ---------------------------------------------------------------

def _fake_gc(existing_values=None):
    ss = MagicMock(title="Inventory")
    ws_obj = None
    if existing_values is not None:
        ws_obj = MagicMock(title=ws.TAB, row_count=50, col_count=len(ws.HEADER))
        ws_obj.get_all_values.return_value = existing_values
        ss.worksheets.return_value = [MagicMock(title="Sheet1"), ws_obj]
    else:
        ss.worksheets.return_value = [MagicMock(title="Sheet1")]
        ws_obj = MagicMock(title=ws.TAB, row_count=100, col_count=len(ws.HEADER))
        ss.add_worksheet.return_value = ws_obj
    gc = MagicMock()
    gc.open_by_key.return_value = ss
    return gc, ss, ws_obj


def test_write_tab_creates_missing_tab_and_writes_raw():
    gc, ss, tab = _fake_gc(existing_values=None)
    rows = [["1975", "available", 50.0, 1, "1975 Set", "https://www.ebay.com/itm/1", "t"]]
    title = ws.write_tab(gc, "https://docs.google.com/spreadsheets/d/INV123/edit", rows)
    assert title == ws.TAB
    gc.open_by_key.assert_called_once_with("INV123")
    ss.add_worksheet.assert_called_once()
    tab.clear.assert_called_once()
    tab.update.assert_called_once_with(
        values=[ws.HEADER] + rows, range_name="A1", value_input_option="RAW",
    )


def test_write_tab_refuses_empty_rows_and_leaves_tab_untouched():
    gc, ss, tab = _fake_gc(existing_values=[ws.HEADER, ["1975", "available", 50.0, 1, "t", "u", "ts"]])
    try:
        ws.write_tab(gc, "INV123", [])
    except ws.NoSeasonSetsError:
        pass
    else:
        raise AssertionError("expected NoSeasonSetsError")
    tab.clear.assert_not_called()
    tab.update.assert_not_called()
    ss.add_worksheet.assert_not_called()


def test_read_tab_returns_empty_when_missing_and_relays_when_present():
    gc_missing, _, _ = _fake_gc(existing_values=None)
    assert ws.read_tab(gc_missing, "INV123") == []

    # Reversed columns verify header-based mapping (also supports 7-col legacy sheet)
    existing = [
        ["Status", "Season", "Lowest price", "Listings", "Example title", "eBay URL", "Last checked"],
        ["available", 1975, 49.5, 2, "1975 Set", "https://www.ebay.com/itm/1", "ts"],
    ]
    gc_present, _, _ = _fake_gc(existing_values=existing)
    rows = ws.read_tab(gc_present, "INV123")
    assert rows == [[1975, "available", 49.5, 2, "1975 Set", "https://www.ebay.com/itm/1", "ts", ""]]


def test_write_tab_retries_on_429():
    gc, ss, tab = _fake_gc(existing_values=[ws.HEADER])
    calls = {"n": 0}

    def flaky_update(**kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("[429] Quota exceeded")

    tab.update.side_effect = flaky_update
    rows = [["1975", "available", 50.0, 1, "1975 Set", "https://www.ebay.com/itm/1", "t"]]
    with patch.object(ws.time, "sleep"):
        ws.write_tab(gc, "INV123", rows)
    assert calls["n"] == 2


# --- ebay_client.find_seller_all_listings -------------------------------------------

def _resp(items, total=None):
    r = MagicMock()
    payload = {"itemSummaries": items}
    if total is not None:
        payload["total"] = total
    r.json.return_value = payload
    return r


def test_find_seller_all_listings_pages_dedupes_and_skips_keyword_exclusions():
    full_page = [_item(number=str(267000000000 + i)) for i in range(2)]
    pages = {
        ("penn state", "0"): _resp(full_page, total=3),
        ("penn state", "2"): _resp([_item(number="267999999999", title="1975 Penn State Shirt Season Set")], total=3),
        ("psu", "0"): _resp([_item(number="267000000000")], total=1),  # duplicate
    }
    calls = []

    def fake_get(url, params, headers):
        calls.append(params)
        return pages.get((params["q"], params["offset"]), _resp([], total=0))

    with patch.object(ebay_client, "_get_app_token", return_value="tok"), \
         patch.object(ebay_client, "_get_with_retry", side_effect=fake_get):
        items = ebay_client.find_seller_all_listings(
            "id", "secret", "wearepinstate",
            queries=("penn state", "psu"), page_size=2, max_pages=5,
        )

    assert len(items) == 3
    assert any("Shirt" in i["title"] for i in items)   # no EXCLUDED_KEYWORDS drop
    assert all(p["filter"] == "sellers:{wearepinstate}" for p in calls)
    assert [(p["q"], p["offset"]) for p in calls] == [
        ("penn state", "0"), ("penn state", "2"), ("psu", "0"),
    ]


def test_find_seller_all_listings_raises_on_api_error():
    with patch.object(ebay_client, "_get_app_token", return_value="tok"), \
         patch.object(ebay_client, "_get_with_retry", side_effect=RuntimeError("503")):
        try:
            ebay_client.find_seller_all_listings("id", "secret", "wearepinstate")
        except RuntimeError:
            return
    raise AssertionError("expected find_seller_all_listings to raise")


# --- main.py wiring -----------------------------------------------------------------

def test_sync_sets_route_checks_auth_first_and_skips_clip():
    body = _fn("sync_sets")
    assert body.index("_run_scan_authorized(request)") < body.index("request.args")
    assert "_ensure_clip_loaded" not in body
    assert "_sync_website_sets(" in body


def test_internal_sets_route_checks_internal_auth_first():
    body = _fn("internal_sets")
    assert body.index("_internal_request_ok(request)") < body.index("request.args")
    assert "_sync_website_sets(" in body


def test_crawl_command_routes_sets_before_lot_count():
    body = _fn("_crawl_dispatch")  # the one dispatcher for Slack and the app
    assert body.index("website_sets.parse_command(raw)") < body.index("n = int(raw)")
    assert "_start_website_sets_sync(" in body


def test_daily_run_scan_hooks_website_sets_sync_on_plain_live_runs():
    body = _fn("run_scan")
    assert "_sync_website_sets(" in body
    assert "if plain_run and not dry:" in body


def test_sync_helper_uses_dedicated_sheet_id_and_dedicated_ebay_helper():
    body = _fn("_sync_website_sets")
    assert "find_seller_all_listings(" in body
    assert "find_seller_listings(" not in body
    assert "WEBSITE_SETS_SHEET_ID" in body
    assert "SPREADSHEET_ID" not in body
    assert "website_sets.sync_photos_to_gcs(" in body
    assert "website_sets.merge_with_manual(" in body
    assert "website_sets.write_tab(" in body
    assert "NoSeasonSetsError" in body
    assert config.WEBSITE_SETS_SELLER == "wearepinstate"


# --- photos & GCS cache -------------------------------------------------------------

def test_photo_url_helpers_and_season_validation():
    assert ws.high_res_photo_url("https://i.ebayimg.com/images/g/XYZ/s-l225.jpg") == (
        "https://i.ebayimg.com/images/g/XYZ/s-l1600.jpg"
    )
    assert ws.photo_id_from_url("https://i.ebayimg.com/images/g/XYZ-1/s-l1600.jpg") == "XYZ-1"
    assert ws.is_allowed_photo_url("https://i.ebayimg.com/images/g/XYZ/s-l1600.jpg") is True
    assert ws.is_allowed_photo_url("http://i.ebayimg.com/images/g/XYZ/s-l1600.jpg") is False
    assert ws.is_allowed_photo_url("https://evil.example.com/a.jpg") is False
    assert ws.is_valid_season("1975") is True
    assert ws.is_valid_season("2026") is True
    for bad in ("", "75", "../etc", "1975/../../x", "abcd", "1800"):
        assert ws.is_valid_season(bad) is False, repr(bad)
    assert ws.photo_blob_name("1975") == "ebay_scout/website_sets/1975.jpg"
    assert ws.hosted_photo_url("https://svc.run.app/", "1975") == (
        "https://svc.run.app/website-sets/photo/1975.jpg"
    )


def test_sync_photos_to_gcs_uploads_new_skips_unchanged_and_handles_failure():
    class _Blob:
        def __init__(self, exists=False, metadata=None):
            self._exists = exists
            self.metadata = metadata
            self.uploaded = None
            self.content_type = None

        def exists(self):
            return self._exists

        def reload(self):
            pass

        def upload_from_string(self, data, content_type=None):
            self.uploaded = data
            self.content_type = content_type
            self._exists = True

    blobs = {
        "ebay_scout/website_sets/1975.jpg": _Blob(exists=False),
        "ebay_scout/website_sets/1976.jpg": _Blob(
            exists=True, metadata={"photo_id": "SAME76", "source_url": "u"}
        ),
        "ebay_scout/website_sets/1977.jpg": _Blob(exists=False),
    }
    bucket = MagicMock()
    bucket.blob.side_effect = lambda name: blobs[name]
    client = MagicMock()
    client.bucket.return_value = bucket

    downloads = []

    def fake_download(url, fallback=""):
        downloads.append((url, fallback))
        if "FAIL77" in url:
            raise RuntimeError("404")
        return b"\xff\xd8\xffJPEG", "image/jpeg"

    rows = [
        ["1975", "available", 50.0, 1, "1975 Set", "https://www.ebay.com/itm/1", "t",
         "https://i.ebayimg.com/images/g/NEW75/s-l1600.jpg"],
        ["1976", "available", 45.0, 1, "1976 Set", "https://www.ebay.com/itm/2", "t",
         "https://i.ebayimg.com/images/g/SAME76/s-l1600.jpg"],
        ["1977", "partial", 20.0, 1, "1977 Partial", "https://www.ebay.com/itm/3", "t",
         "https://i.ebayimg.com/images/g/FAIL77/s-l1600.jpg"],
    ]

    updated, failed = ws.sync_photos_to_gcs(
        "test-bucket", rows, "https://svc.run.app",
        storage_client=client,
        raw_photo_by_season={"1975": "https://i.ebayimg.com/images/g/NEW75/s-l225.jpg"},
        download_fn=fake_download,
    )

    assert updated == ["1975"]
    assert failed == ["1977"]
    # 1975 uploaded & rewritten to hosted URL
    assert blobs["ebay_scout/website_sets/1975.jpg"].uploaded == b"\xff\xd8\xffJPEG"
    assert blobs["ebay_scout/website_sets/1975.jpg"].metadata["photo_id"] == "NEW75"
    assert rows[0][ws.COL_PHOTO_URL] == "https://svc.run.app/website-sets/photo/1975.jpg"
    # 1976 skipped download (already cached with SAME76) and still points at hosted URL
    assert rows[1][ws.COL_PHOTO_URL] == "https://svc.run.app/website-sets/photo/1976.jpg"
    assert all("SAME76" not in u for u, _ in downloads)
    # 1977 failed gracefully and kept its fallback eBay URL
    assert rows[2][ws.COL_PHOTO_URL] == "https://i.ebayimg.com/images/g/FAIL77/s-l1600.jpg"


def test_load_photo_from_gcs_rejects_bad_season_and_returns_bytes():
    assert ws.load_photo_from_gcs("b", "../secret", storage_client=MagicMock()) == (None, None)

    blob = MagicMock()
    blob.exists.return_value = True
    blob.content_type = "image/jpeg"
    blob.download_as_bytes.return_value = b"IMG"
    client = MagicMock()
    client.bucket.return_value.blob.return_value = blob

    data, ctype = ws.load_photo_from_gcs("b", "1975", storage_client=client)
    assert data == b"IMG" and ctype == "image/jpeg"
    client.bucket.return_value.blob.assert_called_once_with("ebay_scout/website_sets/1975.jpg")
