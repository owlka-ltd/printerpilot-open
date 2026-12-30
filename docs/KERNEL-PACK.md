# The design kernel: bundled in the Mac installer

The kernel rides in the installer, so slicing and CAD work on the customer's own machine with nothing to download on first use.

This replaces the first design on branch `cad-kernel-pack` (download on first use, independently approved, never merged). What
that design got right was kept and moved from first use to install time; what bundling made dead was deleted.

## What the customer gets

The Mac installer (`PrinterPilot Hub.app` on the DMG) now carries a complete design kernel, exactly as it already carried the hub's
own Python: a relocatable Python 3.11, `build123d 0.13.0` on OCCT 8.0.1, trimesh, manifold3d, lxml, networkx and every dependency,
bytecode already compiled, plus the licence material. Opening the app places it at `<data dir>/cad-venv`, which is where
`cad/interpreter.py` already looks, so nothing else is wired. Nothing is fetched at run time and no host is needed.

## What the installer does, step by step (`installer/app/install.sh`)

1. Stops the old hub, replaces the program folder wholesale (unchanged), writes the LaunchAgent (unchanged).
2. **Design kernel** (new), by running the installed hub's own `python -m printerpilot_hub.cad.kernel_pack install <bundled folder>`:
   1. If a `cad-venv` exists with no receipt (somebody's hand-made engine): stop. It is never replaced, repaired or
      removed, and the install carries on without comment.
   2. If the installed kernel carries a receipt naming THIS build and every file in it matches its recorded SHA-256: stop, having
      copied nothing. This is what a hub update that did not touch the kernel costs: a few seconds of hashing, no copy, no scan.
   3. Check there is room (kernel size plus 300 MB).
   4. Copy into `cad-venv.installing`, beside the live one, and clear any quarantine mark.
   5. Check every file against the index inside the bundle (SHA-256 per file, symlinks included). A damaged disk image or a failed
      copy stops here.
   6. Start the copy's OWN interpreter and have it build a box, refusing to count a kernel found anywhere but inside the copy. The
      first start of newly written files makes macOS's malware scanner look at all of them, which is where the time goes
      (measured below); it is paid here, not by the customer's first design.
   7. Write the receipt, move any previous kernel of ours aside, rename the new one into place, delete the old. A kill between the
      two renames is undone by the next install; a failed rename puts the old one back.
   Any failure removes the staging folder, leaves an existing `cad-venv` exactly as it was, and says why in a sentence.
3. Starts the hub (unchanged). A kernel that could not be set up does NOT stop the hub installing: the dialog says so and the app
   offers the retry.
4. **Opening the app again** at the same version also repairs the kernel if it went missing or damaged, before asking
   Remove/Keep; if it is whole that is a few seconds of hashing and nothing else. If the repair fails, it says so and still asks
   Remove/Keep (a full disk is the likely cause, and Remove is what frees it).
5. **Remove** deletes a kernel that carries our receipt (or our `.pack` folder with the receipt lost) and never a hand-made one. History, models and printers stay.

## What was deleted, and why nothing is left of it

| Deleted | Why it has no job now |
| --- | --- |
| `download()`, Range-resume, the 4-attempt retry with back-off, `_url_ok`, every `urllib` import | there is nothing to fetch |
| `verify_archive`, `unpack` (tar extraction with the `data` filter), `make_archive`, the `archive` command | there is no archive; the copy is checked file by file instead |
| `Installer` (background thread), `INSTALLER`, `hold_off_s`, strikes, `MAX_HOLD_OFF_S`, `ensure_started`, `PRINTERPILOT_CAD_PACK_AUTOSTART`, the `percent` and `phase` progress | the install is a step of the installer, not a hub-side job |
| `Manifest`, `load_manifest`, `kernel_pack_manifest.json`, `PRINTERPILOT_CAD_PACK_MANIFEST` | the signed, notarised app now vouches for the bundle; the file index inside it still catches a damaged copy. The archive hash and URL had no meaning left |
| `POST /v1/cad/kernel/install` | nothing in the hub can install from anywhere. `GET /v1/cad/kernel` stays: it reports `ready`, `missing`, `outdated`, `damaged`, `unsupported`, `blocked` |
| `build_kernel_pack.sh` (archive, manifest, `--base-url`, `--format`, `--sign`) | replaced by `build_cad_kernel.sh`, which only builds the tree; `build_app.sh` signs and indexes it with the rest of the app |
| `unpublished` and `installing` and `failed` states, "downloading (82 of 198 MB)" and the other network messages | no network step exists |
| `cad-pack-download` handling in `uninstall.sh` | nothing is downloaded |

**Kept, and why:** `disk_state` and `conventional_usable` (the hub must never hand a half-kernel or one for another version to the
worker), the file index and `check_tree`, the smoke test, the receipt, the staged-then-renamed switch with its rollback, the
hand-made-environment protection, `status()` and `unavailable()` (the plain-words 503), and the worker looking again at every
start so a kernel placed after the hub started is found. A test (`test_nothing_in_the_hub_can_fetch_a_kernel_from_the_internet`)
fails if any of the deleted names or an `urllib` import comes back.

## Sizes, measured on the real artefact (unsigned build)

Same machine, same day, `build_app.sh --no-sign`, installed with the app's own executable into a throw-away `HOME`
(`verify_app.sh` runs the same install and then exercises it).

| | before (hub-live) | after (this branch) | change |
| --- | --- | --- | --- |
| **DMG a customer downloads** | 58.9 MB (58,906,131 B) | **339.9 MB (339,895,346 B)** | **+281 MB** |
| App on the mounted image, uncompressed | 113.8 MB | 857.1 MB | +743 MB |
| **Installed on the customer's Mac** | 113.8 MB (all in `~/Library/Application Support/PrinterPilot`) | **857.0 MB** = 113.8 MB there + **743.2 MB** in `~/.local/share/printerpilot/cad-venv` | **+743 MB** |
| Time to run the installer | 3 to 8 s | **51 to 60 s** (almost all of it macOS scanning the new files, see below) | +about 50 s |
| Files in the kernel | none | 18,586 files, 2 symlinks, 5,664 modules compiled | |

**An earlier estimate (310 to 376 MB added) was right for the old way of writing the disk image and is not what a user has to
pay.** The disk image is the same bytes either way; how it is written decides the size, and `hdiutil create -srcfolder` is the poor
way to write it:

| how the disk image of this exact app is written | size | added over 58.9 MB |
| --- | --- | --- |
| `hdiutil create -format UDZO` (what `build_app.sh` did) | 437.3 MB | +378 MB (the top of the 310 to 376 range, give or take) |
| the same with `zlib-level=9` | 414.4 MB | +356 MB |
| `hdiutil create -format ULMO` (LZMA) | 361.2 MB | +302 MB |
| **create a read-write image, then `hdiutil convert` to UDZO (now the default)** | **339.9 MB** | **+281 MB** |
| the same converted to ULMO (`build_app.sh --lzma`) | 246.4 MB | +188 MB |

`--lzma` is opt-in because Apple's notary and stapler have not been run on a ULMO image from this pipeline (UDZO is the format
they have seen). It saves another 93 MB per download; try it on the first signed build and keep it if the notary and `stapler`
accept it.

