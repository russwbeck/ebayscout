"""Tests for the once-daily /run-scan housekeeping gate in ebayscout/main.py."""

from __future__ import annotations

import ast
import datetime
import os
import types

MAIN_PY = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "main.py"
)


def _load_gate(before_hour=15, every_run=False):
    src = open(MAIN_PY, encoding="utf-8").read()
    tree = ast.parse(src)
    fn_node = next(
        n for n in ast.walk(tree)
        if isinstance(n, ast.FunctionDef) and n.name == "_should_run_daily_housekeeping"
    )
    ns = {
        "datetime": datetime,
        "config": types.SimpleNamespace(
            DAILY_HOUSEKEEPING_BEFORE_HOUR=before_hour,
            DAILY_HOUSEKEEPING_EVERY_RUN=every_run,
        ),
    }
    exec(compile(ast.Module(body=[fn_node], type_ignores=[]), "<main.py>", "exec"), ns)
    return ns["_should_run_daily_housekeeping"]


def test_morning_est_and_edt_runs_housekeeping():
    gate = _load_gate(before_hour=15, every_run=False)
    # 09:00 EST (Jan 1 = 14:00 UTC)
    ok, why = gate(datetime.datetime(2027, 1, 1, 14, 0, tzinfo=datetime.timezone.utc))
    assert ok is True
    assert "morning" in why

    # 09:00 EDT (July 1 = 13:00 UTC)
    ok_dst, _ = gate(datetime.datetime(2027, 7, 1, 13, 0, tzinfo=datetime.timezone.utc))
    assert ok_dst is True


def test_evening_est_and_edt_skips_housekeeping():
    gate = _load_gate(before_hour=15, every_run=False)
    # 19:00 EST (Dec 31 = 00:00 UTC Jan 1)
    ok, why = gate(datetime.datetime(2027, 1, 1, 0, 0, tzinfo=datetime.timezone.utc))
    assert ok is False
    assert "evening" in why

    # 19:00 EDT (July 1 = 23:00 UTC)
    ok_dst, _ = gate(datetime.datetime(2027, 7, 1, 23, 0, tzinfo=datetime.timezone.utc))
    assert ok_dst is False


def test_every_run_override_allows_evening():
    gate = _load_gate(before_hour=15, every_run=True)
    ok, why = gate(datetime.datetime(2027, 1, 1, 0, 0, tzinfo=datetime.timezone.utc))
    assert ok is True
    assert "EVERY_RUN" in why


def test_run_scan_gates_sold_check_website_sets_and_purchases():
    src = open(MAIN_PY, encoding="utf-8").read()
    tree = ast.parse(src)
    run_scan_node = next(
        n for n in ast.walk(tree)
        if isinstance(n, ast.FunctionDef) and n.name == "run_scan"
    )
    seg = ast.get_source_segment(src, run_scan_node) or ""
    assert "_should_run_daily_housekeeping()" in seg
    assert "_check_sold_items(scheduled=True)" in seg
    assert "_sync_website_sets(" in seg
