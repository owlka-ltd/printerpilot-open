# Spec — the Print Ledger

Stage 0. Named by the architecture debate as the single biggest omission in the plan, for a reason
that is not primarily technical: **the north star is "usable objects per attempted print, with the
least human attention", and nothing in the product can currently measure either half of it.**

The Ledger is also the substrate for three features the spec already promises and cannot deliver
without it: print memory (bet 6), auto-adapt's learned fixes, and evidence-backed failure recovery
(bet 1). Build it once, early, and those three stop needing their own stores.

---

## 1. What it is

An **append-only** record, one row per print ATTEMPT, written by the adapter. Not a log: a log is
for humans reading backwards, and this is a dataset that answers questions. It is never edited and
never deleted by the product; the customer can delete their own.

It lives with the Library: the customer's own machine in adapter
mode, our encrypted storage in cloud mode. SQLite, because it is already how the recorder indexes
frames and it is the one database that is guaranteed present on every platform we target.

---

## 2. The record

One row per attempt. Every field is written at the moment it becomes known, never backfilled by
guesswork, and `null` means "we did not know", never "zero".

### 2.1 Identity and provenance
| Field | Why it is here |
| --- | --- |
| `attempt_id` | ULID. Sortable by time, unique without coordination. |
| `started_at`, `ended_at` | UTC. |
| `project_revision` | The **immutable** revision of the `.printerpilot` project, never the live project. A project edited after a print must not change what that print says it printed. |
| `source` | `project` / `imported_gcode` / `printer_sdcard` / `reprint:<attempt_id>`. A reprint points at what it repeats. |
| `gcode_sha256` | The exact bytes sent. This is the anchor: two attempts with the same hash are the same instructions, whatever the UI said. |
| `settings_sha256` + the resolved settings blob | The full `--export-settings` dump, stored once and referenced by hash so 600-key blobs are not duplicated per attempt. |
| `blessed_tuple` | `orca_version`, `profiles_version`, `schema_version`, `intent_map_version` (§1.3 of the plan). Without this, a regression caused by an Orca upgrade is indistinguishable from one caused by a settings change. |
| `cad_engine` | Kernel and version, when the geometry came from our CAD. |

### 2.2 The machine and the material
| Field | Why |
| --- | --- |
| `printer_id`, `family`, `brand`, `model`, `variant` | `variant` matters: an A1 with AMS Lite and an A1 without are different machines for this purpose. |
| `firmware_version` | The commonest cause of "it worked last month". |
| `nozzle_diameter`, `nozzle_type` | A hardened 0.6 is not a brass 0.4. |
| `materials[]` | Per slot: type, brand, colour, and a `spool_id` where the customer tracks spools. **Spool-level, not type-level**: "PLA" explains nothing; "this grey roll, opened six weeks ago" explains a lot. |
| `chamber_temp_at_start`, `ambient_if_known` | Cheap to record, and the difference between a summer and winter failure. |

### 2.3 What actually happened
| Field | Why |
| --- | --- |
| `outcome` | `success` / `partial` / `failed` / `cancelled_by_user` / `cancelled_by_printer` / `unknown`. **`unknown` is a first-class value**, not a gap to be filled in later. |
| `usable_objects`, `attempted_objects` | **The north-star numerator and denominator.** For a 75-up plate, 71 good and 4 snapped is the number that matters, and nothing else in the product records it. |
| `failure_class` + `failure_detail` | A small controlled vocabulary (adhesion, spaghetti, layer shift, clog, runout, warp, support failure, collision, power, user error, other) so it can be counted, plus free text so it can be read. |
| `failed_at_layer`, `failed_at_height_mm`, `failed_at_elapsed_s` | Ties the failure to the toolpath and the recording. |
| `recording_id` | Into the recorder's SQLite, so a row opens at the failure frame. |
| `commands[]` | Every command the executor sent, with its approval card id where one was raised. **This is the audit trail**, and keeping it here rather than in a separate file means "what did we do to this print?" is one query. |
| `interventions` | Count of times a human had to touch anything: an approval tapped, a setting changed mid-print, a physical fix. **The north-star denominator for "least human attention".** |
| `eta_predictions[]` | `(at, predicted_finish, method)`. Lets us score our own ETA honestly instead of claiming it is good. |

