"""web_research and the printer-host hook. The hook is what stops a web fetch, shell command or MCP call from being an
unguarded printer command (Moonraker accepts G-code on a plain GET).

MUTATION lines say what to break to see each test fail."""
import json
import subprocess
import sys

from printerpilot_hub.chat import printer_host_hook as hook
from printerpilot_hub.chat import web_tool
from printerpilot_hub.chat.tools import ChatToolContext
from printerpilot_hub.llm.errors import ProviderError
from printerpilot_hub.llm.providers.claude_cli import ClaudeCLIProvider

ENTRIES = [{"id": "sv", "host": "sv08.example.lan"}, {"id": "u1", "host": "192.168.50.50"},
           {"id": "a1", "host": "10.0.0.7:8883"}]
BLOCKED = hook.build_blocklist(ENTRIES, resolve=False)


def deny(tool, **inp):
    return hook.decide({"tool_name": tool, "tool_input": inp}, BLOCKED)


def test_webfetch_to_a_printer_or_the_lan_is_refused_with_the_route():
    """MUTATION: return None at the top of the WebFetch branch."""
    for url in ("http://192.168.50.50/printer/gcode/script?script=G28", "http://sv08.example.lan:7125/server/info",
                "http://10.0.0.7/", "http://printer.local/", "http://localhost:7125/", "http://[::1]/",
                "http://100.101.102.103/"):
        why = deny("WebFetch", url=url)
        assert why and "printer_command" in why, url


def test_webfetch_to_the_internet_passes():
    """MUTATION: treat every host as local in `_resolves_local`."""
    assert deny("WebFetch", url="https://8.8.8.8/") is None
    assert deny("WebSearch", query="klipper release") is None


def test_shell_and_mcp_aimed_at_a_printer_are_refused_but_ordinary_ones_pass():
    """MUTATION: drop the address check or the port check in `_mentions`."""
    assert deny("Bash", command="curl http://192.168.50.50/printer/info")
    assert deny("Bash", command="ssh pi@sv08.example.lan")
    assert deny("Bash", command="curl http://somewhere:7125/printer/gcode/script")
    assert deny("mcp__other__fetch", url="http://192.168.50.50/x")
    assert deny("Bash", command="ls ~/Documents/PrinterPilot") is None
    assert deny("Bash", command="echo 192.168.50.500") is None            # a different number, not the printer
    assert deny("mcp__pp__printer_command", printer_id="u1", host="192.168.50.50") is None   # the safe route itself
    assert deny("Read", file_path="/etc/hosts") is None


LOGINS = hook.build_blocklist(ENTRIES, resolve=False, logins=True)


def login(command, idle=lambda host: True):
    return hook.decide({"tool_name": "Bash", "tool_input": {"command": command}}, LOGINS, idle)


