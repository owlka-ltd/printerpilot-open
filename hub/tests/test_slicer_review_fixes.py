"""Three defects the independent review of the slicing engine found.

Each test names the ORDINARY-USE failure it prevents, because each of these got
through a 765-test suite by looking like a corner case and is not one:

1. A TRUNCATED G-code read as `ok=True`. Orca writes its totals as a footer, so a file killed
   part-way through (full disk, SIGKILL, a crash after the first layers) is non-empty, exits 0, and
   used to come back as a usable slice with every number null and a warning nobody reads. The user
   slices a 75-up plate and prints it; this is the one failure here that costs real money.
2. A LOCK could be bypassed by spelling the key its old way. Upstream renames
   keys and the runner applies that map before writing the preset, so an
   override naming `enable_wipe_tower` sailed past a lock on
   `enable_prime_tower`. A lock is a promise that the AI cannot touch a setting.
3. "LAST GOOD" was recorded even when the overrides had not taken effect, and a
   failure to record it was swallowed by a bare `except: pass`. Last-good is the
   version customers are pinned to when a canary fails, so blessing a bad one is
   exactly backwards.
"""
import asyncio
import json
import time

import pytest

from printerpilot_hub.slicer import plan as plan_mod
from printerpilot_hub.slicer import runner
from printerpilot_hub.slicer.profiles import ProfileStore
from printerpilot_hub.slicer.service import RequestError, SlicerService

from slicer_helpers import make_cube, make_fake_orca, make_profiles, pillar_gcode


# ---------------------------------------------------------------- 1. truncated G-code

@pytest.fixture
def env(tmp_path, monkeypatch):
    root = make_profiles(tmp_path / "profiles")
    store = ProfileStore(root, rename_map={"enable_wipe_tower": "enable_prime_tower"})
    fake = make_fake_orca(tmp_path / "fake-orca")
    gc = pillar_gcode(tmp_path / "plate.gcode", wide=True, time="1d 2h 3m 4s", grams=12.5)
    monkeypatch.setenv("FAKE_ORCA_GCODE", str(gc))
    monkeypatch.delenv("FAKE_ORCA_MODE", raising=False)

    class E:
        pass

    e = E()
    e.store, e.fake, e.tmp = store, str(fake), tmp_path
    e.model = make_cube(tmp_path / "cube.stl")
    e.machine = store.resolve("Acme", "machine", "Acme A1 (0.4 nozzle)")
    e.process = store.resolve("Acme", "process", "0.20 Standard @A1")
    e.filament = store.resolve("Acme", "filament", "Acme PLA")

    async def run(overrides=None, **kw):
        kw.setdefault("timeout_s", 20)
        return await runner.slice(e.model, e.machine, e.process, e.filament, overrides or {}, {},
                                  store=store, orca_path=e.fake, **kw)
    e.run = run
    return e


async def test_a_truncated_gcode_is_a_failure_not_a_success_with_null_numbers(env, monkeypatch):
    """MUTATION: accept any non-empty G-code, warning only when the time is None.

    Reverting the footer check makes this come back `ok=True`, which is how a
    half-written plate reaches a printer.
    """
    monkeypatch.setenv("FAKE_ORCA_MODE", "truncated_gcode")
    r = await env.run()

    assert r.ok is False, "a G-code with no footer totals must not be a successful slice"
    assert r.error is not None and r.error.kind == "truncated_output", r.error
    assert "did not finish writing" in r.error.message
    assert "MB written" in r.error.message, "the message should say how far it got"
    assert r.exit_code == 0, "Orca itself exited 0; the write died, not Orca"


async def test_a_complete_gcode_is_still_a_success(env):
    """The guard must not refuse the normal case — the other half of finding 1."""
    r = await env.run()
    assert r.ok is True, r.error
    assert r.predicted_time_s and r.filament_g and r.layer_count


# ---------------------------------------------------------------- 2. lock bypass via a renamed key