### 2.4 Deliberately NOT in the Ledger
- Camera frames. They belong to the recorder, which already has a retention policy and a disk
  floor; the Ledger points at them.
- Model geometry. The project revision points at it.
- Anything that would make a row expensive to write. A write must never be on the critical path of
  starting a print.

---

## 3. Invariants

1. **Append-only.** Corrections are new rows that supersede, with `supersedes: <attempt_id>`. The
   same shape the review recorder uses for a superseded verdict, and for the same reason: "it was
   wrong and here is the truth" must be distinguishable from "it never happened".
2. **`usable_objects` is the only field a human is ever asked for**, and asking is a single tap on
   the print-complete card ("How many came out usable? 75 / some / none"), never a form. If they do
   not answer, it stays `null` and the attempt is excluded from the metric rather than counted as a
   success. **A metric that flatters itself when nobody answers is worse than no metric.**
3. **A failed write is loud.** If the Ledger cannot be written, the print still starts: refusing to
   print because a database is unhappy would be absurd. But the failure is surfaced, because a
   silently empty Ledger looks exactly like a customer who never prints.
4. **No `unknown` laundering.** `outcome = unknown` is reported as unknown in every aggregate. The
   honest denominator includes the attempts we failed to observe.
5. **The customer owns it.** Visible, exportable as CSV and JSON, deletable per attempt or wholesale.
   Deleting it degrades print memory and says so.

---

## 4. What it is for, concretely

**Print memory.** "On this printer, with this spool, at these settings, N of M came out." That is a
query, not a model's recollection. It is why print memory
survives changing LLM provider.

**Auto-adapt's learned fixes.** The owl-nightlight fix (hold speed to 50% above 36 mm) is a settings
delta that moved `usable_objects` from a known-bad to a known-good number on a specific printer. The
Ledger is where that evidence lives, keyed on model + printer, so the next slice of that model
starts from the version that worked.

**Failure recovery.** `failure_class` + `failed_at_layer` + `recording_id` + `gcode_sha256` is
everything needed to show the customer the frame, the layer and the toolpath together, and to
propose one diagnosed retry rather than a guess.

**Scoring ourselves.** Usable objects per attempt, interventions per successful object, and ETA
error, per printer and over time. If those three do not improve, the product is not working, and
without the Ledger we would not know.

---

## 5. Pooled community evidence — APPROVED, opt-in

Contributing is anonymous. You know what you printed; everyone else sees only that some number of people printed it on a given
printer type, how it went, and what went with higher success rates.

That is two promises, and they are the whole spec: **you can see your own history; nobody can see
whose history they are looking at.** What the pool answers is a question about a POPULATION, never
about a person.

### 5.1 Exactly what a contributed row contains

| Contributed | Never contributed |
| --- | --- |
| `model_ref` — the model's PUBLIC identity (MakerWorld / Printables / Thingiverse id), never the file | the file, the geometry, any mesh or B-rep |
| `printer_family`, `brand`, `model`, `variant`, `firmware_major` | `printer_id`, serial, host, name, the customer's colour choice |
| `nozzle_diameter`, `nozzle_type` | anything identifying the machine as a specific machine |
| `material_type`, `material_brand` | `spool_id` — a spool is personal and identifies a household over time |
| `settings_delta` — **allowlisted numeric and enum keys only, values bucketed** (see §5.2.4) | the full 623-key dump, which is near-unique and therefore a fingerprint; and any free-text key (custom start/end G-code, notes, filenames, host strings), which can be unique to one person |
| `outcome`, `usable_objects`, `attempted_objects`, `interventions` | `failure_detail` free text — prose is identifying and cannot be sanitised reliably |
| `failure_class` from the controlled vocabulary only | camera frames, thumbnails, recordings, timings finer than a day |
| `blessed_tuple` (so evidence can be compared like for like) | `attempt_id`, any account id, any device id, IP, or anything that links two rows to one person |

A row carries **no account, device or household identifier**. It carries exactly one derived value,
the cohort token in §5.2.2, which exists because without it two of the promises above cannot be kept
at all — and which is unlinkable across models by construction.

