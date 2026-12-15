"""The dealer app starts /crawl commands through /internal/app_crawl
(2026-12-15): the same reader as the Slack command, so a command means the
same thing from either.  main.py needs the full stack to import, so this
reads its source."""
import ast
import os

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = open(os.path.join(ROOT, "ebayscout", "main.py"), encoding="utf-8").read()


def _fn(name):
    node = next(n for n in ast.walk(ast.parse(SRC))
                if isinstance(n, ast.FunctionDef) and n.name == name)
    return ast.get_source_segment(SRC, node)


def test_slack_and_the_app_read_crawl_the_same_way():
    assert "_crawl_dispatch(" in _fn("handle_crawl_command")
    body = _fn("internal_app_crawl")
    assert "_crawl_dispatch(raw, _ack)" in body
    assert '"/internal/app_crawl"' in SRC


def test_the_app_route_needs_the_shared_secret():
    body = _fn("internal_app_crawl")
    assert body.index("_operator_request_ok(request)") < body.index("_crawl_dispatch(")


def test_every_crawl_form_lives_in_the_dispatcher():
    body = _fn("_crawl_dispatch")
    for start in ("_start_purchases_pull", "_start_sold_check", "_start_seller_pull",
                  "_start_title_recovery", "_start_website_sets_sync",
                  "CRAWL_MAX_LOTS_CAP", "/internal/crawl"):
        assert start in body, start
