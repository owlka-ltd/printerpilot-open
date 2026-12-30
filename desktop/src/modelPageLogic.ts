// THE ONE MODEL PAGE's own rules (redesign Make and §10 row 3). Pure functions over the page's
// state (`ModelPageState`, kept on the hub per model so the phone and this Mac pick up where the other left off) and what
// the hub reported. `ModelPage.tsx` draws what these return; the tests in `__tests__/model-page.test.tsx` pin them.
//
// The rules, each a test:
// * ONE BUTTON. Step 1 says "Next: printer and colours" and never Slice. Step 2 has NO button until the printer and the
//   colours it REPORTS as loaded are on screen and confirmed; then "Slice for <printer>". After a slice, "Print".
// * A CONFIRMATION IS FOR ONE PRINTER AND ONE REPORT. Choosing another printer, the printer reporting different colours (a
//   head reloaded), or changing a colour's head clears it (the white-newts lesson).
// * ONCE ONLY. While a slice runs the button cannot be pressed again; Cancel is the only thing it offers.
// * CHANGING A SETTING MEANS SLICING AGAIN: it drops the finished slice, and keeps the confirmation (the printer and its
//   colours have not changed).
import type { LoadedHead, LoadedReport, ModelInspected, ModelPageState, PrinterFit, SettingEdits, SliceRunView } from './api'

export type Step = ModelPageState['step']

export function freshState(): ModelPageState {
  return {
    step: 'model',
    printer_id: null,
    confirmed: null,
    map: {},
    told: false,
    copies: 1,
    fill: false,
    one_colour: false,
    settings: {},
    preset: null,
    filament_preset: null,
    slice_job: null,
    sliced_at: null,
  }
}

/** A kept state from the hub (the phone may have written fields this app does not use, or left some out). */
export function fromKept(raw: unknown): ModelPageState {
  const s = freshState()
  if (!raw || typeof raw !== 'object') return s
  const r = raw as Record<string, unknown>
  const step = r.step
  if (step === 'model' || step === 'settings' || step === 'preview') s.step = step
  if (typeof r.printer_id === 'string') s.printer_id = r.printer_id
  const c = r.confirmed as Record<string, unknown> | null | undefined
  if (c && typeof c.printer_id === 'string' && typeof c.colours === 'string') {
    s.confirmed = {
      printer_id: c.printer_id,
      colours: c.colours,
      map: c.map && typeof c.map === 'object' ? (c.map as Record<string, number>) : {},
      at: typeof c.at === 'string' ? c.at : '',
    }
  }
  if (r.map && typeof r.map === 'object') s.map = { ...(r.map as Record<string, number>) }
  s.told = r.told === true
  if (typeof r.copies === 'number' && r.copies >= 1) s.copies = Math.floor(r.copies)
  s.fill = r.fill === true
  s.one_colour = r.one_colour === true
  if (r.settings && typeof r.settings === 'object') s.settings = { ...(r.settings as SettingEdits) }
  if (typeof r.preset === 'string') s.preset = r.preset
  if (typeof r.filament_preset === 'string') s.filament_preset = r.filament_preset
  if (typeof r.slice_job === 'string') s.slice_job = r.slice_job
  if (typeof r.sliced_at === 'string') s.sliced_at = r.sliced_at
  // A preview with no slice behind it is the settings step.
  if (s.step === 'preview' && !s.slice_job) s.step = s.printer_id ? 'settings' : 'model'
  return s
}

/** Is the confirmation still good: same printer, and the printer reports exactly what it reported when he confirmed? */
export function isConfirmed(s: ModelPageState, loaded: LoadedReport | null): boolean {
  const c = s.confirmed
  if (!c || !s.printer_id || c.printer_id !== s.printer_id) return false
  if (!loaded || loaded.printerId !== s.printer_id) return false
  if (c.colours !== loaded.fingerprint) return false
  return sameMap(c.map, s.map)
}

function sameMap(a: Record<string, number>, b: Record<string, number>): boolean {
  const ka = Object.keys(a).sort()
  const kb = Object.keys(b).sort()
  return ka.length === kb.length && ka.every((k, i) => k === kb[i] && a[k] === b[k])
}

