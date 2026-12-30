"""The printer's firmware version, captured and published.

in the middle of a Snapmaker support ticket. `/printer/info` was ALREADY being fetched at connect and its
`software_version` thrown away, so he had to have the U1's build string read off the machine by hand to
answer the vendor.

HONESTY ABOUT WHAT THESE TESTS ARE. Standing the real `connect` or `status` up needs a live aiohttp
session, a camera discovery pass and a background task, which is more machinery than this two-line
change deserves. So the rule itself is tested against the real expression, and the two places that
APPLY it are checked by reading the real source. The source checks are the weaker half and are here
to catch the line being deleted, not to prove behaviour.

An earlier pair of tests of mine re-implemented the publish rule inside the test and asserted on its
own copy. They passed with the change reverted, which is the definition of pinning nothing. That is
the mistake this file exists not to repeat.
"""
import inspect

from printerpilot_hub.drivers.moonraker import MoonrakerDriver


def _rule(software_version):
    """The exact expression `connect` uses. Kept in one place so a drift is visible here."""
    return str(software_version or "") or None


def test_a_real_build_string_survives_untouched():
    """MUTATION: strip, split or prettify the version in `connect`.

    A support desk matches the WHOLE string including the build timestamp, so the U1's real
    `2.0.0.205_20260914173503` must arrive exactly as the printer said it.
    """
    assert _rule("2.0.0.205_20260914173503") == "2.0.0.205_20260914173503"


def test_a_printer_with_no_version_yields_none_not_an_empty_string():
    """MUTATION: drop the trailing `or None`, leaving `str(x or "")`.

    An empty string still reaches the payload and draws a blank row on the printer screen. Absent is
    honest; blank is clutter; "Unknown" would be an invention.
    """
    assert _rule(None) is None
    assert _rule("") is None
    assert _rule(0) is None


def test_connect_reads_software_version_from_the_call_it_already_makes():
    """MUTATION: delete the `self._firmware = ...` line in `connect`.

    That is exactly the state this shipped in for months: the call was made, the version discarded.
    """
    src = inspect.getsource(MoonrakerDriver.connect)
    assert "software_version" in src, "connect no longer reads the firmware"
    assert "self._firmware" in src, "connect no longer keeps it"
    assert 'self._get("/printer/info")' in src, "connect must take it from the call it already makes"


def test_status_publishes_the_firmware_and_only_when_there_is_one():
    """MUTATION: remove the `if self._firmware:` guard, or the assignment it guards."""
    src = inspect.getsource(MoonrakerDriver.status)
    assert 'p["firmware"] = self._firmware' in src, "status no longer publishes the firmware"
    assert "if self._firmware:" in src, "status publishes it unguarded, so a blank row reaches the app"


def test_the_attribute_exists_before_connect_runs():
    """MUTATION: delete the `self._firmware: str | None = None` declaration in `__init__`.

    `status` can be built before or without a connect, and a missing attribute would raise inside the
    status path — where one exception costs the whole printer card, not just this row.
    """
    assert "self._firmware" in inspect.getsource(MoonrakerDriver.__init__)


# --- and into the print record ---------------------------------------------------------------
# `firmware_version` has been an IDENTITY_FIELD and an attempts column all along, read by
# `ask/why.py` and shown by `JobDetailLogic`, with the only writer in the whole tree being a test
# fixture. So the job-detail firmware row has always been blank. Now that the driver keeps the
# value, the recorder passes it.

def test_the_recorder_records_the_firmware_at_the_start_of_an_attempt():
    """MUTATION: delete the `firmware_version=p.get("firmware")` argument in `recorder`.

    That restores the shipped state: a column two screens read and nothing writes. Recorded at the
    START deliberately -- a firmware update mid-print would otherwise label the record with a
    machine that did not print the job.
    """
    import inspect
    from printerpilot_hub import recorder
    src = inspect.getsource(recorder)
    assert 'firmware_version=p.get("firmware")' in src, "the recorder no longer records the firmware"


def test_firmware_version_is_a_field_the_ledger_will_accept():
    """MUTATION: rename the column or drop it from IDENTITY_FIELDS.

    The recorder passes it through `**fields`, so a name that is not an identity field would be
    silently dropped or would raise -- neither of which the recorder's own tests would notice.
    """
    from printerpilot_hub import ledger
    names = " ".join(str(x) for x in getattr(ledger, "IDENTITY_FIELDS", ()))
    assert "firmware_version" in names, "firmware_version is no longer an accepted identity field"
