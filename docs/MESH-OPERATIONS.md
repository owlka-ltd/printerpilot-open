# Cutting into, and adding onto, a mesh

The recorded gap was "no operation currently takes a mesh". This is what was measured, what was built, and what is still
not possible. Every number below was produced by running it on the customer's own files in `~/Documents/PrinterPilot/`.

**Measurement conditions.** The machine's load average was between 15 and 110 during these runs (other agents were working),
so every time is a loose upper bound, not a benchmark. Where a route failed, it failed by not finishing or by giving a wrong
answer, not by being slow once.

## The finding that matters most: Route B lies

**Route B returned 84 mm3 for `postandpeg.3mf`, whose true volume is 2,046 mm3, and said nothing.** The model is two separate
objects; the kernel sewed them into two shells, the code took the first, the solid was reported VALID, and every later step
(the cut included) ran on 4 % of the model. Nothing in the result indicates it is wrong. A slow route gets noticed the first
time it is used; a route that returns a confident wrong answer does not, and a cutter built on it would have quietly removed the
wrong amount of material from a customer's real file. Had the choice been made on timings alone, and the large files met later,
this is what would have shipped. It is why Route C's output is checked against the input (volume, bounding box, closed
surface) and why anything it cannot vouch for is refused in words instead of attempted.

## The three routes, measured

Test cut: a vertical hole through the middle (5 % of the narrower side wide), then a box joined on the side, then a resize.

### Route A: bring the mesh into the CAD kernel (OCCT) as it comes

`build123d.import_stl` on five files (5,294 / 22,788 / 78,714 / 101,426 / 999,850 triangles) returned **one `Face`, invalid, zero
volume, on every one**. A boolean against it raises `Null TopoDS_Shape`. Nothing to time: it does not produce a solid.

### Route B: build a B-rep solid from the triangles (sew, make a solid, merge coplanar faces)

**Read the first row before the timings: this route can be wrong without being slow.**

| File | Triangles | Result |
| --- | --- | --- |
| `postandpeg.3mf` (two objects) | 5,294 | solid valid, **volume 84 mm3 against a true 2,046**: it took the first of two shells and said nothing. Cut 0.04 s |
| `DomeCalibrationTop_227pct.stl` | 22,788 | valid, 16,571 faces, sew 1.4 s, merge 0.5 s, validity check 1.3 s, cut 0.8 s, 9 s end to end, 0.7 GB |
| `Goblet_Base_Meadow_v3.stl` | 78,714 | sewing alone 43 s; **no finished boolean in 300 s** |
| `DomeCalibrationBottom_227pct.stl` | 101,426 | valid; sew 26 s, merge 10 s, check 6.5 s, cut 4.5 s, 61 s end to end, **2.3 GB** |
| `Robin_SUPPORTS_v3.3mf` | 999,850 | **never finished sewing in 300 s** |

It can work on a small simple model. It scales badly (every triangle becomes a face), the time and memory are unpredictable,
and the silent wrong answer on the two-object file is the dangerous part. A cut that "succeeds" on 4 % of the model is worse
than a refusal.

### Route C: stay in mesh space (`manifold3d`, loaded with `trimesh`)

Times are the boolean itself, forced to finish (the library is lazy, and the first run of this table was wrong for exactly
that reason and was redone).

| File | Triangles | To solid | Cut | Add | Resize | Peak memory |
| --- | --- | --- | --- | --- | --- | --- |
| `postandpeg.3mf` | 5,294 | 0.00 s | 0.00 s | 0.00 s | 0.00 s | 0.1 GB |
| `Goblet_Original_190pct_SV08Max.3mf` | 91,390 | 0.03 s | 0.01 s | 0.01 s | 0.00 s | 0.6 GB |
| `Goblet_Base_Meadow_v3.stl` | 78,714 | 0.03 s | 0.02 s | 0.02 s | 0.00 s | 0.2 GB |
| `DomeCalibrationBottom_227pct.stl` | 101,426 | 0.03 s | 0.02 s | 0.02 s | 0.00 s | 0.2 GB |
| `Three_Stands_Meadow_v3.3mf` (3 objects) | 236,142 | 0.05 s | 0.02 s | 0.02 s | 0.00 s | 1.0 GB |
| `Borealis-Fullsize...3mf` | 976,722 | 0.24 s | 0.10 s | 0.13 s | 0.04 s | 2.6 GB |
| `Robin_SUPPORTS_v3.3mf` (99 MB of XML) | 999,850 | 0.40 s | 0.15 s | 0.19 s | 0.06 s | 2.8 GB |

