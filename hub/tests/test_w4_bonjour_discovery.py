"""Slice W4: Bonjour advertising and printer discovery on Windows, driven on any machine with stand-in adapters and a fake zeroconf.

Pinned: the announced name is the Windows computer name as a DNS label (never ``localhost``); the address announced first is the
adapter holding the default route, with virtual adapters (WSL, Hyper-V, VPN) left out; zeroconf is told which interfaces to use ON
WINDOWS ONLY and is built exactly as before elsewhere; SSDP joins the multicast group on every LAN adapter on Windows and once on the
default interface elsewhere (and the two packings of the join request are byte-exact); the Moonraker sweep covers real LAN subnets
only. The real sockets, a real zeroconf browser finding the hub, and the real adapter list are ``scripts/windows_lan_smoke.py`` and
``test_windows_lan_real.py`` on the Windows runner.

MUTATIONS: use ``socket.gethostname()`` only (a Windows PC with no hostname set answers ``localhost``); drop the virtual-adapter
words; pass ``interfaces`` on a Mac; join once on Windows; pack the join request with ``4sl`` on Windows.
"""
import asyncio
import socket
import struct
from types import SimpleNamespace

import pytest

from printerpilot_hub import advertise, discovery, hostos


@pytest.fixture
def windows(monkeypatch):
    monkeypatch.setattr(hostos, "platform_name", lambda: "win32")


def adapter(nice, *ips, name="{GUID}"):
    return SimpleNamespace(nice_name=nice, name=name, ips=[SimpleNamespace(ip=i, network_prefix=24) for i in ips])


PC = [adapter("Wi-Fi", "192.168.1.23", ("fe80::1", 0, 5)),
      adapter("vEthernet (WSL (Hyper-V firewall))", "172.28.80.1"),
      adapter("vEthernet (Default Switch)", "172.17.144.1"),
      adapter("Tailscale", "100.101.102.103"),
      adapter("Loopback Pseudo-Interface 1", "127.0.0.1"),
      adapter("Ethernet 2", "10.0.0.5"),
      adapter("Ethernet", "169.254.7.7")]


# ---- the name -----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("raw,expected", [
    ("DESKTOP-4F2K9A", "DESKTOP-4F2K9A"), ("Alex's PC", "Alex-s-PC"), ("  Zoë Smith  ", "Zo-Smith"),
    ("a" * 80, "a" * 63), ("---", "printerpilot-hub"), ("", "printerpilot-hub"), ("localhost", "printerpilot-hub"),
    ("LocalHost", "printerpilot-hub"), ("my_pc", "my-pc")])
def test_a_computer_name_becomes_one_dns_label(raw, expected):
    assert advertise.dns_label(raw) == expected


def test_on_windows_the_hub_is_announced_under_the_computer_name_not_localhost(windows, monkeypatch):
    """MUTATION: ``bonjour_label`` takes ``socket.gethostname()`` on Windows too."""
    monkeypatch.setattr(advertise, "windows_computer_name", lambda: "DESKTOP-4F2K9A")
    monkeypatch.setattr(socket, "gethostname", lambda: "localhost")
    assert advertise.bonjour_label() == "DESKTOP-4F2K9A"
    assert advertise.computer_name() == "DESKTOP-4F2K9A"
    rec = advertise.txt_record(advertise.bonjour_label(), 8095, ["192.168.1.23"], advertise.computer_name())
    assert rec["host"] == "DESKTOP-4F2K9A.local" and rec["name"] == "DESKTOP-4F2K9A" and rec["ip"] == "192.168.1.23"


def test_windows_computer_name_prefers_windows_then_the_environment_and_never_answers_localhost(monkeypatch):
    import ctypes
    monkeypatch.setattr(ctypes, "WinDLL", lambda *a, **k: (_ for _ in ()).throw(OSError("not windows")), raising=False)
    monkeypatch.setenv("COMPUTERNAME", "ENV-NAME")
    assert advertise.windows_computer_name() == "ENV-NAME"
    monkeypatch.setenv("COMPUTERNAME", "localhost")
    monkeypatch.setattr(socket, "gethostname", lambda: "Sockethost.example.com")
    assert advertise.windows_computer_name() == "Sockethost"
    monkeypatch.delenv("COMPUTERNAME")
    monkeypatch.setattr(socket, "gethostname", lambda: "localhost")
    assert advertise.windows_computer_name() == ""
    monkeypatch.setattr(hostos, "platform_name", lambda: "win32")
    assert advertise.bonjour_label() == "printerpilot-hub"


