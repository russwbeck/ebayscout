"""
ebayscout/website_sets.py

Keep a dedicated Google Sheet's ``Website Sets`` tab in step with active eBay
season-set listings from ``wearepinstate``.

eBay is the master list; the website's season-set status follows it.  A run:
1. Fetches every active listing from the seller via Browse API (client
   credentials flow — public listing data only, no user token).
2. Classifies each title into ``available`` (complete season set), ``partial``
   (partial / incomplete set), or skipped.
3. Groups listings by four-digit season (complete wins over partial, lowest
   price in the group, listing count, representative title + URL, timestamp).
4. Preserves any hand-added off-eBay / manual rows already in the tab (rows
   with a blank ``eBay URL`` not currently listed on eBay, or ``Last checked``
   set to ``manual``) while dropping eBay-sourced rows that sold out.
5. Diffs the merged table against what is currently in the ``Website Sets`` tab
   so Slack can flag whenever the website needs an update (a set sold out,
   flipped between available and partial, changed price/URL, or was newly listed).
6. Replaces the ``Website Sets`` tab of the dedicated ``WEBSITE_SETS_SHEET_ID``
   workbook using ``RAW`` input so the four-digit Season stays text.

Safety invariants:
- Uses its own dedicated ``WEBSITE_SETS_SHEET_ID`` workbook — never reads or
  writes the Inventory workbook (``SPREADSHEET_ID``).
- If eBay returns zero season sets, raises ``NoSeasonSetsError`` and leaves the
  tab untouched.
- Any eBay API error propagates before the tab is touched.

Pure apart from ``read_tab`` and ``write_tab``, which take a gspread client
from the caller.
"""

from __future__ import annotations

import datetime
import math
import re
import time
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from . import price_log
from . import sheet_retry

DEFAULT_SELLER = "wearepinstate"
TAB = "Website Sets"

STATUS_AVAILABLE = "available"
STATUS_PARTIAL = "partial"

HEADER = [
    "Season",
    "Status",
    "Lowest price",
    "Listings",
    "Example title",
    "eBay URL",
    "Last checked",
    "Photo URL",
]

COL_SEASON = 0
COL_STATUS = 1
COL_LOWEST_PRICE = 2
COL_LISTINGS = 3
COL_EXAMPLE_TITLE = 4
COL_EBAY_URL = 5
COL_LAST_CHECKED = 6
COL_PHOTO_URL = 7

PHOTO_GCS_PREFIX = "ebay_scout/website_sets/"
MAX_PHOTO_BYTES = 15 * 1024 * 1024   # 15 MB safety cap per downloaded listing photo
_ALLOWED_PHOTO_HOSTS = ("ebayimg.com", "ebaystatic.com")
_SEASON_RE = re.compile(r"^(?:19|20)\d{2}$")
_EBAY_IMG_SIZE_RE = re.compile(r"/s-l\d+\.(?:jpe?g|png|webp)$", re.IGNORECASE)
_EBAY_PHOTO_ID_RE = re.compile(r"/images/g/([^/?#]+)/")

# Browse item_summary/search requires a query or category_ids alongside the
# sellers:{...} filter.  Running these terms restricted to the seller and
# deduplicating by itemId covers every button/pin/season-set title wording.
QUERIES = (
    "penn state",
    "psu",
    "nittany",
    "season set",
    "buttons",
    "pins",
)
PAGE_SIZE = 200   # Browse API page maximum
MAX_PAGES = 10    # per query: up to 2,000 listings

EASTERN_TZ = ZoneInfo("America/New_York")

# Leading four-digit season year (1900-2099), rejecting multi-year ranges like
# "1975-1976" or "1975/76" so multi-season lots aren't misfiled under one year.
_LEADING_YEAR_RE = re.compile(
    r"^\s*((?:19|20)\d{2})\b(?!\s*[-–—/]\s*(?:19|20)?\d{2}\b)"
)
_SEASON_SET_RE = re.compile(r"\bseason\s+set\b", re.IGNORECASE)
_PARTIAL_WORD_RE = re.compile(r"\b(?:partial|incomplete)\b", re.IGNORECASE)
_PARTIAL_COUNT_RE = re.compile(
    r"\b(?:pins?|buttons?)\s*[-–—:]\s*\d+\s*total\b", re.IGNORECASE
)