/** The finished slice is dropped with the confirmation: a slice made for other colours must not be printed. */
function unconfirmed(s: ModelPageState): ModelPageState {
  return { ...s, confirmed: null, slice_job: null, sliced_at: null, step: s.step === 'preview' ? 'settings' : s.step }
}

/** A new report from the printer (it is read again while the page is open). A changed report clears the confirmation. */
export function reconcile(s: ModelPageState, loaded: LoadedReport | null): ModelPageState {
  if (!s.confirmed) return s
  if (loaded && loaded.printerId === s.printer_id && loaded.fingerprint === s.confirmed.colours) return s
  if (!loaded) return s // not read yet: nothing to compare with, and nothing to print with either
  return unconfirmed(s)
}

/** He picks a printer. The colours start on the hub's suggestion for it; anything confirmed or sliced is dropped. */
export function choosePrinter(s: ModelPageState, printerId: string, fit: PrinterFit | null): ModelPageState {
  if (s.printer_id === printerId) return s
  // Profiles belong to a printer: another printer starts from its own.
  return { ...unconfirmed(s), printer_id: printerId, map: { ...(fit?.suggested ?? {}) }, told: false, one_colour: false, preset: null, filament_preset: null }
}

/** He moves one of the file's colours to another head. Clears the confirmation (it was for the old match). */
export function setHead(s: ModelPageState, colour: number, tool: number): ModelPageState {
  if (s.map[String(colour)] === tool) return s
  return { ...unconfirmed(s), map: { ...s.map, [String(colour)]: tool }, told: true }
}

export function setOneColour(s: ModelPageState, on: boolean): ModelPageState {
  if (s.one_colour === on) return s
  return { ...unconfirmed(s), one_colour: on }
}

/** He confirms this printer and these colours, as the printer reports them now. */
export function confirm(s: ModelPageState, loaded: LoadedReport, at: string): ModelPageState {
  if (!s.printer_id || loaded.printerId !== s.printer_id) return s
  return { ...s, confirmed: { printer_id: s.printer_id, colours: loaded.fingerprint, map: { ...s.map }, at } }
}

/** "Change" on the confirmed line. */
export function unconfirm(s: ModelPageState): ModelPageState {
  return unconfirmed(s)
}

/** A changed setting means slicing again; the printer and colours stay confirmed. */
export function changeSettings(s: ModelPageState, settings: SettingEdits): ModelPageState {
  if (JSON.stringify(settings) === JSON.stringify(s.settings)) return s
  return { ...s, settings, slice_job: null, sliced_at: null, step: s.step === 'preview' ? 'settings' : s.step }
}

/** He picks a print profile (or a filament profile). A different profile means slicing again; the printer and colours
 *  stay confirmed. Changed settings are kept: they apply on top of whichever profile he chose. */
export function choosePreset(s: ModelPageState, preset: string | null): ModelPageState {
  if (preset === s.preset) return s
  return { ...s, preset, slice_job: null, sliced_at: null, step: s.step === 'preview' ? 'settings' : s.step }
}

export function chooseFilamentPreset(s: ModelPageState, name: string | null): ModelPageState {
  if (name === s.filament_preset) return s
  return { ...s, filament_preset: name, slice_job: null, sliced_at: null, step: s.step === 'preview' ? 'settings' : s.step }
}

/** The profiles that match what he typed: every word, in any order, in the name. Nothing typed: all of them. */
export function searchPresets(names: string[], text: string): string[] {
  const words = text.toLowerCase().split(/\s+/).filter(Boolean)
  if (!words.length) return names
  return names.filter((n) => words.every((w) => n.toLowerCase().includes(w)))
}

export function setCopies(s: ModelPageState, copies: number, fill = false): ModelPageState {
  const n = Math.max(1, Math.min(400, Math.floor(copies)))
  if (n === s.copies && fill === s.fill) return s
  return { ...s, copies: n, fill, slice_job: null, sliced_at: null, step: s.step === 'preview' ? 'settings' : s.step }
}

