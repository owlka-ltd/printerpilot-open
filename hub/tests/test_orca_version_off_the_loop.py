"""Reading the Windows Orca's version may start ``orca-slicer.exe --help`` (up to 30 s the first time). It must never do that on the
event loop: every request the hub is serving would wait. Two layers, both pinned here:

  * the ACCESSOR never starts Orca on a thread that is running an event loop (it answers 'not known yet' and reads on a thread);
  * the three async callers that need a FRESH value ask from a worker thread: the fuse route, ``record_good`` after a clean slice,
    and the adapt engine's stamp.

Each test says which revert turns it red. The fake ``--help`` sleeps 1 s; the loop may not stand still for 0.2 s."""
import asyncio
import time

import pytest

from orca_slow_help import MAX_GAP_S, SLOW_S, SlowHelp, Ticker
from printerpilot_hub.slicer import manifest, orca_install
from printerpilot_hub.slicer.profiles import ProfileStore

from test_slicer_server import BODY, body, hub, wait_job  # noqa: F401  (the hub fixture)
from test_adapt_engine import a1_file, u1  # noqa: F401


@pytest.fixture
def slow(tmp_path, monkeypatch):
    return SlowHelp(tmp_path, monkeypatch)


def windows_manifest(slow, tmp_path):
    return manifest.ManifestStore(app=slow.folder, profiles=ProfileStore(tmp_path / "p"), manifest_path=tmp_path / "m.json")


# ================================================================================================== the accessor
async def test_the_accessor_never_starts_orca_on_a_thread_running_the_event_loop(slow, tmp_path):
    """MUTATION: remove the ``_on_event_loop`` guard in ``read_version``: the run happens on the loop thread (and the loop stands
    still for the whole of it)."""
    m = windows_manifest(slow, tmp_path)
    async with Ticker() as t:
        t0 = time.monotonic()
        first = m.installed_orca_version()
        assert time.monotonic() - t0 < MAX_GAP_S, "the first ask waited for Orca"
        assert first == "unknown"                                      # not known YET; the read is under way elsewhere
        assert m.installed_orca_version() == "unknown"                 # asking again does not start a second read
        await asyncio.sleep(0.4)                                       # the loop keeps running while the read goes on elsewhere
    t.assert_never_stalled("the accessor")
    slow.wait_for_background_reads()
    assert slow.runs == [False], slow.runs                              # one run, on a thread with no loop
    assert m.installed_orca_version() == "2.4.2"                       # and the next ask finds it cached


def test_off_the_loop_the_accessor_still_asks_and_caches(slow, tmp_path):
    """The guard is for loop threads only: a worker thread (or a plain script) gets the real answer at once."""
    m = windows_manifest(slow, tmp_path)
    assert m.installed_orca_version() == "2.4.2" and m.installed_orca_version() == "2.4.2"
    assert slow.runs == [False]


# ====================================================================================== the three async callers
async def test_record_good_after_a_clean_slice_does_not_stall_the_loop_and_records_the_real_version(hub, slow, tmp_path):
    """MUTATION: call ``record_good(current())`` directly on the loop again. With the accessor's guard still in place the loop
    would not stall, but the last-good tuple would be recorded with version 'unknown' (blessing a version nobody read), so the
    second assertion catches that revert too."""
    hub.svc._manifests = windows_manifest(slow, tmp_path)
    async with Ticker() as t:
        r = await hub.post("/v1/slicer/slice", json=body(hub), headers=hub.h)
        j = await wait_job(hub, (await r.json())["job_id"], want=("done", "failed"), secs=30)
    assert j["state"] == "done", j
    t.assert_never_stalled("record_good")
    good = hub.svc._manifests.last_good()
    assert good is not None and good.orca_version == "2.4.2"
    assert slow.runs == [False]


async def test_the_adapt_engine_stamp_does_not_stall_the_loop_and_carries_the_real_version(tmp_path, monkeypatch, slow):
    """MUTATION: evaluate ``self._orca_version()`` as an argument on the loop again (the accessor guard would hide the stall, but
    the 3MF would then be stamped with no version, which the second assertion catches)."""
    from adapt_helpers import make_service
    from printerpilot_hub.adapt import engine as E, rewrite
    svc = make_service(tmp_path, monkeypatch)[0]
    svc._manifests = windows_manifest(slow, tmp_path)
    seen = {}
    real = rewrite.write_adapted

    def spy(*a, **kw):
        seen["orca_version"] = kw.get("orca_version")
        return real(*a, **kw)
    monkeypatch.setattr(rewrite, "write_adapted", spy)
    eng = E.AdaptEngine(svc, poll_s=0.01)
    async with Ticker() as t:
        r = await eng.adapt(a1_file(tmp_path), u1(), workdir=tmp_path / "w")
    assert r.status == "ready", r.reason
    t.assert_never_stalled("the adapt engine's version stamp")
    assert seen.get("orca_version") == "2.4.2"
    assert slow.runs == [False]