Reading the 3MF is the real cost (2.5 s for Robin), not the boolean. **Through the real sandbox, end to end, Robin is
about 6 s and 1.6 GB resident.** Seconds, not minutes, at a million triangles, which is the case Route B cannot do at all.

**Did it survive a slice?** Real OrcaSlicer, Snapmaker U1 presets, no printer involved:

* Robin with the hole (1,000,170 triangles): sliced, 18 s, 7.3 h estimate.
* `Goblet_Base` with the hole: sliced, 5 s, 5.8 h estimate. `postandpeg` with the hole: sliced.
* `DomeCalibrationBottom` and `Three_Stands` cut outputs: failed with Orca exit 206. **The untouched original
  `DomeCalibrationBottom` fails with the same 206**, so that is the model being larger than a U1 bed, not the cut. The
  `Three_Stands` original was not run as a control; it is 437 mm wide, so the same explanation is likely, but it was not proved.

### What the measurements found that nobody asked about

1. **A live defect in existing code: `meshcheck.py` called every slicer project "empty".** Bambu/Orca 3MFs keep their geometry
   in separate files inside the zip, as transformed instances. `meshcheck.read_mesh` read only the first `.model`. Run on 8 of the
   customer's own 3MFs (`postandpeg`, `Owl_lanterns_set`, `Blocky_Paddle`, `Turnip`, `Three_Stands`, `Goblet_Original_200pct`,
   `Owl_Pip`, `macaroon_FIXED`) it answered **"The model has no surface in it." for all 8.** Its only caller today is the Meshy
   download path (`meshy.py`), and a generator's single-object file reads fine, so the customer has not been shown this on his
   own files; but the function was wrong for exactly the files he downloads. Fixed on this branch: it now follows components and
   their placements, turns mirrored instances the right way out, and counts triangles before expanding instances. After the fix
   those 8 read: 6 are measured (e.g. `postandpeg` 5,294 triangles, 2 pieces), and 2 are refused as too big to check
   (`Turnip` expands to 6,815,742 triangles, `macaroon_FIXED` 2,057,086), which is the likely reason `Turnip` was killed
   earlier, though that was not proved. `trimesh` follows the same components in the mesh program.
2. **A plate of instanced copies explodes.** `Articulated_Wizard_by_Maker.3mf` is 15 MB and expands to **17,851,744
   triangles** (load 73 s, 3.6 GB, an 887 MB result file, 295 s). `Turnip.3mf` and `Thimblet_1x.3mf` were killed with
   SIGTERM after 207 s and 63 s; **I did not find out why** (most likely the memory pressure of the box, not established).
   Hence the 1,500,000-triangle ceiling, checked right after loading, and the memory/time kill.
3. **Real files can be physically impossible.** `Owl_lanterns_set.3mf`: each of its 44 objects has a mesh volume of 83,040 mm3
   inside a bounding box of 6,660 mm3, i.e. copies stacked on one spot. A boolean on it "works" and produces nonsense. The
   check "volume larger than its own bounding box" refuses it.
4. **Dropping zero-area triangles before trying makes things worse.** `Goblet_Base` has 9 places where the surface pinches,
   and removing degenerate triangles first turned a file the library accepts as it stands into a refusal. Repair is now the
   fallback, never the first step.

## Recommendation, and why

**Mesh space is the right answer, and the evidence is not close.** Route A does not produce a solid. Route B is right for
small models, unpredictable past 20,000 triangles and silently wrong on a multi-object file. Route C does a million-triangle
model in about a second of real work and its output survived a real slice.

The cost is the one the brief named: the result is a mesh. Parametric history is gone for that file.

## What was built

* `hub/printerpilot_hub/cad/mesh_child.py` — the program that does the work. Fixed code that ships with the hub; the customer's
  file is data. Loads STL or 3MF, makes each object a solid (or refuses in words), joins objects, builds the cutter (box,
  cylinder, sphere, or a second model), positions it, cuts or adds, and checks the result changed something.