def test_the_owners_chat_can_work_on_a_printers_own_files_and_software():
    """A fix inside a printer once went to Owlka because this hook refused every login.
    MUTATION: drop the ``logins`` branch in ``decide`` -> red. It names what is refused, never what is allowed."""
    def busy(host):
        raise AssertionError("reading or copying needs no state check")
    for c in ("ssh pi@sv08.example.lan 'tail -50 printer_data/logs/klippy.log'",
              "scp fix.py pi@sv08.example.lan:klipper/klippy/extras/probe_eddy_current.py",
              "rsync -a pi@192.168.50.50:klipper/ ~/Documents/PrinterPilot/Workshop/klipper/",
              "ssh pi@sv08.example.lan \"grep -n 'shutdown' klippy.log\"",
              "ssh pi@sv08.example.lan 'grep -c FIRMWARE_RESTART klippy.log'",
              "ssh pi@sv08.example.lan 'systemctl status klipper'",
              "curl -s http://192.168.50.50:7125/printer/objects/query?print_stats",
              "curl -s http://192.168.50.50:7125/server/files/logs/klippy.log -o k.log",
              "curl -F file=@printer.cfg -F root=config http://192.168.50.50:7125/server/files/upload",
              "scp pi@sv08.example.lan:printer_data/gcodes/dragon.gcode /tmp/",
              "ssh pi@sv08.example.lan 'ls -t printer_data/gcodes/*.gcode | head'",
              "ssh pi@sv08.example.lan \"grep -A 5 'shutdown' klippy.log\"",
              "ssh pi@sv08.example.lan \"grep -n -B 20 'firmware_restart' klippy.log\"",
              "ssh pi@sv08.example.lan \"grep -rn -m 1 'SDCARD_PRINT_FILE' printer_data/config\"",
              "ssh pi@sv08.example.lan 'echo FIRMWARE_RESTART'",
              "ssh pi@sv08.example.lan 'cat klipper/scripts/flash_usb.py | head'",
              "ssh pi@sv08.example.lan 'grep flash_usb klipper/Makefile'",
              "ssh pi@sv08.example.lan 'cd klipper && git grep -n firmware_restart'",
              "ssh pi@sv08.example.lan 'git -C klipper log --oneline --grep=emergency_stop'",
              "ssh pi@sv08.example.lan \"find klipper -name '*.py' | xargs grep -n SDCARD_PRINT_FILE\"",
              "ssh pi@sv08.example.lan \"sed -n '/firmware_restart/,+5p' printer_data/logs/klippy.log\"",
              "ssh pi@sv08.example.lan 'cat > fix.py' <<'E'\nself.gcode.run_script('FIRMWARE_RESTART')\nE",
              "ssh pi@sv08.example.lan 'journalctl -u klipper | grep reboot'",
              "ssh pi@sv08.example.lan 'tail -f klippy.log' & sleep 5; kill %1",
              "curl -s http://192.168.50.50:7125/machine/device_power/devices",
              "python3 read_logs.py --host 192.168.50.50"):
        assert login(c, busy) is None, c
    for ev in ({"tool_name": "WebFetch", "tool_input": {"url": "http://192.168.50.50:7125/printer/info"}},
               {"tool_name": "mcp__other__fetch", "tool_input": {"url": "http://192.168.50.50/x"}}):
        assert hook.decide(ev, LOGINS, busy) is None, ev
    assert login("ssh pi@sv08.example.lan 'sudo systemctl restart klipper'") is None


def test_a_login_never_restarts_a_printer_that_is_printing_or_unreadable():
    """MUTATION: return None for either state in ``_owner_step`` -> red. The host asked about is the one named."""
    for c in ("ssh pi@sv08.example.lan 'sudo systemctl restart klipper'", "ssh pi@sv08.example.lan sudo reboot",
              "ssh pi@sv08.example.lan reboot", "ssh pi@sv08.example.lan 'cd klipper; pkill -f klippy'",
              "ssh sv08.example.lan reboot", "ssh pi@sv08.example.lan -t reboot",
              "ssh pi@sv08.example.lan 'bash -lc \"sudo systemctl restart klipper\"'",
              "ssh pi@sv08.example.lan bash -lc 'sudo reboot'",
              "ssh pi@sv08.example.lan 'sudo su -c \"systemctl restart klipper\"'",
              "ssh pi@sv08.example.lan 'pgrep -f klippy | xargs kill -9'",
              "ssh pi@sv08.example.lan \"ps aux | grep klippy | awk '{print \\$2}' | xargs sudo kill\"",
              "ssh -t sv08.example.lan shutdown -h now", "sshpass -e ssh -o PubkeyAuthentication=no pi@sv08.example.lan reboot",
              "ssh -p 22 pi@sv08.example.lan 'grep x k.log' && ssh pi@sv08.example.lan 'sudo -n reboot'",
              "ssh pi@sv08.example.lan \"bash -c 'systemctl stop klipper'\"",
              "ssh pi@sv08.example.lan 'cd klipper && ./scripts/flash-sdcard.sh /dev/ttyAMA0 btt-octopus'",
              "ssh pi@sv08.example.lan 'python3 katapult/scripts/flashtool.py -f k.bin'",
              "curl -X POST 'http://sv08.example.lan:7125/machine/device_power/off?printer'",
              "ssh pi@sv08.example.lan 'sudo service klipper restart'", "ssh pi@sv08.example.lan 'cd klipper && make flash'",
              "ssh pi@sv08.example.lan <<'E'\nsudo systemctl stop klipper\nE",
              "curl -X POST 'http://sv08.example.lan:7125/machine/services/restart?service=klipper'"):
        asked = []

        def printing(host, asked=asked):
            asked.append(host)
            return False
        assert "printing or paused" in (login(c, printing) or ""), c
        assert asked == ["sv08.example.lan"], c
        assert "could not be read" in (login(c, lambda h: None) or ""), c