### 5.2 Four rules that make the promise true rather than stated

The first draft of this section claimed three things it could not deliver. The independent review of
PR #3 found all three, and they are worth recording because the fixes are the design:

> *"With no identifier, five prints by one person of a niche model count as a cohort of 5, and that
> cohort is one person."* · *"Nobody can delete rows they cannot identify as theirs."* ·
> *"Values of rare or free-text keys can be unique to one person."*

**5.2.0 Nothing is shown below a cohort of five.** No statistic is returned for a model + printer-model combination until **five
distinct contributors** exist for it. The user's own example was "10 people printed this on your printer"; a count of one is a
description of one person, and on a niche model that person is identifiable. Below the floor the app says "not enough yet", which
is honest and costs nothing. This rule is only enforceable because of 5.2.2.

**5.2.1 Public models only.** A model is contributed only when it has a public provenance (a
MakerWorld / Printables / Thingiverse id). **A customer's own CAD design is never contributed**,
because a unique design printed by one person IS that person, however many other fields are
stripped. A per-project "contribute this design's outcomes too" exists, off by default, for someone
who deliberately wants it.

**5.2.2 One contribution per person per model+printer, enforced by an unlinkable cohort token.**
The token is `HMAC(local_secret, model_ref ‖ printer_model)`, where `local_secret` is generated on
the customer's machine and never leaves it.

- **It makes the cohort floor meaningful.** Five rows for a combination now means five distinct
  contributors, because one person can only ever produce one row for it. The previous "5 distinct
  contributions" claim was uncheckable and is withdrawn.
- **It is unlinkable across models.** Two tokens from the same person for two different models are
  two unrelated HMAC outputs. The server cannot join a person's rows into a profile, which is the
  property that matters.
- **It makes deletion possible honestly** (see 5.2.3).
- A later print of the same thing on the same printer **replaces** that person's row rather than
  adding one, so a prolific printer cannot skew a cohort.

**5.2.3 Deletion is by proof of the token, and the honest claim is narrower than the first draft's.**
Switching the setting off stops future contributions immediately, and the app can delete the rows it
contributed by presenting their tokens — it can recompute them from the local secret. **If the
customer wipes the app or loses that secret, past contributions cannot be recalled, and the opt-in
screen says exactly that**: the rows are anonymous, which is the point, and the price of anonymity is
that nobody including us can later prove which were yours. The first draft promised unconditional
retroactive deletion while also promising no identifier, and those two cannot both be true.

**5.2.4 `settings_delta` is an allowlist, not a diff.** A diff against defaults is close to a
fingerprint. So only keys on an explicit allowlist are contributed, each one numeric or enum, each
one bucketed or rounded to a granularity fixed per key (layer height to the published step, speeds
to 10 mm/s, temperatures to 5 °C, percentages to 5). No free-text key is ever contributed: custom
start and end G-code, notes, filenames and host strings are all excluded by type, not by filtering,
because filtering prose for identifiers does not work.

**5.2.5 The transport carries nothing the payload does not.** Contributions go through the relay,
which strips origin and never binds a contribution to a pairing or an account, batched and jittered
so arrival time is not a signal. The relay holds ciphertext for everything else; this is the one path
where it holds a deliberately anonymous aggregate.

### 5.3 What the customer sees, because "clear" was the requirement

- **At first run, one screen, plain English**, in the shape the user used Opt-in, off until tapped, and the app is fully
  functional without it.
- **A "what you share" screen** that shows the literal rows that would be sent, for their own
  prints, so the promise is inspectable rather than asserted.
- **Off is instant, and deletion is honest about its limit** (§5.2.3): switching it off stops
  contributions at once and deletes the rows this install contributed, by proving their cohort
  tokens. The screen says plainly that if the app is wiped first, those rows cannot be recalled,
  because being unable to prove whose they are is the same property that makes them anonymous.
  Promising more than that would be promising that the data is not really anonymous.

### 5.4 What it is FOR, in one line

*"What drove higher success rates"* — the correlation between a settings delta and
`usable_objects / attempted_objects`, per model and per printer. That is the one thing this product
can know that no single customer ever could, and it is why the Ledger's `usable_objects` field
(§2.3) is the most important column in the schema.
