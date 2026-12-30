"""Every route the hub serves has an entry in docs/HUB-API-CONTRACT.md, or is on a named list of debts.

WHY. `test_health_contract.EXPECTED_ROUTES` pins that a route EXISTS. Nothing pinned that it was DOCUMENTED, and the whole
chat family (threads, turns, jobs, attachments) shipped live with no entry at all until two separate reviews noticed.

WHAT COUNTS AS DOCUMENTED. A line in the contract that names the METHOD and the full PATH together, e.g.
``POST /v1/chat/threads/{id}/turns``. Parameter names do not have to agree (`{id}` / `{aid}`: they are placeholders), but
everything else must, and the path must END there: ``/v1/chat/threads`` does not document ``/v1/chat/threads/{id}``, and a
prefix of a longer route does not document the longer route. A route mentioned only in prose, or by a shorthand tail such
as ``/thumb/{at}``, is NOT documented for this test's purposes: that is the point.

THE DEBT LIST. `KNOWN_UNDOCUMENTED` is the routes that were already missing when this test was written. It is honest rather
than empty, and it can only shrink: a route that is in neither the contract nor the list fails, AND a route on the list that
HAS since been documented fails too, so documenting one means deleting its line here, in the same change.

THREAT MODEL: an author who forgets, not one who games it. A heading or a stray mention that happens to contain the string
would satisfy it; a reviewer still has to read the entry.
"""
from __future__ import annotations

import re
from pathlib import Path

from test_health_contract import EXPECTED_ROUTES

CONTRACT = Path(__file__).resolve().parents[2] / "docs" / "HUB-API-CONTRACT.md"

# Found when this test was written. Each is a real, served route with no `METHOD /path` entry. Delete a line when you
# document the route; the second test below makes you.
KNOWN_UNDOCUMENTED: set[tuple[str, str]] = {
    ('GET', '/v1/printers/{id}/job/thumbnail'),
    ('GET', '/v1/printers/{id}/analytics'),
    ('GET', '/v1/printers/{id}/why-slow'),
    ('GET', '/v1/printers/{id}/files/metadata'),
    ('GET', '/v1/printers/{id}/files/thumbnail'),
    ('GET', '/v1/printers/{id}/files/tools'),
    ('GET', '/v1/printers/{id}/jobs'),
    ('POST', '/register-device'),
    ('GET', '/v1/recordings/{job_id}/thumb/{at}'),
    ('GET', '/v1/ledger/attempts/{id}/bed-mesh'),
    ('GET', '/v1/ledger/metrics'),
    ('GET', '/v1/llm/providers'),
    ('PUT', '/v1/llm/providers/{id}'),
    ('DELETE', '/v1/llm/providers/{id}'),
    ('POST', '/v1/llm/probe/{id}'),
    ('POST', '/v1/adapt/inspect'),
    ('POST', '/v1/fuse/inspect'),
    ('POST', '/v1/fuse/apply'),
    ('DELETE', '/v1/printers/{id}/filament/{slot}'),
    ('POST', '/v1/release'),
}


def is_documented(method: str, path: str, text: str) -> bool:
    pat = re.escape(path)
    pat = re.sub(r"\\\{[^}]*?\\\}", r"\\{[^}/` ]*\\}", pat)
    # METHOD, whitespace, optionally a backtick, the path, and then NOT a character that would continue the path.
    # A method can share a line with others ("GET|PUT /v1/x"): allow `|`-joined methods before the final one.
    return re.search(rf"(?<![A-Za-z])(?:[A-Z]+\|)*{method}\s+`?{pat}(?![\w/{{-])", text) is not None


def test_every_served_route_is_documented_or_a_named_debt():
    text = CONTRACT.read_text()
    missing = sorted(r for r in EXPECTED_ROUTES if not is_documented(*r, text) and r not in KNOWN_UNDOCUMENTED)
    assert not missing, (
        f"{len(missing)} route(s) served but not in docs/HUB-API-CONTRACT.md: {missing}. Document each as "
        f"`METHOD /path` with its request, response and refusals.")


def test_the_debt_list_only_shrinks():
    text = CONTRACT.read_text()
    stale = sorted(r for r in KNOWN_UNDOCUMENTED if is_documented(*r, text))
    assert not stale, f"documented now, so delete from KNOWN_UNDOCUMENTED: {stale}"
    gone = sorted(KNOWN_UNDOCUMENTED - EXPECTED_ROUTES)
    assert not gone, f"on the debt list but no longer a route: {gone}"


def test_the_matcher_refuses_near_misses():
    """The matcher itself, so a loosening of the regex is caught here and not by a green run."""
    doc = "`POST /v1/chat/threads/{id}/turns` and `GET /v1/chat/threads` and `/thumb/{at}`"
    assert is_documented("POST", "/v1/chat/threads/{id}/turns", doc)
    assert is_documented("GET", "/v1/chat/threads", doc)
    assert not is_documented("GET", "/v1/chat/threads/{id}", doc)             # a prefix does not cover a longer route
    assert not is_documented("POST", "/v1/chat/threads", doc)                 # wrong method
    assert not is_documented("POST", "/v1/chat/threads/{id}/turn", doc)       # near miss
    assert not is_documented("GET", "/v1/recordings/{job_id}/thumb/{at}", doc)  # shorthand tail is not an entry
    assert not is_documented("POST", "/v1/chat/threads/{id}/turns/x", doc)