export function sliced(s: ModelPageState, slicedJob: string, at: string): ModelPageState {
  return { ...s, slice_job: slicedJob, sliced_at: at, step: 'preview' }
}

/** Which steps he may open: Settings once there is a model; Preview only with a slice. */
export function canOpen(s: ModelPageState, step: Step): boolean {
  if (step === 'preview') return !!s.slice_job
  return true
}

export function goTo(s: ModelPageState, step: Step): ModelPageState {
  return canOpen(s, step) ? { ...s, step } : s
}

export interface ButtonView {
  kind: 'next' | 'none' | 'slice' | 'slicing' | 'print'
  /** The button's words; null = there is no button. */
  label: string | null
  /** The line beside it. */
  caption: string
  enabled: boolean
  /** Cancel is offered beside it (a slice is running). */
  cancel: boolean
}

export interface ButtonCtx {
  loaded: LoadedReport | null
  /** The slicing run, if one is going or just ended. */
  run: SliceRunView | null
  /** A press has been sent and not answered yet. */
  pressing: boolean
  /** "21:41" for the caption after a slice. */
  slicedClock: string | null
  /** The Mac (hub) cannot be reached: Slice says so instead of starting. */
  offline?: boolean
  /** The file's colours have not been read yet (`/v1/adapt/inspect` has not answered). Until then the rows are one made-up
   *  "Colour 1", so a Slice would send a map missing every other colour and the hub refuses it ("Colour 2 has no filament
   *  chosen"): seen on the Mac sweep, when a kept, confirmed page offered Slice before the inspect answered. */
  readingColours?: boolean
  /** `nothingToConfirm`: the printer does not say what it holds and the model is one colour. */
  nothingToConfirm?: boolean
}

export const CAPTION_READING = "Reading the file's colours…"
export const CAPTION_MODEL = 'Slice appears once the printer and colours are confirmed'
export const CAPTION_UNCONFIRMED = 'Slice appears once you have confirmed the printer and colours'
export const CAPTION_CONFIRMED = 'Printer and colours confirmed'
export const CAPTION_UNASKED = 'Nothing is sliced until you press this'
export const CAPTION_FAILED = 'Your settings and colour choices are kept'

export function slicing(run: SliceRunView | null): boolean {
  return !!run && (run.stage === 'preparing' || run.stage === 'slicing')
}

/** THE ONE BUTTON, top right. */
export function button(s: ModelPageState, ctx: ButtonCtx): ButtonView {
  const unasked = !!ctx.nothingToConfirm
  const none = (caption: string): ButtonView => ({ kind: 'none', label: null, caption, enabled: false, cancel: false })
  if (slicing(ctx.run) || ctx.pressing) {
    return { kind: 'slicing', label: 'Slicing…', caption: ctx.run?.line ?? 'Starting the slice…', enabled: false, cancel: slicing(ctx.run) }
  }
  if (s.step === 'model') {
    return { kind: 'next', label: 'Next: printer and colours', caption: CAPTION_MODEL, enabled: true, cancel: false }
  }
  const confirmed = unasked || isConfirmed(s, ctx.loaded)
  if (s.step === 'preview' && s.slice_job && confirmed) {
    const when = ctx.slicedClock ? `Sliced ${ctx.slicedClock} · ` : ''
    return { kind: 'print', label: 'Print', caption: `${when}changing a setting means slicing again`, enabled: true, cancel: false }
  }
  if (!confirmed) return none(CAPTION_UNCONFIRMED)
  if (ctx.readingColours) return none(CAPTION_READING)
  if (ctx.offline) return none('Your Mac is not reachable. The slice will not start.')
  const failed = ctx.run?.stage === 'failed'
  const name = ctx.loaded?.printerName ?? 'this printer'
  return {
    kind: 'slice',
    label: failed ? 'Slice again' : `Slice for ${name}`,
    caption: failed ? CAPTION_FAILED : unasked ? CAPTION_UNASKED : CAPTION_CONFIRMED,
    enabled: true,
    cancel: false,
  }
}