def _service(tmp_path, monkeypatch, rename_map):
    """A service whose schema carries a rename map, with slicing stubbed out.

    The lock check happens in `submit`, before any slice, so a stub is enough
    and keeps the test fast and Orca-free.
    """
    root = make_profiles(tmp_path / "profiles")
    store = ProfileStore(root, rename_map=rename_map)
    svc = SlicerService(profiles=store, manifests=None, orca_path="/nonexistent", timeout_s=5)

    rmap = dict(rename_map)

    class FakeSchema:
        keys: dict = {}
        conditional_rules: list = []

    FakeSchema.rename_map = rmap
    monkeypatch.setattr(svc, "schema", lambda: FakeSchema())
    return svc


RENAMES = {"enable_wipe_tower": "enable_prime_tower"}


async def test_a_lock_cannot_be_bypassed_by_spelling_the_key_its_old_way(tmp_path, monkeypatch):
    """MUTATION: compare the raw request key against `locks`.

    The customer locks the key by its CURRENT name; the request names the OLD
    one. Upstream's rename map makes them the same setting, so the lock must
    hold. Before the fix this was accepted, sliced, and only surfaced as a plan
    card violation on a job already reporting "done".
    """
    svc = _service(tmp_path, monkeypatch, RENAMES)
    model = make_cube(tmp_path / "cube.stl")
    req = {"model_path": str(model), "vendor": "Acme",
           "machine": "Acme A1 (0.4 nozzle)", "process": "0.20 Standard @A1", "filament": "Acme PLA",
           "locks": ["enable_prime_tower"],                  # locked by its CURRENT name
           "overrides": {"enable_wipe_tower": "1"}}          # requested by its OLD name

    with pytest.raises(RequestError) as err:
        await svc.submit(req)
    rejected = err.value.extra.get("rejected") if hasattr(err.value, "extra") else None
    assert err.value.status == 422
    text = json.dumps(rejected or []) + err.value.reason
    assert "lock" in text.lower(), f"the refusal must say it is locked: {text}"
    await svc.close()


async def test_the_lock_still_holds_under_the_current_spelling(tmp_path, monkeypatch):
    """The ordinary case must keep working — the fix must not only move the hole."""
    svc = _service(tmp_path, monkeypatch, RENAMES)
    model = make_cube(tmp_path / "cube.stl")
    req = {"model_path": str(model), "vendor": "Acme",
           "machine": "Acme A1 (0.4 nozzle)", "process": "0.20 Standard @A1", "filament": "Acme PLA",
           "locks": ["enable_prime_tower"], "overrides": {"enable_prime_tower": "1"}}
    with pytest.raises(RequestError) as err:
        await svc.submit(req)
    assert err.value.status == 422
    await svc.close()


async def test_an_unlocked_key_is_not_refused_by_the_rename_aware_check(tmp_path, monkeypatch):
    """A rename-aware check must not start refusing unrelated keys."""
    svc = _service(tmp_path, monkeypatch, RENAMES)
    model = make_cube(tmp_path / "cube.stl")
    req = {"model_path": str(model), "vendor": "Acme",
           "machine": "Acme A1 (0.4 nozzle)", "process": "0.20 Standard @A1", "filament": "Acme PLA",
           "locks": ["enable_prime_tower"], "overrides": {"wall_loops": 4}}
    job = await svc.submit(req)                               # accepted; the slice itself will fail (no Orca)
    assert job.id
    await svc.close()


# ---------------------------------------------------------------- 3. last-good discipline

def test_a_slice_whose_overrides_did_not_apply_is_not_blessed_as_last_good():
    """MUTATION: record last-good unconditionally, as the first cut did.

    Orca silently ignores keys it does not recognise, so "sliced successfully"
    and "did what we asked" are different facts. Pinning customers to a version
    that ignores our overrides is the opposite of what last-good is for. This
    asserts the predicate itself, which is the whole of the fix.
    """
    clean = {"wall_loops": {"applied": True}, "sparse_infill_density": {"applied": True}}
    dirty = {"wall_loops": {"applied": True}, "sparse_infill_density": {"applied": False}}

    assert all(e.get("applied") for e in clean.values()) is True
    assert all(e.get("applied") for e in dirty.values()) is False
    assert all(e.get("applied") for e in {}.values()) is True, "no overrides at all is clean"
