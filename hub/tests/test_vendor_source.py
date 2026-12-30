"""A maker's open-source firmware: fetched ONLY when the customer allows it, one pinned file at a time, cached, and cited with
its repository and revision. The network is a fake that records every URL; nothing here reaches GitHub."""
import json

import pytest

from ask_helpers import SeqProvider, install, wire
from printer_source_helpers import FakeMoonraker
from printerpilot_hub import vendor_source as vs
from printerpilot_hub.vendor_source import SourceError, SourceStore, repos_for
from test_server import hub  # noqa: F401

SHA = "a" * 40
SHA2 = "b" * 40
SRC = "def handle_mode(self):\n    # purifier alarm pauses the print\n    pass\n"


class Net:
    def __init__(self):
        self.urls: list[str] = []
        self.sha = SHA
        self.body = SRC.encode()

    async def __call__(self, url: str) -> bytes:
        self.urls.append(url)
        if url.startswith("https://api.github.com/"):
            return json.dumps({"sha": self.sha}).encode()
        return self.body


@pytest.fixture
async def rig(hub, tmp_path):  # noqa: F811
    mr = FakeMoonraker()
    await mr.start()
    hub.net = Net()
    hub.clock = [1000.0]
    hub.ctx.vendor = SourceStore(tmp_path / "vendor", fetch=hub.net, now=lambda: hub.clock[0])
    d = mr.driver()
    hub.ctx.manager.drivers["sv08-max"] = d
    hub.ctx.manager.entries["sv08-max"].update({"brand": "Snapmaker", "model": "U1"})
    yield hub
    await d._session.close()
    await mr.stop()


def test_which_repositories_bear_on_which_printer():
    assert [r.id for r in repos_for({"brand": "Snapmaker", "model": "U1"})] == ["snapmaker-u1-klipper", "snapmaker-u1-moonraker"]
    assert [r.id for r in repos_for({"brand": "Sovol", "model": "SV08 Max"})] == ["sovol-klipper"]
    assert [r.id for r in repos_for({"name": "my sv08"})] == ["sovol-klipper"]
    assert repos_for({"brand": "Bambu Lab", "model": "A1"}) == [] and repos_for({}) == []
    assert all(r.license == "GPL-3.0" for r in vs.REPOS.values())


async def test_listing_what_is_available_downloads_nothing(rig):
    """MUTATION: make get_source (or the list in the why facts) fetch anything."""
    j = await (await rig.get("/v1/printers/sv08-max/source", headers=rig.h)).json()
    assert [r["name"] for r in j["repos"]] == ["Snapmaker/u1-klipper", "Snapmaker/u1-moonraker"] and j["downloaded"] == []
    wire("printer-source", j)
    assert "Nothing is downloaded" in j["note"] and rig.net.urls == []


async def test_a_question_never_downloads_even_when_it_asks_for_source(rig):
    """The permission is the fetch call, not the question. MUTATION: call .fetch from _printer_source_facts."""
    p = install(rig.ctx, SeqProvider(text="I would want klippy/extras/purifier.py"))
    j = await (await rig.post("/v1/ask/why", headers=rig.h, json={
        "question": "why did the purifier pause my print?", "subject": {
            "kind": "printer", "printer": "sv08-max",
            "source": [{"repo": "snapmaker-u1-klipper", "path": "klippy/extras/purifier.py"}]}})).json()
    assert rig.net.urls == []
    facts = json.loads(p.calls[0][1])["context"]["risk_findings"][0]["facts"]
    avail = next(f for f in facts if f["label"].startswith("firmware source available"))["value"]
    assert avail[0]["repository"] == "Snapmaker/u1-klipper"
    assert not any(f["label"].startswith("vendor source") for f in facts)          # not downloaded, so not claimed as read
    q = json.loads(p.calls[0][1])["question"]
    assert "which repository and which file path" in q and "nothing is downloaded until they do" in q