/** May a Slice press go out now? Once only: never while one is being sent or running, and only when confirmed. */
export function maySlice(s: ModelPageState, ctx: ButtonCtx): boolean {
  return button(s, ctx).kind === 'slice' && !ctx.pressing && !slicing(ctx.run)
}

export interface ColourRow {
  number: number
  name: string
  colour: string | null
  /** The head this colour prints from, AS THE PRINTER REPORTS IT NOW; null when the chosen head is not reported. */
  head: LoadedHead | null
}

/** One row per file colour, each with the head it prints from, drawn from what the printer reports now (never from the
 *  file's own colour order). A file with no colours is one row. */
export function colourRows(inspected: ModelInspected | null, loaded: LoadedReport | null, s: ModelPageState): ColourRow[] {
  const colours = inspected?.colours.length ? inspected.colours : [{ number: 1, colour: null, name: 'Colour 1' }]
  const used = s.one_colour ? colours.slice(0, 1) : colours
  const heads = loaded?.heads ?? []
  return used.map((c) => {
    const tool = s.map[String(c.number)]
    const head = tool === undefined ? (heads.length === 1 ? heads[0] : null) : (heads.find((h) => h.tool === tool) ?? null)
    return { number: c.number, name: s.one_colour ? 'The whole model' : c.name, colour: c.colour, head }
  })
}

/** NOTHING TO CONFIRM (slicing must not need the filament colour): the printer
 *  is online, does not say what filament it holds, and the model prints in one colour. Slice is offered without a confirm. */
export function nothingToConfirm(inspected: ModelInspected | null, loaded: LoadedReport | null, s: ModelPageState): boolean {
  // Not read, or could not be read: the number of colours is unknown, never one. Offline: it may well say once it answers.
  if (!inspected || !loaded || !loaded.online || !s.printer_id || loaded.printerId !== s.printer_id) return false
  return loaded.heads.length === 0 && (s.one_colour || inspected.onlyColour != null || inspected.colours.length <= 1)
}

/** Can he confirm? The printer's report is read, and every colour has a head the printer reports. A printer that reports
 *  nothing can be confirmed for a one-colour file only, and the page says it did not report. */
export function confirmBlocked(rows: ColourRow[], loaded: LoadedReport | null, s: ModelPageState): string | null {
  if (!s.printer_id) return 'Choose a printer first.'
  if (!loaded || loaded.printerId !== s.printer_id) return 'Reading what the printer has loaded…'
  if (!loaded.online) return `The ${loaded.shortName} is offline, so it cannot say what is loaded.`
  if (loaded.heads.length === 0) return rows.length <= 1 ? null : `The ${loaded.shortName} did not say what is loaded.`
  if (rows.some((r) => !r.head)) return 'Choose a head for every colour.'
  return null
}

/** The map the slice is sent with: the shown rows, by head. null for a one-colour slice or a printer with one head. */
export function sliceMap(rows: ColourRow[], loaded: LoadedReport | null, s: ModelPageState): Record<string, number> | null {
  if (s.one_colour || !loaded || loaded.heads.length <= 1) return null
  const m: Record<string, number> = {}
  for (const r of rows) if (r.head) m[String(r.number)] = r.head.tool
  return Object.keys(m).length ? m : null
}

/** WHAT A SLICE WAS ASKED FOR: printer, colours, changed settings, copies, profiles. Recorded when Slice is pressed; a run
 *  that finishes after any of these changed is not this page's slice any more and is not kept (review). */
export function askSignature(s: ModelPageState, colourMap: Record<string, number> | null): string {
  const sorted = (o: Record<string, unknown>) => Object.fromEntries(Object.entries(o).sort(([a], [b]) => a.localeCompare(b)))
  return JSON.stringify({
    printer: s.printer_id,
    map: colourMap ? sorted(colourMap) : null,
    oneColour: s.one_colour,
    settings: sorted(s.settings),
    copies: s.copies,
    fill: s.fill,
    preset: s.preset,
    filament: s.filament_preset,
  })
}