@pytest.mark.skipif(__import__('sys').platform != 'darwin', reason="pretends sys.platform is darwin for a moment; only done on a Mac")
def test_on_a_mac_the_names_come_from_scutil_exactly_as_before(monkeypatch):
    monkeypatch.setattr(hostos, "platform_name", lambda: "darwin")
    monkeypatch.setattr(advertise.sys, "platform", "darwin")
    calls = []

    def fake_run(argv, **kw):
        calls.append(argv)
        return SimpleNamespace(returncode=0, stdout="My-Mac\n" if "LocalHostName" in argv else "My Mac\n")
    monkeypatch.setattr(advertise.subprocess, "run", fake_run)
    assert advertise.bonjour_label() == "My-Mac" and advertise.computer_name() == "My Mac"
    assert [c[-1] for c in calls] == ["LocalHostName", "ComputerName"]


# ---- the interface -------------------------------------------------------------------------------------------
def test_the_default_route_adapter_comes_first_and_virtual_ones_are_left_out():
    """MUTATION: drop the virtual-adapter words (the WSL 172.28.x address is announced and a phone is sent there), or stop putting
    the default-route adapter first (the TXT record's ``ip`` is ``ips[0]``)."""
    got = advertise.windows_lan_ipv4s(PC, default_ip="10.0.0.5")
    assert got == ["10.0.0.5", "192.168.1.23"]
    assert advertise.windows_lan_ipv4s(PC, default_ip="192.168.1.23") == ["192.168.1.23", "10.0.0.5"]
    assert advertise.windows_lan_ipv4s(PC, default_ip=None) == ["192.168.1.23", "10.0.0.5"]


def test_a_pc_whose_only_network_is_virtual_still_announces_something():
    only_virtual = [adapter("vEthernet (WSL)", "172.28.80.1")]
    assert advertise.windows_lan_ipv4s(only_virtual, default_ip=None) == ["172.28.80.1"]


def test_loopback_link_local_tailscale_and_public_addresses_are_never_announced():
    odd = [adapter("Ethernet", "127.0.0.1", "169.254.1.1", "100.64.5.5", "8.8.8.8", "192.168.50.9", "not-an-ip")]
    assert advertise.windows_lan_ipv4s(odd, default_ip=None) == ["192.168.50.9"]


def test_local_ipv4s_is_the_windows_list_on_windows_and_unchanged_elsewhere(windows, monkeypatch):
    monkeypatch.setattr(advertise, "windows_lan_ipv4s", lambda: ["10.9.9.9"])
    assert advertise.local_ipv4s() == ["10.9.9.9"]
    monkeypatch.setattr(hostos, "platform_name", lambda: "darwin")
    import ifaddr
    monkeypatch.setattr(ifaddr, "get_adapters", lambda: PC)
    assert advertise.local_ipv4s() == ["192.168.1.23", "172.28.80.1", "172.17.144.1", "10.0.0.5"], "the Mac keeps its old, unfiltered answer"


def test_the_default_route_probe_sends_nothing_and_fails_quietly(monkeypatch):
    sent = []

    class S:
        def __init__(self, *a): pass
        def connect(self, addr): self.addr = addr
        def getsockname(self): return ("192.168.1.23", 50000)
        def sendto(self, *a): sent.append(a)
        def send(self, *a): sent.append(a)
        def close(self): pass
    monkeypatch.setattr(advertise.socket, "socket", S)
    assert advertise.default_route_ipv4() == "192.168.1.23" and sent == []

    class Dead(S):
        def connect(self, addr): raise OSError("network unreachable")
    monkeypatch.setattr(advertise.socket, "socket", Dead)
    assert advertise.default_route_ipv4() is None


# ---- zeroconf is told its interfaces on Windows only ------------------------------------------------------
def test_zeroconf_options_are_empty_on_a_mac_and_name_the_lan_interfaces_on_windows(monkeypatch):
    """MUTATION: return the options on a Mac too (the Mac's announcement would change)."""
    from zeroconf import IPVersion
    monkeypatch.setattr(hostos, "platform_name", lambda: "darwin")
    assert advertise._zeroconf_options(["10.0.0.5"]) == {}
    monkeypatch.setattr(hostos, "platform_name", lambda: "win32")
    assert advertise._zeroconf_options(["10.0.0.5", "192.168.1.23"]) == {"interfaces": ["10.0.0.5", "192.168.1.23"], "ip_version": IPVersion.V4Only}
    assert advertise._zeroconf_options([]) == {}


