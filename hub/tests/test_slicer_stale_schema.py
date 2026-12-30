"""A settings list written by an OLDER generator must never be served.

Found on the user's hub: ``<data>/slicer/orca-schema-v2.4.2.json`` was written by generator 3, which recorded neither
``owner`` nor ``nocli``. ``SettingDef.settable`` is derived from those two, so every key loaded as settable (858 of
858) -- the print-host password and API key included -- and, because a generated file outranks the bundled one, that
was what the All settings screen received. The hub must notice, fall back to the bundled list (637 settable), and SAY
so.
"""
import json
import logging

import pytest

from printerpilot_hub import paths
from printerpilot_hub.slicer import manifest as M
from printerpilot_hub.slicer import schema as S
from printerpilot_hub.slicer import service as svc
from printerpilot_hub.slicer.service import SlicerService, bundled_schema_path, newest_schema_path

from test_slicer_schema import MINI
from test_slicer_server import hub  # noqa: F401  (the real-app fixture)

SECRETS = ("printhost_password", "printhost_apikey", "printhost_user", "print_host")


@pytest.fixture(autouse=True)
def _clean(monkeypatch, isolated_dirs):
    monkeypatch.delenv("PRINTERPILOT_ORCA_SCHEMA", raising=False)
    svc._warned.clear()
    # THESE PIN THE GENERATOR-STAMP GUARD with the 2.4.2 files they were written against (generator-3 file was a 2.4.2 list), so
    # the hub is set back to 2.4.2 for them (orca_choice's way-back flag). The hub slices with 2.5.1 and passes a 2.4.2 generated
    # list over for its VERSION as well; that is pinned with the switch.
    from printerpilot_hub.slicer import orca_choice
    (paths.config_dir() / orca_choice.FLAG_FILE).write_text("")


def _legacy_doc(generator_version=3):
    """The shape of the file on the user's hub: the bundled facts, minus what generator 4 added (owner, nocli, settable)."""
    doc = json.loads((svc.BUNDLED_SCHEMA_DIR / "orca-schema-v2.4.2.facts.json").read_text(encoding="utf-8"))
    doc.pop("facts_only", None)
    for k in doc["keys"].values():
        for f in ("owner", "nocli", "settable", "unsettable_class", "confident"):
            k.pop(f, None)
    if generator_version is None:
        doc.pop("generator_version")
    else:
        doc["generator_version"] = generator_version
    return doc


def _put(doc, name="orca-schema-v2.4.2.json"):
    d = paths.data_dir() / "slicer"
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text(json.dumps(doc), encoding="utf-8")
    return d / name


def test_the_legacy_shape_really_reads_as_everything_settable():
    """The premise. If this stops holding the other tests are testing a bug that no longer exists."""
    s = S.Schema.from_dict(_legacy_doc())
    assert len(s.keys) == 858 and all(d.settable for d in s.keys.values()) and s.keys["printhost_password"].settable


@pytest.mark.parametrize("gen", [3, None, 0], ids=["generator-3", "unstamped", "zero"])
def test_a_stale_or_unstamped_generated_file_is_passed_over_for_the_bundled_one(isolated_dirs, gen):
    stale = _put(_legacy_doc(gen))
    assert newest_schema_path() == bundled_schema_path() != stale
    s = SlicerService().schema()
    assert sum(d.settable for d in s.keys.values()) == 637
    for k in SECRETS:
        assert not s.keys[k].settable and s.keys[k].unsettable_class == "connection"


def test_a_file_stamped_current_but_missing_the_verdict_is_still_refused(isolated_dirs):
    """A hand-bumped stamp over old data: the check reads the data, not only the stamp."""
    _put(_legacy_doc(S.GENERATOR_VERSION))
    assert newest_schema_path() == bundled_schema_path()


def test_a_garbled_file_is_passed_over_not_crashed_on(isolated_dirs):
    (paths.data_dir() / "slicer").mkdir(parents=True)
    (paths.data_dir() / "slicer" / "orca-schema-v2.4.2.json").write_text("{not json")
    assert newest_schema_path() == bundled_schema_path()
    assert "cannot be read" in SlicerService().schema_rejections()[0]["reason"]


