# SPEC — Watching a print, so the customer does not have to

**Status: specified, not built.** Written, the evening an SV08 Max lost six parts off a 75-up plate and **he found them by
looking at the printer.** The app had a camera pointed at that plate, a recorder storing a frame every few seconds with its layer
number, a flags table, and push notifications. It said nothing.

That is the gap this closes. *"It is printing"* and *"it is printing something usable"* are
different claims, and only the second one is worth waking someone for.

## 0. What it must never do

**It never touches the printer.** Not a pause, not a cancel, not an object skip. It raises a flag
and sends a notification; the person decides. An automatic pause on a false positive ruins a good
print, and the whole value of this feature is that it is trusted — a watcher that acts on its own
has to be right far more often than one that only speaks.

So two things are settled rather than open. **Build against the camera the customer already has**,
whatever its angle — a watcher that only works with ideal hardware is a watcher nobody has. And
**an automatic pause is a deliberate non-goal for now**, not an oversight: it may become an opt-in
setting later, and it earns that only after the false-alarm count in §4 shows the thing is right
often enough to be trusted with a decision.

**It never claims more than it saw.** Every alert carries the frame it was looking at and the
layer number. If the model is unsure, the alert says so in those words.

## 1. Why a vision model rather than anything else

The printer cannot help. Klipper has no idea a part has come loose; `print_stats` says `printing`
right up until the toolhead hits something. Neither does the slicer. The only witness is the
camera, which we already run and already record.

We already have a provider-agnostic LLM seam (`hub/printerpilot_hub/llm/`) with a capability
matrix, and the customer's own model credentials. A vision-capable model looking at two frames a
few layers apart is a direct answer to "has this gone wrong", needs no training data of ours, and
improves as the customer's model improves.

**The cost is the customer's allowance**, which makes restraint a design constraint rather than an
optimisation. See §4.

## 2. What gets sent, and when

* **Trigger:** every `WATCH_EVERY_LAYERS` layers, or every `WATCH_EVERY_MINUTES` minutes,
  whichever comes first — and once at the end of the first layer, because a first layer that did
  not stick is the single most common failure and the cheapest to catch.
* **Payload:** the newest frame, plus one from roughly ten layers earlier, plus the plain facts —
  printer, file, layer *n* of *m*, how long it has been printing. Two frames, because a still
  photograph of a half-built object is ambiguous and a *change* is not.
* **Never sent:** the customer's file, their model library, their location, anything from the
  ledger. A frame and a few numbers.

## 3. What comes back

A typed verdict. Not prose we then parse — the same rule the adapt engine and the CAD engine
already follow:

```json
{"verdict": "ok" | "suspect" | "failed" | "cannot_tell",
 "what": "<one plain sentence>",
 "where": "<optional: which part of the picture>"}
```

* `ok` — nothing happens. No flag, no notification, no entry anywhere the customer reads.
* `suspect` — a flag on the recording timeline at that layer. **No notification.** This is the
  tier that exists so the timeline is useful later without the phone buzzing.
* `failed` — a flag AND one push notification carrying the frame and the sentence.
* `cannot_tell` — recorded in the log, flagged **only** if it happens repeatedly. A camera that
  has been knocked, or a chamber that is too dark, is worth saying once and never worth saying
  twenty times.

**An unparseable or missing answer is `cannot_tell`.** It is never `ok`. Treating a failure to
answer as "fine" is how a watcher becomes decoration.

## 4. Crying wolf is the way this feature dies

A check that produces alerts nobody believes has been switched off by its own output, whatever the
settings say. So:

* **At most one `failed` notification per print**, until the customer responds to it. The second,
  third and fourth spaghetti alert add nothing and cost everything.
* **A `failed` verdict must repeat before it notifies** — two consecutive checks, not one. A single
  frame catching the toolhead mid-travel across the camera is not a failure.
* **The customer can say "it is fine"** from the notification, which suppresses the rest of that
  print and is recorded, so we can count how often we were wrong. **That count is the measure of
  this feature**, and it belongs in the ledger. If we cannot see our own false-positive rate we
  cannot tell whether this is working.
* **Off is a first-class setting**, per printer, and the app says plainly what it costs to run.

## 5. What the customer sees

A notification that says what it saw, not that something happened: *"Something has come loose on
the SV08 Max around layer 150."* with the picture. Opening it goes to that moment on the camera
timeline — which, after the History grouping change, spans the whole print rather than one
recording segment.

From there the existing controls do the work: pause, skip an object, or carry on. The watcher
offers no control of its own.

**No jargon reaches the screen.** Not `verdict`, not `suspect`, not a confidence number.