def test_every_printer_a_command_names_is_checked():
    """MUTATION: ask only about the first printer named -> the printing one loses its print, red."""
    for c in ("for h in 192.168.50.50 sv08.example.lan; do ssh pi@$h 'sudo systemctl restart klipper'; done",
              "scp pi@192.168.50.50:x.cfg /tmp/ && ssh pi@sv08.example.lan 'sudo systemctl restart klipper'"):
        for printing in ("192.168.50.50", "sv08.example.lan"):
            assert "printing or paused" in (login(c, lambda h, p=printing: h != p) or ""), (c, printing)
    assert "put_file_on_printer" in login("scp pi@192.168.50.50:a.cfg /tmp/ && scp a.gcode pi@sv08.example.lan:gcodes/")


def test_who_may_log_in_follows_the_person_asking(tmp_path):
    """One process can outlive a change of developer status. MUTATION: make ``set_logins`` do nothing -> red."""
    f = tmp_path / "b.json"
    hook.write_blocklist(f, [], logins=True)
    hook.set_logins(f, False)
    assert json.loads(f.read_text())["logins"] is False
    f.write_text("{broken")
    hook.set_logins(f, True)
    assert f.read_text() == "{broken"


def test_a_login_never_carries_gcode_or_a_print_control():
    """MUTATION: drop the ``_CONTROL`` or ``_BAMBU_COMMANDS`` check -> red."""
    for c in ("ssh pi@sv08.example.lan 'curl localhost:7125/printer/gcode/script?script=G28'",
              "ssh pi@sv08.example.lan 'curl localhost/printer/gcode/script?script=G28'",
              "ssh pi@sv08.example.lan 'echo G28 > /tmp/printer'",
              "ssh pi@sv08.example.lan 'echo M24 > printer_data/comms/klippy.serial'",
              "ssh pi@sv08.example.lan 'echo G28 | tee /tmp/printer'",
              "ssh pi@sv08.example.lan <<'E'\ncurl -s localhost:7125/printer/gcode/script?script=G28\nE",
              "python3 - <<'E'\nurlopen('http://192.168.50.50:7125/printer/gcode/script?script=G28')\nE",
              "curl -X POST http://192.168.50.50:7125/server/job_queue/start",
              "watch -n 5 curl http://192.168.50.50:7125/printer/print/cancel",
              "curl -X POST http://192.168.50.50:7125/printer/print/start?filename=x.gcode",
              "curl http://192.168.50.50:7125/printer/emergency_stop", "curl -X POST 192.168.50.50:7125/printer/restart",
              "curl http://192.168.50.50:7125/api/printer/command --json '{\"commands\": [\"G28\"]}'",
              "mosquitto_pub -h 10.0.0.7 -p 8883 -t device/x/request -m '{}'"):
        why = login(c)
        assert why and "printer_command" in why, c
    web = {"tool_name": "WebFetch", "tool_input": {"url": "http://192.168.50.50/printer/gcode/script?script=G28"}}
    assert "printer_command" in hook.decide(web, LOGINS, lambda h: True)