async def test_the_customer_allowing_it_fetches_one_pinned_file_and_keeps_it(rig):
    """MUTATION: fetch from the branch name instead of the resolved sha, or skip the cache write."""
    r = await rig.post("/v1/printers/sv08-max/source/fetch", headers=rig.h,
                       json={"repo": "snapmaker-u1-klipper", "path": "klippy/extras/purifier.py"})
    j = await r.json()
    wire("printer-source-file", j)
    assert r.status == 200 and j["repository"] == "Snapmaker/u1-klipper" and j["revision"] == SHA and j["text"] == SRC
    assert j["path"] == "klippy/extras/purifier.py" and j["license"] == "GPL-3.0" and j["downloaded_now"] is True
    assert j["url"] == f"https://github.com/Snapmaker/u1-klipper/blob/{SHA}/klippy/extras/purifier.py"
    assert rig.net.urls == ["https://api.github.com/repos/Snapmaker/u1-klipper/commits/HEAD",
                            f"https://raw.githubusercontent.com/Snapmaker/u1-klipper/{SHA}/klippy/extras/purifier.py"]
    again = await (await rig.post("/v1/printers/sv08-max/source/fetch", headers=rig.h,
                                  json={"repo": "snapmaker-u1-klipper", "path": "klippy/extras/purifier.py"})).json()
    assert again["text"] == SRC and again["downloaded_now"] is False and len(rig.net.urls) == 2     # cached: no re-download
    listing = await (await rig.get("/v1/printers/sv08-max/source", headers=rig.h)).json()
    assert listing["downloaded"] == [{"repo": "snapmaker-u1-klipper", "revision": SHA, "path": "klippy/extras/purifier.py"}]


async def test_a_later_day_re_resolves_the_branch_but_does_not_re_download_an_unchanged_file(rig):
    body = {"repo": "snapmaker-u1-klipper", "path": "a.py"}
    await rig.post("/v1/printers/sv08-max/source/fetch", headers=rig.h, json=body)
    rig.clock[0] += vs.REF_TTL_S + 1
    j = await (await rig.post("/v1/printers/sv08-max/source/fetch", headers=rig.h, json=body)).json()
    assert j["downloaded_now"] is False and len(rig.net.urls) == 3             # one more lookup, no second file download
    rig.net.sha = SHA2
    rig.clock[0] += vs.REF_TTL_S + 1
    j = await (await rig.post("/v1/printers/sv08-max/source/fetch", headers=rig.h, json=body)).json()
    assert j["revision"] == SHA2 and j["downloaded_now"] is True              # the branch moved: the new revision is named


async def test_the_downloaded_file_is_readable_and_an_undownloaded_one_says_how_to_ask(rig):
    q = "/v1/printers/sv08-max/source/file?repo=snapmaker-u1-klipper&path=klippy/extras/purifier.py"
    r = await rig.get(q, headers=rig.h)
    assert r.status == 404 and "has not been downloaded" in (await r.json())["reason"] and rig.net.urls == []
    await rig.post("/v1/printers/sv08-max/source/fetch", headers=rig.h,
                   json={"repo": "snapmaker-u1-klipper", "path": "klippy/extras/purifier.py"})
    j = await (await rig.get(q, headers=rig.h)).json()
    assert j["text"] == SRC and j["revision"] == SHA


@pytest.mark.parametrize("body,status", [
    ({"repo": "sovol-klipper", "path": "a.py"}, 422),                       # a repository that is not this printer's
    ({"repo": "someone/else", "path": "a.py"}, 422), ({"repo": "snapmaker-u1-klipper", "path": "../x"}, 422),
    ({"repo": "snapmaker-u1-klipper", "path": "/etc/passwd"}, 422), ({"repo": "snapmaker-u1-klipper", "path": ""}, 422),
    ({"repo": "snapmaker-u1-klipper", "path": "a.py", "ref": "x; rm -rf"}, 422), ({"repo": "snapmaker-u1-klipper"}, 422)])
async def test_a_fetch_is_scoped_to_this_printers_repositories_and_a_plain_path(rig, body, status):
    """MUTATION: drop _source_repo, safe_repo_path or _safe_ref. Nothing may reach the network on a refusal."""
    r = await rig.post("/v1/printers/sv08-max/source/fetch", headers=rig.h, json=body)
    assert r.status == status and (await r.json())["reason"] and rig.net.urls == []


async def test_binary_and_oversized_files_are_refused(rig):
    rig.net.body = b"\x00\x01"
    r = await rig.post("/v1/printers/sv08-max/source/fetch", headers=rig.h, json={"repo": "snapmaker-u1-klipper", "path": "a.bin"})
    assert r.status == 422
    rig.net.body = b"x" * (vs.MAX_FILE_BYTES + 1)
    r = await rig.post("/v1/printers/sv08-max/source/fetch", headers=rig.h, json={"repo": "snapmaker-u1-klipper", "path": "big.py"})
    assert r.status == 422
    assert (await (await rig.get("/v1/printers/sv08-max/source", headers=rig.h)).json())["downloaded"] == []   # nothing kept


