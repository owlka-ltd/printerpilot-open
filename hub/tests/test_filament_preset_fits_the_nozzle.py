"""A FILAMENT PRESET NAMED FOR ANOTHER NOZZLE IS A LAST RESORT (real-maker check).

Snapmaker's Orca ships "Generic PLA @U1 0.2 nozzle" / "0.6 nozzle" / "0.8 nozzle" beside the plain one. Make showed
"Filament: Generic PLA @U1 0.2 nozzle" next to "Nozzle 0.4 mm", because `choose_filament` took the first Generic.
"""
from printerpilot_hub.adapt.plan import choose_filament
from printerpilot_hub.slicer.profiles import ResolvedPreset


def _p(name: str, nozzle: str | None = None) -> ResolvedPreset:
    s = {"filament_type": ["PLA"]}
    if nozzle:
        s["nozzle_diameter"] = [nozzle]
    return ResolvedPreset(name=name, kind="filament", vendor="Snapmaker", settings=s, chain=[name])


class Store:
    def resolve(self, vendor, kind, name):
        return _p(name)


def _presets(names):
    return {"filament": [{"vendor": "Snapmaker", "name": n, "compatible": "yes"} for n in names]}


def test_a_04_nozzle_gets_the_plain_generic_not_the_02_one():
    names = ["Generic PLA @U1 0.2 nozzle", "Generic PLA @U1 0.6 nozzle", "Generic PLA"]
    got = choose_filament(Store(), _presets(names), _p("U1 0.4", "0.4"), "PLA", None)
    assert got.name == "Generic PLA"                        # MUTATION: drop the nozzle sort -> "... 0.2 nozzle" -> red


def test_a_02_nozzle_gets_its_own_and_one_named_for_nothing_else_still_works():
    names = ["Generic PLA", "Generic PLA @U1 0.2 nozzle"]
    assert choose_filament(Store(), _presets(names), _p("U1 0.2", "0.2"), "PLA", None).name in ("Generic PLA", "Generic PLA @U1 0.2 nozzle")
    only = choose_filament(Store(), _presets(["Generic PLA @U1 0.2 nozzle"]), _p("U1 0.4", "0.4"), "PLA", None)
    assert only.name == "Generic PLA @U1 0.2 nozzle"        # nothing fits: still a preset, never a refusal