def test_a_print_file_only_reaches_a_printer_through_the_checked_way():
    """The 50 C bed floor and the preflight are in put_file_on_printer; a copy over a login skips them.
    MUTATION: drop ``_puts_a_print_file`` -> red."""
    for c in ("scp cold.gcode pi@sv08.example.lan:printer_data/gcodes/", "rsync -a a.gcode pi@192.168.50.50:gcodes/",
              "cat a.gcode | ssh pi@sv08.example.lan 'cat > gcodes/a.gcode'",
              "curl -F file=@a.gcode http://192.168.50.50:7125/server/files/upload",
              "curl -k -T plate.gcode.3mf ftps://bblp:x@10.0.0.7:990/",
              # MUTATION: drop ``_PRINT_FOLDER`` from ``_a_print`` -> a folder of slices skips both checks, red.
              "rsync -av out/ pi@sv08.example.lan:printer_data/gcodes/", "scp -r out pi@sv08.example.lan:printer_data/gcodes",
              "sftp pi@sv08.example.lan:printer_data/gcodes <<'E'\nput -r out\nE",
              "tar c out | ssh pi@sv08.example.lan 'tar x -C printer_data/gcodes'",
              "scp -r out pi@sv08.example.lan:/tmp/ && ssh pi@sv08.example.lan 'mv /tmp/out ~/printer_data/gcodes/'",
              "ssh pi@sv08.example.lan 'cd printer_data/gcodes && wget http://example.com/a.gcode'",
              # MUTATION: drop ``_OCTOPRINT`` -> Moonraker's other upload passes, and print=true starts it, red.
              "curl -F file=@a.gcode http://192.168.50.50:7125/api/files/local",
              "curl -sF file=@a.gcode http://192.168.50.50:7125/api/files/local",
              "curl -ksT plate.gcode.3mf ftps://bblp:x@10.0.0.7:990/",
              "curl -F print=true -F file=@a.gcode http://192.168.50.50:7125/api/files/local",
              "python3 - <<'E'\nrequests.post('http://192.168.50.50:7125/api/files/local', files={'file': f})\nE"):
        assert "put_file_on_printer" in (login(c) or ""), c


def test_a_print_file_is_only_deleted_the_way_that_asks_him():
    """In any state. MUTATION: drop DELETES from ``_owner_step`` -> red."""
    for c in ("ssh pi@sv08.example.lan 'rm printer_data/gcodes/a.gcode'",
              "ssh pi@sv08.example.lan 'rm -rf ~/printer_data/gcodes/*'",
              "ssh pi@sv08.example.lan 'cd printer_data/gcodes && rm -f *'",
              "ssh pi@sv08.example.lan \"find printer_data/gcodes -name '*.gcode' | xargs rm\"",
              "ssh pi@sv08.example.lan 'find printer_data/gcodes -mtime +30 -delete'",
              "ssh pi@sv08.example.lan 'find printer_data/gcodes -mtime +30 -exec rm {} +'",
              "curl -X DELETE http://192.168.50.50:7125/server/files/gcodes/a.gcode",
              "curl -sX DELETE http://192.168.50.50:7125/server/files/gcodes/a.gcode",
              "curl -sSX DELETE http://192.168.50.50:7125/server/files/gcodes/a.gcode",
              "curl -X DELETE 'http://192.168.50.50:7125/server/files/directory?path=gcodes/old&force=true'",
              "sftp pi@sv08.example.lan <<'E'\nrm printer_data/gcodes/a.gcode\nE"):
        assert "delete_file" in (login(c) or ""), c


