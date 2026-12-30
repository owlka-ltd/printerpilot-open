"""The blessed tuple: reading, comparing, pinning and reporting. Never upgrading."""
import json
import plistlib

import pytest

from printerpilot_hub import paths
from printerpilot_hub.slicer import manifest as M
from printerpilot_hub.slicer import orca_choice
from printerpilot_hub.slicer import intent as intent_mod
from printerpilot_hub.slicer.profiles import ProfileStore
from printerpilot_hub.slicer.schema import GENERATOR_VERSION

from slicer_helpers import make_profiles

SHA = "a" * 64


def tuple_dict(**kw):
    d = {"orca_version": "2.4.2", "orca_sha256_per_platform": {"macos": SHA}, "profiles_version": "02.04.00.16",
         "schema_version": "v2.5.1", "intent_map_version": intent_mod.load().version}
    d.update(kw)
    return d


@pytest.fixture
def ms(tmp_path):
    app = tmp_path / "Orca.app"
    (app / "Contents").mkdir(parents=True)
    (app / "Contents" / "Info.plist").write_bytes(plistlib.dumps({"CFBundleShortVersionString": "2.4.2"}))
    sdir = tmp_path / "slicerdir"
    sdir.mkdir()
    current = json.dumps({"generator_version": GENERATOR_VERSION, "keys": {"layer_height": {"settable": True}}})
    for tag in ("v2.5.1", "v2.5.10", "v2.4.2", "v2.4.10"):   # only the active version's list counts (v2.5.1 here)
        (sdir / f"orca-schema-{tag}.json").write_text(current)
    root = make_profiles(tmp_path / "profiles")
    return M.ManifestStore(app=app, profiles=ProfileStore(root), manifest_path=tmp_path / "blessed.json", schema_dir=sdir)


def write_manifest(ms, blessed, signature=None):
    doc = {"blessed": blessed}
    if signature is not None:
        doc["signature"] = signature
    ms.manifest_path.write_text(json.dumps(doc))


def test_tuple_validation_names_what_is_wrong():
    assert M.BlessedTuple.from_dict(tuple_dict()).orca_version == "2.4.2"
    for bad, msg in ((tuple_dict(orca_version=""), "orca_version"), (tuple_dict(profiles_version=5), "profiles_version"),
                     (tuple_dict(orca_sha256_per_platform={"macos": "xyz"}), "sha256"),
                     ({k: v for k, v in tuple_dict().items() if k != "schema_version"}, "schema_version"), ([], "object")):
        with pytest.raises(M.ManifestError, match=msg):
            M.BlessedTuple.from_dict(bad)


def test_current_reads_what_is_installed(ms):
    c = ms.current()
    assert c.orca_version == "2.4.2"
    assert c.profiles_version == "02.04.00.16"                  # highest vendor index (shared library), not the first
    assert c.schema_version == "v2.5.1"                         # the active version's list; the newer-looking v2.5.10 is passed over
    assert c.intent_map_version == intent_mod.load().version and c.orca_sha256_per_platform == {}


def test_current_with_the_way_back_flag_reads_the_2_4_files(ms, isolated_dirs):
    (paths.config_dir() / orca_choice.FLAG_FILE).write_text("")
    assert ms.current().schema_version == "v2.4.2"              # v2.4.10 is a different version, not a newer 2.4.2


def test_current_never_raises_when_things_are_missing(tmp_path):
    m = M.ManifestStore(app=tmp_path / "nope.app", profiles=ProfileStore(tmp_path / "none"),
                        manifest_path=tmp_path / "x.json", schema_dir=tmp_path / "nodir")
    c = m.current()
    # No schema generated here, so the hub is on the one that ships with it, and says so.
    assert (c.orca_version, c.profiles_version, c.schema_version) == ("unknown", "unknown", "v2.5.1")


def test_available_is_none_without_a_file_and_loud_when_malformed(ms):
    assert ms.available() is None
    ms.manifest_path.write_text("{oops")
    with pytest.raises(M.ManifestError, match="unreadable"):
        ms.available()
    ms.manifest_path.write_text(json.dumps({"nothing": 1}))
    with pytest.raises(M.ManifestError, match="no 'blessed'"):
        ms.available()


def test_without_a_verifier_the_manifest_is_never_called_trusted(ms):
    write_manifest(ms, tuple_dict(), {"alg": "ed25519", "sig": "zz"})
    m = ms.available()
    assert m.verified is False and "NOT trusted" in m.verify_reason


def test_verifier_decides_and_a_crashing_verifier_verifies_nothing(ms):
    write_manifest(ms, tuple_dict(), {"sig": "good"})
    seen = {}

    def ok(payload, sig):
        seen["payload"], seen["sig"] = payload, sig
        return sig["sig"] == "good"
    ms.verifier = ok
    assert ms.available().verified is True
    assert seen["payload"] == M.canonical(tuple_dict())          # the signature covers exactly the canonical tuple
    write_manifest(ms, tuple_dict(), {"sig": "bad"})
    assert ms.available().verified is False
    write_manifest(ms, tuple_dict())                             # no signature at all
    assert ms.available().verified is False and "no signature" in ms.available().verify_reason
    write_manifest(ms, tuple_dict(), {"sig": "good"})
    ms.verifier = lambda p, s: 1 / 0
    m = ms.available()
    assert m.verified is False and "failed to run" in m.verify_reason


def test_differences_ignore_the_download_sha(ms):
    cur = ms.current()
    other = M.BlessedTuple.from_dict(tuple_dict(profiles_version="02.04.00.99", schema_version="v2.5.1",
                                                orca_sha256_per_platform={"macos": "b" * 64}))
    assert cur.differences(other) == ["profiles_version"]
    assert cur.differences(M.BlessedTuple.from_dict(tuple_dict(schema_version="v2.5.1"))) == []


def test_report_matches_and_mismatches(ms):
    r = ms.report()
    assert r["manifest"] is None and r["matches_manifest"] is None and r["auto_upgrade"] is False
    write_manifest(ms, tuple_dict(schema_version="v2.5.1"))
    r = ms.report()
    assert r["matches_manifest"] is True and r["differences"] == [] and r["manifest"]["verified"] is False
    write_manifest(ms, tuple_dict(orca_version="2.5.0", schema_version="v2.5.1"))
    r = ms.report()
    assert r["matches_manifest"] is False and r["differences"] == ["orca_version"]
    ms.manifest_path.write_text("garbage")
    r = ms.report()
    assert r["manifest_error"] and r["matches_manifest"] is None


def test_pin_persists_and_refuses_an_unverified_manifest_tuple(ms):
    t = M.BlessedTuple.from_dict(tuple_dict())
    assert ms.pinned() is None
    ms.pin(t)                                                    # no manifest to be unverified against
    assert ms.pinned() == t
    ms.unpin()
    assert ms.pinned() is None
    write_manifest(ms, tuple_dict())
    with pytest.raises(M.ManifestError, match="unverified"):
        ms.pin(t)
    assert ms.pinned() is None
    ms.pin(t, allow_unverified=True)
    assert ms.report()["pinned"] == t.to_dict()
    with pytest.raises(M.ManifestError):
        ms.pin({"orca_version": "x"})


def test_last_good_round_trips_and_ignores_corruption(ms):
    assert ms.last_good() is None
    t = M.BlessedTuple.from_dict(tuple_dict())
    ms.record_good(t)
    assert ms.last_good() == t and ms.report()["last_good"] == t.to_dict()
    (M.state_dir() / "last_good.json").write_text("{bad")
    assert ms.last_good() is None
