# Spec — "Prepared for an A1. Want it on your U1?"

The most common flow is finding a file on a model site and wanting it adjusted for your own machine. The assistant checks and
adapts as much of the 3MF or STL as it can, with the settings in the background for people who want to see or control them.

**This is the primary flow of the product**, not a feature inside it. Everything else — the library,
the queue, the ledger, the AI seam — exists to make this moment work and to make it work better next
time.

---

## 1. Why this is nearly built already

A `.3mf` from MakerWorld or Printables **declares what it was prepared for**. Measured today on a
real file (`/tmp/elfhp/L35.3mf`), `Metadata/project_settings.config` carries 653 keys including:

| Key | Value in that file | What it gives us |
| --- | --- | --- |
| `printer_model` | `Sovol SV08 MAX` | **the sentence**: "this was prepared for a …" |
| `printer_settings_id` | `Sovol SV08 MAX 0.4 nozzle` | the exact source machine profile |
| `nozzle_diameter` | `0.4` | line widths, minimum feature size |
| `printable_area` | `500x500` | will it even fit the target bed |
| `print_settings_id` | `0.20mm Standard @Sovol SV08 MAX 0.4 nozzle` | **the INTENT** — "0.20 Standard" |
| `gcode_flavor` | `klipper` | start/end G-code family |
| `filament_type` | `['PLA']` | material mapping |

So the detection is a read, not an inference. **And the conversion already exists**: an earlier conversion script
converts Bambu/other MakerWorld 3mfs for the Snapmaker U1 today, and already produces a structured
diff — `identity_swaps`, `gcode_swaps`, `keys_dropped`, `values_clamped`, `rules_matched`. That diff
*is* the plan card. The work is to generalise it from one target printer to all of them, put the AI
in front of it, and trigger it on import.

---

## 2. The flow, as the customer experiences it

1. **A model arrives** — share sheet from Safari, the in-app browser, a file, or a link pasted into
   the assistant. Nothing is asked of them yet.
2. **We read its origin and compare it to their printers.** One sentence, no jargon:
   > **"This was prepared for a Bambu A1. You have a Snapmaker U1 and an SV08 Max."**
   > *Adapt it for the U1* · *Adapt it for the Max* · *Leave it alone*
3. **One click.** It adapts, slices on the target, and comes back with:
   > **"Ready for your U1 — 9 h 45, 24 per plate, 198 g.**
   > I changed 6 things. The big ones: your U1's start G-code instead of the A1's, four colours
   > mapped to your loaded spools, and the speed held back above 36 mm because the arms are thin.
   > *Print* · *See all changes* · *Ask for something different*"
4. **Settings are behind "See all changes"**, never in front. The full 939-key tree is one more tap
   from there, searchable, for the people who want it.

**If it cannot be adapted, that is also one sentence**: *"This is 340 mm tall and your U1 tops out at
335. It fits the Max."* Never a silent failure, never a partial adaptation presented as a success.

---

## 3. Carry the INTENT, not the settings

The single most important design rule here, and the one that makes it work across brands.

A source file has 653 resolved values tuned for a machine the customer does not own. Copying them is
wrong: the A1's speeds, accelerations, line widths and cooling are properties of the A1.

So the mapping is:

```
source print_settings_id  "0.20mm Standard @Bambu Lab A1 0.4 nozzle"
        ↓  intent: layer 0.20, quality tier "Standard", 0.4 nozzle
target profile chain      "0.20 Standard @Snapmaker U1 (0.4 nozzle)"   ← the TARGET's own profile
        ↓  then re-apply only the DELIBERATE departures from default
            (the author set walls 2→4? carry that. The author's accel? drop it.)
```

The ~32-key intent map built for the AI seam is exactly this vocabulary. **Three classes of key:**

- **Intent — carried.** Layer height, wall count, infill density and pattern, supports on/off and
  style, brim, quality tier. These are what the designer decided about the OBJECT.
- **Machine — replaced, never carried.** Start/end G-code, bed shape, accelerations, jerk, max
  speeds, retraction, nozzle diameter, flavour. These are facts about a printer the customer does
  not own, and carrying them is how you get a crash or a cold mess.
- **Unknown — preserved but inert.** Anything we do not classify is kept in the project verbatim
  (project-document invariant 2.4) and shown read-only. Never silently dropped, never blindly applied.

---

## 4. What the AI does, and what it must not

**Does:**
- Writes the sentence in step 2 and the explanation in step 3, in the customer's language.
- Chooses the target quality tier when the source's has no exact equivalent, and says why.
- Proposes the *departures*: "the arms are 26 mm tall and 8 mm thick, so I slowed the top half".
- Reads the result and flags what it is unsure about.

**Must not:**
- Write raw G-code, a slicer config, or a printer command. It proposes typed edits to the ~32-key
  intent map and deterministic code does the rest — the property that makes the whole AI layer
  provider-agnostic.
- Invent a value outside the target printer's clamps. Out-of-range proposals are dropped and
  reported, not clamped silently.
- Touch a setting the customer has locked.

**It also works with no AI configured at all.** The adaptation is deterministic; the AI writes the
prose and proposes the departures. A customer with no key still gets the one-click adapt, just with
plainer wording and no "make it stronger".

---

## 5. Multi-material is where this earns its keep

The hardest and most valuable part, and the one `u1_prep.py` already solves for one printer.

- **Source: Bambu AMS, 4 slots.** Target: **U1, four independent heads**, or **A1 with AMS Lite**, or
  a single-extruder printer.
- Map the source's filament sequence to **what is physically loaded right now** on the target, which
  the hub already knows from the driver.
- Recompute **flush volumes** for the target's geometry. `u1_prep.py` already handles the case where
  a dual-nozzle source (H2D) carries a 2×n×n flush matrix that the target cannot use, keeping the
  first nozzle's n×n block.
- **Single-extruder target:** say so honestly — *"this uses 4 colours and your printer has one. I can
  print it in one colour, or split it into 4 plates you swap by hand."*

---

## 6. It gets better every time, and that is the ledger

The adaptation is recorded against (model, target printer) in the Print Ledger. When the customer
reports how many came out usable, the settings that produced the good result become the starting
point for the next adaptation of that model on that printer.

The owl nightlight are the worked example: the fix was *hold speed to 50% above 36 mm*, discovered
by hand after a failed plate. In the target state the second attempt starts from the first attempt's
answer without anyone remembering it.

---

## 7. What is left to build

| Piece | State |
| --- | --- |
| Read a 3mf's declared origin | **Measured working today** (zip + one JSON read) |
| Convert a 3mf to one target printer, with a structured diff | **Working in `u1_prep.py`** for the U1 |
| Slice on the target and read back real numbers | **Merged** (`slicer/` engine, 878 tests) |
| Typed AI proposals, clamped, provider-agnostic | **Merged** (`llm/` seam) |
| Learned fixes per model + printer | **Merged** (`ledger/`) |
| Generalise the conversion to every paired printer | **next** |
| The one-sentence offer and the one-click accept, on the phone | **next** |
| Share sheet / URL scheme so a MakerWorld page reaches us | **next** |

Three of the six engines this flow needs are already on `main`. The remaining work is the
generalisation and the two screens.