* `hub/printerpilot_hub/cad/mesh_sandbox.py` — runs it under `sandbox.py`'s own operating-system profile, scrubbed
  environment, process group and kill-on-overrun watch (120 s, 4 GB, 256 MB file). It does not copy the sandbox; it calls it.
  It refuses to run if the sandbox is missing. A model-written script is unchanged: it still cannot import `trimesh`.
* `hub/printerpilot_hub/cad/meshwork.py` — the service: validates, finds the files (Library model or CAD design), runs one job
  at a time, files the result in the Library as a new model. The original is never opened for writing.
* `POST /v1/cad/mesh`, documented in `HUB-API-CONTRACT.md`.
* `meshcheck.py`: the 3MF reader above.
* `requirements-cad.txt`: `trimesh`, `manifold3d`, `lxml`, `networkx`, all permissive (MIT / Apache-2.0 / BSD).

## What a customer still cannot do

* Edit a mesh's sizes afterwards. The result is a mesh and says so.
* Keep colours, per-object settings, supports or paint from a slicer project. A 3MF's objects are joined into one plain
  model and the customer is told.
* Work on a model that is not a closed solid with a gap or pinch that cannot be mended, on copies stacked on one spot, or on
  more than 1,500,000 triangles. Each is refused in words with something to try; none is repaired for them.
* Work on a STEP or OBJ file (STL and 3MF only), or a mesh in the middle of a plate of many parts without joining them.
* Pick a spot by touching the model. The position is numbers from the middle of the model; nothing in the app calls this
  route yet (the iPhone has no screen for it, and no iPhone code was changed).
* Use it on a machine where the design engine's environment lacks the four packages: it answers 503 `unavailable` in plain words with
  NO command in it: a customer cannot run one, and the fix is a job for whoever set the hub up (the recipe is below and at the
  top of `hub/requirements-cad.txt`). **Today that is every customer install**: `hub/installer/build_app.sh` bundles only
  `requirements.txt`, so the packaged app has neither the design engine nor the mesh tools. Making that work with no terminal is
  an open product decision (see the end of this file), not something this route can paper over.
  **The hub's own `.venv` does not have `trimesh` or `manifold3d`**; neither does any interpreter on this Mac. The mesh tests ran
  against a scratch environment (`/tmp/pp-mesh-venv`) and `PRINTERPILOT_CAD_PYTHON` pointing at it.

## Known unknowns (named, not fixed)

* `Turnip.3mf` and `Thimblet_1x.3mf` were killed by SIGTERM after 207 s and 63 s when loaded with trimesh; the cause was not
  established. The expansion of instanced copies (see the `meshcheck` finding) is the likely reason, not a proved one.
* No untouched-original control was run for `Three_Stands_Meadow_v3.3mf` against the Orca exit 206 (the original
  `DomeCalibrationBottom` was, and fails identically).

## To deploy

Install the mesh tools into the design engine's environment in the SAME action as the merge (not before; the feature is not
deployed until then, and until then `/v1/cad/mesh` honestly answers 503 "not installed"):

    <design-engine python> -m pip install -r hub/requirements-cad.txt

`<design-engine python>` is the SEPARATE interpreter named by `PRINTERPILOT_CAD_PYTHON`, never `hub/.venv`: the hub's
`requirements.txt` pins `Pillow==11.1.0` and `requirements-cad.txt` (through `build123d`) needs `Pillow>=12.2`, so installing
the second into the hub's own environment fails. The full recipe is the comment block at the top of `hub/requirements-cad.txt`.
If `PRINTERPILOT_CAD_PYTHON` names a path that does not exist the route answers the same 503 (and the hub's log names the
path); it no longer says "try again".

## Running these tests

The mesh tests (`test_mesh_work.py`) need an interpreter with the mesh tools, found through `PRINTERPILOT_CAD_PYTHON`. **Without
it they SKIP, and plain `pytest` on the hub's own venv reports green with them skipped** unless you pass `-rs`. Set
`REQUIRE_CAD=1` to turn a missing tool into a failure, and read the summary line: a run that skipped the file did not test it.

    PRINTERPILOT_CAD_PYTHON=<cad-venv>/bin/python REQUIRE_CAD=1 hub/.venv/bin/python -m pytest -rs hub/tests/test_mesh_work.py