async def test_start_registers_the_service_under_the_windows_name_on_the_chosen_interface(windows, monkeypatch):
    import zeroconf.asyncio as zasync
    made = {}

    class FakeAzc:
        def __init__(self, **kw):
            made["kw"] = kw
            self.registered = []

        async def async_register_service(self, info):
            made["info"] = info

        async def async_unregister_service(self, info):
            made["unregistered"] = True

        async def async_close(self):
            made["closed"] = True
    monkeypatch.setattr(zasync, "AsyncZeroconf", FakeAzc)
    monkeypatch.setattr(advertise, "windows_computer_name", lambda: "DESKTOP-4F2K9A")
    monkeypatch.setattr(advertise, "windows_lan_ipv4s", lambda: ["10.0.0.5", "192.168.1.23"])
    monkeypatch.setattr(advertise, "_hub_id", lambda: "KEY")
    monkeypatch.delenv("PRINTERPILOT_NO_BONJOUR", raising=False)
    stop = await advertise.start(8095)
    assert stop is not None
    info = made["info"]
    assert info.type == "_printerpilot._tcp.local." and info.port == 8095
    assert info.server == "DESKTOP-4F2K9A.local." and info.name.startswith("PrinterPilot Hub (DESKTOP-4F2K9A)")
    assert [socket.inet_ntoa(a) for a in info.addresses] == ["10.0.0.5", "192.168.1.23"]
    props = {k.decode(): v.decode() for k, v in info.properties.items()}
    assert props["host"] == "DESKTOP-4F2K9A.local" and props["ip"] == "10.0.0.5" and props["port"] == "8095" and props["id"] == "KEY"
    assert made["kw"]["interfaces"] == ["10.0.0.5", "192.168.1.23"]
    await stop()
    assert made["unregistered"] and made["closed"]


async def test_start_with_no_lan_address_says_so_and_announces_nothing(windows, monkeypatch, caplog):
    monkeypatch.setattr(advertise, "windows_lan_ipv4s", lambda: [])
    monkeypatch.delenv("PRINTERPILOT_NO_BONJOUR", raising=False)
    caplog.set_level("WARNING")
    assert await advertise.start(8095) is None
    assert "no LAN address" in caplog.text


# ---- SSDP ---------------------------------------------------------------------------------------------------
class RecordingSocket:
    def __init__(self, fail_for=()):
        self.opts, self.fail_for = [], set(fail_for)

    def setsockopt(self, level, opt, val):
        if opt == socket.IP_ADD_MEMBERSHIP and socket.inet_ntoa(val[4:8]) in self.fail_for:
            raise OSError(10049, "the requested address is not valid")
        self.opts.append((level, opt, val))


def test_on_windows_the_group_is_joined_on_every_lan_adapter_with_a_4_byte_interface_field():
    """MUTATION: join once with INADDR_ANY on Windows (the join goes to whichever adapter Windows likes, often the wrong one), or pack
    with ``4sl`` (8-byte ``l`` on a 64-bit Mac; on Windows it is 4, but this is the explicit, platform-independent form)."""
    s = RecordingSocket()
    assert discovery._ssdp_join_group(s, ["10.0.0.5", "192.168.1.23"]) == ["10.0.0.5", "192.168.1.23"]
    joins = [v for (_, opt, v) in s.opts if opt == socket.IP_ADD_MEMBERSHIP]
    assert joins == [socket.inet_aton("239.255.255.250") + socket.inet_aton("10.0.0.5"),
                     socket.inet_aton("239.255.255.250") + socket.inet_aton("192.168.1.23")]
    assert all(len(j) == 8 for j in joins)


def test_one_adapter_refusing_the_join_does_not_stop_the_others_and_all_refusing_raises():
    s = RecordingSocket(fail_for=["10.0.0.5"])
    assert discovery._ssdp_join_group(s, ["10.0.0.5", "192.168.1.23"]) == ["192.168.1.23"]
    with pytest.raises(OSError):
        discovery._ssdp_join_group(RecordingSocket(fail_for=["10.0.0.5"]), ["10.0.0.5"])


def test_off_windows_the_group_is_joined_once_on_the_default_interface_exactly_as_before():
    s = RecordingSocket()
    assert discovery._ssdp_join_group(s, []) == []
    (join,) = [v for (_, opt, v) in s.opts if opt == socket.IP_ADD_MEMBERSHIP]
    assert join == struct.pack("4sl", socket.inet_aton("239.255.255.250"), socket.INADDR_ANY)