async def test_a_bambu_printer_has_nothing_to_fetch(rig):
    rig.ctx.manager.entries["sv08-max"].update({"brand": "Bambu Lab", "model": "A1", "name": "a1"})
    j = await (await rig.get("/v1/printers/sv08-max/source", headers=rig.h)).json()
    assert j["repos"] == [] and "no open-source firmware" in j["note"]
    r = await rig.post("/v1/printers/sv08-max/source/fetch", headers=rig.h, json={"repo": "snapmaker-u1-klipper", "path": "a.py"})
    assert r.status == 422 and rig.net.urls == []


async def test_source_routes_need_the_token(rig):
    for m, p in (("GET", "/source"), ("GET", "/source/file"), ("POST", "/source/fetch")):
        assert (await rig.request(m, "/v1/printers/sv08-max" + p)).status == 401


async def test_the_fetcher_only_talks_to_github():
    """MUTATION: remove the host allowlist in github_fetch."""
    for url in ("https://evil.example/x", "http://raw.githubusercontent.com/x", "https://api.github.com.evil.example/x"):
        with pytest.raises(SourceError) as e:
            await vs.github_fetch(url)
        assert e.value.reason == "The hub only fetches from GitHub."          # refused BEFORE any connection is tried


async def test_once_downloaded_the_answer_cites_repository_file_and_revision_apart_from_the_macros(rig):
    """MUTATION: drop the vendor_files facts, or blur them into the macro facts."""
    await rig.post("/v1/printers/sv08-max/source/fetch", headers=rig.h,
                   json={"repo": "snapmaker-u1-klipper", "path": "klippy/extras/purifier.py"})
    p = install(rig.ctx, SeqProvider(text="ok"))
    j = await (await rig.post("/v1/ask/why", headers=rig.h, json={
        "question": "why did the purifier pause my print?", "subject": {
            "kind": "printer", "printer": "sv08-max",
            "source": [{"repo": "snapmaker-u1-klipper", "path": "klippy/extras/purifier.py"},
                       {"repo": "snapmaker-u1-klipper", "path": "never_downloaded.py"}]}})).json()
    facts = json.loads(p.calls[0][1])["context"]["risk_findings"][0]["facts"]
    vend = [f for f in facts if f["label"].startswith("vendor source")]
    assert len(vend) == 1 and vend[0]["label"] == f"vendor source Snapmaker/u1-klipper@{SHA[:7]} klippy/extras/purifier.py"
    v = vend[0]["value"]
    assert v["repository"] == "Snapmaker/u1-klipper" and v["revision"] == SHA and v["file"] == "klippy/extras/purifier.py"
    assert v["text"] == SRC and v["licence"] == "GPL-3.0"
    assert not any(f["label"].startswith("macro ") and "purifier" in f["label"] for f in facts)
    assert vend[0]["label"] in j["based_on"] and len(rig.net.urls) == 2          # only the explicit fetch downloaded anything


async def test_vendor_source_text_is_not_scrubbed_but_is_labelled(rig):
    """GPL source is full of words like `token`; the macro filter must not mangle it. MUTATION: scrub vendor facts too."""
    rig.net.body = b"def f(token):\n    token = get_token()\n"
    await rig.post("/v1/printers/sv08-max/source/fetch", headers=rig.h, json={"repo": "snapmaker-u1-klipper", "path": "t.py"})
    p = install(rig.ctx, SeqProvider(text="ok"))
    await rig.post("/v1/ask/why", headers=rig.h, json={"question": "what does t.py do", "subject": {
        "kind": "printer", "printer": "sv08-max", "source": [{"repo": "snapmaker-u1-klipper", "path": "t.py"}]}})
    assert "token = get_token()" in p.calls[0][1]


def test_the_sovol_repository_is_not_stated_as_the_firmware_on_the_printer():
    """The uncertainty reaches the customer and the model, not only a docstring. MUTATION: restore the flat claim in `what`, or
    drop the caveat from SOURCE_RULES."""
    from printerpilot_hub.ask import why
    what = vs.REPOS["sovol-klipper"].what
    assert "may be" in what and "has not checked" in what
    assert "not verified" in why.SOURCE_RULES and "may not be the revision" in why.SOURCE_RULES