def test_working_near_the_print_folder_is_not_stopped():
    """Reads, copies OFF the printer, renames, and its other files. MUTATION: match ``gcodes`` anywhere in the command -> red."""
    for c in ("rsync -av pi@sv08.example.lan:printer_data/gcodes/ ~/Documents/PrinterPilot/print_archive/",
              "scp -r pi@sv08.example.lan:printer_data/gcodes /tmp/", "ssh pi@sv08.example.lan 'ls -la printer_data/gcodes/'",
              "ssh pi@sv08.example.lan 'cd printer_data/gcodes && head -100 a.gcode > /tmp/head.txt'",
              "ssh pi@sv08.example.lan 'cd ~/printer_data/gcodes && ls -la > ~/list.txt'",
              "ssh pi@sv08.example.lan 'cd ~/printer_data/gcodes && grep -h M140 *.gcode > ~/beds.txt'",
              "ssh pi@sv08.example.lan 'cd ~/printer_data/gcodes && unzip -l plates.zip'",
              "curl -fsSL http://192.168.50.50:7125/api/files/local",
              "ssh pi@sv08.example.lan 'tar c -C printer_data/gcodes .' > /tmp/prints.tar",
              "ssh pi@sv08.example.lan 'cd printer_data/gcodes && mv a.gcode b.gcode'",
              "ssh pi@sv08.example.lan 'rm printer_data/config/old.cfg'", "ssh pi@sv08.example.lan 'rm /tmp/copy.py'",
              "ssh pi@sv08.example.lan 'cd printer_data/gcodes && rm /tmp/head.txt /tmp/a.gcode'",
              "curl -X DELETE 'http://192.168.50.50:7125/server/files/directory?path=config/old&force=true'",
              "scp pi@sv08.example.lan:printer_data/gcodes/a.gcode /tmp/ && rm /tmp/a.gcode",
              "sftp pi@sv08.example.lan <<'E'\nget printer_data/gcodes/a.gcode\nE",
              "rsync -av klipper/ pi@sv08.example.lan:klipper/", "curl -s http://192.168.50.50:7125/api/files/local",
              "curl -s 'http://192.168.50.50:7125/server/files/list?root=gcodes'",
              "curl -s http://192.168.50.50:7125/server/files/gcodes/delete-me.gcode -o /tmp/x.gcode",
              "curl -X DELETE http://192.168.50.50:7125/server/files/config/old.cfg"):
        assert login(c) is None, c


def test_a_customers_chat_still_cannot_log_in():
    """MUTATION: default ``logins`` to True -> red."""
    assert deny("Bash", command="ssh pi@sv08.example.lan ls")


def test_whether_it_is_printing_is_read_from_the_printer(monkeypatch):
    """MUTATION: treat an unknown state, or a printer that does not answer, as idle -> red."""
    def answers(query, info=None):
        monkeypatch.setattr(hook, "_get_json", lambda url: query if "objects" in url else info)
        return hook.not_printing("x")

    def st(print_state, klippy="ready"):
        return {"status": {"print_stats": {"state": print_state}, "webhooks": {"state": klippy}}}
    assert answers(st("printing")) is False and answers(st("paused")) is False
    assert answers(st("standby")) is True and answers(st("complete")) is True
    assert answers(st("printing", "shutdown")) is True
    assert answers(st("odd")) is None and answers(None) is None
    assert answers(None, {"klippy_state": "error"}) is True and answers(None, {"klippy_state": "disconnected"}) is None


def test_an_unreadable_printer_list_fails_closed(tmp_path):
    """MUTATION: make `main` fall back to an empty blocklist when the file cannot be read."""
    ev = json.dumps({"tool_name": "WebFetch", "tool_input": {"url": "http://192.168.50.50/"}})
    out = subprocess.run([sys.executable, hook.__file__, str(tmp_path / "missing.json")], input=ev,
                         capture_output=True, text=True, check=True).stdout
    d = json.loads(out)["hookSpecificOutput"]
    assert d["permissionDecision"] == "deny" and "could not be read" in d["permissionDecisionReason"]
    ev2 = json.dumps({"tool_name": "Read", "tool_input": {"file_path": "/x"}})
    out2 = subprocess.run([sys.executable, hook.__file__, str(tmp_path / "missing.json")], input=ev2,
                          capture_output=True, text=True, check=True).stdout
    assert out2.strip() == ""                                            # other tools are not this hook's business