async def test_ssdp_on_windows_binds_both_ports_joins_each_adapter_and_searches_out_of_each(windows, monkeypatch):
    binds, joins, sends = [], [], []

    class FakeSock:
        def __init__(self, *a, **k): self.cur_if = None
        def setsockopt(self, level, opt, val):
            if opt == socket.IP_ADD_MEMBERSHIP:
                joins.append(socket.inet_ntoa(val[4:8]))
            elif opt == socket.IP_MULTICAST_IF:
                self.cur_if = socket.inet_ntoa(val)
        def bind(self, addr): binds.append(addr)
        def setblocking(self, b): pass
        def sendto(self, data, addr): sends.append((self.cur_if, addr))
        def recvfrom(self, n): raise OSError("a stand-in socket receives nothing; the listener ends at once")
        def close(self): pass

    class FakeSocketModule:                # only discovery sees this; the event loop keeps the real socket module
        def __getattr__(self, name):
            return getattr(socket, name)
        socket = FakeSock
    monkeypatch.setattr(discovery, "socket", FakeSocketModule())
    monkeypatch.setattr(advertise, "local_ipv4s", lambda: ["10.0.0.5", "192.168.1.23"])
    # The stand-in socket never reaches the event loop: Windows' proactor loop registers a real socket handle with its
    # completion port (a stand-in has none, so it raised AttributeError on the runner), and the Mac's selector loop would
    # call recvfrom. Either way the listener must just hear nothing and end.
    async def hears_nothing(sock, n):
        raise OSError("a stand-in socket receives nothing; the listener ends at once")
    monkeypatch.setattr(asyncio.get_running_loop(), "sock_recvfrom", hears_nothing)
    out = []
    await discovery.ssdp_bambu(0.05, out)
    assert sorted(binds) == [("", 1990), ("", 2021)]
    assert joins.count("10.0.0.5") == 2 and joins.count("192.168.1.23") == 2          # two ports x two adapters
    assert {(i, a) for i, a in sends} == {(ip, ("239.255.255.250", p)) for ip in ("10.0.0.5", "192.168.1.23") for p in (1990, 2021)}


def test_the_moonraker_sweep_covers_real_lan_subnets_only_on_windows(windows, monkeypatch):
    """MUTATION: sweep every adapter. The WSL switch would cost another 254 connection attempts per run for no printer."""
    import ifaddr
    monkeypatch.setattr(ifaddr, "get_adapters", lambda: PC)
    monkeypatch.setattr(advertise, "windows_lan_ipv4s", lambda: ["10.0.0.5", "192.168.1.23"])
    hosts = discovery._local_subnet_hosts()
    assert len(hosts) == 2 * 253 and "192.168.1.1" in hosts and "10.0.0.254" in hosts
    assert "192.168.1.23" not in hosts and "10.0.0.5" not in hosts, "never ourselves"
    assert not any(h.startswith("172.") for h in hosts)


def test_the_moonraker_sweep_on_a_mac_still_sweeps_every_private_adapter(monkeypatch):
    import ifaddr
    monkeypatch.setattr(hostos, "platform_name", lambda: "darwin")
    monkeypatch.setattr(ifaddr, "get_adapters", lambda: PC)
    hosts = discovery._local_subnet_hosts()
    assert any(h.startswith("172.28.80.") for h in hosts) and any(h.startswith("192.168.1.") for h in hosts)


async def test_the_moonraker_probe_finds_a_printer_answering_on_the_sweep_address(monkeypatch):
    """The real probe against a real local server standing in for a Moonraker (the sweep list is pointed at it)."""
    from aiohttp import web
    app = web.Application()

    async def info(_):
        return web.json_response({"result": {"hostname": "voron"}})
    app.router.add_get("/printer/info", info)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 7125)
    try:
        await site.start()
    except OSError:
        pytest.skip("port 7125 is in use on this machine")
    try:
        monkeypatch.setattr(discovery, "_local_subnet_hosts", lambda: ["127.0.0.1", "127.0.0.2"])
        out = []
        await discovery.probe_moonraker(3.0, out)
    finally:
        await runner.cleanup()
    hosts = {e["host"]: e for e in out}
    assert "127.0.0.1" in hosts and hosts["127.0.0.1"]["family"] == "moonraker" and hosts["127.0.0.1"]["name_hint"] == "voron"
