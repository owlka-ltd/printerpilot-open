"""Profile chain resolution, rename application and "what can this printer use" (synthetic vendor tree)."""
import hashlib
from pathlib import Path

import pytest

from printerpilot_hub.slicer.profiles import ProfileError, ProfileStore, value_fix_keys

from slicer_helpers import make_profiles, write_json

REAL = Path("/Applications/OrcaSlicer.app/Contents/Resources/profiles")


@pytest.fixture
def root(tmp_path):
    return make_profiles(tmp_path / "profiles")


@pytest.fixture
def store(root):
    return ProfileStore(root, rename_map={"enable_wipe_tower": "enable_prime_tower"})


def tree_hash(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(root.rglob("*.json")):
        h.update(p.name.encode() + p.read_bytes())
    return h.hexdigest()


def test_vendors_and_index(store):
    assert store.vendors() == ["Acme", "OrcaFilamentLibrary"]
    idx = store.vendor_index("Acme")
    assert idx.version == "02.04.00.10" and "Acme A1 mini" in idx.machine_model_names
    assert idx.lists["process"]["0.20 Standard @A1"] == "process/0.20 Standard @A1.json"


def test_inherits_chain_child_wins_root_first_and_metadata_dropped(store):
    p = store.resolve("Acme", "process", "0.20 Standard @A1")
    assert p.chain == ["0.20 Standard @A1", "fdm_process_020", "fdm_process"]
    s = p.settings
    assert s["wall_loops"] == "3"                    # leaf overrides the root's "2"
    assert s["sparse_infill_density"] == "15%"       # root value survives
    assert s["layer_height"] == "0.20"               # middle layer overrides root
    assert s["compatible_printers"] == ["Acme A1 (0.4 nozzle)"]
    assert s["name"] == "0.20 Standard @A1"
    for meta in ("inherits", "instantiation", "setting_id", "from"):
        assert meta not in s


def test_inherits_across_vendors_into_the_shared_library(store):
    p = store.resolve("Acme", "filament", "Acme PLA")
    assert p.chain == ["Acme PLA", "Generic PLA", "fdm_filament_pla"]
    assert p.vendor == "Acme"
    assert p.settings["nozzle_temperature"] == ["205"]        # leaf beats the library's two-extruder list
    assert p.settings["filament_type"] == ["PLA"]             # from the library root


def test_stale_key_is_renamed_not_dropped(store):
    p = store.resolve("Acme", "process", "0.20 Standard @A1")
    assert "enable_wipe_tower" not in p.settings
    assert p.settings["enable_prime_tower"] == "1" and p.renamed == {"enable_wipe_tower": "enable_prime_tower"}
    # with no rename table the stale key is simply kept verbatim: nothing vanishes either way
    raw = ProfileStore(store.root).resolve("Acme", "process", "0.20 Standard @A1")
    assert raw.settings["enable_wipe_tower"] == "1" and raw.renamed == {}


def test_value_rewriting_rename_warns_and_keeps_the_value(root):
    st = ProfileStore(root, rename_map={"enable_wipe_tower": "enable_prime_tower"}, value_fix={"enable_wipe_tower"})
    p = st.resolve("Acme", "process", "0.20 Standard @A1")
    assert p.settings["enable_prime_tower"] == "1"
    assert any("rewrites its value" in w for w in p.warnings)
    assert value_fix_keys([{"keys": ["a", "b"], "renames_to": "c", "touches_value": True},
                           {"keys": ["z"], "renames_to": None, "touches_value": True}]) == {"a", "b"}


def test_reading_never_modifies_the_profile_tree(root, store):
    before = tree_hash(root)
    store.resolve("Acme", "process", "0.20 Standard @A1")
    store.resolve("Acme", "filament", "Acme PLA")
    store.presets_for({"id": "x", "brand": "Acme", "model": "A1", "family": "x"})
    assert tree_hash(root) == before


def test_errors_are_typed_and_plain(root, store):
    with pytest.raises(ProfileError, match="No process preset named 'nope'"):
        store.resolve("Acme", "process", "nope")
    with pytest.raises(ProfileError, match="Unknown preset kind"):
        store.resolve("Acme", "bogus", "x")
    write_json(root / "Acme" / "process" / "fdm_process.json", {
        "type": "process", "name": "fdm_process", "inherits": "fdm_process_020"})        # a -> b -> a
    with pytest.raises(ProfileError, match="circular"):
        ProfileStore(root).resolve("Acme", "process", "0.20 Standard @A1")
    write_json(root / "Acme" / "process" / "fdm_process.json", {
        "type": "process", "name": "fdm_process", "inherits": "ghost parent"})
    with pytest.raises(ProfileError, match="inherits 'ghost parent'"):
        ProfileStore(root).resolve("Acme", "process", "0.20 Standard @A1")
    (root / "Acme" / "process" / "fdm_process.json").write_text("{not json")
    with pytest.raises(ProfileError, match="unreadable"):
        ProfileStore(root).resolve("Acme", "process", "0.20 Standard @A1")


def test_resolve_file_flattens_a_user_preset_through_its_parent(store, tmp_path):
    f = write_json(tmp_path / "mine.json", {"name": "mine", "type": "process", "inherits": "0.20 Standard @A1",
                                           "wall_loops": "6"})
    p = store.resolve_file(f, "process", vendor="Acme")
    assert p.settings["wall_loops"] == "6" and p.settings["layer_height"] == "0.20" and p.name == "mine"
    assert p.chain[:2] == ["mine", "0.20 Standard @A1"]
    bad = write_json(tmp_path / "bad.json", {"name": "bad", "inherits": "ghost"})
    with pytest.raises(ProfileError):
        store.resolve_file(bad, "process", vendor="Acme")


def test_presets_for_matches_the_exact_model_never_a_substring(store):
    a1 = store.presets_for({"id": "p", "brand": "Acme", "model": "A1", "family": "x"})
    assert a1["matched_models"] == [{"vendor": "Acme", "model": "Acme A1"}]
    assert [m["name"] for m in a1["machine"]] == ["Acme A1 (0.4 nozzle)"]            # NOT "A1 mini"
    mini = store.presets_for({"id": "p", "brand": "Acme", "model": "A1 mini", "family": "x"})
    assert [m["name"] for m in mini["machine"]] == ["Acme A1 mini (0.4 nozzle)"]


def test_presets_for_lists_compatible_presets_and_hides_abstract_and_foreign(store):
    r = store.presets_for({"id": "p", "brand": "Acme", "model": "A1", "family": "x"})
    proc = {e["name"]: e["compatible"] for e in r["process"]}
    assert proc == {"0.20 Standard @A1": "yes", "0.20 Cond": "unverified"}          # not the mini's, not fdm_*
    fil = {e["name"]: e["compatible"] for e in r["filament"]}
    assert fil == {"Acme PLA": "yes", "Generic PLA": "yes"}                         # shared library included, abstract not
    assert r["machine"][0]["printer_variant"] == "0.4"


def test_presets_for_unknown_printer_is_empty_not_a_guess(store):
    r = store.presets_for({"id": "mystery", "brand": "Nobody", "model": "Z9", "family": "x"})
    assert r["matched_models"] == [] and r["machine"] == r["process"] == r["filament"] == []
    assert store.presets_for({"id": "x", "family": "x"})["matched_models"] == []      # no identity at all


def test_catalogue_identity_is_used_when_the_entry_has_only_an_id(root):
    # hub entries can carry just an id like "sv08-max"; the catalogue turns that into brand + model
    write_json(root / "Sovol.json", {"name": "Sovol", "version": "1", "machine_model_list": [
        {"name": "Sovol SV08 MAX", "sub_path": "machine/m.json"}], "machine_list": [], "process_list": [],
        "filament_list": []})
    (root / "Sovol").mkdir()
    r = ProfileStore(root).presets_for({"id": "sv08-max", "family": "moonraker"})
    assert r["matched_models"] == [{"vendor": "Sovol", "model": "Sovol SV08 MAX"}]


@pytest.mark.skipif(not REAL.is_dir(), reason="OrcaSlicer is not installed here")
def test_real_bundle_snapmaker_u1_chain_resolves():
    p = ProfileStore(REAL).resolve("Snapmaker", "process", "0.20 Standard @Snapmaker U1 (0.4 nozzle)")
    assert p.chain[0].startswith("0.20 Standard") and len(p.chain) >= 3 and p.settings["layer_height"]
    m = ProfileStore(REAL).resolve("Snapmaker", "machine", "Snapmaker U1 (0.4 nozzle)")
    assert m.settings["gcode_flavor"] == "klipper" and m.settings["printer_model"] == "Snapmaker U1"