## 6. Where it lives

| Piece | Where |
| --- | --- |
| The sampler and the schedule | `hub/printerpilot_hub/watcher.py` (new) |
| Frames and layer numbers | `recorder.py`, already stores both, with thumbnails |
| Flags on the timeline | `recorder.add_flag(job_id, at, layer, kind, text)`, already exists |
| The model call | the existing `llm/` seam — provider-agnostic, never a vendor SDK |
| The notification | the existing push path |
| False-positive count | the Print Ledger |

Nothing here needs a new storage idea. The recorder was built for this and did not know it.

## 6a. Two rules the user gave from his own bench, both of which stop false alarms

### A bed slinger must not be judged by comparing frames

He is right, and it matters because §2 makes the **comparison** do most of the work. A bed slinger
throws the whole plate backwards and forwards through the frame, so two photographs a few layers
apart differ completely for reasons that have nothing to do with the print. Feeding that to a model
and asking "has this changed" produces alarms all night.

**The hub already knows.** Every printer carries a `shape` — `corexy_enclosed`, `toolchanger`,
`bedslinger` — so this is a property to read, not a setting to ask for. On a bed slinger the watcher
uses a single frame and does not compare. The first-layer check in §2 still works there, because the
bed is parked when it runs, and it is the highest-value catch anyway.

a Bambu A1 is a bed slinger, so this is not hypothetical, and it is why the acceptance test in §8 must not be the only machine
it is tried on.

### Extrusion against expectation must subtract the objects the customer skipped

The cheapest honest check of "is plastic still coming out" is actual filament used against what the
sliced file expects at this progress. **It is wrong whenever an object has been excluded**, because
an excluded object keeps advancing the file position while extruding nothing. The shortfall then
looks like under-extrusion and is not.

Measured on the user's own print the night this was written: seven of seventy-five objects skipped, and the ratio fell steadily
from 98.1% to 97.5% over an hour for that reason alone. A fixed tolerance measured from the start of the print would have tripped
near the END of a healthy print and left it paused overnight at 95% done.

So:

* **Subtract the excluded objects' share.** Moonraker reports which objects are excluded
  (`exclude_object.excluded_objects`) and the sliced file knows each object's extrusion, so the
  expectation can be corrected rather than fudged.
* **Until that is implemented, judge the STEP rather than the level.** A real restriction shows as a sudden fall between
  consecutive checks; exclusions show as a slow slope. That is what the interim watcher on the user's print used, after the first
  version got it wrong.
* **Never widen a tolerance to make a known-good print pass.** Correct the expectation instead. A
  tolerance loosened to accommodate an explainable drift stops catching the thing it exists for.

## 7. Open, to be settled by measuring

* `WATCH_EVERY_LAYERS` and `WATCH_EVERY_MINUTES`. Start conservative; the right numbers come from
  running it against the recordings we already have, which is a free offline test set of real
  prints including tonight's failure.
* Whether `suspect` should become `failed` after N in a row.
* Whether the first-layer check deserves its own tighter prompt. It probably does: a first layer is
  a flat, high-contrast picture with one obvious question, and it is the highest-value catch.

## 8. The test that matters

Tonight's recording of the SV08 Max is on disk, and it contains the moment six parts came off.
**The acceptance test is that the watcher finds it** — run offline against those frames, with the
layer where it should have spoken written down. Anything that cannot catch a failure we already
have a recording of is not ready to watch a live print.

### What the recording actually shows, checked rather than assumed

One recorded job, **1,094 frames**, layers 144 to 155 covered continuously at
roughly 80 to 90 frames per layer (layers 153 and 154 carry 185 and 163, which is the pause and
the object-skip). The frames and their layer numbers are on disk and the files open. So the test
set exists.

Comparing a frame from **layer 146** against one from **layer 155**: the grid of parts is visibly
less regular, with gaps where the earlier frame has a continuous row. **There is a signal.** It is
not dramatic.

**And that is the honest finding: this camera is badly placed for this job.** It sits low and
oblique, which is ideal for watching the toolhead and poor for noticing that six items are missing
from a grid of seventy-five. A failure that would be obvious from above is subtle from here.

Three consequences for whoever builds this:

* **Do not tune against one camera.** What works on this low oblique view may be the wrong design
  for a top-down one, and vice versa.
* **The two-frame comparison is doing most of the work**, not the single image. That is already in
  §2 and this is the evidence for it.
* **Say so to the customer.** If the view is one the watcher cannot judge well, it is better to
  say that once when it is switched on than to miss things quietly. A watcher that knows what it
  cannot see is worth more than one that guesses.
