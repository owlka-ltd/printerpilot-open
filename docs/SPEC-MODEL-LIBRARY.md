# Spec — model library, MakerWorld / Printables, lists and auto-adapt

V1 scope. Implements the model-browsing requirement ("Browse MakerWorld and Printables in the app",
"Lists and queues", "Auto-adapt every model to every printer") with the legal and technical route
settled rather than assumed.

---

## 1. How we reach MakerWorld and Printables — the route is SANCTIONED, not scraped

**Established.** Neither site publishes a developer API:

- **MakerWorld:** no documented public API, no developer portal, no access-token programme.
  Its Terms of Use grant an end user "a personal, non-transferable, non-exclusive, revocable,
  limited license to access and use the Services" — an end-user licence, not a developer one.
- **Printables:** no public API either. Prusa has repeatedly been asked and has not published one.
  Third-party scrapers exist; that is not a precedent we follow.
- **Thingiverse DOES have a real public API**, and is the one library where native in-app search is
  legitimately available.

**But Printables already sanctions exactly the pattern we need.** Prusa ships an official
Printables → PrusaSlicer integration: browsing Printables, one click sends the model straight into
the slicer. So "a third-party application receives a model from a logged-in user's own session" is
the supported, intended flow, not a workaround. We use the same shape.

### 1.1 Four routes, in order of preference

1. **The iOS share sheet and a URL scheme — the primary route.** `printerpilot://` plus a Share
   Extension, so "Share → PrinterPilot" from Safari on any model page, on any site, hands us the
   model or its page. Zero terms-of-service exposure, works on MakerWorld, Printables, Thingiverse,
   Cults, Thangs and anywhere else, and it is the same mechanism Prusa uses. **This is the route
   that must work flawlessly**; everything below is convenience on top of it.
2. **An in-app browser of the real sites** (`WKWebView`, the customer signed in with their own
   account, their own cookies, their own download entitlement). An "Add to PrinterPilot" toolbar
   button captures the page. We render their site; we do not re-implement it.
3. **Thingiverse native search** through its public API, so in-app search genuinely works somewhere.
4. **A partnership** with Bambu or Prusa is the only route to native MakerWorld/Printables search,
   and it is a commercial conversation, not an engineering task. Nothing here is blocked on it.

### 1.2 Rules that keep us on the right side of it

- **No crawler, no bulk fetch, no catalogue mirror.** We never enumerate, index or cache their
  listings. A list entry is a BOOKMARK: url, title, author, licence, thumbnail url, site. Nothing
  more.
- **Downloads happen in the customer's own session**, under their own account, through the webview
  or the share sheet. We never fetch a file with our own credentials and never on their behalf in
  bulk.
- **We never re-host.** A downloaded file lands in the customer's Library on their own machine, and
  nowhere else. Cloud mode stores it as their private file, not as a catalogue entry.
- **Licence is always shown** next to the model, taken from the page, and carried into the project.
  A model whose licence forbids commercial use shows that before a 75-up plate is sliced.
- **Attribution travels with the model** into the project and the Ledger, so "where did this come
  from" is always answerable.

---

## 2. The Library and lists

**Library**: models, projects, sliced files, lists. One per
customer, living where the compute lives.

**Lists** are the unit of intent, and the thing the Queue tab consumes:
- A list has a name ("PTA sale: 100 owl nightlight by Sat"), optional target date, and items.
- An item has: the model bookmark or a Library model, **quantity**, **colours/materials**, optional
  per-item notes, and a resolved state per paired printer (see §3).
- Lists feed the scheduler, which answers "can this date be met" with numbers rather than optimism,
  and says plainly when it cannot.

---

## 3. Auto-adapt — generalising `u1_prep.py`

When a model joins a list, the adapter prepares it **for every paired printer, in the background**,
and reports what it found. This is the generalisation of what an earlier conversion script already does for
the Snapmaker U1.

Per printer, per model:
1. **Fit and orient** to that printer's bed and exclusion zones.
2. **Map colours to what is actually loaded** — the U1's four heads, the A1's AMS trays — and
   compute flush volumes where the slicer needs them.
3. **Fill the plate** for the requested quantity, honouring the printer's real usable area.
4. **Apply that printer's start/end G-code and project-format version.**
5. **Apply learned fixes from print memory** for this model + printer, from the Print Ledger
   (`SPEC-PRINT-LEDGER.md`): the owl-nightlight "hold speed above 36 mm" fix is exactly this, and it
   must be applied automatically rather than remembered by a person.
6. **Slice, and record the real numbers**: per plate, per printer.

The result is the line the product exists to show: **"Ready for Max: 75 per plate, 27 h · U1: 24
per plate, 9 h 45"**. Every number comes from a real slice, never an estimate.

**Failures are first-class.** A model that cannot be adapted to a printer says why in one plain
sentence ("taller than the U1's 335 mm"), and the other printers still get their answer. A silent
omission here would be read as "this printer cannot do it", which may be false.

---

## 4. What V1 does not do

- No native MakerWorld or Printables search (no API exists; §1.4).
- No social features, no feeds, no following, no comments. The Community row
  is links out, and stays that way.
- No automatic downloading of a whole collection. One model at a time, by a human action.
