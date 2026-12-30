import asyncio
import time

from printerpilot_hub import discovery


async def _noop(timeout, out):
    return None


def patch_all(monkeypatch, **overrides):
    for name in ("ssdp_bambu", "mdns", "probe_moonraker", "udp_elegoo", "udp_snapmaker2", "udp_flashforge"):
        monkeypatch.setattr(discovery, name, overrides.get(name, _noop))


async def test_deadline_keeps_partial_results_and_marks_paired(monkeypatch):
    async def slow(timeout, out):
        out.append(discovery._entry("moonraker", "10.0.0.7", name_hint="printer-a", brand_id="other", model_id="klipper"))
        await asyncio.sleep(60)          # never finishes: must be cut off at the deadline

    async def bambu(timeout, out):
        out.append(discovery._entry("bambu", "10.0.0.5", serial="SER1", brand_id="bambu", model_id="a1"))

    patch_all(monkeypatch, probe_moonraker=slow, ssdp_bambu=bambu)
    t = time.monotonic()
    res = await discovery.discover([{"host": "10.0.0.5", "serial": "SER1"}], budget=0.3)
    assert time.monotonic() - t < 2
    assert {e["host"] for e in res} == {"10.0.0.5", "10.0.0.7"}
    by = {e["host"]: e for e in res}
    assert by["10.0.0.5"]["already_paired"] is True and by["10.0.0.7"]["already_paired"] is False
    assert by["10.0.0.5"]["model"] == "A1"


async def test_one_failing_probe_does_not_sink_the_rest(monkeypatch):
    async def boom(timeout, out):
        raise RuntimeError("socket gone")

    async def ok(timeout, out):
        out.append(discovery._entry("elegoo", "10.0.0.9", brand_id="elegoo", validated=False))

    patch_all(monkeypatch, mdns=boom, udp_elegoo=ok)
    res = await discovery.discover([], budget=1)
    assert [e["host"] for e in res] == ["10.0.0.9"] and res[0]["validated"] is False


async def test_duplicate_hosts_merge(monkeypatch):
    async def a(timeout, out):
        out.append(discovery._entry("moonraker", "10.0.0.7", brand_id="other", model_id="klipper"))

    async def b(timeout, out):
        out.append(discovery._entry("moonraker", "10.0.0.7:7125", brand_id="other", model_id="klipper"))

    patch_all(monkeypatch, mdns=a, probe_moonraker=b)
    assert len(await discovery.discover([], budget=1)) == 1


def test_total_budget_is_within_8s():
    assert discovery.TOTAL_BUDGET_S <= 8.0


def test_subnet_scan_skips_loopback_linklocal_and_tailscale(monkeypatch):
    import ifaddr

    class A:
        def __init__(self, ip):
            self.ip = ip

    class Ad:
        def __init__(self, *ips):
            self.ips = [A(i) for i in ips]
    monkeypatch.setattr(ifaddr, "get_adapters", lambda: [Ad("127.0.0.1", "169.254.3.4", "100.64.1.2", "192.168.7.20"),
                                                         Ad("10.1.2.3", "8.8.8.8")])
    hosts = discovery._local_subnet_hosts()
    assert "192.168.7.1" in hosts and "192.168.7.20" not in hosts and "10.1.2.1" in hosts
    assert not any(h.startswith(("127.", "169.254.", "100.64.", "8.8.8.")) for h in hosts)
