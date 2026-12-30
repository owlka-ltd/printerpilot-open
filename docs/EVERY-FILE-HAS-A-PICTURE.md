# Every print and every file is shown with a picture of it

**The rule.** Wherever the app (phone or Mac) shows a print, a job, a file or a model, a picture of THAT THING sits beside it.
A stock photo of the printer is not a picture of the file. A tile with no picture says why, in words.

**One rule, for every screen (after the user's screenshots).** A picture of the MODEL, always: the render inside the file, or one the hub
draws. The camera is a separate button on a printing job, and the photo of how a print came out lives in its details. A generic icon only when
there is no render at all, and then a sentence says why. A tile never changes picture between refreshes.

**One resolver, in the hub** (`hub/printerpilot_hub/print_picture.py`, `server._resolve_print_picture`), so every screen and both apps get
the same answer: `GET /v1/prints/{id}/picture`, `GET /v1/printers/{id}/job/picture`, `GET /v1/queue/{id}/picture`,
`GET /v1/queue/candidates/{adapt_job}/picture`. `X-Picture-Source` says which was used. For a print, running or ended, in order:
1. `embedded` the slicer's thumbnail in the file (3MF preview or G-code block), found by name in the PrinterPilot folder / Library
2. `project` the 3MF a G-code was sliced from
3. `printer` the render in the printer's own copy: Moonraker's G-code thumbnail (fetched in the background; `202` while it is coming), or
   for a Bambu the plate picture (`plate_<n>.png` of the plate being printed) read from the job's 3MF on the SD card in the same read
   that gives the model title. That read takes only the FRONT of the 3MF, where Bambu Studio puts the pictures and `3D/3dmodel.model`
   (`drivers/zip_head.py`): the user's 39 MB A1 job took 530 s to download whole mid-print and 6.8 s to read this way
4. `drawn` a drawing the hub already made (never started by the request), then
5. `drawn` a drawing the hub makes from the PRINTER'S copy of the G-code when that copy has no thumbnail and the Mac has no copy (none of the
   user's U1 G-codes carry a thumbnail). Started only for a RUNNING print: one download of the file being printed (a Moonraker GET), one at a
   time, deleted once drawn; `202` meanwhile. The drawing is kept, keyed to the printer's copy (name, size, time)
6. `none` a sentence saying why. There is NO camera step: a print whose file is gone from the printer and the hub shows the
   placeholder and the sentence, never a camera photo.
A queue item, queue candidate or file uses the render sources only.

**Stable.** A found render is remembered for a running print too (a file's render does not change while it prints), and a slow printer
yields a `202` ("being fetched"; the apps retry it) rather than a lesser picture. A finished print's picture is kept in `print_pictures/`
(capped at 48 MiB, oldest first), stamped with the rule version it was chosen under (`rule`, now 3); an entry without the current version
is ignored and replaced. A camera frame is never a source, and a kept entry that says `camera` is a miss. A running print's picture is never written to disk.

**Clients.** iOS: `FilePicture` + `PictureRequest` (`Features/Shared/FilePicture.swift`). Mac: `Picture.tsx` + the `picture` command.

**The guards** (they fail when a new place shows a file with no picture):
- iOS: `PrinterPilotTests/FilePictureTests.swift` (`PictureGuard`), per `some View` declaration.
- Mac: `hub/tests/test_desktop_every_file_has_a_picture.py`, per component.
Both match the field names this app uses for a file or print name, so a view that spells its field differently is invisible to
them; review a new screen for it. Each has an exemption list with a reason per entry. The lists can only shrink: an entry that is
now satisfied fails the test, and a ceiling must be edited to grow them.