def test_the_hook_runs_standalone_from_a_foreign_cwd(tmp_path):
    """Claude runs it from a temp dir where the hub package is not importable. MUTATION: import the hub package in it."""
    bl = tmp_path / "b.json"
    hook.write_blocklist(bl, ENTRIES)
    ev = json.dumps({"tool_name": "Bash", "tool_input": {"command": "curl 192.168.50.50"}})
    out = subprocess.run([sys.executable, "-I", hook.__file__, str(bl)], input=ev, cwd=tmp_path,
                         capture_output=True, text=True, check=True).stdout
    assert json.loads(out)["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_settings_wire_the_hook_to_webfetch_bash_and_mcp(tmp_path):
    s = web_tool.hook_settings(tmp_path / "b.json")
    [entry] = s["hooks"]["PreToolUse"]
    assert entry["matcher"] == "WebFetch|Bash|mcp__.*"
    assert str(web_tool.HOOK_PATH) in entry["hooks"][0]["command"] and str(tmp_path / "b.json") in entry["hooks"][0]["command"]


class Printers:
    entries = {e["id"]: e for e in ENTRIES}


class FakeClaude(ClaudeCLIProvider):
    def __init__(self, answer="Klipper v0.13.0. Source: https://www.klipper3d.org", raise_=None):
        self.answer, self.raise_, self.calls = answer, raise_, []

    async def run_agent(self, question, *, system, extra, cwd, timeout):
        settings_path = extra[extra.index("--settings") + 1]
        self.calls.append(json.loads(open(settings_path).read()))
        blocked = json.loads(open(self.calls[-1]["hooks"]["PreToolUse"][0]["hooks"][0]["command"].split()[-1].strip("'")).read())
        self.calls[-1]["blocked"] = blocked
        if self.raise_:
            raise self.raise_
        return self.answer


async def test_web_research_hands_the_subprocess_this_hubs_printers_and_marks_the_answer_unmeasured():
    """MUTATION: build the blocklist from an empty list in `_research`."""
    p = FakeClaude()
    r = await web_tool.WEB_RESEARCH.run(ChatToolContext(printers=Printers(), executor=None, provider=p),
                                        {"question": "latest klipper"})
    assert r.ok and "not measured" in r.message and not r.observations
    assert "192.168.50.50" in p.calls[0]["blocked"]["addresses"] and "sv08.example.lan" in p.calls[0]["blocked"]["names"]


async def test_web_research_says_so_when_it_cannot():
    r = await web_tool.WEB_RESEARCH.run(ChatToolContext(printers=Printers(), executor=None, provider=object()),
                                        {"question": "latest klipper"})
    assert not r.ok and "Claude" in r.message
    p = FakeClaude(raise_=ProviderError("Claude took too long to answer."))
    r = await web_tool.WEB_RESEARCH.run(ChatToolContext(printers=Printers(), executor=None, provider=p),
                                        {"question": "latest klipper"})
    assert not r.ok and "too long" in r.message and "do not invent" in r.message


def test_web_research_gives_claude_only_the_two_web_tools_and_a_hooks_only_settings_file(tmp_path):
    """MUTATION: add Bash to `WEB_TOOLS`, add a key beside "hooks" in `hook_settings`, or drop `--settings`."""
    ex = list(web_tool.claude_args(tmp_path / "s.json"))
    assert ex[ex.index("--tools") + 1] == "WebSearch,WebFetch"
    assert ex[ex.index("--allowedTools") + 1] == "WebSearch,WebFetch"
    assert ex[ex.index("--settings") + 1] == str(tmp_path / "s.json")
    assert not {"--mcp-config", "--resume", "--continue", "--add-dir", "--plugin-dir"} & set(ex)
    s = web_tool._prepare(tmp_path, ENTRIES)
    assert set(json.loads(s.read_text())) == {"hooks"}, "the settings file carries the printer hook and nothing else"


def test_run_agent_passes_the_callers_flags_and_time_through(monkeypatch):
    import asyncio
    seen = {}

    async def fake_run(self, prompt, system, *, extra=(), cwd=None, timeout=0):
        seen.update(extra=extra, cwd=cwd, timeout=timeout)
        return "ok"
    monkeypatch.setattr(ClaudeCLIProvider, "_run", fake_run)
    prov = object.__new__(ClaudeCLIProvider)
    asyncio.run(prov.run_agent("q", system="s", extra=("--tools", "X"), cwd="/tmp", timeout=900))
    assert seen == {"extra": ("--tools", "X"), "cwd": "/tmp", "timeout": 900}


def test_web_research_is_registered_in_a_fresh_interpreter():
    """MUTATION: drop the `web_tool` import from `chat/__init__.py`."""
    code = ("import printerpilot_hub.chat; from printerpilot_hub.chat.tools import registered_extras; "
            "print(sorted(t.name for t in registered_extras()))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
    assert "'web_research'" in out and not web_tool.WEB_RESEARCH.writes