**If the customer keeps the app after installing** (dragging it to Applications rather than deleting it from the disk image), the
857 MB app and the 857 MB install are both on disk: about 1.7 GB. The kernel is deliberately *not* kept twice inside the
program folder; the second copy is the app itself, which is also what the Remove button and the repair on reopening need.

The baseline was measured twice: the first read of its image was taken while it was still being written (46.7 MB, wrong), the
figure above is after the build had finished.

## Found while bundling (and fixed)

* **The "does it start" check rewrote about 5,000 compiled files in the tree it was vouching for.** It ran
  `python -I -c ...` and relied on `PYTHONDONTWRITEBYTECODE=1`, but `-I` makes Python ignore every `PYTHON*` variable. Found when the
  first real install failed its own `verify` straight afterwards. It now runs with `-B` and a throw-away `HOME` (which also stops a
  `.cache` folder appearing inside the kernel), and a test pins both.
* **`python -I` ignores `PYTHONDONTWRITEBYTECODE`** (isolated mode drops every `PYTHON*` variable). Any step that must not write
  bytecode has to say `-B` on the command line. A check that mutates what it verifies makes every later hash check meaningless.
* **Timestamp bytecode does not survive the trip.** The kernel was compiled in a scratch folder, then copied into the app, the
  disk image and the data folder. A timestamp `.pyc` is valid only while its source has the mtime it was compiled against, and
  `cp -R` does not keep it. The bytecode is now `unchecked-hash`, which does not depend on mtimes; the tree is sealed and
  hash-verified, so nothing can change a source behind it. (The hub's own payload has the same latent problem and is not touched
  here: it runs with bytecode writing off and so recompiles in memory at every start. Not measured.)

## The cost of bundling, stated