def test_the_skip_is_logged_and_reported_never_quiet(isolated_dirs, caplog):
    stale = _put(_legacy_doc(3))
    with caplog.at_level(logging.WARNING):
        newest_schema_path()
        newest_schema_path()
    warned = [r for r in caplog.records if "ignoring generated settings list" in r.getMessage()]
    assert len(warned) == 1 and str(stale) in warned[0].getMessage()      # once, not per request
    (rej,) = SlicerService().schema_rejections()
    assert rej["path"] == str(stale) and "generator 3" in rej["reason"]


def test_a_current_generated_file_still_wins_and_reports_nothing_skipped(isolated_dirs):
    # Current = this generator AND the OrcaSlicer the hub slices with (2.4.2 here, set back by the fixture).
    out = S.write_schema(S.build_schema(MINI, "v2.4.2"), paths.data_dir() / "slicer")
    assert newest_schema_path() == out and SlicerService().schema_rejections() == []


def test_a_stale_file_does_not_hide_a_good_one_for_this_orca(isolated_dirs):
    good = S.write_schema(S.build_schema(MINI, "v2.4.2"), paths.data_dir() / "slicer")
    _put(_legacy_doc(3), "orca-schema-v2.4.10.json")
    assert newest_schema_path() == good


def test_a_list_for_another_orca_is_never_served_however_new(isolated_dirs):
    """Previously, the newest tag won ("v2.4.10" over "v2.4.2", as versions). Now only a list for the OrcaSlicer the hub
    slices with is served: any other would make the version guard refuse every slice."""
    a = S.write_schema(S.build_schema(MINI, "v2.4.2"), paths.data_dir() / "slicer")
    S.write_schema(S.build_schema(MINI, "v2.4.10"), paths.data_dir() / "slicer")
    assert newest_schema_path() == a
    assert any("OrcaSlicer 2.4.10" in r["reason"] for r in SlicerService().schema_rejections())


def test_a_stale_operator_env_file_is_passed_over_but_a_missing_one_stays_visible(isolated_dirs, monkeypatch, tmp_path):
    mine = tmp_path / "mine.json"
    mine.write_text(json.dumps(_legacy_doc(3)))
    monkeypatch.setenv("PRINTERPILOT_ORCA_SCHEMA", str(mine))
    assert newest_schema_path() == bundled_schema_path()
    monkeypatch.setenv("PRINTERPILOT_ORCA_SCHEMA", str(tmp_path / "gone.json"))
    assert newest_schema_path() == tmp_path / "gone.json"


def test_the_manifest_does_not_call_a_refused_file_installed(isolated_dirs, tmp_path):
    _put(_legacy_doc(3), "orca-schema-v9.9.9.json")
    ms = M.ManifestStore(schema_dir=paths.data_dir() / "slicer")
    assert ms.installed_schema_version() == "v2.4.2"          # the bundled tag (set back to 2.4.2), not the refused v9.9.9


def test_the_bundled_file_passes_its_own_check():
    """A GENERATOR_VERSION bump without regenerating the bundled file would otherwise go unnoticed."""
    doc = json.loads(bundled_schema_path().read_text(encoding="utf-8"))
    assert S.untrusted_reason(doc) is None


async def test_the_route_serves_637_settable_and_names_what_it_ignored(hub, isolated_dirs):
    stale = _put(_legacy_doc(3))
    j = await (await hub.get("/v1/slicer/schema", headers=hub.h)).json()
    assert sum(1 for d in j["keys"].values() if d["settable"]) == 637
    assert j["keys"]["printhost_password"]["settable"] is False
    assert j["ignored_schemas"][0]["path"] == str(stale)


def test_an_older_stamp_is_refused_even_when_the_data_looks_complete(isolated_dirs):
    """The stamp is what protects the NEXT bump, when old and new files differ in meaning but not in shape."""
    doc = json.loads(bundled_schema_path().read_text(encoding="utf-8"))
    doc["generator_version"] = S.GENERATOR_VERSION - 1
    _put(doc)
    assert newest_schema_path() == bundled_schema_path()
