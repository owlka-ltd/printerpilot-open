"""The fuse route reads the Orca version to stamp the copies it slices; on Windows that may start Orca (see
``test_orca_version_off_the_loop.py``). Its own file because it needs the fuse test hub, which shares a fixture name with the
slicer one.

NOT TIMED. This used to time the gaps between event loop ticks. The geometry below runs on a thread, but it is
pure Python and holds the interpreter lock, so on a busy Mac, or at background priority, the loop waited more than half a
second for its turn with nothing wrong in the route. Instead each slow step is HELD until the loop has run a callback: a step
called on the loop can never see that happen, however fast or slow the machine is."""
import asyncio
import threading


from orca_slow_help import SlowHelp
from printerpilot_hub import hostos, server
from printerpilot_hub.fuse import apply, detect
from printerpilot_hub.fuse import service

from test_fuse_service import fake_kernel, hub, model  # noqa: F401  (the hub fixture)
from printerpilot_hub.slicer import manifest
from printerpilot_hub.slicer.profiles import ProfileStore


LOOP_ANSWER_S = 30.0      # only ever waited out when a step really is on the loop


async def test_the_fuse_route_keeps_its_slow_steps_off_the_loop_and_stamps_the_real_version(hub, tmp_path, monkeypatch):
    """MUTATIONS, each red: call ``detect.inspect`` / ``apply.fuse_file`` / ``stamped_copy`` straight from the coroutine
    instead of through ``asyncio.to_thread``; or call ``installed_orca_version()`` directly in ``fuse_apply`` (the accessor
    guard would hide the stall, but the slice copies would then be stamped with no version)."""
    slow = SlowHelp(tmp_path / "win", monkeypatch)
    svc = hub.app[server.CTX].slicer
    svc._manifests = manifest.ManifestStore(app=slow.folder, profiles=ProfileStore(tmp_path / "p"), manifest_path=tmp_path / "m.json")
    monkeypatch.setattr(apply, "run_kernel", fake_kernel)
    loop = asyncio.get_running_loop()
    answered: dict[str, list[bool]] = {}        # step -> for each call: did the loop run something while the step was held?

    def held(step, real):
        def run(*a, **kw):
            ran = threading.Event()
            loop.call_soon_threadsafe(ran.set)
            answered.setdefault(step, []).append(ran.wait(LOOP_ANSWER_S))
            return real(*a, **kw)
        return run

    monkeypatch.setattr(hostos, "run", held("orca version", hostos.run))
    monkeypatch.setattr(detect, "inspect", held("inspect", detect.inspect))
    monkeypatch.setattr(apply, "fuse_file", held("fuse", apply.fuse_file))
    monkeypatch.setattr(service, "stamped_copy", held("stamped copy", service.stamped_copy))
    seen = {}
    real = server.fuse_service.slicer_slice_fn

    def spy(submit, slice_body, version, work):
        seen["version"] = version
        return real(submit, slice_body, version, work)
    monkeypatch.setattr(server.fuse_service, "slicer_slice_fn", spy)
    f = model(hub.tmp)
    body = {"path": str(f), "slice": {"vendor": "Snapmaker", "machine": "Snapmaker U1 (0.4 nozzle)",
                                      "process": "0.20 Standard @Snapmaker U1 (0.4 nozzle)", "filament": "Snapmaker PLA @U1"}}
    r = await hub.post("/v1/fuse/apply", json=body, headers=hub.h)
    await r.read()
    assert set(answered) == {"orca version", "inspect", "fuse", "stamped copy"}, answered    # every held step was reached
    assert all(all(v) for v in answered.values()), f"the event loop was blocked during: {answered}"
    assert seen.get("version") == "2.4.2"
    assert slow.runs == [False]