**Every hub release now re-ships and re-notarises the whole kernel.** The kernel changes only when `KERNEL_PIN` moves; the hub
changes constantly, and the notary is sent one ~340 MB disk image instead of a ~47 MB one. Apple's notary time was
**not measured**: submitting means uploading the image to Apple, which was out of bounds for this work. What can be said is that the
upload alone is ~5.8 times the size, and that the notary scans every Mach-O inside (341 `.so`/`.dylib` files in the kernel, against 63 in the
hub's own payload before). The first signed build will give the number; it should be recorded here then.

## Cold start (unchanged from the download design, still true)

The first import of a freshly written kernel takes 37 to 50 s on an M-series Mac, **and it is macOS's malware scanner**
(`XprotectService` at 66 to 83 % CPU), not compilation. A byte-for-byte copy of a warm tree is cold again; a rename keeps it warm.
So the installer pays it inside step 2.6 above (the better trade than the customer paying it on their first design), before the rename that switches the kernel on, and the customer's first design is
fast. Precompiled bytecode earns its place differently: the design sandbox forbids writing bytecode, so without it every generated
design recompiles (+1.6 to 2.6 s each time). `build_cad_kernel.sh` fails the build if any module lacks bytecode.

## Licence material and the source offer

`kernel_pack_licences.py` writes `LICENCES/` into the kernel: `NOTICES.md`, `OCCT/` (LGPL-2.1 and the Open CASCADE exception, copied
from the `V8_0_1` tag), `SOURCES.md` (the written offer) and every licence file the 62 Python packages ship. It states no legal
conclusion. Bundling removes the download-host question; **it does not remove the obligation to make the source available**.

* **The offer's address is a setting with no default**: `build_app.sh --source-url` or `PP_SOURCE_URL`, the page where whoever
  publishes the installer offers the source. A signed build without one refuses to run; `--allow-no-source-url`
  overrides, writing "ADDRESS NOT SET" into the offer so it cannot pass for a real one. The refusal is deliberate: it makes a licence
  obligation something the machine enforces rather than something a person remembers.
* Unknowns written down in `NOTICES.md`, unchanged: the wheel ships no OCCT licence text; `libfreeimage` and `libraw` are published
  upstream under a choice of licences including copyleft ones and nothing says which applies to these copies; the 100 native libraries'
  "usual licence" column was not verified against these builds; 3 packages ship no licence file and 2 declare none; `certifi` is MPL-2.0;
  `threejs_materials` is 89 MB of assets whose licence was not read. **Still open: a legal read before public release.**
* "Libraries stay replaceable" is true of the installed copy (plain files under `~/.local/share/printerpilot/cad-venv`), not of the
  signed disk image. Unchanged in substance from the download design.

## Not exercised, said plainly

* **Signing and notarising.** `build_app.sh` signs every Mach-O in the app (now including the kernel's 341 libraries and its own Python) with the
  same loop it already used; this was built `--no-sign` and neither the signing of the kernel's libraries nor Apple's acceptance of
  them was run. The sealed app's `files.json` is taken after signing for that reason.
* A notarised, hardened-runtime app launching the installed kernel. The kernel is a separate process with its own interpreter, so
  inherited restrictions should not apply, but nobody has watched it.
* Intel Macs: the kernel is arm64 only and the hub says so in plain words.
* The launcher shows only a notification while the roughly minute-long kernel step runs; there is no progress bar.

## Windows (slice W7)

The kernel pack and the sandbox for AI-written scripts now exist for x86_64 Windows. Everything below is written and tested against a
fake Windows API on a Mac; what the real Windows does is shown by the `cad` job of `.github/workflows/desktop-windows.yml`
(dispatch with `which = cad`), whose results are the only evidence for it. **Until that job has run, none of this is proven on Windows.**

* **The pack.** `hub/installer/build_cad_kernel_windows.ps1 -Into DIR [-SourceUrl URL] [-Index]` is the Windows twin of `build_cad_kernel.sh`:
  python-build-standalone 3.11 (its `python.exe` stays at the TOP of the folder, `Lib\site-packages` beneath), then
  `requirements-cad-windows.lock` installed by hash into the pack's own interpreter, licence material, bytecode compiled as
  unchecked-hash, a check that nothing remembers the build folder, and a start-up test. The lock is the Mac lock's versions with
  win_amd64 hashes (regenerate with the command in its header). **W5's installer build calls this script**; installing is the same
  `python -m printerpilot_hub.cad.kernel_pack install <folder>` as on a Mac.
* **Where it lives.** `<data dir>\cad-venv\python.exe` (a hand-made venv keeps `Scripts\python.exe`, still found). `kernel_pack.py` judges
  both layouts, accepts only AMD64, and renames the staged folder into place with `hostos.rename`, retrying for up to 90 s when the
  antivirus has a file in it open (`RENAME_PATIENCE_S`).
* **The sandbox** (`cad/winsandbox.py`, through ctypes). An AppContainer with NO capabilities (so no network and no loopback), made once under
  the name `PrinterPilot.CadSandbox`. Per run: the container's SID is given read and run on the interpreter's folders (once; checked first
  by reading the access list) and read and write on the one fresh work folder, BEFORE any file is put in it; the child is created
  suspended with `PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES`, put in a Job Object (`KILL_ON_JOB_CLOSE`, committed memory, live-process
  count and CPU time capped), and resumed. **Any failure refuses the run with one plain sentence and nothing executes; there is no
  unsandboxed fall-back.** Mesh work uses the same launcher.
* **Differences from the Mac, not hidden.** Memory is the job's committed memory, not resident size, so the same number is a slightly
  tighter cap. There is no per-process file-size limit; the host watches the work folder instead (twice the file cap, once a second). The
  CPU cap ends the process without an answer rather than saying so. The Mac's `RLIMIT_AS`/`RLIMIT_FSIZE` are not set (the children skip
  them where there is no `resource` module).
* **Not done.** Customer-facing text in the kernel/worker still says "this Mac" on Windows, and `LICENCES/NOTICES.md` is Mac-worded (it names
  `.dylib` files and `codesign`); both need a Windows wording before a customer sees them. Nothing signs the pack's DLLs.
  `python -m printerpilot_hub.cad.winsandbox remove` forgets the container (for W5's uninstaller).
