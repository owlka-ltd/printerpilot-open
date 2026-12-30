"""Klipper filament load / unload macros run for most of a minute.

Moonraker answers `/printer/gcode/script` only when the script has FINISHED, and `_post` used to give up after 30 s and
report "lost contact" for a load that was working. LOAD_FILAMENT ~45 s, UNLOAD_FILAMENT tens of seconds.

These drive the real `_post` with a fake session that records the timeout it was given.
"""
import asyncio

from printerpilot_hub.drivers import moonraker as m


class _Resp:
    status = 200

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class _Session:
    def __init__(self):
        self.timeouts = []

    def post(self, url, json=None, timeout=None):
        self.timeouts.append(timeout.total)
        return _Resp()


def _driver():
    d = m.MoonrakerDriver.__new__(m.MoonrakerDriver)
    d._session = _Session()
    d.base = "http://printer"
    d.held = lambda: False
    return d


def test_post_default_stays_thirty_seconds():
    d = _driver()
    asyncio.run(d._post("/printer/gcode/script", {"script": "M117 hi"}))
    assert d._session.timeouts == [30]


def test_post_takes_a_longer_timeout():
    d = _driver()
    asyncio.run(d._post("/printer/gcode/script", {"script": "x"}, timeout_s=m.LONG_MACRO_S))
    assert d._session.timeouts == [m.LONG_MACRO_S]


def test_the_two_filament_commands_are_long_and_nothing_else_is():
    assert m.LONG_MACRO_WORDS == {"LOAD_FILAMENT", "UNLOAD_FILAMENT"}
    assert m.LONG_MACRO_S > 60


def test_send_uses_the_long_timeout_for_load_lines_only():
    """Reads the real `send` source: the gcode path must pick the long timeout from the command word."""
    import inspect
    src = inspect.getsource(m.MoonrakerDriver.send)
    assert "LONG_MACRO_WORDS" in src and "timeout_s=wait" in src