class NoSeasonSetsError(RuntimeError):
    """Raised when eBay returned no listings matching season-set title rules."""


def now_eastern_iso(now: datetime.datetime | None = None) -> str:
    """Current timestamp formatted as US Eastern ISO-8601 (to the second)."""
    dt = now or datetime.datetime.now(datetime.timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.astimezone(EASTERN_TZ).isoformat(timespec="seconds")


def parse_command(text: str | None) -> tuple[bool, bool, str | None]:
    """Read the text after ``/crawl``.

    Returns ``(is_sets, dry_run, error)``:
      - ``/crawl sets``         -> ``(True, False, None)``
      - ``/crawl sets dry``     -> ``(True, True, None)``
      - ``/crawl sets dry-run`` -> ``(True, True, None)``
      - ``/crawl sets bogus``   -> ``(True, False, "Usage: ...")``
      - anything else           -> ``(False, False, None)``
    """
    m = re.match(r"(?i)^\s*sets\b\s*(.*?)\s*$", text or "")
    if not m:
        return False, False, None
    arg = m.group(1).strip().lower()
    if not arg:
        return True, False, None
    if arg in ("dry", "dry-run", "dry_run", "dryrun"):
        return True, True, None
    return True, False, "Usage: `/crawl sets` or `/crawl sets dry`."


def search_params(seller: str, query: str, offset: int,
                  page_size: int = PAGE_SIZE) -> dict[str, str]:
    """Browse item_summary/search params for one page of one seller's listings."""
    return {
        "q": query,
        "filter": f"sellers:{{{seller}}}",
        "limit": str(page_size),
        "offset": str(offset),
    }


def parse_title(title: str | None) -> tuple[str, str] | None:
    """Classify one eBay listing title into ``(season, status)`` or ``None``.

    Rules:
    - Must start with a four-digit year (e.g. ``1975``).
    - Contains ``partial`` or ``incomplete``, or matches ``Pins - 11 Total`` /
      ``Buttons - 11 Total`` -> ``(season, "partial")``.
    - Contains ``Season Set`` -> ``(season, "available")``.
    - Anything else -> ``None`` (skipped).

    Partial rules are checked before ``Season Set`` so titles like
    ``1975 Penn State Partial Season Set`` or ``1975 Season Set Incomplete``
    always classify as ``partial``.
    """
    text = str(title or "").strip()
    if not text:
        return None
    m = _LEADING_YEAR_RE.match(text)
    if not m:
        return None
    season = m.group(1)
    if _PARTIAL_WORD_RE.search(text) or _PARTIAL_COUNT_RE.search(text):
        return season, STATUS_PARTIAL
    if _SEASON_SET_RE.search(text):
        return season, STATUS_AVAILABLE
    return None


def _parse_price(raw) -> float | None:
    """Convert a Browse price value or sheet cell to a finite float, or None."""
    if raw is None or raw == "":
        return None
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        v = float(raw)
        return round(v, 2) if math.isfinite(v) else None
    try:
        v = float(str(raw).replace("$", "").replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    return round(v, 2) if math.isfinite(v) else None


def _listing_url(item: dict) -> str:
    url = str(item.get("itemWebUrl") or "").strip()
    if url:
        return url
    num = price_log.ebay_item_number(item.get("itemId"))
    return f"https://www.ebay.com/itm/{num}" if num else ""


def is_valid_season(season: str | None) -> bool:
    """True only for a strict four-digit season year (1900-2099)."""
    return bool(_SEASON_RE.fullmatch(str(season or "").strip()))


def photo_blob_name(season: str) -> str:
    """GCS object path for one season's cached primary photo."""
    if not is_valid_season(season):
        raise ValueError(f"invalid season: {season!r}")
    return f"{PHOTO_GCS_PREFIX}{season}.jpg"


def hosted_photo_url(service_base_url: str, season: str) -> str:
    """Public URL on this Cloud Run service serving one season's cached .jpg."""
    if not is_valid_season(season):
        raise ValueError(f"invalid season: {season!r}")
    return f"{service_base_url.rstrip('/')}/website-sets/photo/{season}.jpg"


def high_res_photo_url(url: str | None) -> str:
    """Upgrade an eBay CDN thumbnail URL (e.g. ``s-l225.jpg``) to ``s-l1600.jpg``."""
    u = str(url or "").strip()
    if not u:
        return ""
    if is_allowed_photo_url(u):
        return _EBAY_IMG_SIZE_RE.sub("/s-l1600.jpg", u)
    return u


def photo_id_from_url(url: str | None) -> str:
    """Extract eBay's stable image ID from ``.../images/g/<id>/...``, or ``""``."""
    m = _EBAY_PHOTO_ID_RE.search(str(url or ""))
    return m.group(1) if m else ""


def is_allowed_photo_url(url: str | None) -> bool:
    """True only for ``https://`` URLs hosted on eBay's image CDNs."""
    u = str(url or "").strip()
    if not u:
        return False
    parsed = urlparse(u)
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        return False
    host = parsed.hostname.lower()
    return any(host == h or host.endswith("." + h) for h in _ALLOWED_PHOTO_HOSTS)


def extract_primary_photo(item: dict) -> tuple[str, str]:
    """Return ``(high_res_url, raw_url)`` for one Browse item summary."""
    raw = str((item.get("image") or {}).get("imageUrl") or "").strip()
    if not raw:
        thumbs = item.get("thumbnailImages") or []
        if thumbs:
            raw = str((thumbs[0] or {}).get("imageUrl") or "").strip()
    if not raw:
        return "", ""
    return high_res_photo_url(raw), raw


def build_rows(items: list[dict], checked_at: str) -> tuple[list[list], list[str]]:
    """Group Browse item summaries into sorted ``Website Sets`` rows + skipped titles.

    Returns ``(rows, skipped_titles)`` where each row is in ``HEADER`` order:
      ``[Season, Status, Lowest price, Listings, Example title, eBay URL, Last checked, Photo URL]``

    Grouping rules:
    - One row per four-digit season, sorted ascending.
    - ``available`` (complete) wins over ``partial``.
    - ``Lowest price`` is the lowest finite price in the season group (or ``""``).
    - ``Listings`` is the count of matching eBay listings for that season.
    - ``Example title``, ``eBay URL``, and ``Photo URL`` come from the first
      listing matching the season's winning status (so an ``available`` season
      always links to and pictures a complete set).
    """
    groups: dict[str, list[dict]] = {}
    skipped: list[str] = []

    for item in items:
        title = str(item.get("title") or "").strip()
        parsed = parse_title(title)
        if parsed is None:
            if title:
                skipped.append(title)
            continue
        season, status = parsed
        price = _parse_price((item.get("price") or {}).get("value"))
        hi_photo, raw_photo = extract_primary_photo(item)
        groups.setdefault(season, []).append({
            "status": status,
            "price": price,
            "title": title,
            "url": _listing_url(item),
            "photo_url": hi_photo,
            "raw_photo_url": raw_photo,
        })

    rows: list[list] = []
    for season in sorted(groups):
        group = groups[season]
        has_complete = any(g["status"] == STATUS_AVAILABLE for g in group)
        status = STATUS_AVAILABLE if has_complete else STATUS_PARTIAL
        rep = next((g for g in group if g["status"] == status), group[0])
        prices = [g["price"] for g in group if g["price"] is not None]
        lowest = min(prices) if prices else ""
        rows.append([
            str(season),
            status,
            lowest,
            len(group),
            rep["title"],
            rep["url"],
            checked_at,
            rep["photo_url"],
        ])

    return rows, skipped


def raw_photo_by_season(items: list[dict]) -> dict[str, str]:
    """Map each matched season to the raw (un-upgraded) Browse photo URL of its
    representative listing, used as a fallback if ``s-l1600.jpg`` fails."""
    groups: dict[str, list[tuple[str, str]]] = {}
    for item in items:
        parsed = parse_title(item.get("title"))
        if parsed is None:
            continue
        season, status = parsed
        _, raw_url = extract_primary_photo(item)
        groups.setdefault(season, []).append((status, raw_url))
    out: dict[str, str] = {}
    for season, entries in groups.items():
        has_complete = any(st == STATUS_AVAILABLE for st, _ in entries)
        target = STATUS_AVAILABLE if has_complete else STATUS_PARTIAL
        rep_url = next((u for st, u in entries if st == target), entries[0][1])
        if rep_url:
            out[season] = rep_url
    return out


def download_photo(url: str, fallback_url: str = "", timeout: int = 20) -> tuple[bytes, str]:
    """Download one eBay listing photo (capped at ``MAX_PHOTO_BYTES``).

    Tries ``url`` (typically upgraded ``s-l1600.jpg``) and falls back to
    ``fallback_url`` if the upgraded size fails.  Refuses non-eBay / non-HTTPS
    URLs and oversized or non-image responses.
    """
    import requests

    candidates = [u for u in (url, fallback_url) if u]
    if not candidates:
        raise ValueError("no photo URL provided")
    # Deduplicate while preserving order
    seen: set[str] = set()
    unique = [u for u in candidates if not (u in seen or seen.add(u))]

    last_exc: Exception | None = None
    for candidate in unique:
        if not is_allowed_photo_url(candidate):
            last_exc = ValueError(f"disallowed photo URL host: {candidate}")
            continue
        try:
            with requests.get(candidate, stream=True, timeout=timeout) as resp:
                resp.raise_for_status()
                ctype = (resp.headers.get("Content-Type") or "image/jpeg").split(";", 1)[0].strip().lower()
                if not ctype.startswith("image/"):
                    raise ValueError(f"unexpected Content-Type {ctype!r} for {candidate}")
                chunks: list[bytes] = []
                total = 0
                for chunk in resp.iter_content(chunk_size=65536):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > MAX_PHOTO_BYTES:
                        raise ValueError(f"photo exceeds {MAX_PHOTO_BYTES} bytes: {candidate}")
                    chunks.append(chunk)
                data = b"".join(chunks)
                if not data:
                    raise ValueError(f"empty photo body from {candidate}")
                return data, ctype
        except Exception as exc:
            last_exc = exc
            continue
    raise RuntimeError(f"photo download failed: {last_exc}") from last_exc


def sync_photos_to_gcs(
    bucket_name: str,
    rows: list[list],
    service_base_url: str,
    *,
    storage_client=None,
    raw_photo_by_season: dict[str, str] | None = None,
    download_fn=None,
) -> tuple[list[str], list[str]]:
    """Ensure each season in ``rows`` has its primary `.jpg` cached in GCS and
    point ``row[COL_PHOTO_URL]`` at ``/website-sets/photo/<season>.jpg``.

    Skips re-downloading when the existing GCS blob already carries the same
    eBay ``photo_id`` (or ``source_url``) in its metadata.  A single photo
    download failure logs a warning and leaves that row's eBay URL intact
    rather than aborting the whole sync.

    Returns ``(updated_seasons, failed_seasons)``.
    """
    if storage_client is None:
        from google.cloud import storage
        storage_client = storage.Client()
    downloader = download_fn or download_photo
    raw_map = raw_photo_by_season or {}
    bucket = storage_client.bucket(bucket_name)

    updated: list[str] = []
    failed: list[str] = []

    for row in rows:
        season = str(row[COL_SEASON]).strip() if len(row) > COL_SEASON else ""
        src_url = str(row[COL_PHOTO_URL]).strip() if len(row) > COL_PHOTO_URL else ""
        if not is_valid_season(season) or not src_url:
            continue

        target_url = hosted_photo_url(service_base_url, season)
        if src_url == target_url:
            continue

        blob = bucket.blob(photo_blob_name(season))
        pid = photo_id_from_url(src_url)

        # Check if GCS already has this exact photo so unchanged seasons cost 0 downloads
        already_current = False
        try:
            if blob.exists():
                blob.reload()
                meta = blob.metadata or {}
                if (pid and meta.get("photo_id") == pid) or (meta.get("source_url") == src_url):
                    already_current = True
        except Exception as exc:
            print(f"!!! WEBSITE SETS PHOTO: metadata check failed for {season}: {exc}",
                  flush=True)

        if already_current:
            row[COL_PHOTO_URL] = target_url
            continue

        try:
            data, ctype = downloader(src_url, raw_map.get(season, ""))
            blob.metadata = {
                "season": season,
                "photo_id": pid,
                "source_url": src_url,
            }
            blob.upload_from_string(data, content_type=ctype)
            row[COL_PHOTO_URL] = target_url
            updated.append(season)
        except Exception as exc:
            print(f"!!! WEBSITE SETS PHOTO: failed for {season} ({src_url}): {exc}",
                  flush=True)
            failed.append(season)

    return updated, failed


def load_photo_from_gcs(
    bucket_name: str,
    season: str,
    *,
    storage_client=None,
) -> tuple[bytes | None, str | None]:
    """Load a cached season-set photo from GCS, or ``(None, None)`` if absent."""
    if not is_valid_season(season):
        return None, None
    if storage_client is None:
        from google.cloud import storage
        storage_client = storage.Client()
    blob = storage_client.bucket(bucket_name).blob(photo_blob_name(season))
    if not blob.exists():
        return None, None
    blob.reload()
    return blob.download_as_bytes(), (blob.content_type or "image/jpeg")


def is_manual_row(row: list) -> bool:
    """True if an existing sheet row was added/pinned manually rather than synced from eBay.

    Two ways an operator marks a manual row without adding extra columns:
    - ``Last checked`` is ``manual`` (case-insensitive): explicit override, kept
      even if eBay also has a listing for that season.
    - ``eBay URL`` is blank: an off-eBay set (e.g. 1972/1973 partials), kept
      whenever eBay has no active listing for that season.
    """
    if not row:
        return False
    season = str(row[COL_SEASON]).strip() if len(row) > COL_SEASON else ""
    if not season or season.lower() == "season":
        return False
    checked = str(row[COL_LAST_CHECKED]).strip().lower() if len(row) > COL_LAST_CHECKED else ""
    url = str(row[COL_EBAY_URL]).strip() if len(row) > COL_EBAY_URL else ""
    return checked == "manual" or url == ""


def _is_pinned_manual(row: list) -> bool:
    checked = str(row[COL_LAST_CHECKED]).strip().lower() if len(row) > COL_LAST_CHECKED else ""
    return checked == "manual"


def _pad_row(row: list) -> list:
    out = list(row[:len(HEADER)])
    while len(out) < len(HEADER):
        out.append("")
    out[COL_SEASON] = str(out[COL_SEASON]).strip()
    return out


def merge_with_manual(existing_rows: list[list], ebay_rows: list[list]) -> list[list]:
    """Combine freshly fetched ``ebay_rows`` with manual rows from ``existing_rows``.

    - Every eBay-sourced row (non-empty ``eBay URL``, ``Last checked != "manual"``)
      that disappeared from eBay is dropped (so sold-out sets are removed and
      flagged by ``diff_rows``).
    - A manual row with ``Last checked == "manual"`` is always kept as-is.
    - An off-eBay row (blank ``eBay URL``) is kept when eBay has no listing for
      that season; if eBay later lists that season, the live eBay row takes over.
    - Returns rows sorted ascending by four-digit ``Season``.
    """
    by_season: dict[str, list] = {}
    for r in ebay_rows:
        padded = _pad_row(r)
        if padded[COL_SEASON]:
            by_season[padded[COL_SEASON]] = padded

    for r in existing_rows:
        if not is_manual_row(r):
            continue
        padded = _pad_row(r)
        season = padded[COL_SEASON]
        if not season:
            continue
        if _is_pinned_manual(padded) or season not in by_season:
            by_season[season] = padded

    return [by_season[s] for s in sorted(by_season)]


def _row_map(rows: list[list]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for r in rows:
        if not r:
            continue
        season = str(r[COL_SEASON]).strip() if len(r) > COL_SEASON else ""
        if not season or season.lower() == "season":
            continue
        out[season] = {
            "season": season,
            "status": str(r[COL_STATUS]).strip().lower() if len(r) > COL_STATUS else "",
            "lowest_price": _parse_price(r[COL_LOWEST_PRICE]) if len(r) > COL_LOWEST_PRICE else None,
            "listings": r[COL_LISTINGS] if len(r) > COL_LISTINGS else "",
            "title": str(r[COL_EXAMPLE_TITLE]).strip() if len(r) > COL_EXAMPLE_TITLE else "",
            "url": str(r[COL_EBAY_URL]).strip() if len(r) > COL_EBAY_URL else "",
        }
    return out


def _price_changed(old_p: float | None, new_p: float | None) -> bool:
    if old_p is None and new_p is None:
        return False
    if old_p is None or new_p is None:
        return True
    return abs(old_p - new_p) >= 0.005


def diff_rows(existing_rows: list[list], new_rows: list[list]) -> dict:
    """Compare existing ``Website Sets`` rows against newly fetched rows.

    Returns a dict describing every change that affects the website:
      - ``added``:          seasons newly appearing
      - ``removed``:        seasons that disappeared (sold out / ended)
      - ``status_changed``: seasons whose status flipped (available <-> partial)
      - ``price_changed``:  same status, lowest price changed
      - ``url_changed``:    same status & price, representative listing URL changed
      - ``website_needs_update``: True if any of the above lists is non-empty
      - ``initial_sync``:   True if the tab had no prior rows
    """
    old_map = _row_map(existing_rows)
    new_map = _row_map(new_rows)

    added: list[dict] = []
    removed: list[dict] = []
    status_changed: list[dict] = []
    price_changed: list[dict] = []
    url_changed: list[dict] = []

    for season in sorted(set(old_map) | set(new_map)):
        old = old_map.get(season)
        new = new_map.get(season)
        if old is None and new is not None:
            added.append({
                "season": season,
                "status": new["status"],
                "lowest_price": new["lowest_price"],
                "url": new["url"],
            })
        elif new is None and old is not None:
            removed.append({
                "season": season,
                "status": old["status"],
                "lowest_price": old["lowest_price"],
                "url": old["url"],
            })
        elif old is not None and new is not None:
            if old["status"] != new["status"]:
                status_changed.append({
                    "season": season,
                    "old_status": old["status"],
                    "new_status": new["status"],
                    "lowest_price": new["lowest_price"],
                    "url": new["url"],
                })
            elif _price_changed(old["lowest_price"], new["lowest_price"]):
                price_changed.append({
                    "season": season,
                    "status": new["status"],
                    "old_price": old["lowest_price"],
                    "new_price": new["lowest_price"],
                    "url": new["url"],
                })
            elif old["url"] != new["url"]:
                url_changed.append({
                    "season": season,
                    "status": new["status"],
                    "old_url": old["url"],
                    "new_url": new["url"],
                })

    needs_update = bool(added or removed or status_changed or price_changed or url_changed)
    return {
        "added": added,
        "removed": removed,
        "status_changed": status_changed,
        "price_changed": price_changed,
        "url_changed": url_changed,
        "website_needs_update": needs_update,
        "initial_sync": len(old_map) == 0,
    }


def _relaid(row: list, header: list) -> list:
    """Re-order a sheet row read under ``header`` into ``HEADER`` column order."""
    by_col = {str(h).strip().lower(): v for h, v in zip(header, row)}
    return [by_col.get(col.lower(), "") for col in HEADER]


def _with_retry(fn):
    """Run one Sheets write call, retrying 429 quota responses via sheet_retry."""
    for delay in sheet_retry.retry_delays():
        try:
            return fn()
        except Exception as exc:
            if delay is None or not sheet_retry.is_rate_limited(exc):
                raise
            time.sleep(delay)


def read_tab(gspread_client, spreadsheet_id: str) -> list[list]:
    """Read existing rows from the ``Website Sets`` tab in ``HEADER`` order.

    Returns ``[]`` if the tab does not exist yet or is empty.  Never reads any
    other tab of the Inventory workbook.
    """
    ss = gspread_client.open_by_key(price_log._spreadsheet_key(spreadsheet_id))
    ws = {w.title: w for w in ss.worksheets()}.get(TAB)
    if ws is None:
        return []
    values = ws.get_all_values(value_render_option="UNFORMATTED_VALUE")
    if len(values) <= 1:
        return []
    header = values[0]
    return [_relaid(r, header) for r in values[1:] if any(str(c).strip() for c in r)]


def write_tab(gspread_client, spreadsheet_id: str, rows: list[list]) -> str:
    """Replace the ``Website Sets`` tab contents with ``HEADER`` + ``rows``.

    Creates the tab if it does not exist.  Refuses to write an empty list
    (raises ``NoSeasonSetsError``) so a broken query or empty response can
    never wipe the tab.  Writes with ``value_input_option="RAW"`` so the
    four-digit Season stays text and titles are never evaluated as formulas.
    """
    if not rows:
        raise NoSeasonSetsError(
            f"Refusing to overwrite `{TAB}` with 0 season sets; tab left unchanged."
        )
    ss = gspread_client.open_by_key(price_log._spreadsheet_key(spreadsheet_id))
    ws = {w.title: w for w in ss.worksheets()}.get(TAB)
    made = ws is None
    if made:
        ws = _with_retry(lambda: ss.add_worksheet(
            title=TAB, rows=max(100, len(rows) + 10), cols=len(HEADER),
        ))
    elif ws.row_count < len(rows) + 1 or ws.col_count < len(HEADER):
        _with_retry(lambda: ws.resize(
            rows=max(ws.row_count, len(rows) + 1),
            cols=max(ws.col_count, len(HEADER)),
        ))
    _with_retry(lambda: ws.clear())
    _with_retry(lambda: ws.update(
        values=[HEADER] + rows, range_name="A1", value_input_option="RAW",
    ))
    return TAB


def _fmt_price(p) -> str:
    val = _parse_price(p)
    return f"${val:.2f}" if val is not None else "n/a"


def format_changes(diff: dict) -> list[str]:
    """Human-readable bullet lines for every website-relevant change in ``diff``."""
    lines: list[str] = []
    for item in diff.get("removed", []):
        lines.append(
            f"• *{item['season']}*: `{item['status']}` → *sold out / not listed* "
            f"(was {_fmt_price(item['lowest_price'])})"
        )
    for item in diff.get("status_changed", []):
        lines.append(
            f"• *{item['season']}*: `{item['old_status']}` → `{item['new_status']}` "
            f"({_fmt_price(item['lowest_price'])})"
        )
    for item in diff.get("added", []):
        lines.append(
            f"• *{item['season']}*: *newly listed* `{item['status']}` "
            f"({_fmt_price(item['lowest_price'])})"
        )
    for item in diff.get("price_changed", []):
        lines.append(
            f"• *{item['season']}* (`{item['status']}`): "
            f"{_fmt_price(item['old_price'])} → {_fmt_price(item['new_price'])}"
        )
    for item in diff.get("url_changed", []):
        lines.append(
            f"• *{item['season']}* (`{item['status']}`): active listing URL changed"
        )
    return lines


def summary_text(
    seller: str,
    rows: list[list],
    skipped: list[str],
    diff: dict | None = None,
    *,
    dry_run: bool = False,
    error: str | None = None,
    max_chars: int = 3500,
) -> str:
    """Format a Slack message for a Website Sets sync (live, dry run, or error)."""
    if error:
        return (
            f"⚠️ Website Sets sync for *{seller}* failed (tab unchanged): {error}"
        )

    avail = sum(1 for r in rows if r[COL_STATUS] == STATUS_AVAILABLE)
    partial = sum(1 for r in rows if r[COL_STATUS] == STATUS_PARTIAL)
    change_lines = format_changes(diff) if diff else []

    if dry_run:
        lines = [
            f"🧪 *[DRY RUN] Website Sets sync* (`{seller}`) — nothing written to `{TAB}`.",
            f"Found *{len(rows)}* seasons ({avail} available, {partial} partial) "
            f"and *{len(skipped)}* skipped listings.",
        ]
        if change_lines:
            lines.append("*Changes vs current tab:*")
            lines.extend(change_lines)
        else:
            lines.append("No website changes vs current tab.")
        if rows:
            lines.append("*Rows that would be written:*")
            for r in rows:
                lines.append(
                    f"• `{r[COL_SEASON]}` | {r[COL_STATUS]} | {_fmt_price(r[COL_LOWEST_PRICE])} "
                    f"| {r[COL_LISTINGS]} listing{'s' if r[COL_LISTINGS] != 1 else ''} | {r[COL_EXAMPLE_TITLE]}"
                )
        if skipped:
            lines.append(f"*Skipped titles ({len(skipped)}):*")
            for title in skipped[:25]:
                lines.append(f"• {title}")
            if len(skipped) > 25:
                lines.append(f"• … and {len(skipped) - 25} more (see Cloud Run logs)")
    else:
        if diff and diff.get("website_needs_update"):
            header = (
                f"🌐 *Website Sets updated* (`{seller}` → `{TAB}`) — "
                f"*website update needed* ({len(rows)} seasons: {avail} available, {partial} partial)."
            )
            lines = [header] + change_lines
        else:
            lines = [
                f"🌐 Synced *{len(rows)}* seasons ({avail} available, {partial} partial; "
                f"{len(skipped)} skipped) from *{seller}* into `{TAB}`. "
                f"No website changes needed."
            ]

    text = "\n".join(lines)
    if len(text) > max_chars:
        text = text[: max_chars - 32].rstrip() + "\n… (truncated; see Cloud Run logs)"
    return text
