# Every Orca setting, in the app

**The bar:**

## The size of it, measured rather than guessed

Counted from OrcaSlicer 2.4.2's own bundled profiles on this Mac:

| Profile kind | Profiles shipped | Distinct settings |
| --- | --- | --- |
| process (how to print) | 2,942 | 434 |
| filament | 4,455 | 218 |
| machine | 1,430 | 231 |
| **total distinct** | **8,827** | **883** |

The hub today maps **32**. That is not a shortfall in the hub — `slicer/intent_map.json` says what it
is for in its own first line: *"The ONLY settings an LLM may change."* It is a safety list for the
assistant, and it was never the customer's surface. **Parity needs a different source.**

> **Update.** The assistant no longer has a list of its own: it reaches every setting this screen reaches, from the > same schema
(`hub/printerpilot_hub/ask/reach.py`), with a short set of safety confirmations instead of a whitelist.

## Where the truth lives

**Orca's own profile JSON**, in `OrcaSlicer.app/Contents/Resources/profiles/`. Every vendor directory
carries `process/`, `filament/` and `machine/` files, and they inherit from one another through
`inherits`. That inheritance chain IS the default system: a setting absent from a printer's profile is
not unset, it is inherited.

**So the app must never carry its own list of settings.** A hand-written list is 883 opportunities to
drift from the slicer actually doing the work, and it would be wrong the first time Orca ships a
release. The hub reads Orca's files; the app renders what the hub reports.

## What has to be built

1. **A schema endpoint on the hub.** Walk Orca's profiles, resolve `inherits`, and return every
   setting with its key, its resolved default for the chosen printer and filament, and its type.
2. **Type and range come from Orca's own definitions. DECIDED.**

   Parsing the C++ and hand-writing an overlay are both worse than asking Orca, which is open source and can be made to print
   its own units and valid ranges.

   **What Orca already has.** `src/libslic3r/PrintConfig.cpp` carries **780** setting definitions --
   `grep -c 'def = this->add("' src/libslic3r/PrintConfig.cpp` on the v2.4.2 tag; the file has 870
   `this->add(` lines in total, the rest being other overloads. Each definition sets `label`,
   `category`, `tooltip`, `sidetext` (the units), `min`, `max`, `enum_values` and a default. That structure exists because it is what draws Orca's own settings
   dialog — nothing has to be derived.

   **What we do with it.** Extract those definitions rather than build and link Orca. A dumper written
   into its source is the more obviously faithful route, but it means compiling Orca and its whole
   dependency stack to run fifty lines. The definitions are regular enough to read directly:
   a prototype on 2.4.2 produced **753 settings**, 649 with labels, 203 with units, 341 with a
   minimum, 53 with explicit choices. (753 against 780 is the gap the cross-check below exists to
   close, and it is why the generator must fail on a missing key rather than quietly ship 753.)

   **The cross-check is what makes the cheap route safe,** because an extractor can silently miss
   things and a silent gap is exactly the failure this whole document exists to prevent. Orca will
   state its own key list: `OrcaSlicer --export-settings` emits 616 keys. The generator must compare
   its extraction against that list AND against the keys used by the 8,827 bundled profiles, and fail
   loudly on any key it did not find a definition for. If that check ever becomes hard to keep honest,
   the in-source dumper is the fallback — and switching to it is a stated decision, not a quiet drift.

   **Licence.** Nothing of Orca's is linked or shipped. The output is facts about settings — names,
   units, numbers — which is not Orca's code. (A dumper built into its source WOULD be a derivative
   work: it would stay on our build machine and never be distributed.)
3. **A settings screen driven entirely by that payload** — grouped as Orca groups them, searchable,
   with "changed from default" visible. 883 settings is unusable as a flat list, so search and
   "what did I change" are not polish, they are how it is navigable at all.
4. **Writing them back**: a changed setting becomes an override layer the hub passes to Orca on the
   next slice. Never edit a vendor profile in place — `slicer/runner.py` already takes that care.

## Units and choice names

**Units are facts, and ship.** The bundled schema drops Orca's `sidetext` because the field can hold words. A unit is
not words: "mm/s" is a fact about a setting, like its type or minimum. So the generator now maps each `sidetext` onto a
closed list of unit symbols (`schema.UNIT_SYMBOLS`: mm, mm/s, mm/s², mm³/s, °C, %, °, s, Hz, layers...) and ships that
as `unit`. Anything not on the list gives no unit; the raw text still never ships. 336 of 858 settings carry one.

**Choice names are ours.** Every value of every choice setting has a name we wrote (`text.ENUM_NAMES`), e.g.
`tree(auto)` is "Tree, placed automatically". A test fails when an Orca release adds a value we have not named.

Both are put into the fields the app already reads (`sidetext`, `enum_labels`) when the hub loads the schema, so a phone
already installed shows them with no app update. Reversing the unit decision is one PR: the generator, the bundled file,
two tests and this section.

## Orca's own layout

The generator reads WHICH key Orca's settings dialog (`src/slic3r/GUI/Tab.cpp`) places on which page and in which
group, in its order, and ships that as identifiers (`page` "process.quality", `group` "seam", `ui_order`). 564 of 637
settable keys are placed on v2.4.2; the rest are not in Orca's dialog either. The titles a person reads are ours
(`text.PAGE_TITLES`, `text.GROUP_TITLES`). When the hub loads the schema a placed setting's `category` becomes its page
("Print: Strength") and `group_title` its group, so the phone already installed groups by Orca's pages, not by
"More print settings".

## What is NOT in doubt

The compute stays on the Mac or PC. Orca is AGPL and cannot ship in an App Store binary, and the CAD
kernel is a 574 MB native stack. That is a known size limit and it is a licence and size
fact, not a staging choice. **It is also not a reason for the phone to show less.**
