"""The credential filter for printer configuration. TRUE POSITIVES ONLY: an option NAMED like a credential that carries a value is
hidden, by name, and everything else is sent as it is. The negative tests matter as much as the positive ones: the first design hid
`[authorization]` and protected nothing.

Every secret below is invented. Each test names the MUTATION that must make it fail."""
import logging

import pytest

from printerpilot_hub import redact
from printerpilot_hub.redact import (RedactionError, describe_hidden, has_value, key_is_sensitive, redact_config, redact_gcode,
                                     redact_variable)

PW = "hunter2-wifi-pass"
API = "Zq81xkd9Aa77Pq02Lm55Rt"
SECRETS = [PW, API, "s3cretSpoolman99", "bob:pw99", "ghp_live_value_1", "obicoTok123"]

CFG = f"""\
[mcu]
serial: /dev/serial/by-id/usb-Klipper_stm32-1234

[spoolman]
server: http://192.168.50.5:7912
api_key: s3cretSpoolman99

[obico]
auth_token: obicoTok123
url: https://app.obico.io/hooks/public-looking

[wifi_helper]
ssid: HomeNetwork
password = {PW}

[authorization]
trusted_clients:
    192.168.50.0/16
    127.0.0.0/8
force_logins: True

[gcode_macro NOTIFY]
variable_note: 'hello'
gcode:
  M117 Done
  RUN_SHELL_COMMAND CMD=curl PARAMS="-H 'X-Api-Key: {API}' http://localhost/x"
  _TOOLHEAD_PARK_PAUSE_CANCEL
  RESUME_BASE
"""


def gone(text: str, *secrets: str) -> None:
    for s in secrets:
        assert s not in text, f"a credential reached the output: {s[:6]}..."


# ------------------------------------------------------------------------------------------------ what is hidden
def test_a_credential_named_option_with_a_value_is_hidden_and_named():
    """MUTATION: empty _SUBSTRINGS in redact.py and every secret below survives."""
    r = redact_config(CFG)
    gone(r.text, PW, API, "s3cretSpoolman99", "obicoTok123")
    names = {(h["option"], h["where"]) for h in r.hidden}
    assert ("api_key", "[spoolman]") in names and ("auth_token", "[obico]") in names and ("password", "[wifi_helper]") in names
    assert any(o == "X-Api-Key" for o, _ in names)                      # the one written inside a curl header in a macro


def test_nothing_else_is_touched():
    """The point of the correction. MUTATION: re-add a hide-by-shape rule (links, e-mail, long strings, ssid, serial, section
    names) and one of these goes missing."""
    t = redact_config(CFG).text
    for keep in ("[authorization]", "trusted_clients:", "192.168.50.0/16", "force_logins: True", "ssid: HomeNetwork",
                 "serial: /dev/serial/by-id/usb-Klipper_stm32-1234", "url: https://app.obico.io/hooks/public-looking",
                 "server: http://192.168.50.5:7912", "M117 Done", "_TOOLHEAD_PARK_PAUSE_CANCEL", "RESUME_BASE",
                 "variable_note: 'hello'", "[wifi_helper]"):
        assert keep in t, keep


def test_a_line_that_cannot_be_classified_is_sent_not_dropped():
    """FAIL OPEN, deliberately. MUTATION: drop unclassifiable lines again and this fails."""
    out = redact_config("[x]\nok: 1\n!!! free text here ???\nplain words\n").text
    assert "!!! free text here ???" in out and "plain words" in out and "ok: 1" in out


def test_long_lines_and_token_shaped_strings_are_not_hidden_by_shape():
    """MUTATION: re-add the long-string rule and an ordinary long identifier or a hash is hidden."""
    long = "a1b2c3d4" * 40
    t = f"[x]\nfingerprint: {long}\n"
    assert long in redact_config(t).text
    assert "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08" in redact_gcode(
        "M118 9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08").text


def test_an_empty_or_template_value_is_not_a_credential():
    """From the real printer: Obico's macros have `variable_one_time_passcode: ''` and print `{one_time_passcode}`. Hiding those
    is a false positive. MUTATION: drop has_value() and the three assertions fail."""
    t = ("[gcode_macro O]\nvariable_one_time_passcode: ''\ngcode:\n"
         "  {action_respond_info('Obico one_time_passcode: {one_time_passcode}')}\n  {% if one_time_passcode != '' %}\n")
    r = redact_config(t)
    assert r.text == t.rstrip("\n") and r.hidden == []
    assert not has_value("''") and not has_value("{x}") and not has_value("") and has_value("abc")


def test_a_credential_option_with_no_value_is_left_alone():
    r = redact_config("[x]\npassword:\napi_key =\n")
    assert r.hidden == [] and "password:" in r.text


def test_a_value_on_the_lines_below_is_hidden_with_it():
    """MUTATION: drop the in_value state and the continuation leaks."""
    t = "[x]\npassword:\n    line-one-secret\n    line-two-secret\nnext_key: 5\n"
    r = redact_config(t)
    gone(r.text, "line-one-secret", "line-two-secret")
    assert "next_key: 5" in r.text and r.hidden == [{"option": "password", "where": "[x]"}]


@pytest.mark.parametrize("line", [
    "RUN_SHELL_COMMAND CMD=curl PARAMS=\"-H 'X-Api-Key: " + API + "'\"",
    "curl -H 'Authorization: Bearer " + API + "' http://localhost/x",
    "curl -u bob:pw99 http://localhost/x", "curl --user bob:pw99 http://localhost/x",
    "wget --header='X-Token: " + API + "' http://localhost/x",
    "SET_GCODE_VARIABLE MACRO=cfg VARIABLE=api_key VALUE=" + API,
    "{% set password = '" + PW + "' %}", "M118 token=" + API, "M118 Bearer " + API,
])
def test_a_credential_written_inline_in_gcode_is_hidden(line):
    """MUTATION: remove _INLINE, _AUTH_HEADER, _BEARER, _CURL_USER or _SET_VALUE (each line needs a different one)."""
    r = redact_gcode(line, "in macro X")
    gone(r.text, PW, API, "bob:pw99")
    assert r.hidden and all(h["where"] == "in macro X" for h in r.hidden)


def test_ordinary_gcode_is_unchanged():
    for ok in ("variable_bed_mesh_calibrate_target_temp_65", "/home/sovol/printer_data/config/Macro.cfg", "G1 X10.5 Y200 F7800",
               "SET_HEATER_TEMPERATURE HEATER=extruder TARGET=210", "# basic setup, then the key point", "M117 token of thanks"):
        r = redact_gcode(ok)
        assert r.text == ok and r.hidden == [], ok


def test_a_private_key_block_is_hidden_including_its_middle():
    """MUTATION: only drop the BEGIN line and the body leaks."""
    t = "[x]\nnote: hi\n-----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBgkq\nbodybody\n-----END PRIVATE KEY-----\nafter: 1\n"
    r = redact_config(t)
    gone(r.text, "MIIEvQIBADANBgkq", "bodybody")
    assert redact.KEY_BLOCK in r.text and "after: 1" in r.text and r.hidden[0]["option"] == "private key"


@pytest.mark.parametrize("k,expect", [("password", True), ("wifi_password", True), ("apiKey", True), ("API_KEY", True),
                                      ("auth_token", True), ("client_secret", True), ("webhook_url", True), ("psk", True),
                                      ("passphrase", True), ("access_key", True), ("authorization", True),
                                      ("ssid", False), ("serial", False), ("user", False), ("login", False), ("email", False),
                                      ("key", False), ("monkey", False), ("homing_speed", False), ("trusted_clients", False),
                                      ("pause_park", False), ("filament_sensor_print", False)])
def test_which_option_names_are_credential_names(k, expect):
    """MUTATION: widen _WORDS to include user/login/serial/ssid/key and the False rows fail."""
    assert key_is_sensitive(k) is expect


# ------------------------------------------------------------------------------------------------ never silent
def test_what_was_hidden_is_reported_by_name_and_never_by_value():
    """MUTATION: put the value in the note, or return no `hidden`."""
    r = redact_config(CFG)
    note = describe_hidden(r.hidden)
    assert "api_key [spoolman]" in note and "auth_token [obico]" in note and "include them" in note
    gone(note, *SECRETS)
    assert all(set(h) == {"option", "where"} for h in r.hidden)
    assert describe_hidden([]) is None


# ------------------------------------------------------------------------------------------------ include them anyway
def test_asked_to_include_secrets_nothing_is_hidden():
    """It is their printer. MUTATION: ignore `reveal`."""
    r = redact_config(CFG, reveal=True)
    assert r.text == CFG and r.hidden == []
    assert PW in r.text and API in r.text
    assert redact_gcode("password: x", reveal=True).text == "password: x"
    assert redact_variable("api_key", "abc", reveal=True) == ("abc", [])


# ------------------------------------------------------------------------------------------------ variables
def test_a_credential_variable_is_hidden_by_name_when_it_holds_a_value():
    """MUTATION: skip key_is_sensitive in redact_variable."""
    assert redact_variable("variable_api_key", API, "in macro X") == (redact.REMOVED, [{"option": "variable_api_key", "where": "in macro X"}])
    assert redact_variable("park_x", -2) == ("-2", [])
    assert redact_variable("variable_api_key", "''") == ("''", [])


# ------------------------------------------------------------------------------------------------ the one fail-closed case
def test_a_fault_in_the_filter_sends_nothing_and_the_text_is_not_in_the_error(monkeypatch):
    """A bug is the one place "no" is right. MUTATION: let the exception propagate with its message, or return partial text."""
    def boom(line, where=""):
        raise ValueError("leaked " + PW)
    monkeypatch.setattr(redact, "redact_line", boom)
    for fn, text in ((redact_gcode, "M117 " + PW), (redact_config, "[x]\nk: v " + PW)):
        with pytest.raises(RedactionError) as ei:
            fn(text)
        assert PW not in str(ei.value) and PW not in repr(ei.value) and ei.value.__cause__ is None
    with pytest.raises(RedactionError):
        redact_variable("v", "x")


def test_redaction_logs_nothing(caplog):
    """MUTATION: add a log line carrying the text and this fails."""
    with caplog.at_level(logging.DEBUG):
        redact_config(CFG)
        redact_gcode("password: " + PW)
    assert caplog.records == []


def test_redaction_is_stable_on_its_own_output():
    once = redact_config(CFG).text
    assert redact_config(once).text == once


# ------------------------------------------------------------------------------------------------ a credential inside a VALUE
def test_a_notifier_link_with_a_bot_token_is_hidden_whatever_the_option_is_called():
    """The option name `url` is innocent, so the name rule never fires; the value is the secret. MUTATION: remove _NOTIFY_URL
    and the notifier-section rule and the token survives."""
    for t in ("[notifier x]\nurl: tgram://123456:AAH-bottoken/chat\n", "[mcu]\nurl: tgram://123456:AAH-bottoken/chat\n",
              "[mcu]\nlink: discord://webhookid/webhooktoken\n"):
        r = redact_config(t)
        gone(r.text, "AAH-bottoken", "webhooktoken", "123456:")
        assert r.hidden


def test_every_value_in_a_notifier_section_is_hidden_and_named():
    """MUTATION: drop in_notifier."""
    r = redact_config("[notifier home]\nurl: https://example.com/hook/abc\nevents: started\nbody: x\n  more-token-lines\n[server]\nport: 7125\n")
    gone(r.text, "example.com", "more-token-lines")
    assert "port: 7125" in r.text and {h["option"] for h in r.hidden} >= {"url", "events", "body"}


def test_a_password_in_the_userinfo_of_a_link_is_hidden_and_the_address_still_reads():
    """`[mqtt] url: mqtt://bob:pw123@broker/`. MUTATION: remove _USERINFO."""
    r = redact_config("[mqtt]\nurl: mqtt://bob:pw123@broker/\naddress: bob:pw123@broker:1883\n")
    gone(r.text, "pw123")
    assert "mqtt://bob:" in r.text and "@broker/" in r.text and "@broker:1883" in r.text
    assert {"password in a link", "password in address"} <= {h["option"] for h in r.hidden}
    gone(redact_gcode("curl https://u:pw123@h/x").text, "pw123")


def test_ordinary_links_and_addresses_are_still_untouched():
    """The correction must not become the eager filter again. MUTATION: hide every URL."""
    t = "[spoolman]\nserver: http://192.168.50.5:7912\nurl: https://github.com/Sovol3d/klipper\naddress: broker.local:1883\n"
    r = redact_config(t)
    assert r.text == t.rstrip("\n") and r.hidden == []


# A LITERAL list, not redact._NOTIFY_SCHEMES: parametrising over the thing under test deletes the case along with the entry.
PINNED_SCHEMES = ("tgram", "discord", "slack", "pover", "pushover", "pbul", "ifttt", "mailgun", "mailto", "mailtos", "matrix",
                  "matrixs", "msteams", "twilio", "sns", "ntfy", "ntfys", "gotify", "gotifys", "json", "jsons", "form", "forms",
                  "xml", "xmls")


def test_the_pinned_list_is_the_whole_list():
    """Adding a scheme means pinning it here. MUTATION: add one to _NOTIFY_SCHEMES without a case below."""
    assert set(redact._NOTIFY_SCHEMES) == set(PINNED_SCHEMES)


@pytest.mark.parametrize("scheme", PINNED_SCHEMES)
def test_every_notification_scheme_is_pinned_individually(scheme):
    """Outside a [notifier] section, each scheme's link body is hidden. MUTATION: drop any one entry from _NOTIFY_SCHEMES and
    exactly that parametrised case fails."""
    for text in (f"[mcu]\nurl: {scheme}://tok123:SECRETbody/chat\n", f"M118 {scheme.upper()}://tok123:SECRETbody/chat"):
        out = redact_config(text).text if text.startswith("[") else redact_gcode(text).text
        gone(out, "SECRETbody", "tok123")
        assert f"{scheme}://{redact.REMOVED}".lower() in out.lower()
