// The only way this app talks to anything. Every call is a Tauri command implemented in Rust;
// there is no `fetch` in the frontend and no bearer token in the webview.
//
// The hub sends no CORS headers, so a `fetch` to http://127.0.0.1:8095 from a webview origin
// would be blocked anyway. Keeping the HTTP in Rust means one code path on both platforms and
// nothing loaded in a web context can read the token.

import { invoke } from '@tauri-apps/api/core'

export type Group = 'needsYou' | 'onTrack' | 'ready' | 'offline'

export const GROUP_HEADING: Record<Group, string> = {
  needsYou: 'Needs you',
  onTrack: 'On track',
  ready: 'Ready',
  offline: 'Offline',
}

/** Screen order, top to bottom. Mirrors `status::Group::all()`. */
export const GROUP_ORDER: Group[] = ['needsYou', 'onTrack', 'ready', 'offline']

export interface PrinterCard {
  id: string
  /** Where the hub lists this printer in the ONE shared order (0 = first). */
  position?: number
  name: string
  group: Group
  state_label: string
  line: string
  percent: number | null
  job_title: string | null
  can_start_now: boolean
  why_not_startable: string | null
  nozzle_c: number | null
  bed_c: number | null
  colour: string | null
  /** A print is on the machine (printing or paused): the card uses the hero layout. Rust decides. */
  running: boolean
  print_name: string | null
  layer_text: string | null
  eta_text: string | null
  camera: CameraTile | null
  /** Said instead of a camera box when a running printer has no camera. */
  no_camera_text: string | null
  /** Which shipped printer photo is this one's (`src/assets/printers/<key>.jpg`), or null. */
  photo_key: string | null
  /** The card offers Controls: a job is on it, it is reachable and not watch-only. Rust decides (the controls rule). */
  can_control: boolean
  /** Paused, or failed with the job still loaded: the card stays under its Needs-you row. */
  stopped_with_job: boolean
  /** When the hub last heard from it (ISO). The screen counts its age from it. Absent from older builds. */
  heard_at?: string | null
  /** When the print should finish (ISO), running cards only. */
  eta_at?: string | null
  /** The hub's state word: printing, paused, idle, complete, cancelled, error, offline, unknown. */
  state_key?: string
  /** When the print started (ISO), running cards only. */
  started_at?: string | null
  /** Stop's question on a running card, naming what is lost, in the hub's own words (Rust `status::stop_confirm`). */
  stop_confirm?: string | null
  // ROBUSTNESS (Rust `status::PrinterCard`, `truth.rs`). All absent from an older build / hub; the screen then does as before.
  /** The print's stage in words ("Heating the bed"), said instead of "printing 0%". */
  stage?: string | null
  /** The finish time cannot be trusted yet: say "Working it out", draw no finish time. */
  finish_unknown?: boolean
  /** "Paused 3 h · nozzle cold, bed off". */
  paused_line?: string | null
  /** Paused with both heaters off: "Check before resuming" leads, Resume steps back. */
  paused_cold?: boolean
  /** The hub's word on the bed while paused: false = OFF, true = held hot, null/absent = not said. */
  paused_bed_hot?: boolean | null
  paused_reason?: string | null
  /** The next planned pause (a colour change), while it is still ahead. */
  next_pause?: { label?: string | null; at?: string | null; text?: string | null } | null
  /** `job.skip`: the one answer to "can an object be skipped". Absent = the old rule. */
  skip?: { available: boolean; reason?: string | null } | null
  /** The print finished and its part is still on the plate. */
  done?: boolean
  done_line?: string | null
  /** What the printer can do. Empty = not loaded: nothing is filtered. */
  capabilities?: string[]
  /** "3 colours" / "PLA", under the print's name. */
  material_line?: string | null
}

/** One "Needs you" row: what happened and the buttons that do the thing (Rust `needs_you.rs`, the phone's rules). */
export type NeedsYouAction = 'resume' | 'openCamera' | 'clearAlerts' | 'retry' | 'dismiss' | 'restartAndReheat' | 'planResume'
export interface NeedsYouItem {
  printerId: string
  printerName: string
  kind: 'error' | 'paused' | 'wentOffline' | 'alert'
  message: string
  progressNote: string | null
  expectState: string
  actions: NeedsYouAction[]
}
export interface PrintersScreen {
  cards: PrinterCard[]
  needsYou: NeedsYouItem[]
  /** Every printer id in the ONE shared order (the hub's). */
  order: string[]
}
export interface PlanResumeWords { intro: string; steps: string[]; footnote: string }

/** Which Library model a running print was made from: exactly one, or a sentence saying why not. */
export type ModelMatch =
  /** `scale` is the fraction the print was made at (0.6 = 60%) when the hub knows it. */
  | { kind: 'one'; model: ModelChoice; scale?: number | null }
  /** No model is linked but the hub KEPT the print's own G-code: open it (picture, layers, settings) and offer "Find the original". */
  | { kind: 'keptFile'; path: string; name: string; sourceSentence: string | null }
  | { kind: 'unsure'; sentence: string }
  /** The hub is still getting the print's file from the printer: show the sentence and ask again. */
  | { kind: 'fetching'; sentence: string }

export interface LocalCandidate {
  path: string
  name: string
  where: string
  size: number | null
  libraryId: string | null
  score: number | null
  /** The fraction the print was made at (0.6 = 60%) when the hub could tell from the shape. */
  scale: number | null
  why: string
}
export interface OnlineResult {
  site: string
  title: string
  url: string
  designer: string | null
  /** The site's cover, served by the hub (render first). */
  pictureUrl?: string | null
}
export interface FoundOriginal {
  query: string
  local: LocalCandidate[]
  online: OnlineResult[]
  onlineNote: string | null
  shapeNote: string | null
  printedSizeMm: number[] | null
  searched: string[]
}
export interface GcodeSettings {
  rows: [string, string][]
  count: number
}
/** A print whose G-code the hub kept but whose model is not linked: what the kept-print screen needs. */
export interface KeptPrint {
  printerId: string
  /** The print's file name on the printer: the key the hub links by. */
  file: string
  path: string
  name: string
  sourceSentence: string | null
}
/** "Printed at 60%": null when the print was made at full size or the hub does not know. */
export function printedAt(scale: number | null | undefined): string | null {
  if (scale == null || !Number.isFinite(scale) || scale <= 0 || Math.abs(scale - 1) < 0.005) return null
  return `Printed at ${Math.round(scale * 100)}%`
}

/**
 * ONE PRINTER CAN APPEAR TWICE. A printer that is printing and carrying a warning is in both
 * "Needs you" and "On track", which is the phone's rule (`PrintersLogic.swift:27-28`) — it is
 * still on track, and the warning still wants an answer. So a list of cards must be keyed by
 * group AND id, never by id alone, or React drops one of the two.
 */
export const cardKey = (c: PrinterCard) => `${c.group}|${c.id}`

/**
 * One entry per real printer, for anywhere that is a LIST OF MACHINES rather than a list of
 * screen rows — the print sheet's destination list, and the printer count. Without this the
 * sheet offers the same printer twice whenever it is printing with a warning on it.
 */
export function distinctPrinters(cards: PrinterCard[]): PrinterCard[] {
  const seen = new Set<string>()
  const once = cards.filter((c) => (seen.has(c.id) ? false : (seen.add(c.id), true)))
  // A list of machines is in the shared printer order (the cards arrive grouped by state).
  return once.every((c) => c.position !== undefined) ? once.slice().sort((a, b) => a.position! - b.position!) : once
}

/**
 * The HEADINGS on screen. "Offline" has none: the phone renders offline printers underneath the
 * "Ready" heading as a different-looking row, not as a section of their own.
 */
export const GROUP_HEADING_OR_NONE: Record<Group, string | null> = {
  needsYou: 'Needs you',
  onTrack: 'On track',
  ready: 'Ready',
  offline: null,
}

export type Sort = 'lastPrinted' | 'lastOpened' | 'modified' | 'name' | 'largest'

/** The words on the control, and the order they appear in. Mirrors `sort::Sort`. */
export const SORTS: { value: Sort; label: string }[] = [
  { value: 'lastPrinted', label: 'Last printed' },
  { value: 'lastOpened', label: 'Last opened' },
  { value: 'modified', label: 'Last changed' },
  { value: 'name', label: 'Name' },
  { value: 'largest', label: 'Largest first' },
]

/** The default, and the reason is in `sort.rs`: it is the only date true for every file. */
export const DEFAULT_SORT: Sort = 'modified'

export interface FileRow {
  path: string
  name: string
  detail: string
  kind: string | null
  kindWord: string | null
  hasThumbnail: boolean
  readyToPrint: boolean
  /** The hub's slicer takes this file, so the sheet offers Slice. */
  canSlice: boolean
}

export interface FileList {
  countText: string
  folderPath: string
  truncated: boolean
  rows: FileRow[]
}

export interface PrintPlan {
  /** Printer ids the FILENAME suggests the file was sliced for. A hint, never an answer. */
  suggested: string[]
}

/** Settings > Connection (Rust `connection.rs`). */
export interface ConnectionView {
  how: string
  testLabel: string
  canForget: boolean
  forgetLabel: string
  forgetQuestion: string
  forgetDetail: string
  forgetYes: string
  forgetNo: string
}
export interface ConnectionTest { ok: boolean; line: string }
export interface Connection {
  paired: boolean
  base: string
  problem: string | null
  needsACode: boolean
  /** The hub is on another computer and this app reaches it through PrinterPilot's relay. */
  viaRelay: boolean
}

export interface StartResult {
  state: string
  entryId: string | null
  printerName: string | null
  fileName: string | null
  reason: string | null
  fix: string | null
}

// ------------------------------------------------------------------------------------- Jobs
// Every sentence below was written in Rust (`jobs.rs`, a port of the phone's JobsLogic and
// JobDetailLogic). This file only names the shapes.

export type Tone = 'neutral' | 'good' | 'warning' | 'bad' | 'info'

export interface Thumb {
  /** The file to ask `thumbnail` about; null means draw the kind icon alone. */
  path: string | null
  kind: string | null
  mayHavePicture: boolean
}

export interface HistoryRow {
  /** `printer|print`: a print id is only unique within one printer. */
  key: string
  printerId: string
  printId: string
  title: string
  /** The slicer settings the file was named after, when it was: a muted line under the title. */
  detail: string | null
  printerName: string | null
  when: string
  duration: string
  outcome: string
  outcomeTone: Tone
  /** One line, the worst thing, or null. Null is the common case: a clean print says nothing. */
  summary: { sentence: string; tone: Tone } | null
  thumb: Thumb
}

export interface History {
  rows: HistoryRow[]
  countText: string
  /** Set when some printers' history failed to load and others did. */
  problem: string | null
}

export type DetailRow =
  | { kind: 'fact'; label: string; value: string }
  | {
      kind: 'filament'
      slot: string | null
      material: string | null
      brand: string | null
      colourHex: string | null
      colourWord: string | null
      spool: string | null
    }
  | { kind: 'event'; atText: string; text: string; tone: Tone }
  | { kind: 'note'; text: string }

export interface DetailSection {
  id: string
  title: string
  rows: DetailRow[]
}

export interface AskEntry {
  /** The hub's ledger id for this print; handed back unchanged to `askWhy`. */
  attemptId: string
  /** The id of the detail section the card sits right under. */
  afterSection: string
  title: string
  suggestions: string[]
}

export interface JobDetail {
  title: string
  detail: string | null
  headline: string
  headlineTone: Tone
  sections: DetailSection[]
  hasLedgerRecord: boolean
  printerName: string | null
  hasPictures: boolean
  thumb: Thumb
  /** Present when the hub has a record of this print to answer "why" from. */
  ask: AskEntry | null
  /** "How many parts came out usable?": present once the print has ended and the hub holds a record to attach it to. */
  usable: UsableView | null
  /** "The bed it printed on": absent when the hub recorded nothing about the bed. */
  bed: BedHint | null
  /** The printer's file and when the print started: what "Layers" asks the hub for (`GET /v1/print-files`). */
  file: string
  startedAt: string
}

/** The two steppers, every limit and every word decided in Rust (`printdetails.rs`). */
export interface UsableView {
  question: string
  attempted: number
  usable: number
  attemptedLabel: string
  usableLabel: string
  attemptedMin: number
  attemptedMax: number
  usableMin: number
  usableMax: number
  saveLabel: string
}

export interface KeyLine { key: string; label: string; value: string }
export interface SettingEntry { key: string; value: string; haystack: string }
/** The slicer settings a print was sliced with. `recorded` false = the hub holds none, and `noneWords` says so. */
export interface SettingsView {
  recorded: boolean
  title: string
  note: string
  noneWords: string | null
  keyHeading: string
  keyLines: KeyLine[]
  allHeading: string
  searchPrompt: string
  entries: SettingEntry[]
}

export type BedState = 'captured' | 'unsupported' | 'unreachable' | 'failed' | 'notRecorded'
export interface BedHint { title: string; state: BedState; words: string | null }
export interface BedView {
  title: string
  /** `captured` (with a mesh), `unsupported` / `unreachable` / `failed` (words), or `couldNotLoad` (words). */
  state: string
  words: string | null
  mesh: number[][] | null
  /** The whole recorded mesh (with its extent and measured points) for the bed screen. */
  meshData?: BedMeshData | null
  profile: string | null
  whenNote: string | null
}

export interface Picture {
  jobId: string
  /** The hub's own time string; handed back unchanged to fetch the frame. */
  at: string
  layer: number | null
  timeText: string
}

export interface PicturesView {
  entries: Picture[]
  /** Slider positions where the recorder flagged something other than a plain state change. */
  marks: number[]
  note: string | null
  problem: { text: string; canRetry: boolean } | null
}

// ------------------------------------------------------------------- Printer detail (a read; controls are below)
// Written in Rust (`printer_detail.rs`). Charts arrive in unit space: x and y are 0..1 with y UP,
// and the screen only scales them to pixels.

export interface Fact {
  label: string
  value: string
}
export interface TempRow {
  label: string
  text: string
  heaterOff: boolean
}
export interface AlertRow {
  levelWord: string
  tone: Tone
  text: string
  atText: string | null
}
export interface ChartPoint {
  x: number
  y: number
}
export interface ChartTick {
  at: number
  label: string
}
export interface Chart {
  title: string
  xLabel: string
  lines: { dashed: boolean; points: ChartPoint[] }[]
  marker: ChartPoint | null
  reference: ChartTick | null
  xTicks: ChartTick[]
  yTicks: ChartTick[]
  caption: string | null
}
export interface PrinterDetail {
  id: string
  name: string
  colour: string | null
  stateLabel: string
  line: string
  percent: number | null
  jobTitle: string | null
  facts: Fact[]
  temps: TempRow[]
  tempsNote: string | null
  alerts: AlertRow[]
  charts: Chart[]
  chartsNote: string | null
  camera: { id: string; name: string; note: string | null } | null
  /** The tier chip and the sheet it opens (`abilities.rs`); null when the hub named no tier. */
  abilities: Abilities | null
  /** The swatch strip at the top of the filament card (`materials.rs`); empty means no strip. */
  materials: MaterialSwatch[]
  /** The PrintTools card on a multi-tool Bambu (`print_tools.rs`); empty or absent means no card. */
  printTools?: PrintToolRow[]
  /** The 24 named colours of the colour popover; empty when no reel here can be set. Absent from an older build. */
  colourPalette?: PaletteColour[]
  /** The AMS humidity lines (`ams.rs`). Absent or empty: nothing is drawn. */
  ams?: AmsView
}
export interface PaletteColour { name: string; hex: string }
export interface AmsLine {
  unit: string
  text: string
  damp: boolean
  drying: string | null
  note: string | null
  spoken: string
}
export interface AmsView { lines: AmsLine[]; footnote: string | null }
export interface PrintToolRow {
  index: number
  label: string
  place: string | null
  temps: string
  nozzle: string | null
  colourHex: string | null
  purpose: string | null
  reported: boolean
  note: string | null
}

/** Written in Rust (`abilities.rs`): the phone's tier chip and "What you can do from here" sheet. */
export interface Abilities {
  chip: { word: string; tone: 'watch' | 'control' | 'full'; label: string }
  title: string
  pairedFor: string
  canHeading: string
  can: string | null
  cannotHeading: string
  cannot: string | null
  cannotReason: string | null
}

// ------------------------------------------------------------------- Alerts
// Written in Rust (`alerts.rs`), the phone's notification centre: every printer's alerts in one list, the unread
// count, and Clear. Every sentence and every decision is Rust's; this side draws.

export interface AlertRowView {
  id: string
  printerId: string
  printerName: string
  /** The print's real name as the printer reports it. Null when the printer has no print. */
  jobName: string | null
  /** Set when the print is still the printer's current one: draw its picture with `Picture of={{ printerJob }}`. */
  jobPictureOf: string | null
  /** What kind of alert it is: `errorCode` is the one with a Clear on the row. */
  category: string
  title: string
  /** Null on a recovery: nothing is left to do. */
  advice: string | null
  text: string
  tone: Tone
  unread: boolean
  recovered: boolean
  /** Null on a condition (offline, driver error): it has no honest time. */
  atText: string | null
  whenText: string | null
  /** The hub can Dismiss it and bring it back with Undo. False for a printer not answering (a transient condition). */
  canDismiss: boolean
  /** Wave 3 (c): the hub's frozen picture for this notice, `/v1/notices/{id}/picture`. */
  pictureUrl?: string | null
}
export interface AlertsScreen {
  rows: AlertRowView[]
  earlier: AlertRowView[]
  unread: number
  canClear: boolean
  emptyTitle: string | null
  emptyMessage: string | null
}
export interface ClearOutcome {
  sentence: string
  failed: string[]
}

// ------------------------------------------------------------------- Filament
// Written in Rust (`filament.rs`). Every word and figure is decided there; this side draws.
export interface FilamentSheet {
  title: string
  slot: number
  reelId: string | null
  reelName: string | null
  headline: string | null
  confidenceText: string | null
  heading: string
  intro: string
  gramsLabel: string
  gramsNote: string | null
  materialLabel: string | null
  button: string
  busyButton: string
}
export interface FilamentRow {
  slotLabel: string | null
  reel: {
    name: string
    headline: string
    uncertain: boolean
    tone: 'normal' | 'danger' | 'warning'
    aside: string | null
    confidenceText: string
  } | null
  offer: { title: string; note: string | null; action: string } | null
  spoken: string
  /** Wave 3 (d): run-out and usual-rate sentences under the figure. Absent from an older build. */
  forecast?: { text: string; tone: 'warning' | 'quiet'; basis: string | null }[]
  sheet: FilamentSheet
  /** A reel set on the printer itself: "How full is this reel?" with the hub's own choices. Absent from an older build or hub. */
  fullness?: { question: string; slot: number; choices: { fraction: number; label: string }[] } | null
}
/** What a fullness tap sends: the app's own words, decoded by `filament::FullnessAnswer` (camelCase fields). */
export interface FullnessAnswer {
  printerId: string
  slot: number
  fraction: number
}
/** One loaded material's dot, decided in Rust (`materials.rs`). */
export interface MaterialSwatch {
  /** Always a valid `#RRGGBB`. */
  colour: string
  active: boolean
  /** Type (and percentage) beside the dot; only for a lone material. */
  text: string | null
  /** "7%" in the warning colour; only with several materials. */
  low: string | null
  spoken: string
  /** The hub said this colour was typed in, not read from the reel: drawn hatched. Absent from an older build. */
  unconfirmed?: boolean
  /** The hub marked this slot unverified (a 2.85 mm reel on a virtual slot, never confirmed on a real report). */
  unverified?: boolean
  /** Wave 3 (a). All absent from an older build, which then draws a plain dot. */
  slot?: string
  place?: string
  settable?: boolean
  notSettableWhy?: string | null
  colourName?: string
  midPrintConfirm?: string | null
  sameAs?: string[]
  /** Wave 3 (d): "Runs out during this print (around 03:40)". */
  runsOut?: string | null
  /** Wave 3 (a), a printer that stores no colour: "Saved in PrinterPilot. The printer does not store colours.", under the picker. */
  colourNote?: string | null
  /** True: picking a colour saves it on the hub's reel record (`filament_save_colour`), not as a printer command. */
  savesInHub?: boolean
}
export interface FilamentView {
  rows: FilamentRow[]
  /** Wave 3 (a): one dot per reel whose colour the hub keeps (a printer that stores none). Absent from an older build. */
  hubColours?: MaterialSwatch[]
  hubPalette?: PaletteColour[]
}

// ------------------------------------------------------------------- Queue
// Written in Rust (`queue.rs`). Every sentence is the hub's or the phone's own; this side draws.
// The Ready card has the phone's Start and Send anyway. Both run only when pressed.

export interface QueueTransferLine {
  text: string
  /** 0..1, only while the file is going across. */
  progress: number | null
}
export interface QueueNote {
  text: string
  tone: Tone
}
export interface QueueReady {
  entryId: string
  /** Where Start sends it: the printer the hub said is free. */
  printerId: string
  /** A send is in flight, so the button is shown and cannot be pressed. */
  busy: boolean
  message: string
  transfer: QueueTransferLine | null
  notes: QueueNote[]
  problem: string | null
  caption: string | null
  /** Which of his queues offered it. */
  queueName: string | null
}
export interface QueueColourPair {
  needHex: string | null
  needType: string | null
  loadedHex: string | null
  loadedName: string | null
  /** False when the hub's own match says the loaded reel is a poor fit. */
  fits: boolean
}
export interface QueuePlan {
  printerName: string | null
  /** "3h 21m on SV08 Max"; null when the hub does not know. */
  timeText: string | null
  timeBasis: string | null
  gramsText: string | null
  doneText: string | null
  colours: QueueColourPair[]
  colourNote: string | null
  warnings: string[]
}
export interface QueueEntry {
  id: string
  position: number
  name: string
  target: string
  sizeText: string
  transfer: QueueTransferLine | null
  problem: string | null
  canMoveUp: boolean
  canMoveDown: boolean
  canRemove: boolean
  queueId: string | null
  kind: 'file' | 'printer_file' | 'model' | 'link' | string
  /** False for a model or link: it needs preparing, and Start is never offered. */
  startable: boolean
  needs: string | null
  libraryId: string | null
  url: string | null
  site: string | null
  plan: QueuePlan | null
  /** The hub's own reason a job that could start has no Start offered ("Can't start yet: ..."). Null when it said none. */
  blockedReason?: string | null
  /** The printer this job's queue prints on, when it is exactly one. Jobs groups by it. Absent from older test fixtures. */
  targetPrinterId?: string | null
  /** The printer the file was prepared for: where a refused job's Try again starts it when its queue prints on several. */
  preparedForPrinterId?: string | null
  /** It cannot start as it is, and nothing behind it will. Its row has the fix and Remove; never a skip. */
  stuck?: QueueStuck | null
}
export interface QueueStuck {
  reason: string
  fix: string | null
  /** The ONE fix button; null when the fix is removing it (the row's own Remove does that). */
  fixButton: { action: 'prepare_again' | string; label: string } | null
}
/** One of his queues. */
export interface QueueSection {
  id: string
  name: string
  feedsText: string
  allPrinters: boolean
  printerIds: string[]
  doneText: string | null
  implicit: boolean
  entryIds: string[]
}
export interface QueueChoice {
  id: string
  name: string
  feedsText: string
  /** The queue feeds every printer. */
  feedsAll?: boolean
  /** The printer ids it feeds, when not all. */
  feeds?: string[]
}
/** Which printers a queue feeds: all of them, or the listed ones. */
export interface QueueLinks {
  all: boolean
  printers: string[]
}
/** Something to put in a queue: exactly one of libraryId, printerFile, url. */
export interface QueueSource {
  queue?: string | null
  libraryId?: string | null
  printerFile?: { printer: string; path: string } | null
  url?: string | null
  title?: string | null
  thumbnailUrl?: string | null
  name?: string | null
  /** A G-code file in the PrinterPilot folder, with the printer the customer said it was sliced for. */
  path?: string | null
  preparedFor?: string | null
}
/** Something to put on a list: exactly one of libraryId, url. */
export interface ListSource {
  libraryId?: string | null
  url?: string | null
  title?: string | null
  thumbnailUrl?: string | null
}
export interface QueueAdded {
  text: string
}
// Browsing the hub's Mac (`mac_browser.rs`) and the Queue's "Add a file" (`queue_add.rs`). Rust decides every word, order and
// button; these are only the shapes it sends. The paths in them are the HUB's computer's, never this one's.
export interface MacPlace {
  id: string
  name: string
  path: string
  cloud: boolean
}
export interface MacPlacesSection {
  title: string
  note: string | null
  places: MacPlace[]
}
export interface MacPlacesView {
  sections: MacPlacesSection[]
  places: MacPlace[]
  searchPrompt: string
}
export interface MacRow {
  name: string
  path: string
  isDir: boolean
  kind: string | null
  tappable: boolean
  dimmed: boolean
  wantsPicture: boolean
  detail: string | null
  modified: string | null
}
export interface MacFolderView {
  path: string
  name: string
  crumbs: { name: string; path: string }[]
  up: string | null
  rows: MacRow[]
  empty: string | null
  truncated: string | null
  sorts: { id: string; label: string }[]
}
export interface MacArranged {
  rows: MacRow[]
  empty: string | null
}
export interface MacQuestion {
  path: string
  name: string
  title: string
  intro: string
  note: string | null
  options: { choice: string; title: string; consequence: string }[]
  footer: string
  notNow: string
}
export type MacResolution = { kind: 'use'; path: string; name: string } | { kind: 'ask'; question: MacQuestion } | { kind: 'failed'; message: string }
export type MacAnswer = { kind: 'done'; path: string; name: string; notes: string[] } | { kind: 'failed'; message: string }
export interface CandidateRow {
  adaptJob: string
  name: string
  printerId: string
  printerName: string
  sizeBytes: number
  detail: string
  picture: string
}
export interface CandidatesView {
  heading: string
  rows: CandidateRow[]
  empty: string | null
  chooseTitle: string
  chooseDetail: string
}
export interface CandidateOptions {
  mode: 'queue' | 'printer' | string
  heading: string
  options: { id: string; label: string; detail: string | null }[]
  selected: string | null
  none: string | null
  confirm: string
  working: string
  footer: string
}
export interface GcodeRow {
  printerId: string
  printerName: string
  madeForThis: string | null
  warning: string | null
  checking: { text: string; hint: string; skip: string }
}
export interface GcodeChoose {
  path: string
  name: string
  title: string
  headline: string
  rows: GcodeRow[]
  empty: string | null
  failedAction: string
}
export type GcodeStep = { kind: 'choose'; choose: GcodeChoose } | { kind: 'added'; text: string }
export interface GcodeReview {
  printerId: string
  printerName: string
  headline: string
  findings: { sentence: string; fix: string | null }[]
  wouldBeStopped: boolean
  note: string
  addAnyway: string
  chooseAnother: string
}
export type GcodeCheck = { kind: 'clean' } | { kind: 'review'; review: GcodeReview }
export interface NextUp {
  printerId: string
  name: string
}
export interface ListItem {
  id: string
  kind: 'library' | 'link' | string
  title: string
  detail: string
  missing: boolean
  pictureAddress: string | null
  libraryId: string | null
  url: string | null
  site: string | null
  canQueue: boolean
}
export interface ListData {
  id: string
  name: string
  isDefault: boolean
  countText: string
  items: ListItem[]
}
export interface ListsView {
  lists: ListData[]
  notice: string | null
  created: string | null
}
export interface QueueStop {
  sentence: string
  fix: string | null
}
/** Why a Start did not go ahead, in the hub's words. */
export interface QueueStartProblem {
  text: string
  stops: QueueStop[]
  /** True only for a pre-flight stop: "Send anyway" then replaces "Start". */
  canSendAnyway: boolean
  /** The hub wants the trays confirmed first (H3C): the screen opens the tray picker. */
  needsTrayConfirmation?: boolean
  /** A chosen tray holds another colour: the picker offers "use it anyway". */
  colourMismatch?: boolean
}

/** One loaded tray (`trays.rs` `TrayChoice` / `PlanTray`). `tool` is 0-based; the screen writes PrintTool tool + 1. */
export interface TrayChoice {
  slot: number
  /** "AMS 1, slot 3", or "Tray 3" when the hub did not say. */
  label: string
  colourHex: string | null
  material: string | null
  type: string | null
  tool: number | null
  remainingPct: number | null
  addressable: boolean
}
export interface TraysView {
  trays: TrayChoice[]
  problem: string | null
}
/** How one tray compares with what a colour needs (the hub's `colour_band`, `type_ok`, `tool_ok`). */
export interface TrayPlanOption {
  slot: number
  colourBand: string | null
  typeOk: boolean | null
  toolOk: boolean | null
}
export interface TrayPlanRow {
  filament: number
  tool: number
  label: string
  needsHex: string | null
  needsType: string | null
  slicedForTool: number | null
  suggestedSlot: number | null
  options: TrayPlanOption[]
}
/** `queue_tray_plan`: the tray picker's data. Rows empty with a `note`: the hub cannot say which tray each colour uses. */
export interface TrayPlan {
  file: string
  note: string | null
  trays: TrayChoice[]
  rows: TrayPlanRow[]
  labelsMissing: boolean
}
/** What the tray picker's Start sends beside the plain start. */
export interface TrayStart {
  trays: Record<string, number>
  allowColourMismatch: boolean
}
export interface QueueStartOutcome {
  view: QueueView | null
  problem: QueueStartProblem | null
}
export interface QueueView {
  ready: QueueReady[]
  /** Every job, flat. Each queue's `entryIds` picks its own, numbered from 1 within it. */
  entries: QueueEntry[]
  /** His queues in his order (priority). One section holding everything on a hub from before named queues. */
  queues: QueueSection[]
  /** The assumption behind every "done by", said once. */
  forecastBasis: string | null
  /** Set when the hub has no named queues: "update the hub". Queue management is not offered then. */
  oldHub: string | null
  empty: { title: string; message: string } | null
  printersNote: string | null
}

// ------------------------------------------------------------------- Slicing
// Written in Rust (`slicing.rs`). Every sentence, number and default is decided there; `Slice.tsx` draws.
// Nothing here starts, pauses or cancels a print. A slice makes a file; "Add to queue" lists it.

export interface SlicePrinter {
  id: string
  name: string
  kind: string
}
export interface SlicePresetOption {
  name: string
  caution: string | null
  unverified: string | null
}
export interface SlicePresetList {
  id: 'machine' | 'process' | 'filament'
  title: string
  chosen: string | null
  countText: string
  options: SlicePresetOption[]
}
export interface SliceSetup {
  subtitle: string
  printers: SlicePrinter[]
  printerId: string | null
  blocked: { title: string; message: string } | null
  noProfiles: string | null
  presetsProblem: string | null
  presets: SlicePresetList[]
  cannotSlice: string | null
  /** The chosen printer slices per tray (the H3C): the screen shows "Trays" and the slice carries `trays`. Rust
   * decides it from the presets answer's `engine` (`slicing::tray_mapped`). Absent from older test fixtures = false. */
  trayMapped?: boolean
}
/** What the customer last picked; names the hub no longer lists are replaced by Rust. */
export interface SlicePicks {
  machine: string | null
  process: string | null
  filament: string | null
  /** Which of the three was just changed: only a changed machine moves the print profile with it. */
  changed: 'machine' | 'process' | 'filament' | null
}
export interface SliceTile {
  id: string
  label: string
  value: string
}
export interface SliceRaw {
  exitCode: string | null
  blocks: { title: string; text: string; clipped: string | null }[]
}
export type SliceJob =
  | {
      kind: 'running'
      title: string
      elapsed: string
      /** 0..1, only when Orca reported a percentage. */
      progress: number | null
      message: string | null
      baselineNote: string | null
      closingNote: string
    }
  | {
      kind: 'done'
      title: string
      tiles: SliceTile[]
      warnings: string[]
      canQueue: boolean
      noGcode: string | null
      /** Ask for what the changes did: the hub has a plan, or the slice carried changes and so owes one. */
      planExpected: boolean
      /** How many plates Orca wrote; only an all-plates slice's count is believed (`slicePlateLearn`). */
      plateCount: number | null
      /** A colour-mixing slice: the predicted colours and what the finished file says mixing added. */
      mix?: MixReport | null
    }
  | { kind: 'failed'; title: string; message: string; said: string | null; raw: SliceRaw | null }
  | { kind: 'lost'; title: string; text: string }
export interface SliceStarted {
  jobId: string
  view: SliceJob
  /** The plate this slice was asked for (0 = all of them). */
  sentPlate: number
}
export interface SliceQueued {
  title: string
  text: string
}

// ------------------------------------------------------------------- Orca's calibration prints (slice 15a)
// Written in Rust (`calibration.rs`). Which tests are offered, their ranges, what is wrong with a typed value, the exact
// request and every sentence are decided there; `Calibration.tsx` draws. NOTHING HERE PRINTS.

export interface CalibrationWords {
  entryTitle: string
  entryText: string
  asking: string
  cantTitle: string
  retry: string
  notOfferedTitle: string
  footer: string
  filamentLabel: string
  filamentChoose: string
  whatItTellsYou: string
  howToRead: string
  settingsTitle: string
  sliceButton: string
  slicingButton: string
  seeLayers: string
  queueNote: string
  back: string
  close: string
}
export interface CalibrationChoice {
  value: string
  label: string
}
export interface CalibrationParam {
  key: string
  label: string
  unit: string
  kind: 'number' | 'integer' | 'choice' | 'bool'
  /** The default as text ("230", "0.002", "archimedeanchords", "0"/"1" for a switch). */
  defaultValue: string
  min: number | null
  max: number | null
  step: number | null
  multipleOf: number | null
  choices: CalibrationChoice[]
  help: string | null
}
export interface CalibrationTest {
  id: string
  name: string
  group: string
  whatItTellsYou: string
  howToRead: string
  available: boolean
  whyNot: string | null
  params: CalibrationParam[]
  /** The row's second line: what it tells you, or why it is not offered for this printer. */
  rowText: string
}
export interface CalibrationNotOffered {
  id: string
  name: string
  whyNot: string
}
export interface CalibrationList {
  tests: CalibrationTest[]
  notOffered: CalibrationNotOffered[]
}
export interface CalibrationFilament {
  name: string
  unverified: string | null
}
export interface CalibrationScreen {
  title: string
  filaments: CalibrationFilament[]
  filament: string | null
  list: CalibrationList | null
  /** The sentence on the "Can't make calibration prints" card. */
  failure: string | null
}
export interface CalibrationCheck {
  problems: string[]
  cannotSlice: string | null
}
export interface CalibrationRun {
  bands: string[]
  squares: string[]
  verified: { message: string; ok: boolean | null } | null
  notes: string[]
}
export type CalibrationJob =
  | { kind: 'running'; text: string; elapsed: string; progress: number | null }
  | {
      kind: 'ready'
      title: string
      summary: string | null
      run: CalibrationRun | null
      warnings: string[]
      canQueue: boolean
      noGcode: string | null
      /** "Add to the queue for Acme A1". */
      queueLabel: string
    }
  | { kind: 'failed'; title: string; message: string; said: string | null; raw: SliceRaw | null }
  | { kind: 'lost'; title: string; text: string }
export interface CalibrationStarted {
  jobId: string
  view: CalibrationJob
}
export interface CalibrationQueued {
  text: string
}

// ------------------------------------------------------------------- Plate, Ask for a change, the plan card
// Written in Rust (`slice_plate.rs`, `slice_ask.rs`). Ranges, words, when the plate picker is shown, what is sent, what the
// assistant did and how to undo it are decided there; `SlicePlate.tsx`, `SliceAsk.tsx` and `SlicePlan.tsx` draw.

/** The plate controls as the customer left them. Held by the screen and handed back to Rust; Rust owns what it means. */
export interface PlateOptions {
  plate: number
  arrange: boolean
  orient: boolean
  rotateZ: number
  rotateX: number
  rotateY: number
  scalePercent: number
  copies: number
}
export interface PlateInput {
  options: PlateOptions
  /** How many plates the file has, once an all-plates slice has said so. */
  knownCount: number | null
}
export interface PlateView {
  title: string
  summary: string
  hintClosed: string
  hintOpen: string
  picker: { title: string; options: { value: number; label: string }[]; value: number; note: string } | null
  toggles: { id: 'arrange' | 'orient'; title: string; on: boolean; disabled: boolean; note: string }[]
  steppers: { id: string; title: string; value: number; text: string; min: number; max: number; step: number }[]
  /** Said instead of a Copies control on a project. */
  copiesNote: string | null
  /** The reset button's label; null when everything is as in the file. */
  reset: string | null
  input: PlateInput
}

export interface ScriptDiff {
  added: string[]
  removed: string[]
}
export interface AskedChange {
  key: string
  label: string
  sentence: string
  isPreset: boolean
  diff: ScriptDiff | null
}
export interface HeldChange {
  key: string
  label: string
  sentence: string
  why: string
  gateReason: string
  diff: ScriptDiff | null
  header: string
  whyLine: string | null
  applyLabel: string
  leaveLabel: string
}
/** What the assistant did. Opaque to the screen except for the words; handed back to Rust with every call. */
export interface AskState {
  request: string
  message: string
  applied: AskedChange[]
  held: HeldChange[]
  header: string
  requestLine: string
  emptyText: string | null
  refusedLines: string[]
  leftOutLines: string[]
  undoLabel: string | null
  [hidden: string]: unknown
}
/** The words of the Ask row and its box. */
export interface AskWords {
  title: string
  rowText: string
  sheetText: string
  placeholder: string
  examples: string[]
  working: string
  button: string
}
export interface AskDone {
  asked: AskState
  edits: SettingEdits
  /** Set when the assistant switched a profile or filament. */
  picks: SlicePicks | null
  /** Set when a slice began. */
  started: SliceStarted | null
}
export interface AskUndone {
  edits: SettingEdits
  picks: SlicePicks | null
  note: string
}
export type PlanView =
  | {
      kind: 'card'
      title: string
      deltas: string
      risks: string[]
      changesLabel: string
      changes: { key: string; label: string; from: string; to: string }[]
    }
  | { kind: 'note'; text: string }

// ------------------------------------------------------------------- All settings and saved presets
// Written in Rust (`slicer_settings.rs`). Pages, groups, names, units, choice names, which values are changed and every
// request body are decided there; `SlicerSettings.tsx` draws. The customer's changes are held by the screen as
// `SettingEdits` (key -> its values) and handed back with every call; Rust checks them and returns the cleaned set.

export type SettingEdits = Record<string, string[]>

/** Which printer and which three Orca presets the settings are for. */
export interface SettingsFor {
  printerId: string
  machine: string
  process: string
  filament: string
}
export interface SettingsQuery {
  text: string
  level: 'all' | 'simple' | 'advanced' | 'expert'
  changedOnly: boolean
  editableOnly: boolean
  /** The page whose groups are drawn when nothing is being searched. */
  open: string | null
}
export interface SettingControl {
  kind: 'switch' | 'choice' | 'number' | 'text'
  /** Current values, one per extruder for the settings that hold several. A switch is "1" or "0". */
  values: string[]
  choices: { value: string; name: string }[]
  unit: string | null
  rangeNote: string | null
  nullableNote: string | null
  noValueNote: string | null
  multiNote: string | null
  hint: string | null
  multiline: boolean
}
export interface SettingRow {
  key: string
  title: string
  valueText: string
  changed: boolean
  was: string | null
  level: string | null
  viewOnly: string | null
  presetText: string | null
  warning: string | null
  control: SettingControl | null
}
export interface SettingGroup {
  id: string
  title: string
  rows: SettingRow[]
}
export interface SettingSection {
  id: string
  title: string
  count: number
  changed: number
  open: boolean
  groups: SettingGroup[]
}
// ---- Objects: one object's own settings and height ranges (slice 15c; `slice_objects.rs` decides every word and rule) ----
/** The row on the slice screen. */
export interface SliceObjectsRow {
  title: string
  subtitle: string
  /** "2 changed", beside the row; null when nothing was. */
  pill: string | null
}
export interface SliceObjectLine {
  id: number
  name: string
  summary: string
  parts: string | null
  changed: boolean
}
export interface SliceObjectsView {
  title: string
  objects: SliceObjectLine[]
  empty: string | null
  footnote: string
  row: SliceObjectsRow
  /** "Paint on the model": present only when the hub says it can paint (`slice_paint.rs`). */
  paint: PaintRow | null
}
// ---- Paint on the model before slicing (slice C3; `slice_paint.rs` decides every word, number and request body) ----
/** The entry on the Objects screen, and the pill on the slice screen's Objects row. */
export interface PaintRow {
  title: string
  subtitle: string
  /** "Painted" once something is painted; null before. */
  pill: string | null
}
export interface PaintChoice {
  id: string
  title: string
}
/** Where the 3D view put the model (`ViewerStage.placement`): Rust needs it to turn a picked scene point into plate millimetres. */
export interface PaintPlace {
  holder: [number, number, number]
  turn: number
}
export interface PaintView {
  title: string
  kinds: PaintChoice[]
  kind: string
  modes: PaintChoice[]
  mode: string
  radiusMm: number
  radiusMin: number
  radiusMax: number
  brushLabel: string
  /** "6 mm": the brush's diameter. */
  brushText: string
  /** The colour brush's filaments; empty for every other brush. */
  filaments: { number: number; label: string; words: string; colour: string; chosen: boolean }[]
  legend: { colour: string; words: string }[]
  note: string
  gesture: string
  footnote: string
  undo: string
  clear: string
  turnLabel: string
  no3d: string
  readingModel: string
  countText: string
  canUndo: boolean
  canClear: boolean
  problem: string | null
  /** The paint of the kind being painted, for the 3D view: [x, y, z, radius, 0xRRGGBB, on] in scene space; on is 0 for Erase. */
  dabs: [number, number, number, number, number, number][]
  /** Said when the picture is cut to the newest paint (all of it is still sent). */
  cutNote: string | null
  row: PaintRow
}
export interface PaintBrushChange {
  kind?: string
  mode?: string
  radiusMm?: number
  filament?: number
}
export interface SliceObjectOwnLine {
  key: string
  title: string
  valueText: string
}
export interface SliceObjectRangesBlock {
  header: string
  none: string
  footer: string
  add: string
  lines: { index: number; title: string; summary: string }[]
}
/** One object, or one height range of it. */
export interface SliceObjectView {
  name: string
  title: string
  /** "For b.stl only". */
  note: string
  ownHeader: string
  ownNone: string
  ownFooter: string | null
  own: SliceObjectOwnLine[]
  addOwn: string
  pickerTitle: string
  /** Absent for a height range. */
  ranges: SliceObjectRangesBlock | null
  undo: string | null
}
/** What a change did: why it was not taken (or null), and the row for the slice screen. */
export interface SliceObjectChanged {
  problem: string | null
  row: SliceObjectsRow
}

export interface SlicerSettingsView {
  title: string
  summary: string
  banners: { tone: 'bad' | 'warn' | 'muted'; text: string }[]
  changedCount: number
  changedText: string
  filtering: boolean
  matchText: string | null
  highlights: { key: string; label: string; value: string; changed: boolean; was: string | null }[]
  sections: SettingSection[]
  empty: string | null
  truncated: string | null
  /** The customer's changes after Rust checked them against these presets: the screen replaces its own with this. */
  edits: SettingEdits
  dropped: string | null
}
export interface SettingSet {
  edits: SettingEdits
  /** Why the value was not taken. The edits are then as they were. */
  problem: string | null
}
export interface SavedPresetRow {
  id: string
  name: string
  note: string | null
  summary: string
  /** The question Delete asks first. Rust decides its words. */
  deleteConfirm: Confirm
}
export interface SavedPresetWords {
  renameButton: string
  deleteButton: string
  renameTitle: string
  nameLabel: string
  renameYes: string
  renameNo: string
}
export interface SavedPresets {
  presets: SavedPresetRow[]
  problem: string | null
  noneText: string
  words: SavedPresetWords
}
/** What a rename or a delete answers with: one sentence, and the hub's list as it is now. */
export interface SavedPresetsChanged {
  note: string
  saved: SavedPresets
}
export interface UseSavedPreset {
  id: string
  name: string
  picks: SlicePicks
  edits: SettingEdits
  notes: string[]
}
export interface SavedPreset {
  id: string
  name: string
  text: string
}

// ------------------------------------------------------------------- Model work
// Written in Rust (`modelwork.rs`). Every sentence, number and default is decided there; `Models.tsx` draws.
// Inspect READS a Library model; edit saves a NEW Library model. Neither addresses a printer.

/** What a picture tile gets: a data URL and which kind it is, or the hub's sentence for having none. */
export interface PictureOut {
  dataUrl: string | null
  /** embedded / project / drawn / printer / camera. A camera frame is how the plate LOOKED, not the model. */
  source: string | null
  reason: string | null
  /** The hub answered 202: it is still getting or drawing this picture. Ask again; do not call it missing. */
  pending?: boolean
}

export interface ModelChoice {
  id: string
  name: string
  /** "3MF" or "STL"; empty when the hub gave no file to read it from. */
  format: string
  detail: string
  /** Why this model cannot be looked inside, in the hub's words; null when it can. */
  problem: string | null
  /** Where the hub keeps the file (a place on the hub's computer); "" when it gave none. */
  path: string
}
// ------------------------------------------------------------------- Fix loose pieces
// Written in Rust (`fuse.rs`). The hub's words pass through; the app decides only the title and what is offered.

export interface FuseInspection {
  /** The hub's headline, verbatim. */
  headline: string
  /** The hub's per-object sentences, verbatim. */
  details: string[]
  /** The hub's offer; null unless the model needs it and can be fused here. */
  offer: string | null
  needed: boolean
  /** False when the hub could not measure every part. */
  measuredAll: boolean
  /** True only for a 3MF the hub says needs it: the "Fuse them" button exists iff this is true. */
  canApply: boolean
  /** Why there is no "Fuse them" button for a model that needs it (an STL). */
  applyNote: string | null
}
export interface FuseDone {
  title: string
  /** good: checked and better. warn: fused but not confirmed. plain: nothing changed. */
  tone: 'good' | 'warn' | 'plain'
  changed: boolean
  verified: boolean
  /** The hub's lines, verbatim. */
  lines: string[]
  /** Where the new 3MF is, on the computer running the hub. */
  file: string | null
  originalNote: string
}
// ------------------------------------------------------------------- Start from a basic shape
// Written in Rust (`shapes.rs`, `shapes/sketch.rs`). The window holds the settings as an opaque map and sends it back with every
// change; Rust moves each number inside its range, hides what does not apply, writes every sentence and builds every body.

/** One setting's value: a number, a switch, a choice, or a list of [across, back] points in millimetres. */
export type ShapeValue = number | boolean | string | [number, number][]
export type ShapeValues = Record<string, ShapeValue>

export interface ShapesWords {
  title: string
  back: string
  loading: string
  tryAgain: string
  reset: string
  addAnotherShape: string
  clearSearch: string
  nameLabel: string
  namePlaceholder: string
  noWebgl: string
  buildingPreview: string
  resetView: string
  /** The 3D view's buttons: the view menu, the size box, the wireframe. */
  views: string
  showSizeBox: string
  showWireframe: string
  sketch: {
    draw: string
    numbers: string
    cancel: string
    done: string
    undo: string
    redo: string
    deletePoint: string
    snapOn: string
    snapOff: string
    startAgain: string
    clearAll: string
    fit: string
    addAPoint: string
    across: string
    back: string
    canvasLabel: string
    emptyHint: string
    /** Screen pixels within which a pointer takes hold of a point / adds into a line. */
    grabPx: number
    linePx: number
    /** The grid snap when it is on, in millimetres. */
    snapMm: number
  }
  built: { done: string; lookInModels: string; makeAnother: string; openSteps: string }
}
export interface ShapeChip {
  /** null is "All". */
  id: string | null
  name: string
  count: number
}
export type ShapesLoad =
  | { state: 'ready'; version: string; searchPlaceholder: string; chips: ShapeChip[]; total: number; unreadable: string | null; fromCopy: boolean }
  | { state: 'outOfDate'; title: string; message: string }
  | { state: 'failed'; title: string; message: string }
/** `shapes::RefreshView`: what asking the hub in the background found. `load` is set only when its library differs from the one on screen. */
export interface ShapesRefresh {
  changed: boolean
  load: ShapesLoad | null
}
export interface ShapeTile {
  id: string
  name: string
  blurb: string
  /** Starts from a drawing. */
  sketch: boolean
  /** Shown under the name while searching. */
  category: string | null
}
export interface ShapeSection {
  id: string
  /** Empty for a list of matches. */
  title: string
  subtitle: string | null
  tiles: ShapeTile[]
}
export interface ShapesBrowse {
  searching: boolean
  countText: string | null
  sections: ShapeSection[]
  noMatch: { title: string; hint: string; clearLabel: string } | null
}
/** `viewer::Placement` + `viewer::CameraView` for a model on no plate. */
export interface ShapeFrame {
  placement: { holder: [number, number, number]; turn: number }
  camera: ViewerCamera
}
export interface ShapePicture {
  id: string
  part: ViewerPart
  frame: ShapeFrame
}
export type ShapesNext = { then: 'stop' } | { then: 'again'; waitMs: number } | { then: 'reload' }
export interface ShapesPictures {
  pictures: ShapePicture[]
  failed: { id: string; reason: string }[]
  pendingText: string | null
  next: ShapesNext
}
export type ShapePoint = [number, number]
export type ShapeRow =
  | {
      kind: 'number'
      name: string
      label: string
      help: string
      value: number
      valueText: string
      min: number
      max: number
      minText: string
      maxText: string
      step: number
      editText: string
      isDefault: boolean
      resetLabel: string
    }
  | { kind: 'toggle'; name: string; label: string; help: string; on: boolean }
  | { kind: 'choice'; name: string; label: string; help: string; value: string; choices: { value: string; label: string }[]; segmented: boolean }
  | {
      kind: 'drawing'
      name: string
      label: string
      help: string
      summary: string | null
      points: ShapePoint[]
      curve: ShapePoint[] | null
      closed: boolean
      editLabel: string
      lineWidth: number | null
    }
export interface ShapeEditor {
  shapeId: string
  title: string
  blurb: string
  defaultName: string
  /** The settings as they stand; send them back with the next change. */
  values: ShapeValues
  groups: { title: string; rows: ShapeRow[] }[]
  allDefault: boolean
  sketchProblem: string | null
  note: { name: string; text: string } | null
  notSavedNote: string
}
/** One change to the settings. Rust reads typed text, snaps numbers, and refuses what the shape does not offer. */
export type ShapeEdit =
  | { op: 'none' }
  | { op: 'number'; name: string; value: number }
  | { op: 'typed'; name: string; text: string }
  | { op: 'flag'; name: string; on: boolean }
  | { op: 'choice'; name: string; value: string }
  | { op: 'points'; name: string; points: ShapePoint[] }
  | { op: 'reset'; name: string }
  | { op: 'resetAll' }
export interface ShapeModel {
  part: ViewerPart
  frame: ShapeFrame
  sizeText: string
  dims: { axis: string; text: string }[]
  volumeText: string
  /** The camera for each of the phone's four views (Isometric, Front, Top, Right). */
  views: { id: string; title: string; camera: ViewerCamera }[]
  /** The size box: 12 edges as 24 end points in scene space, and its colour. */
  sizeBox: { points: [number, number, number][]; hex: string }
  /** The colour the model is drawn in while the wireframe is on. */
  wireHex: string
}
export type ShapePreview =
  | { state: 'ready'; key: string; model: ShapeModel; reframe: boolean; remembered: boolean }
  /** The hub said no to these settings, in words. The last good model stays on screen under it. */
  | { state: 'refused'; message: string }
  | { state: 'failed'; message: string }
export interface SketchProblem {
  message: string
  /** The two lines to draw in red, as the index of each line's first point. */
  segments: number[]
}
export interface SketchView {
  points: ShapePoint[]
  mode: 'closed' | 'smooth' | 'open' | 'profile'
  closed: boolean
  curve: ShapePoint[] | null
  problem: SketchProblem | null
  sizeText: string | null
  countText: string
  canAdd: boolean
  canRemove: boolean
  canFinish: boolean
  index: number | null
  note: string | null
  profileNote: string | null
}
export type SketchAction =
  | { op: 'view' }
  | { op: 'add'; x: number; y: number; tolerance: number }
  | { op: 'move'; index: number; x: number; y: number }
  | { op: 'remove'; index: number }
  | { op: 'hit'; x: number; y: number; radius: number }
  | { op: 'coordinate'; index: number; axis: 'across' | 'back'; text: string }
  | { op: 'addNext' }
  | { op: 'clear' }
  | { op: 'replace'; points: ShapePoint[] }
export interface ShapeBuildBar {
  canBuild: boolean
  reason: string | null
  showReason: boolean
  button: string
}
export interface ShapeBuilt {
  title: string
  design: string
  revision: string
  name: string
  sizeText: string | null
  volumeText: string | null
  summary: string | null
  checksTitle: string | null
  checks: { check: string; state: 'pass' | 'fail' | 'unknown'; sentence: string }[]
  savedWhere: string
}
// ------------------------------------------------------------------- The design workbench
// Written in Rust (`cad.rs`). The steps live in Rust; the window sends what was done to a step and draws what comes back.

export interface CadWords {
  designsTitle: string
  backToMake: string
  backToDesigns: string
  loading: string
  tryAgain: string
  newDesign: string
  nameLabel: string
  namePlaceholder: string
  stepsHeading: string
  addStep: string
  whichShape: string
  edit: string
  duplicate: string
  delete: string
  moveUp: string
  moveDown: string
  done: string
  changeShape: string
  cutBadge: string
  versionsHeading: string
  goBackTo: string
  goBackSure: string
  keepWorking: string
  shown: string
  printTime: string
  sliceIt: string
  saveAFile: string
  checksHeading: string
  lastSaved: string
  close: string
  throwAwayTitle: string
  throwAwayText: string
  throwAway: string
  choosePicture: string
  changePicture: string
  pictureChosen: string
  noWebgl: string
  buildingPreview: string
  resetView: string
  views: string
  showSizeBox: string
  showWireframe: string
  openSteps: string
}
export interface CadDesignRow {
  id: string
  head: string | null
  name: string
  versionsText: string
  problem: string | null
}
export type CadDesigns =
  | { state: 'ready'; rows: CadDesignRow[]; empty: { title: string; message: string } | null }
  | { state: 'outOfDate'; title: string; message: string }
  | { state: 'failed'; title: string; message: string }
export interface CadStepRow {
  id: string
  number: number
  title: string
  facts: string
  cuts: boolean
  canUp: boolean
  canDown: boolean
}
export interface CadOpChoice {
  id: string
  title: string
  fields: string
  needsShape: boolean
}
export type CadRow =
  | ShapeRow
  | { kind: 'heading'; label: string }
  | { kind: 'text'; name: string; label: string; value: string }
  | {
      kind: 'profile'
      name: string
      label: string
      profileKind: string
      kinds: { kind: string; what: string }[]
      summary: string | null
      points: ShapePoint[]
      numbers: ShapeRow[]
      drawable: boolean
      editLabel: string
    }
  | { kind: 'asset'; name: string; label: string; chosen: boolean; needsDesign: string | null }
  | {
      kind: 'sketch'
      name: string
      label: string
      summary: string
      drawing: ShapePoint[][]
      axes: string
      side: boolean
      /** The hub's sentence for what this sketch must be. */
      shapeNote?: string | null
      editLabel: string
      value: unknown
      spec: unknown
    }
  | { kind: 'other'; label: string; note: string }
/** A number in a step's form that can follow a variable (`cad/variables.rs`). */
export interface CadLinkChip {
  row: string
  scope: 'field' | 'shape'
  key: string
  formula: string | null
}
export interface CadVariableRow {
  name: string
  text: string
  isFormula: boolean
  valueText: string
  problem: string | null
  usesText: string | null
  uses: number
}
export interface CadVariablesCard {
  title: string
  intro: string
  rows: CadVariableRow[]
  canAdd: boolean
  addLabel: string
  addNote: string | null
  names: string[]
  help: string
}
export interface CadStepEditor {
  id: string
  title: string
  what: string
  cuts: boolean
  rows: CadRow[]
  shape: { label: string; name: string; blurb: string; canChange: boolean; note: string | null } | null
  shapeGroups: { title: string; rows: ShapeRow[] }[]
  shapeId: string | null
  axes: string | null
  note: { name: string; text: string } | null
  /** Empty when the hub has no variables. */
  links?: CadLinkChip[]
}
export interface CadVersionRow {
  id: string
  title: string
  shown: boolean
  sizeText: string | null
  intent: string | null
  problem: string | null
  canRevert: boolean
  revertWarning: string | null
}
export interface CadSavedCard {
  name: string
  sizeText: string | null
  volumeText: string | null
  summary: string | null
  checks: { check: string; state: 'pass' | 'fail' | 'unknown'; sentence: string }[]
}
export interface CadWorkbench {
  title: string
  designId: string | null
  head: string | null
  isNew: boolean
  name: string
  steps: CadStepRow[]
  stepCountText: string | null
  emptyText: string | null
  canAdd: boolean
  /** Why nothing can be added: the design's one step is the whole design (a logo). */
  addNote?: string | null
  ops: CadOpChoice[]
  opsTitle: string
  selected: string | null
  editor: CadStepEditor | null
  save: { canSave: boolean; reason: string | null; showReason: boolean; button: string }
  dirty: boolean
  /** A save or a go-back is on its way: the steps cannot be changed until it answers. */
  busy: boolean
  generation: number
  canPreview: boolean
  notSavedNote: string
  note: string | null
  problem: string | null
  saved: CadSavedCard | null
  actions: { formats: { format: string; label: string }[]; usesSavedNote: string | null } | null
  versions: CadVersionRow[]
  versionsProblem: string | null
  /** The variables card; absent or null when the hub does not offer variables. */
  variables?: CadVariablesCard | null
}
/** One change to the steps. A form row's `name` says which field (`size#1` is one number of a vector, `profile@width` one of an outline). */
export type CadEdit =
  | { op: 'name'; text: string }
  | { op: 'addStep'; opId: string; shapeId: string | null }
  | { op: 'duplicate'; step: string }
  | { op: 'delete'; step: string }
  | { op: 'moveUp'; step: string }
  | { op: 'moveDown'; step: string }
  | { op: 'param'; step: string; edit: ShapeEdit }
  | { op: 'shapeParam'; step: string; edit: ShapeEdit }
  | { op: 'text'; step: string; field: string; text: string }
  | { op: 'profileKind'; step: string; field: string; kind: string }
  | { op: 'changeShape'; step: string; shapeId: string }
  | { op: 'asset'; step: string; field: string; asset: string }
  | { op: 'variable'; name: string; text: string }
  | { op: 'addVariable'; name: string; text: string }
  | { op: 'removeVariable'; name: string }
  | { op: 'link'; key: string; formula: string | null }
  | { op: 'sketchDone'; step: string; field: string }
// ------------------------------------------------------------------- The constrained sketch editor (`cad/sketch_edit.rs`)
export type SketchTool = 'select' | 'line' | 'arc' | 'circle'
export type SketchEditAction =
  | { op: 'view' }
  | { op: 'tool'; tool: SketchTool }
  | { op: 'probe'; x: number; y: number; radius: number }
  | { op: 'place'; x: number; y: number; radius: number }
  | { op: 'finish' }
  | { op: 'select'; x: number; y: number; radius: number; add: boolean }
  | { op: 'selectRule'; id: string; add: boolean }
  | { op: 'clearSelection' }
  | { op: 'dragBegin'; x: number; y: number; radius: number }
  | { op: 'dragTo'; x: number; y: number }
  | { op: 'dragEnd' }
  | { op: 'addRule'; rule: string }
  | { op: 'delete' }
  | { op: 'setValue'; rule: string; text: string }
  | { op: 'link'; rule: string; formula: string | null }
  | { op: 'undo' }
  | { op: 'redo' }
  | { op: 'startAgain' }
  | { op: 'snap'; on: boolean }
export interface SketchEditorView {
  title: string
  side: boolean
  axes: string
  tool: SketchTool
  tools: { tool: SketchTool; label: string; key: string }[]
  toolHint: string
  points: { id: string; at: ShapePoint; selected: boolean; free: boolean; fixed: boolean; openEnd: boolean; inChain: boolean }[]
  entities: { id: string; kind: string; path: ShapePoint[]; selected: boolean; free: boolean }[]
  dimensions: {
    rule: string
    /** Rows out from the drawing, so labels along one side do not cover each other. */
    level?: number
    kind: string
    from: ShapePoint
    to: ShapePoint
    at: ShapePoint
    normal: ShapePoint
    text: string
    editText: string
    linked: string | null
    selected: boolean
    conflict: boolean
    title: string
  }[]
  glyphs: { rule: string; kind: string; symbol: string; title: string; at: ShapePoint; stack: number; selected: boolean; conflict: boolean }[]
  palette: { rule: string; title: string; symbol: string; what: string; measures: boolean; reading: string | null }[]
  paletteHint: string | null
  selectionText: string | null
  badge: { state: 'empty' | 'unknown' | 'checking' | 'exact' | 'under' | 'over' | 'failed' | 'refused'; label: string; words: string }
  note: string | null
  openNote: string | null
  /** What the step needs drawn: "outlines", "outline" or "path". */
  draws?: string
  /** The hub's sentence for it. */
  shapeNote?: string | null
  canUndo: boolean
  canRedo: boolean
  canDelete: boolean
  canStartAgain: boolean
  snap: boolean
  probe: { at: ShapePoint; point: string | null; hv: 'horizontal' | 'vertical' | null; ghost: ShapePoint[] } | null
  chain: ShapePoint[]
  dragging: boolean
  generation: number
  bounds: [number, number, number, number]
  countsText: string
  variables: string[]
}
export type CadTime =
  | { state: 'working'; job: string; text: string; waitMs: number }
  | { state: 'done'; sentence: string }
  | { state: 'failed'; message: string }
// ------------------------------------------------------------------- Cut into or add onto
// Written in Rust (`meshcombine.rs`). The form holds TEXT and sends it; Rust reads the numbers and writes every sentence.
// The result is a NEW Library model (one STL mesh); the original is never touched.

export interface MeshDraft {
  /** "cut" or "add". */
  op: string
  /** "shape" or "model". */
  toolKind: string
  /** "cylinder", "box" or "sphere". */
  shape: string
  diameter: string
  width: string
  depth: string
  height: string
  through: boolean
  /** "x", "y" or "z". */
  axis: string
  toolModelId: string
  atX: string
  atY: string
  atZ: string
  restOnTop: boolean
  baseScale: string
  toolScale: string
}
export interface MeshWords {
  flattenWarning: string
  hubMeshWords: string
  positionHelp: string
  slowNote: string
  shapes: { value: string; label: string }[]
}
export interface MeshDone {
  title: string
  text: string
  /** The hub's own sentence about what it did, verbatim. */
  hubSummary: string | null
  notes: string[]
  /** The hub's own words about what a mesh is. */
  meshNote: string | null
  /** One line per measurement the hub gave. */
  measured: string[]
  saved: ModelChoice
}
export interface ModelLibrary {
  countText: string
  models: ModelChoice[]
  /** STEP files: a CAD drawing, not a mesh. Each can be made printable (`modelworkFromStep`); none can be looked inside. */
  stepFiles: ModelChoice[]
  /** Designs made in PrinterPilot: they open in the step workbench. */
  designs: { id: string; head?: string | null; name: string; detail: string; openLabel: string }[]
  othersNote: string | null
  unreadableNote: string | null
  empty: { title: string; message: string } | null
}
/** `modelpick.rs`: the words of the measure panel and the STEP rows. The webview writes none of them. */
export interface PickWords {
  measureHelp: string
  measureFirst: string
  measureStart: string
  snapLabel: string
  measuring: string
  no3d: string
  readingModel: string
  measureButton: string
  stepSection: string
  stepWords: string
  stepButton: string
  stepWorking: string
}
/** The hub's measurement, said: "12.3 mm" and "x +1.0 · y −2.0 · z +3.0 mm". */
export interface MeasureView {
  distance: string
  axes: string
  /** Only when the hub moved the points to corners. */
  snappedNote: string | null
}
export interface ModelTile {
  id: string
  label: string
  value: string
}
export interface ModelColourRow {
  label: string
  colour: string | null
  area: string
  faces: string
}
export interface ModelPartRow {
  index: number | null
  name: string
  role: string | null
  size: string | null
  bounds: string | null
  faces: string | null
  volume: string
  watertight: boolean | null
  gaps: string | null
  extruder: string | null
  colour: string | null
  colours: ModelColourRow[]
  approximate: string | null
  /** The app could not read this one part; the others are drawn. */
  unreadable: string | null
}
export interface ModelFormChoice {
  value: string
  label: string
  colour: string | null
}
export interface ModelAxisChoice {
  value: string
  label: string
  acrossLabel: string
  upLabel: string
}
export interface ModelEditForm {
  maxSteps: number
  parts: ModelFormChoice[]
  axes: ModelAxisChoice[]
  extruders: ModelFormChoice[]
}
export interface ModelInspection {
  title: string
  subtitle: string | null
  frameNote: string
  tiles: ModelTile[]
  colours: ModelColourRow[]
  parts: ModelPartRow[]
  warnings: string[]
  notes: string[]
  slicerNote: string | null
  edit: ModelEditForm | null
  cannotEdit: string | null
}
/** What the edit form holds, as TEXT. Rust reads every number out of it; the webview parses none. */
export interface ModelDraftStep {
  op: 'scale' | 'hole'
  part: string
  axis: string
  by: 'size' | 'factor'
  amount: string
  extruder: string
  zone: 'auto' | 'uniform'
  across: string
  up: string
  size: string
  shape: 'hex' | 'round'
  reach: 'depth' | 'end'
  distance: string
  direction: '+' | '-'
  wallExtruder: string
}
export interface ModelStepLine {
  text: string
  warnings: string[]
}
export interface ModelEditDone {
  title: string
  text: string
  saved: ModelChoice
  lines: ModelStepLine[]
  result: ModelInspection
}

// ------------------------------------------------------------------- Add printer, printer settings, Remove printer
// Written in Rust (`pairing.rs`): the phone's Add printer state machine, its bodies and every sentence. The screens draw.

export type PairingScreen =
  | { kind: 'scanning' }
  | { kind: 'found' }
  | { kind: 'enterIp' }
  | { kind: 'brandGrid' }
  | { kind: 'modelGrid'; brandId: string }
  | { kind: 'bambuChoice' }
  | { kind: 'steps' }
  | { kind: 'pairing' }
  | { kind: 'capability' }
  | { kind: 'naming' }
  | { kind: 'done' }
  | { kind: 'failed'; reason: string; fix: string }

export type PairingAction =
  | { kind: 'select'; index: number }
  | { kind: 'enterIp' }
  | { kind: 'notListed' }
  | { kind: 'manualHost'; host: string }
  | { kind: 'brand'; id: string }
  | { kind: 'model'; brandId: string; modelId: string }
  | { kind: 'bambu'; mode: 'watchOnly' | 'fullControl' }
  | { kind: 'back' }
  | { kind: 'retry' }
  | { kind: 'continue' }

export interface PairingStep {
  text: string
  imageKey: string | null
}
export interface CatalogueModel {
  id: string
  label: string
  family: string
  shape: string
  fields: string[]
  steps: PairingStep[]
}
export interface CatalogueBrand {
  id: string
  label: string
  models: CatalogueModel[]
  countText: string
}
export interface DiscoveredPrinter {
  family: string
  brand: string
  model: string
  shape: string
  host: string
  serial: string | null
  nameHint: string | null
  alreadyPaired: boolean
  title: string
  subtitle: string
}
export interface PairingTarget {
  family: string
  brand: string
  model: string
  shape: string
  host: string | null
  steps: PairingStep[]
}
export interface PairedPrinter {
  id: string
  title: string
  printerName: string
  tierTitle: string
  tierSummary: string
  capabilities: { label: string; ok: boolean; text: string }[]
  bambuWatchWarning: string | null
}
export interface PairingView {
  screen: PairingScreen
  heading: string
  canGoBack: boolean
  discovered: DiscoveredPrinter[]
  brands: CatalogueBrand[]
  target: PairingTarget | null
  bambuMode: 'watchOnly' | 'fullControl' | null
  modeLabel: string | null
  fields: { key: string; title: string }[]
  credentials: Record<string, string>
  manualHost: string
  validation: string | null
  loadError: string | null
  nothingAnswered: string | null
  noCatalogue: string | null
  paired: PairedPrinter | null
  name: string
  colour: string
  colourChoices: string[]
  words: Record<string, string>
}
export interface PrinterSettingsForm {
  printerId: string
  printerName: string
  connected: boolean
  connectedText: string
  name: string
  colour: string
  host: string
  bambu: boolean
  colourChoices: string[]
  words: Record<string, string>
}
export interface RemovalPlan {
  willDelete: { title: string; detail: string }[]
  willKeep: { title: string; detail: string }[]
}
export interface RemoveView {
  printerId: string
  title: string
  intro: string
  keep: RemovalPlan
  deleteAll: RemovalPlan
  words: Record<string, string>
}

// ------------------------------------------------------------------- Settings
// Written in Rust (`settings.rs`). AI helpers are SUBSCRIPTION ONLY: nothing here takes or sends a key.

export interface AiHelperRow {
  id: string
  name: string
  company: string
  model: string
  state: 'notSetUp' | 'needsKey' | 'switchedOff' | 'ready' | 'inUse'
  statusText: string
  explanation: string
  setUp: boolean
  canChange: boolean
  canMakeDefault: boolean
  canTest: boolean
  saveLabel: string
  fix: string | null
}
export interface ClaudeSignInRow {
  id: string
  label: string
  location: string
  plan: string | null
  inUse: boolean
  canUse: boolean
  canSignIn: boolean
  unreadable: string | null
}
export interface AiView {
  unavailable: string | null
  rows: AiHelperRow[]
  subtitle: string
  claude: { headline: string; notice: string | null; signIns: ClaudeSignInRow[] } | null
  notice: { ok: boolean; text: string } | null
  noticeRow: string | null
  words: Record<string, string>
}
export interface PairCodeView {
  code: string | null
  how: string | null
  safetyTitle: string | null
  fingerprint: string | null
  safetyBody: string | null
  safetyNeedsAction: boolean
  problem: string | null
}
export interface SettingsChoice {
  id: string
  title: string
  scale: number
}
export interface SettingsPage {
  appearance: SettingsChoice[]
  textSizes: SettingsChoice[]
  links: { id: string; title: string; subtitle: string }[]
  version: string
  words: Record<string, string>
}

// ------------------------------------------------------------------- How was the print? and What the assistant remembers
// Written in Rust (`howwasit.rs`, `memory.rs`). Every sentence, the order, the prompt window and the arithmetic of
// "N more waiting" are decided there; `HowWasIt.tsx` and `Settings.tsx` draw. None of this touches a printer.

export interface HowWasItAsk {
  /** The hub's print key, handed back unchanged. */
  key: string
  subject: string
  listSubject: string
  title: string
  body: string | null
  whenText: string | null
  /** "stopped" or "finished". */
  shapeWord: string
  /** The printer already said this one stopped: offer help, do not ask how it was. */
  stopped: boolean
  /** WHICH PRINT: the real name (never the slicer settings), those settings quietly, the printer, and when it ended. */
  name: string
  nameDetail: string | null
  printerName: string | null
  /** "Finished yesterday 14:20 · took 8h 16m". */
  endedLine: string | null
  /** The hub's model render, `/v1/prints/{id}/picture`; null when the hub sent no print id. */
  pictureAddress: string | null
  /** The end-of-print photo, when the hub sent one the picture route can fetch. */
  endPhotoAddress: string | null
}
export interface HowWasItWords {
  defaultTitle: string
  good: string
  problem: string
  help: string
  noThanks: string
  dismissWithoutAnswering: string
  skip: string
  skipOlder: string
  helpInList: string
  problemTitle: string
  problemNotePlaceholder: string
  addPhoto: string
  send: string
  sending: string
  cancel: string
  done: string
  saved: string
  diagnoseIntro: string
  diagnoseButton: string
  diagnoseRunning: string
  tryAgain: string
  listTitle: string
  close: string
  photosNeedDirect: string
}
export interface HowWasItView {
  /** Set instead of a list when it cannot be shown (an old hub, or nothing readable and nothing on screen). */
  unavailable: string | null
  /** A refresh failed but the list already on screen is kept: the reason. */
  notice: string | null
  asks: HowWasItAsk[]
  total: number
  photoPromise: string | null
  waitingText: string | null
  showingNote: string | null
  promptKey: string | null
  moreWaiting: string | null
  empty: { title: string; message: string } | null
  problems: { id: string; label: string }[]
  words: HowWasItWords
}
export interface HowWasItAnswer {
  /** True only when the hub said it took the answer. */
  stored: boolean
  failure: string | null
  photoNote: string | null
  /** The list as it now is; null only when there was none to change (the screen then reloads). */
  view: HowWasItView | null
}
export interface HowWasItCause {
  howSure: string
  cause: string
  whatToChange: string | null
  basedOn: string[]
}
export interface HowWasItDiagnosis {
  causes: HowWasItCause[]
  cannotTell: string | null
  nextStep: string | null
  lookedAt: string | null
  couldNotSee: string[]
  footer: string
}
export interface HowWasItPhotoWords {
  unreadableNote: string | null
  addedLabel: string
}

export interface MemoryNote {
  id: number
  text: string
  topic: string | null
  savedText: string | null
}
export interface MemoryView {
  unavailable: string | null
  notice: string | null
  promise: string | null
  notes: MemoryNote[]
  emptyText: string | null
  canForgetAll: boolean
  words: {
    title: string
    empty: string
    delete: string
    forgetAll: string
    confirmTitle: string
    confirmMessage: string
    confirmYes: string
    cancel: string
    cantLoad: string
  }
}
export interface MemoryForget {
  done: boolean
  failure: string | null
  view: MemoryView | null
}

// ---- Chat (`chat.rs`): the phone's Chat tab. Rust decides and words everything; Chat.tsx draws. ----

export interface ChatTab { threadId: string; label: string; selected: boolean }
export interface ChatProposalView {
  id: string
  kind: 'command' | 'start' | 'prepare'
  printerId: string
  title: string
  whatHappens: string
  whyRisky: string
  /** Where it is done, and that nothing was sent. */
  note: string
  actionable: boolean
  status: string
  statusWords: string | null
  /** The one button this proposal can have: "Start print" (opens the start screen), "Open Models", "Do it" (sends a command). */
  button: string | null
  /** For a start: the file it names. */
  file: string | null
  /** The state the assistant saw. */
  state: string
}
/** A picture or file the assistant showed in Chat (`chat::ItemFile`). */
export interface ShownFile {
  threadId: string
  attachmentId: string
  name: string
  picture: boolean
  /** "PDF · 1.2 MB" */
  kindWords: string
}

/** A file picked with the system Open panel or dropped on the window, staged by its path (`chat::PickedFile`). */
export interface PickedFile {
  name: string
  path: string
  sizeBytes: number
}

/** Files staged from paths, and the sentence for any refused (`chat::StagedFiles`). */
export interface StagedFiles {
  files: PickedFile[]
  refused: string | null
}

export interface ChatItem {
  id: string
  kind: 'customer' | 'assistant' | 'work' | 'proposal'
  text: string
  attached: string | null
  tone: 'answer' | 'question' | 'problem' | 'progress' | null
  steps: { line: string }[]
  proposal: ChatProposalView | null
  /** "devd" when the developer daemon wrote the line. */
  source: string | null
  jobId: string | null
  /** A devd question's options (buttons). Empty for every other line. */
  options: string[]
  /** TRUE only on the latest devd question while the thread needs an answer. */
  answerable: boolean
  image: { threadId: string; attachmentId: string; name: string } | null
  /** Pictures (inline) and files (chips) the assistant showed on this line (`show_file`). Absent from older builds. */
  shown?: ShownFile[]
  /** An Owlka "approved but not run" note: the words Retry sends as an ordinary message. Only on the newest such note. */
  retryText: string | null
}
export type NotifyEvent =
  | 'print_started' | 'print_complete' | 'print_paused' | 'print_error' | 'print_cancelled'
  | 'custom_watches' | 'ai_failure' | 'eta_method_change' | 'connection'
/** Written in Rust (`ai_check.rs`): the hub's plate-empty camera check, Off/On per printer. Only printers with a camera. */
export interface AiCheckRow {
  printerId: string
  name: string
  on: boolean
}
/** What a tap answers: the state the hub now has, or `unavailable` when the hub turned out to be too old. */
export interface AiCheckSetOutcome {
  on: boolean
  unavailable: string | null
}
export interface AiCheckView {
  label: string
  explain: string
  /** Set when the hub cannot do this (an older hub): say it, show no switches. */
  unavailable: string | null
  rows: AiCheckRow[]
}

export interface NotifyPrefsView {
  intro: string
  detail: string
  rows: { event: NotifyEvent; title: string; detail: string; on: boolean }[]
  elsewhere: string
}
/** What an "Ask about ..." opened Chat about. A file is the hub's own path: the hub reads it, nothing is uploaded. */
export type AskSubject = { kind: 'printer'; name: string } | { kind: 'file'; path: string; name: string }
export interface ChatScreen {
  /** The chip above the field after an "Ask about ...". */
  subject: { line: string; isFile: boolean } | null
  tabs: ChatTab[]
  selected: string | null
  items: ChatItem[]
  note: string | null
  statusLine: string | null
  unavailable: string | null
  draft: string
  /** The assistant is working on this conversation right now (the hub says so): show Stop, keep refreshing. */
  running: boolean
  /** Requests handed to Owlka, each a card with five stages. Absent from older test fixtures. */
  owlkaJobs?: OwlkaJobCard[]
  /** "1 request waiting for you": a button on the status line that jumps to that card. */
  jobsWaiting?: string | null
  words: {
    title: string
    empty: string
    placeholder: string
    send: string
    attach: string
    removeAttachment: string
    newConversation: string
    delete: string
    deleteTitle: string
    deleteMessage: string
    cancel: string
    attachmentPromise: string
    notNow: string
  }
}
export interface ChatSendOutcome {
  status: 'notSent' | 'answered' | 'couldNotAnswer' | 'cutOff' | 'waiting' | 'added'
  /** TRUE whenever the hub did not take the message: the words stay in the field. */
  keepText: boolean
  failure: string | null
  screen: ChatScreen
}
export interface ChatProposalOutcome { words: string; goTo: string | null; status: string }

// ---- Starting a file on a printer (`start.rs`). Rust holds what the press sends; these are only the shapes. ----

export type StartFrom = { from: 'file'; printerId: string; path: string } | { from: 'proposal'; proposalId: string }
export interface StartMatch { phrase: string; tone: 'good' | 'neutral' | 'caution' }
export interface StartHeadChoice {
  head: number
  label: string
  swatch: string | null
  empty: boolean
  detail: string | null
  matched: StartMatch
  note: string | null
}
export interface StartColourRow {
  tool: number
  label: string
  needsHex: string | null
  needsType: string | null
  suggestedHead: number | null
  suggestionNote: string | null
  choices: StartHeadChoice[]
}
export interface StartView {
  session: number
  printerId: string
  printerName: string
  filePath: string
  fileName: string
  stateWord: string
  stateLine: string
  fromChat: boolean
  colourScreen: boolean
  rows: StartColourRow[]
  sharesAHead: string | null
  pickEveryHead: string
  button: string
  nothingYet: string
}
export interface StartOutcome {
  kind: 'started' | 'stateChanged' | 'needsConfirm' | 'refused' | 'killSwitch' | 'declined' | 'notSent'
  words: string
  card: ConfirmCard | null
  confirmButton: string | null
  finished: boolean
}
export interface PrinterFileRow {
  path: string
  name: string
  detail: string
  modifiedText: string
  /** For the screen's sort (the phone's four). */
  sizeBytes: number
  modifiedAt: number
  /** The G-code the hub keeps of this file: "Layers" opens it. Null when it keeps none. */
  layers: { path: string; name: string } | null
}
/** The hub's answer to "Print on a different printer" (hub `print_elsewhere.py`), as it sends it. */
export interface PrintElsewhereAnswer {
  printed_on: { id: string; name: string }
  model: { path: string; name: string } | null
  no_model: string | null
  colours_needed: number | null
  any: boolean
  printers: {
    id: string
    name: string
    state: string
    online: boolean
    can: boolean
    when: 'now' | 'queue' | null
    why: string | null
    note: string | null
    colours: { tool: number; hex: string | null; name: string | null; material: string | null }[]
    colours_text: string
  }[]
}
export interface PrinterFiles { canStart: boolean; /** Add to a queue: offered even while the printer is busy. */ canQueue: boolean; canDelete: boolean; note: string | null; rows: PrinterFileRow[] }

// ---- A file on a printer, in detail (`filedetail.rs`), and the PrinterPilot folder's rename / Trash (`folderedit.rs`). ----

export interface FileFact { label: string; value: string }
export interface Confirm { title: string; body: string; yes: string; no: string }
export interface FileDetailView {
  printerId: string
  printerName: string
  path: string
  name: string
  facts: FileFact[]
  canStart: boolean
  /** Add to a queue is offered: the printer can start prints, busy or not. */
  canQueue: boolean
  /** While it prints: why Print is not offered. */
  busyNote: string | null
  canDelete: boolean
  printButton: string
  queueButton: string
  seeModelButton: string
  deleteButton: string
  deleteConfirm: Confirm
}
export type FileRun = HistoryRow & { tally: string | null }
export interface FileHistory { heading: string; runs: FileRun[]; nothing: string | null }
export interface RecentRow {
  jobId: string
  file: string
  title: string
  detail: string | null
  status: string
  tone: 'good' | 'bad' | 'muted'
  duration: string
  ended: string | null
}
export interface RecentJobs { heading: string; rows: RecentRow[]; canReprint: boolean; reprintButton: string }
export interface RenameSheet { start: string; note: string; maxLength: number; tooLong: string; saveButton: string }
export interface TrashQuestion { title: string; body: string; yes: string; no: string }
export interface Edited { name: string; path: string; kind: 'done' | 'problem'; words: string }

// ---- Live controls (`controls.rs`). Every decision is made in Rust; these are only the shapes. ----

export interface SpeedLevel { label: string; pct: number; current: boolean }
export interface SpeedView {
  kind: 'slider' | 'levels'
  currentPct: number | null
  min: number
  max: number
  step: number
  levels: SpeedLevel[]
}
export interface FlowView { currentPct: number; min: number; max: number }
export interface HeaterView {
  label: string
  heater: 'nozzle' | 'bed'
  tool: string | null
  current: number | null
  target: number | null
  max: number
}
export interface FanView { name: string; label: string; pct: number | null; controllable: boolean }
export interface ControlsView {
  printerId: string
  /** The state the screen is showing; sent back with every command as `expect_state`. */
  expectState: string
  offered: boolean
  note: string | null
  canPause: boolean
  canResume: boolean
  canStop: boolean
  /** M112, any state but offline; never on a Bambu. The hub always asks first. */
  canEmergencyStop: boolean
  speed: SpeedView | null
  flow: FlowView | null
  heaters: HeaterView[]
  fans: FanView[]
  light: { on: boolean | null; canFlash: boolean } | null
  zOffset: { line: string; steps: number[] } | null
  canSkipObjects: boolean
  /** Moving the head, pushing filament, calibrating: only when the printer is not on a print. */
  motion: { xySteps: number[]; xyDefault: number; zSteps: number[]; zDefault: number } | null
  extrude: { retracts: number[]; lengthMin: number; lengthMax: number; lengthDefault: number; speeds: number[]; speedDefault: number } | null
  calibrations: { kind: string; title: string; question: string; detail: string }[]
  /** Said instead of those three while a print is running or paused. */
  idleOnlyNote: string | null
  /** The hub's notes for this printer (`controls::notes_of`). Absent from older fixtures. */
  notes?: ControlNote[]
}
export interface ControlNote {
  id: string
  text: string
  /** The hub set `retry: true`: "Try the controls again" can clear it. */
  offersRetry: boolean
}
/** What "Try the controls again" came back with (`controls::RetryOutcome`). */
export interface RetryOutcome {
  forgotten: boolean
  capabilities: string[]
  /** Words for the person when it did not work (a hub without the route), else null. */
  message: string | null
}
export type ControlRequest =
  | { kind: 'pause' }
  | { kind: 'resume' }
  | { kind: 'stop' }
  | { kind: 'speed'; pct: number }
  | { kind: 'flow'; pct: number }
  | { kind: 'nozzle'; tool: string | null; target: number }
  | { kind: 'bed'; target: number }
  | { kind: 'fan'; name: string; pct: number }
  | { kind: 'light'; on: boolean; flash?: boolean }
  | { kind: 'emergencyStop' }
  | { kind: 'jog'; axis: 'X' | 'Y' | 'Z'; distance: number }
  | { kind: 'home'; axes: 'XY' | 'Z' | 'ALL' }
  | { kind: 'extrude'; length: number; speed: number }
  | { kind: 'calibrate'; calibration: string }
  | { kind: 'zOffset'; mm: number }
  | { kind: 'skipObjects'; names: string[] }
  /** Wave 3 (a): set one reel's colour. The hub decides whether it may. */
  | { kind: 'slotColour'; slot: number; colourHex: string }
export interface ConfirmCard { title: string; whatHappens: string; whyRisky: string }

export interface ConsoleQuick { label: string; line: string; asksFirst: boolean }
export interface ConsoleView {
  printerId: string
  title: string
  offered: boolean
  note: string | null
  /** The state on screen; sent back with every line as `expect_state`. */
  expectState: string
  stateLabel: string
  safetyNote: string
  emptyNote: string
  placeholder: string
  rowSubtitle: string
  quick: ConsoleQuick[]
  choices: { id: string; label: string }[]
}
export interface ConsoleEntry { atText: string; command: string; response: string; isError: boolean }
export interface ConsolePendingCard {
  line: string
  expectState: string
  token: string
  card: ConfirmCard
  expiresInS: number
  scopeNote: string
}
export interface ConsoleAnswer { card: ConsolePendingCard | null; entry: ConsoleEntry | null; reload: boolean }
export type CommandOutcome =
  | { kind: 'sent'; response: string | null }
  | { kind: 'stateChanged'; message: string }
  | { kind: 'needsConfirm'; token: string; card: ConfirmCard; expiresInS: number }
  | { kind: 'refused'; message: string }
  | { kind: 'killSwitch'; message: string }

// ---- The printer page's panels (`panels.rs`; the hub shapes are docs/HUB-API-EXTENSIONS.md section 7, snake_case). ----

export interface PanelPrinter {
  id: string
  name: string
  /** The state word sent back as `expect_state` with every write from the panels. */
  expectState: string
  stateLabel: string
  /** Printing or paused. */
  active: boolean
  /** Idle, complete or cancelled, and reachable. */
  free: boolean
  offline: boolean
  watchOnly: boolean
  /** Offer "Read what each macro does" (the printer declares macros and is not watch-only). */
  sourceOffered: boolean
  capabilities: string[]
  heads: { tool: string | null }[]
  hasBed: boolean
  chamber: { current: number | null; target: number | null } | null
  nozzleC: number | null
  bedC: number | null
  /** The file being printed (printing or paused), else null. */
  jobFile?: string | null
}
export type PanelRoute = 'console' | 'catalog' | 'temps' | 'system' | 'meshProfiles' | 'mesh' | 'endstops'
/** `found` false = the hub said 404: this printer does not have it (hide the section). `message` = the hub's sentence for a refusal. */
export interface PanelRead<T = unknown> {
  ok: boolean
  found: boolean
  status: number
  body: T | null
  message: string | null
}
export type PanelAction = 'gcode' | 'temp' | 'calibrate' | 'delete_file'
export interface HubConsoleEntry { time: number; type: 'command' | 'response'; message: string }
export interface HubConsoleLog { entries: HubConsoleEntry[]; count: number }
export type CommandKind = 'filament' | 'calibration' | 'light' | 'nozzle' | 'print' | 'motion' | 'other' | 'builtin'
export interface CatalogCommand { name: string; help: string; macro: boolean; hidden: boolean; kind: CommandKind | string; asks_first: boolean }
export interface CommandCatalog { commands: CatalogCommand[]; count: number; z_offset_save: string | null }
export interface TempSensor { id: string; label: string; kind: 'nozzle' | 'bed' | 'chamber' | 'other' | string; temps: (number | null)[]; targets: (number | null)[] | null }
export interface TempHistory { seconds: number; sensors: TempSensor[] }
export interface SystemInfo {
  save_config_pending: boolean | null
  klipper: { state?: string; message?: string; version?: string; hostname?: string } | null
  host: { cpu_temp_c?: number; cpu_usage_pct?: number; memory_used_pct?: number; memory_total_mb?: number; uptime_s?: number; cpus?: number; os?: string; throttled?: unknown } | null
  mcus: { name: string; version?: string; load_pct?: number; task_avg_us?: number }[]
  totals: { jobs?: number; print_time_s?: number; total_time_s?: number; filament_m?: number; longest_print_s?: number } | null
  input_shaper: { x?: { type?: string; freq_hz?: number; damping?: number }; y?: { type?: string; freq_hz?: number; damping?: number } } | null
  updates: { name: string; version?: string; remote_version?: string; update_available?: boolean }[] | null
  power_devices: { device: string; status?: string; locked_while_printing?: boolean }[] | null
  spoolman: boolean
}
export interface MeshProfiles { active: string | null; profiles: { name: string; range_mm: number; rows: number; cols: number }[] }
/** `GET /bed-mesh`: `mesh[y][x]` is millimetres of deviation from flat. */
export interface BedMeshData { mesh: number[][]; min?: number[]; max?: number[]; profile?: string | null; probed?: number[][] }

// The Mainsail-grade bed screen. Every number and sentence is written in Rust (`bed_mesh.rs`, a port of the phone's
// `BedMeshAnalysis.swift`); the screen draws what it is given and holds only the choices (surface, tilt, compare, view).
export type BedMeshSource = 'smoothed' | 'probed'
export interface BedMeshPoint { x: number; y: number; z: number; mx: number; my: number }
export interface BedMeshDisplay {
  /** The shown surface (`mesh[y][x]`, with its bed extent): smoothed or probed, tilt removed or not, or the change from an earlier bed. */
  mesh: { mesh: number[][]; min: number[]; max: number[] }
  points: BedMeshPoint[]
  lowest: number
  highest: number
  range: number
  verdict: string
  notes: string[]
  isDifference: boolean
  statRows: { label: string; value: string }[]
  pointsLine: string
  scaleLabels: string[]
  scaleNote: string
  summary: string
  hasProbed: boolean
  sourceNote: string | null
  measuredSurface: boolean
  profile: string | null
  exaggeration: number
  mapTop: string
  mapBottom: string
  mapLeft: string
  mapRight: string
  mapHint: string
  mapLabel: string
}
export interface BedMeshPick { row: number; col: number; x: number; y: number; z: number; mx: number; my: number; readout: string }
export interface BedMeshEarlierList { items: { attemptId: string; title: string }[]; problem: string | null }
export interface BedMeshCompareLoad { earlier: BedMeshData | null; problem: string | null; note: string | null }
export interface Endstops { endstops: Record<string, string>; state?: string }
export interface PlateObject {
  name: string
  /** The hub's label ("Dragon 3"), else the name made short. Decided in Rust. */
  label: string
  /** Drawn on the plate and in the list, from 1. Decided in Rust. */
  number: number
  /** "x,y x,y ..." in 0..1 plate space, y already flipped for drawing. */
  points: string
  cx: number
  cy: number
  skipped: boolean
  current: boolean
}
export interface ObjectsView { aspect: number; objects: PlateObject[]; note: string | null }

// ---- Cameras (cameras.rs). Every word and every position is decided in Rust; these are the shapes it sends.
/** One button of the camera switcher (`cameras::CameraChoice`). */
export interface CameraChoice {
  cameraId: string
  name: string
  note: string | null
  /** An additional camera: live only, never recorded, so no timeline. */
  extra: boolean
}
export interface CameraTile {
  printerId: string
  printerName: string
  cameraId: string
  name: string
  note: string | null
  offline: boolean
  stateWord: string
  /** An additional camera: live only, never recorded. */
  extra: boolean
  /** A box that crops this camera's picture keeps the top of it: the A1's nozzle, bed and print are up there. */
  keepTop?: boolean
  /** The switcher, decided in Rust: every camera of the printer in the hub's order when it has MORE THAN ONE, else empty (no switcher). */
  choices: CameraChoice[]
}
export interface CamerasView {
  tiles: CameraTile[]
  empty: string | null
}
export type CameraFocus =
  | { kind: 'latest' }
  | { kind: 'around'; atMs: number }
  | { kind: 'earlier'; fromMs: number }
  | { kind: 'later'; toMs: number }
export interface CameraFrame {
  at: string
  atMs: number
  timeText: string
  layer: number | null
  stateWord: string | null
}
export interface CameraFlag {
  kind: 'pause' | 'error' | 'ai' | 'state' | 'other'
  kindLabel: string
  layerText: string | null
  timeText: string
  text: string
  atMs: number
  index: number | null
  tick: number | null
  isProblem: boolean
}
export interface CameraPlayback {
  phase: 'ready' | 'empty' | 'failed'
  title: string | null
  sentence: string | null
  canRetry: boolean
  recordings: { jobId: string; title: string; outcomeWord: string; running: boolean }[]
  selectedJob: string | null
  running: boolean
  frames: CameraFrame[]
  selectedIndex: number
  flags: CameraFlag[]
  firstProblem: number | null
  layerRange: [number, number] | null
  layerAxis: { layer: number; fraction: number }[]
  window: { fromMs: number; toMs: number | null } | null
  hasEarlier: boolean
  hasLater: boolean
  spanText: string
  note: string | null
  noFrameText: string
  noLiveText: string
}

/** An invoke's arguments without the keys left unset, so an optional argument added later (the H3C's `trays`) leaves every
 * existing message exactly as it was, key for key. */
const unset = <T extends Record<string, unknown>>(o: T): T => Object.fromEntries(Object.entries(o).filter(([, v]) => v !== undefined)) as T

export const api = {
  pair: () => invoke<Connection>('pair'),
  /** The twelve-character code from the phone. Never a sign-in: there is no such door in this app. */
  pairWithCode: (code: string) => invoke<Connection>('pair_with_code', { code }),
  printers: () => invoke<PrinterCard[]>('printers'),
  /** Read-only. The Printers screen in one read: the cards and the Needs-you rows. */
  printersScreen: () => invoke<PrintersScreen>('printers_screen'),
  /** Save the order a drag made (`PUT /v1/printers/order`). Reorders the hub's list; touches no printer. */
  setPrinterOrder: (order: string[]) => invoke<string[]>('printers_set_order', { order }),
  /** "Dismiss" on a Lost contact row. Local only; sends nothing to the hub. */
  needsYouDismiss: (printerId: string) => invoke<void>('needs_you_dismiss', { printerId }),
  /** "Clear" on a Needs-you row: that printer's live alerts only. */
  needsYouClear: (printerId: string) => invoke<void>('needs_you_clear', { printerId }),
  /** Resume, or Restart and reheat the bed, through the hub's state-bound route. A card comes back as needsConfirm. */
  needsYouAct: (printerId: string, expectState: string, action: 'resume' | 'restartAndReheat', confirmToken: string | null) =>
    invoke<CommandOutcome>('needs_you_act', { printerId, expectState, action, confirmToken }),
  planResumeWords: () => invoke<PlanResumeWords>('plan_resume_words'),
  /** Read-only. Every printer's alerts in one list, plus what is under "Earlier". */
  alertsView: () => invoke<AlertsScreen>('alerts_view'),
  /** Read-only. The number beside Alerts in the navigation. */
  alertsUnread: () => invoke<number>('alerts_unread'),
  connectionView: () => invoke<ConnectionView>('connection_view'),
  /** Read-only: asks the hub's health route. */
  connectionTest: () => invoke<ConnectionTest>('connection_test'),
  /** Removes this computer's pairing (relay only) and answers with the code screen's connection. */
  connectionForget: () => invoke<Connection>('connection_forget'),
  /** The bell's count, and this computer's banners for anything new (raised in Rust; never from the webview). */
  alertsTick: () => invoke<{ unread: number; shown: number }>('alerts_tick'),
  /** Which alerts reach this computer. Local; nothing is sent to the hub or the phone. */
  notifyPrefs: () => invoke<NotifyPrefsView>('notify_prefs'),
  notifySet: (event: NotifyEvent, on: boolean) => invoke<NotifyPrefsView>('notify_set', { event, on }),
  /** The hub's camera check per printer. A read. */
  aiCheckView: () => invoke<AiCheckView>('ai_check_view'),
  /** Sets ONE printer on the hub (never the whole copy of the notification settings). Answers with the state the hub now has. */
  aiCheckSet: (printerId: string, on: boolean) => invoke<AiCheckSetOutcome>('ai_check_set', { printerId, on }),
  /** Local only (nothing goes to the hub): these rows have been looked at. */
  alertsMarkRead: (ids: string[]) => invoke<void>('alerts_mark_read', { ids }),
  /** Deletes the hub's stored alerts: `all` (the bell's Clear), `live` or `resolved`. Never a printer command. */
  alertsClear: (scope: 'all' | 'live' | 'resolved' = 'all') => invoke<ClearOutcome>('alerts_clear', { scope }),
  files: (sort: Sort, query: string) => invoke<FileList>('files', { sort, query }),
  thumbnail: (path: string) => invoke<string | null>('thumbnail', { path }),
  /** A folder or Library file's picture: embedded, its project's, or drawn by the hub (`pending` while drawn: ask again). */
  filePicture: (path: string, large = false) => invoke<PictureOut>('file_picture', { path, large }),
  /** A picture of a print / a printer's current job / a queued file, from the hub's one resolver (Picture.tsx). */
  picture: (address: string, large: boolean) => invoke<PictureOut>('picture', { address, large }),
  printPlan: (fileName: string) => invoke<PrintPlan>('print_plan', { fileName }),
  /**
   * `preparedFor` is the printer the customer says the file was SLICED for; `printerId` is where
   * it should GO. They are separate because the hub refuses the pairing when they do not match,
   * and an earlier version of this app passed the same value for both and switched that check
   * off. There is deliberately no default for `preparedFor`.
   */
  startPrint: (path: string, printerId: string, preparedFor: string) =>
    invoke<StartResult>('start_print', { path, printerId, preparedFor }),
  transfer: (entryId: string) => invoke<Record<string, unknown>>('transfer', { entryId }),
  /** Read-only. Every print on every printer, newest first. */
  history: () => invoke<History>('history'),
  /** Read-only. Everything the hub recorded about one print, in sentences. */
  jobDetail: (printerId: string, printId: string) => invoke<JobDetail>('job_detail', { printerId, printId }),
  /** Read-only. The slicer settings one print was sliced with (a 404 from the hub comes back as `recorded: false`). */
  jobSettings: (printerId: string, printId: string) => invoke<SettingsView>('job_settings', { printerId, printId }),
  /** Read-only. The bed as it was when one print began: a mesh, or the words for why there is none. */
  jobBed: (printerId: string, printId: string) => invoke<BedView>('job_bed', { printerId, printId }),
  bedMeshDisplay: (mesh: BedMeshData, source: BedMeshSource, removeTilt: boolean, earlier: BedMeshData | null, earlierName: string | null) =>
    invoke<BedMeshDisplay | null>('bed_mesh_display', { mesh, source, removeTilt, earlier, earlierName }),
  bedMeshPick: (mesh: BedMeshDisplay['mesh'], nx: number, ny: number, measured: boolean, difference: boolean) =>
    invoke<BedMeshPick | null>('bed_mesh_pick', { mesh, nx, ny, measured, difference }),
  bedMeshHeightWords: (exaggeration: number, scale: number) => invoke<string>('bed_mesh_height_words', { exaggeration, scale }),
  bedMeshEarlier: (printerId: string) => invoke<BedMeshEarlierList>('bed_mesh_earlier', { printerId }),
  bedMeshCompare: (mesh: BedMeshData, source: BedMeshSource, removeTilt: boolean, attemptId: string) =>
    invoke<BedMeshCompareLoad>('bed_mesh_compare', { mesh, source, removeTilt, attemptId }),
  /** A pure step of one of the two counters; the limits are Rust's. `field` is `attempted` or `usable`. */
  usableAdjust: (attempted: number, usable: number, field: 'attempted' | 'usable', to: number) =>
    invoke<UsableView>('usable_adjust', { attempted, usable, field, to }),
  /** Writes ONE note in the hub's ledger (how many parts came out usable). Addresses no printer. */
  jobUsableSave: (printerId: string, printId: string, usable: number, attempted: number) =>
    invoke<void>('job_usable_save', { printerId, printId, usable, attempted }),
  /** Read-only. The index of pictures the hub holds of one print, thinned for a slider. */
  jobPictures: (printerId: string, printId: string) => invoke<PicturesView>('job_pictures', { printerId, printId }),
  /** Read-only. One picture as a data URL; `thumb` is the small one used while the slider moves. */
  jobPicture: (jobId: string, at: string, thumb: boolean) =>
    invoke<string | null>('job_picture', { jobId, at, thumb }),
  /** Read-only. One printer in full: readings, every alert, the two charts, whether it has a camera. */
  printerDetail: (printerId: string) => invoke<PrinterDetail>('printer_detail', { printerId }),
  /** Wave 3 (a): save a reel's colour on the hub's own record. Sends nothing to the printer; allowed at any time. */
  saveReelColour: (printerId: string, slot: number, colourHex: string) => invoke<void>('filament_save_colour', { printerId, slot, colourHex }),
  /** Read-only. The filament card; `null` when the hub has no such route (no card, as on the phone). */
  printerFilament: (printerId: string) => invoke<FilamentView | null>('printer_filament', { printerId }),
  /** Read-only. The "Macros and settings" screen (`printer_source.rs`). `showSecrets` becomes `include_secrets=1` on the hub only when true. */
  printerSource: (printerId: string, printerName: string, showSecrets: boolean, shareWithAssistant: boolean) =>
    invoke<SourceScreen>('printer_source', { printerId, printerName, showSecrets, shareWithAssistant }),
  /** Pure. The two switches' words and positions; the assistant one is forced off while the display one is off. */
  printerSourceSecrets: (show: boolean, share: boolean) => invoke<SourceSecrets>('printer_source_secrets', { show, share }),
  /** Read-only. "Ask why it did something" about this printer's macros. `include_secrets` goes to the hub only while BOTH switches are
   *  on (Rust decides); only the flag is sent, never a value. */
  printerAskWhy: (printerId: string, question: string, showSecrets: boolean, shareWithAssistant: boolean) =>
    invoke<AskWhy>('printer_ask_why', { printerId, question, showSecrets, shareWithAssistant }),
  /** Read-only. One config file; credential values are hidden by the hub unless `showSecrets`. */
  printerConfigFile: (printerId: string, path: string, showSecrets: boolean) =>
    invoke<ConfigFileView>('printer_config_file', { printerId, path, showSecrets }),
  /** Read-only. A maker's firmware file that is ALREADY downloaded; never downloads. */
  printerSourceFile: (printerId: string, repo: string, path: string) =>
    invoke<SourceFileView>('printer_source_file', { printerId, repo, path }),
  /** The one POST on that screen: the hub downloads ONE named file from the maker's public repository. Nothing reaches the printer. */
  printerSourceFetch: (printerId: string, repo: string, path: string) =>
    invoke<FetchedView>('printer_source_fetch', { printerId, repo, path }),
  /** Writes the hub's filament ledger only: a weight from the kitchen scales for one reel. Never a printer command. */
  filamentWeigh: (reelId: string, grams: string) => invoke<void>('filament_weigh', { reelId, grams }),
  /** Writes the hub's filament ledger only: how full a reel set on the printer is, so the hub starts counting it. */
  filamentFullness: (answer: FullnessAnswer) => invoke<void>('filament_fullness', { answer }),
  /** Writes the hub's filament ledger only: a fresh reel in a slot. Never a printer command. */
  filamentAddReel: (printerId: string, slot: number, material: string, grams: string) =>
    invoke<void>('filament_add_reel', { printerId, slot, material, grams }),
  /** Read-only. What the printer screen may offer right now (decided in Rust from the live printer). */
  printerControls: (printerId: string) => invoke<ControlsView>('printer_controls', { printerId }),
  /** "Try the controls again": asks the hub to forget a refusal. Sends nothing to the printer. */
  controlsRetry: (printerId: string) => invoke<RetryOutcome>('controls_retry', { printerId }),
  /** Read-only. The objects on the plate, for skipping. */
  printerObjects: (printerId: string) => invoke<ObjectsView>('printer_objects', { printerId }),
  /**
   * THE ONE WRITE on the printer screen: a live control through the hub's state-bound command route.
   * `expectState` is the state on screen. `customerConfirmed` is true only after the app has just asked the
   * customer about this exact request (cancel, skip objects); Rust answers the hub's card for those two only.
   */
  printerCommand: (
    printerId: string,
    expectState: string,
    request: ControlRequest,
    confirmToken: string | null,
    customerConfirmed: boolean,
  ) => invoke<CommandOutcome>('printer_command', { printerId, expectState, request, confirmToken, customerConfirmed }),
  /** Read-only. The printer console (the phone's ConsoleView): what is offered, the state on screen, the quick buttons. */
  printerConsole: (printerId: string) => invoke<ConsoleView>('printer_console', { printerId }),
  /**
   * One console line through the hub's state-bound command route. Called ONLY on an explicit press (send, a quick
   * button, or "Do it" on the hub's card, then with that card's line, state and token). null = nothing to send.
   */
  consoleSend: (printerId: string, expectState: string, line: string, confirmToken: string | null) =>
    invoke<ConsoleAnswer | null>('console_send', { printerId, expectState, line, confirmToken }),
  /** "Cancel" on a console card: sends nothing, returns the history line that says so. */
  consoleDeclined: (line: string) => invoke<ConsoleEntry>('console_declined', { line }),
  /** Read-only. What the printer page's panels need to know about one printer (state, capabilities, heads, chamber). */
  panelPrinter: (printerId: string) => invoke<PanelPrinter>('panel_printer', { printerId }),
  /** Read-only. One of the seven panel reads. A 404 comes back as `found: false`, never as an error. */
  panelGet: <T = unknown>(printerId: string, route: PanelRoute, opts: { count?: number; seconds?: number } = {}) =>
    invoke<PanelRead<T>>('panel_get', { printerId, route, count: opts.count ?? null, seconds: opts.seconds ?? null }),
  /**
   * A write from the panels through the hub's state-bound command route: gcode, temp, calibrate or delete_file only.
   * `confirmToken` only on a resend of the identical request after the hub's card.
   */
  panelCommand: (printerId: string, expectState: string, action: PanelAction, args: Record<string, unknown>, confirmToken: string | null) =>
    invoke<CommandOutcome>('panel_command', { printerId, expectState, action, args, confirmToken }),
  /** Read-only. The files on one printer, newest first, and whether Start may be offered. */
  printerFiles: (printerId: string) => invoke<PrinterFiles>('printer_files', { printerId }),
  /** Read-only. The detail sheet of one file on a printer: its facts and which buttons are offered. */
  printerFileDetail: (printerId: string, path: string) => invoke<FileDetailView>('printer_file_detail', { printerId, path }),
  /** Read-only. Every recorded print of that file on that printer. A rejection is the "could not load" sentence. */
  printerFileHistory: (printerId: string, path: string) => invoke<FileHistory>('printer_file_history', { printerId, path }),
  /** Read-only. The printer's own recent prints, each with Re-print. */
  printerRecentJobs: (printerId: string) => invoke<RecentJobs>('printer_recent_jobs', { printerId }),
  /** Pure. What the folder file's rename sheet starts with and says. */
  folderRenameSheet: (name: string) => invoke<RenameSheet>('folder_rename_sheet', { name }),
  /** Pure. The question asked before a folder file goes to the Trash. */
  folderTrashQuestion: (name: string) => invoke<TrashQuestion>('folder_trash_question', { name }),
  /** Pure. Whether Save is worth offering for what is typed. */
  folderCanRename: (typed: string, current: string) => invoke<boolean>('folder_can_rename', { typed, current }),
  /** THE WRITE of the rename sheet (`POST /v1/folder/rename`): on the press of Save, for the one file chosen. */
  folderRenameFile: (path: string, name: string) => invoke<Edited>('folder_rename_file', { path, name }),
  /** THE WRITE of the Trash question (`POST /v1/folder/delete`): on the press of "Move to Trash", for the one file chosen. */
  folderTrashFile: (path: string) => invoke<Edited>('folder_trash_file', { path }),
  /** Read-only. The picture of a file on a printer. */
  printerFilePicture: (printerId: string, path: string) =>
    invoke<PictureOut>('printer_file_picture', { printerId, path }),
  /** Reads only: opens a start screen. Nothing is sent to the printer. */
  startOpen: (from: StartFrom) => invoke<StartView>('start_open', { from }),
  /** THE PRESS of Start printing: one head per colour row, in the screen's order. One request at most. */
  startConfirm: (session: number, chosen: (number | null)[]) =>
    invoke<StartOutcome>('start_confirm', { session, chosen }),
  /** The hub's card answered: confirm resends the identical request once; otherwise nothing is sent. */
  startCard: (session: number, confirm: boolean) => invoke<StartOutcome>('start_card', { session, confirm }),
  /** The screen was closed. Nothing is sent. */
  startClose: (session: number) => invoke<boolean>('start_close', { session }),
  /** Read-only. One still from a printer's camera as a data URL; rejects with the hub's own sentence. */
  printerSnapshot: (cameraId: string) => invoke<string | null>('printer_snapshot', { cameraId }),
  /** Read-only. Every camera, for the Cameras grid. */
  cameras: () => invoke<CamerasView>('cameras_view'),
  /** Read-only. One camera screen: the recordings, and ONE time window of the chosen one (never the whole index). */
  cameraPlayback: (printerId: string, jobId: string | null, focus: CameraFocus) =>
    invoke<CameraPlayback>('camera_playback', { printerId, jobId, focus }),
  /** Read-only. Which picture "Jump to layer" lands on, or the sentence saying why not. */
  /** Read-only. The Printers screen's timeline: the running print's whole recording, thinned by the hub to 240 pictures. */
  heroTimeline: (printerId: string) => invoke<CameraPlayback>('hero_timeline', { printerId }),
  /** Read-only. Which Library model a print was made from, by file name. */
  modelForPrint: (printerId: string, file: string) => invoke<ModelMatch>('model_for_print', { printerId, file }),
  /** "Print on a different printer" (`GET /v1/print-elsewhere`): a read. */
  printElsewhere: (printerId: string, file: string, startedAt: string | null) =>
    invoke<PrintElsewhereAnswer>('print_elsewhere', { printerId, file, startedAt }),
  /** Read-only. The hub's record of a print's files, raw (`source.path` is the model it linked); null when it cannot say. */
  printFilesRead: (printerId: string, file: string, startedAt: string | null = null) =>
    invoke<unknown>('print_files_read', { printerId, file, startedAt }),
  /** Read-only. Where each copy of a print sits on the plate, raw (`parsePlateLayout` reads it); null on an older hub. */
  plateLayout: (printerId: string, file: string, startedAt: string | null = null) =>
    invoke<unknown>('plate_layout', { printerId, file, startedAt }),
  /** "Find the original": candidates on this computer, then MakerWorld and Printables. Slow the first time (up to ~90 s). */
  findOriginal: (printerId: string, file: string) => invoke<FoundOriginal>('find_original', { printerId, file }),
  /** The customer's pick. Answers the model to open (kind 'one', with the scale) or why not. */
  linkOriginal: (printerId: string, file: string, pick: { path?: string | null; libraryId?: string | null; scale?: number | null }) =>
    invoke<ModelMatch>('link_original', { printerId, file, path: pick.path ?? null, libraryId: pick.libraryId ?? null, scale: pick.scale ?? null }),
  /** The slicer settings a kept G-code was sliced with (read-only). Rejects with the hub's sentence when the file carries none. */
  gcodeSettings: (path: string) => invoke<GcodeSettings>('gcode_settings', { path }),
  openInBrowser: (url: string) => invoke<void>('open_in_browser', { url }),
  /** The model sites (MakerWorld, Printables, Thingiverse, MyMiniFactory) through the hub's `/v1/sites` routes. The status comes back with the body (`interpret` reads it). */
  sitesCall: (method: 'GET' | 'POST', path: string, body: unknown = null) =>
    invoke<{ status: number; body: unknown }>('sites_call', { method, path, body }),
  /** ONE request in the customer's own MakerWorld web session (a hidden page of the site's own origin). Rust: `site_session.rs`. */
  siteSessionFetch: (site: string, origin: string, method: string, path: string, body: string | null) =>
    invoke<{ status: number; type: string; text: string; error?: string | null }>('site_session_fetch', { site, origin, method, path, body }),
  /** Shows the site's OWN sign-in page and resolves when the customer closes it. A password is never seen by this app. */
  siteSignIn: (site: string) => invoke<void>('site_sign_in', { site }),
  cameraJumpLayer: (layers: (number | null)[], layer: number) =>
    invoke<{ index: number | null; sentence: string | null }>('camera_jump_layer', { layers, layer }),
  /** Read-only. What is next, in print order, and which printers are free for it. */
  queue: () => invoke<QueueView>('queue_view'),
  /** Moves one queued job a place; changes the hub's list and nothing on a printer. */
  queueMove: (entryId: string, up: boolean) => invoke<QueueView>('queue_move_entry', { entryId, up }),
  /** Drag: the job takes the place of another job in the SAME queue. Changes the hub's list only. */
  queueMoveTo: (entryId: string, targetId: string) => invoke<QueueView>('queue_move_entry_to', { entryId, targetId }),
  /** Move a job to another queue (it goes last there) and/or rename it. */
  queueEdit: (entryId: string, queue: string | null, name: string | null) => invoke<QueueView>('queue_edit_entry', { entryId, queue, name }),
  queuesCreate: (name: string, links: QueueLinks) => invoke<QueueView>('queues_create', { name, links }),
  queuesEdit: (id: string, name: string | null, links: QueueLinks | null) => invoke<QueueView>('queues_edit', { id, name, links }),
  /** A queue with jobs needs `moveTo`; the hub refuses (in words) without it. No file is deleted. */
  queuesDelete: (id: string, moveTo: string | null) => invoke<QueueView>('queues_delete', { id, moveTo }),
  queuesMove: (id: string, up: boolean) => invoke<QueueView>('queues_move', { id, up }),
  /** The queues he can add to. Rejects with "update the hub" on an older hub. */
  queueChoices: () => invoke<QueueChoice[]>('queue_choices'),
  /** Add a model, a printer's file or a link to a queue. Starts nothing. */
  queueAddItem: (source: QueueSource) => invoke<QueueAdded>('queue_add_item', { source }),
  /** BROWSING THE HUB'S MAC (never this computer). Places and folders are reads. */
  macPlaces: () => invoke<MacPlacesView>('mac_places'),
  macFolder: (path: string, places: MacPlace[], accepts: string[]) => invoke<MacFolderView>('mac_folder', { path, places, accepts }),
  /** The folder's rows in the order asked for, narrowed by what was typed. Asks nothing of the hub. */
  macArrange: (rows: MacRow[], sort: string, query: string) => invoke<MacArranged>('mac_arrange', { rows, sort, query }),
  /** A file was chosen: use it where it is, or ask "Where should it live?". Moves and copies nothing. */
  macResolve: (path: string, name: string) => invoke<MacResolution>('mac_resolve', { path, name }),
  /** The answer to "Where should it live?". The hub does the move or copy. */
  macAnswer: (path: string, name: string, choice: string) => invoke<MacAnswer>('mac_answer', { path, name, choice }),
  /** The queue's Add a file. Nothing here starts a print. */
  queueCandidates: () => invoke<CandidatesView>('queue_candidates'),
  queueCandidateOptions: (printerId: string, printerName: string) => invoke<CandidateOptions>('queue_candidate_options', { printerId, printerName }),
  queueCandidateAdd: (adaptJob: string, mode: string, choice: string) => invoke<QueueAdded>('queue_candidate_add', { adaptJob, mode, choice }),
  queueGcodeOpen: (path: string, name: string) => invoke<GcodeStep>('queue_gcode_open', { path, name }),
  /** The hub's pre-flight for this file on this printer. A read: adds nothing. */
  queueGcodeCheck: (path: string, printerId: string) => invoke<GcodeCheck>('queue_gcode_check', { path, printerId }),
  queueGcodeAdd: (path: string, name: string, printerId: string) => invoke<QueueAdded>('queue_gcode_add', { path, name, printerId }),
  /** The Printers cards' "Next up" lines. A read; an older hub answers nothing. */
  queueNextUp: () => invoke<NextUp[]>('queue_next_up'),
  listsView: () => invoke<ListsView>('lists_view'),
  listsCreate: (name: string) => invoke<ListsView>('lists_create', { name }),
  listsRename: (id: string, name: string) => invoke<ListsView>('lists_rename', { id, name }),
  listsDelete: (id: string) => invoke<ListsView>('lists_delete', { id }),
  listsMove: (id: string, up: boolean) => invoke<ListsView>('lists_move', { id, up }),
  listsAddItem: (listId: string, source: ListSource) => invoke<ListsView>('lists_add_item', { listId, source }),
  listsRemoveItem: (listId: string, itemId: string) => invoke<ListsView>('lists_remove_item', { listId, itemId }),
  listsMoveItemToList: (listId: string, itemId: string, to: string) => invoke<ListsView>('lists_move_item_to_list', { listId, itemId, to }),
  listsReorderItem: (listId: string, itemId: string, up: boolean | null, targetId: string | null) =>
    invoke<ListsView>('lists_reorder_item', { listId, itemId, up, targetId }),
  /** "Queue this": the item becomes a row in a queue. Starts nothing. */
  listsQueueItem: (listId: string, itemId: string, queue: string | null) => invoke<QueueAdded>('lists_queue_item', { listId, itemId, queue }),
  /** Takes one job out of the queue (the hub deletes its own copy of the file only). */
  queueRemove: (entryId: string) => invoke<QueueView>('queue_remove_entry', { entryId }),
  /** Start a queued job (or Send anyway after a pre-flight stop was shown). Runs only from a button press. */
  queueStart: (entryId: string, printerId: string, sendAnyway: boolean, trays: TrayStart | null = null) =>
    // `trays` undefined is dropped from the message: the plain start is exactly as before.
    invoke<QueueStartOutcome>('queue_start_entry', unset({ entryId, printerId, sendAnyway, trays: trays ?? undefined })),
  /** READ-ONLY. Does this queue start go through the tray picker (H3C), and with what; null = start as always. */
  queueTrayPlan: (entryId: string, printerId: string) => invoke<TrayPlan | null>('queue_tray_plan', { entryId, printerId }),
  /** READ-ONLY. The trays loaded on a printer, for the Slice screen's tray choice. */
  printerTrays: (printerId: string) => invoke<TraysView>('printer_trays', { printerId }),
  /** Read-only. Who can be sliced for and the presets Orca ships for the chosen printer. */
  slicingSetup: (printerId: string | null, picks: SlicePicks | null) =>
    invoke<SliceSetup>('slicing_setup', { printerId, picks }),
  /** STARTS A SLICE on the hub's Mac (CPU-heavy; the hub runs one at a time). Call it from a click and nowhere else. */
  slicingStart: (modelPath: string, printerId: string, machine: string, process: string, filament: string, plate: PlateInput | null = null, trays: number[] | null = null) =>
    invoke<SliceStarted>('slicing_start', unset({ modelPath, printerId, machine, process, filament, plate, trays: trays ?? undefined })),
  /** STARTS A SLICE WITH THE CUSTOMER'S CHANGES (sent as `overrides`). Call it from the Slice click and nowhere else. */
  slicingStartChanged: (
    modelPath: string,
    printerId: string,
    machine: string,
    process: string,
    filament: string,
    edits: SettingEdits,
    plate: PlateInput | null = null,
    trays: number[] | null = null,
  ) =>
    invoke<SliceStarted>('slicing_start_changed', unset({ modelPath, printerId, machine, process, filament, edits, plate, trays: trays ?? undefined })),
  /** The Plate section for this file: its words and choices. Sends nothing. */
  slicePlateView: (modelPath: string, plate: PlateInput | null) => invoke<PlateView>('slice_plate_view', { modelPath, plate }),
  /** Changes one plate control (`field` is an id the view names); the value stays inside its range. Sends nothing. */
  slicePlateSet: (modelPath: string, plate: PlateInput | null, field: string, value: number) =>
    invoke<PlateView>('slice_plate_set', { modelPath, plate, field, value }),
  /** "Put the plate back as in the file". Sends nothing. */
  slicePlateReset: (modelPath: string, plate: PlateInput | null) => invoke<PlateView>('slice_plate_reset', { modelPath, plate }),
  /** A finished all-plates slice says how many plates the file has. Sends nothing. */
  slicePlateLearn: (modelPath: string, plate: PlateInput | null, sentPlate: number, plateCount: number | null) =>
    invoke<PlateView>('slice_plate_learn', { modelPath, plate, sentPlate, plateCount }),
  /** The row on the slice screen ("Objects", how many changed). Sends nothing. A different file or plate drops the object
   *  changes kept for the old one. */
  sliceObjectsRow: (modelPath: string, plate: PlateInput | null) => invoke<SliceObjectsRow>('slice_objects_row', { modelPath, plate }),
  /** Opens Objects: the hub lists the model's objects (a read; it writes nothing), once per file and plate. */
  sliceObjectsOpen: (modelPath: string, plate: PlateInput | null) => invoke<SliceObjectsView>('slice_objects_open', { modelPath, plate }),
  /** The "Painted" pill for the slice screen. Sends nothing; a different file or plate drops the painting kept for the old one. */
  slicePaintRow: (modelPath: string, plate: PlateInput | null) => invoke<PaintRow>('slice_paint_row', { modelPath, plate }),
  /** Open the Paint screen: one read of the hub, naming the slice's presets. Writes nothing. */
  slicePaintOpen: (f: SettingsFor, modelPath: string, plate: PlateInput | null, place: PaintPlace) =>
    invoke<PaintView>('slice_paint_open', { printerId: f.printerId, machine: f.machine, process: f.process, filament: f.filament, modelPath, plate, place }),
  slicePaintBrush: (change: PaintBrushChange, place: PaintPlace) => invoke<PaintView>('slice_paint_brush', { change, place }),
  /** The brush meets the model: `points` are scene points the 3D view found under the pointer. Sends nothing. */
  slicePaintTouch: (phase: 'began' | 'moved' | 'ended', points: [number, number, number][], place: PaintPlace) =>
    invoke<PaintView>('slice_paint_touch', { phase, points, place }),
  slicePaintUndo: (place: PaintPlace) => invoke<PaintView>('slice_paint_undo', { place }),
  slicePaintClear: (place: PaintPlace) => invoke<PaintView>('slice_paint_clear', { place }),
  /** One object, or one height range of it (`range` is its place among the object's ranges). Sends nothing. */
  sliceObjectView: (objectId: number, range: number | null) => invoke<SliceObjectView>('slice_object_view', { objectId, range }),
  /** The settings editor's list cut to what this object (or range) may carry. Searching sends nothing. */
  sliceObjectSettingsView: (f: SettingsFor, objectId: number, range: number | null, text: string) =>
    invoke<SlicerSettingsView>('slice_object_settings_view', { printerId: f.printerId, machine: f.machine, process: f.process, filament: f.filament, objectId, range, text }),
  /** Gives one object (or range) a value for a setting. Checked in memory; sends nothing. */
  sliceObjectSet: (f: SettingsFor, objectId: number, range: number | null, key: string, values: string[]) =>
    invoke<SliceObjectChanged>('slice_object_set', { printerId: f.printerId, machine: f.machine, process: f.process, filament: f.filament, objectId, range, key, values }),
  /** Takes one setting off an object (or range). Sends nothing. */
  sliceObjectClear: (objectId: number, range: number | null, key: string) => invoke<SliceObjectChanged>('slice_object_clear', { objectId, range, key }),
  /** Adds a height range, "from 20 mm to 30 mm" (as typed). A refusal is the sentence. Sends nothing. */
  sliceObjectAddRange: (objectId: number, from: string, to: string) => invoke<SliceObjectChanged>('slice_object_add_range', { objectId, from, to }),
  /** Removes a height range. Sends nothing. */
  sliceObjectRemoveRange: (objectId: number, index: number) => invoke<SliceObjectChanged>('slice_object_remove_range', { objectId, index }),
  /** "Undo my changes to this object". Sends nothing. */
  sliceObjectReset: (objectId: number) => invoke<SliceObjectChanged>('slice_object_reset', { objectId }),
  /** The words of the Ask row and its box. Sends nothing. */
  sliceAskWords: () => invoke<AskWords>('slice_ask_words'),
  /** ASKS THE HUB'S ASSISTANT for a change, and the hub STARTS ONE SLICE with what it applied. Call it from the Ask click and
   *  nowhere else. The hub's own AI answers: this app holds no key. */
  sliceAsk: (
    modelPath: string,
    printerId: string,
    machine: string,
    process: string,
    filament: string,
    edits: SettingEdits,
    plate: PlateInput | null,
    text: string,
    asked: AskState | null,
  ) => invoke<AskDone>('slice_ask', { modelPath, printerId, machine, process, filament, edits, plate, text, asked }),
  /** APPLIES one change the hub held for his yes: ONE slice carrying the hub's own confirmation. From the Apply click only. */
  sliceAskApply: (
    modelPath: string,
    printerId: string,
    machine: string,
    process: string,
    filament: string,
    edits: SettingEdits,
    plate: PlateInput | null,
    asked: AskState,
    key: string,
  ) => invoke<AskDone>('slice_ask_apply', { modelPath, printerId, machine, process, filament, edits, plate, asked, key }),
  /** "Leave it out": the held change stays on screen as left out. Sends nothing. */
  sliceAskLeaveOut: (asked: AskState, key: string) => invoke<AskState>('slice_ask_leave_out', { asked, key }),
  /** "Undo what the assistant changed": settings and profiles go back. Sends nothing. */
  sliceAskUndo: (asked: AskState, edits: SettingEdits, sliced: boolean) =>
    invoke<AskUndone>('slice_ask_undo', { asked, edits, sliced }),
  /** Read-only. What a finished slice's changes did, or a note in the hub's words when it has no plan. */
  slicePlan: (jobId: string) => invoke<PlanView>('slice_plan', { jobId }),
  /** Reads the settings list and what the presets hold (once, then from memory); searching and editing send nothing. */
  slicerSettingsView: (f: SettingsFor, query: SettingsQuery, edits: SettingEdits, refresh = false) =>
    invoke<SlicerSettingsView>('slicer_settings_view', { printerId: f.printerId, machine: f.machine, process: f.process, filament: f.filament, query, edits, refresh }),
  /** Checks one new value. Sends nothing: the answer is the new set of changes, or why the value was not taken. */
  slicerSettingsSet: (f: SettingsFor, key: string, values: string[], edits: SettingEdits) =>
    invoke<SettingSet>('slicer_settings_set', { printerId: f.printerId, machine: f.machine, process: f.process, filament: f.filament, key, values, edits }),
  /** Puts one setting (or, with no key, every setting) back to what the preset says. Sends nothing. */
  slicerSettingsReset: (key: string | null, edits: SettingEdits) =>
    invoke<SettingEdits>('slicer_settings_reset', { key, edits }),
  /** Read-only. The customer's saved presets for one printer. */
  slicerMyPresets: (printerId: string) => invoke<SavedPresets>('slicer_my_presets', { printerId }),
  /** Read-only. What choosing a saved preset puts in the screen: its three Orca presets and its changes. */
  slicerMyPresetUse: (printerId: string, presetId: string) =>
    invoke<UseSavedPreset>('slicer_my_preset_use', { printerId, presetId }),
  /** SAVES the changes as a named preset for this printer (or updates `replaceId`). Changes the hub's list of presets and
   *  nothing else. Call it from the Save click and nowhere else. */
  slicerMyPresetSave: (f: SettingsFor, edits: SettingEdits, name: string, replaceId: string | null) =>
    invoke<SavedPreset>('slicer_my_preset_save', { printerId: f.printerId, machine: f.machine, process: f.process, filament: f.filament, edits, name, replaceId }),
  /** RENAMES a saved preset on the hub's list (the name only). Call it from the Rename box's button and nowhere else. */
  slicerMyPresetRename: (printerId: string, presetId: string, name: string) =>
    invoke<SavedPresetsChanged>('slicer_my_preset_rename', { printerId, presetId, name }),
  /** DELETES a saved preset from the hub's list. `confirmed` is the customer's yes to the preset row's `deleteConfirm`;
   *  without it Rust sends nothing. Call it from that question's yes button and nowhere else. */
  slicerMyPresetDelete: (printerId: string, presetId: string, name: string, confirmed: boolean) =>
    invoke<SavedPresetsChanged>('slicer_my_preset_delete', { printerId, presetId, name, confirmed }),
  /** Read-only. Which OrcaSlicer is installed against the settings list, and whether the 2.5 preview is on (`slicer_orca.rs`). */
  /** With a printer: that printer's `can_mix` (the H3C mixes with Bambu Studio, `?printer=<id>`). */
  slicerOrcaStatus: (printerId?: string | null) => invoke<OrcaStatus>('slicer_orca_status', { printerId: printerId ?? null }),
  /** Read-only. The OrcaSlicer 2.5 preview's settings list, searched; read from the hub once, then searched in Rust. */
  slicerPreviewList: (query: string, filter: PreviewFilter) => invoke<PreviewList>('slicer_preview_list', { query, filter }),
  /** SLICES TWICE on the hub's Mac (normal and 2.5 preview), nothing to a printer. Call it from "Compare with 2.5" only. */
  slicerCompareStart: (modelPath: string, printerId: string, machine: string, process: string, filament: string, plate: PlateInput | null) =>
    invoke<CompareStarted>('slicer_compare_start', { modelPath, printerId, machine, process, filament, plate }),
  /** Read-only. Where a comparison is. */
  slicerCompareView: (compareId: string) => invoke<CompareView>('slicer_compare_view', { compareId }),
  /** Read-only. The mixing card: what is loaded, and the mix held in Rust for this file and printer. */
  /** `trayMapped` (the H3C): the filaments to mix are the printer's trays, and a mixed slice sends them all as `trays`. */
  sliceMixOpen: (modelPath: string, printerId: string, trayMapped = false) => invoke<MixView>('slice_mix_open', { modelPath, printerId, trayMapped }),
  /** One change to the mix. Held in Rust; NOTHING is sent to the hub. */
  sliceMixChange: (change: MixChange) => invoke<MixView>('slice_mix_change', { change }),
  /** Read-only (arithmetic on the hub). The predicted colour and the extra tool changes, before slicing. */
  sliceMixCheck: (modelPath: string, printerId: string, machine: string) => invoke<MixCheck>('slice_mix_check', { modelPath, printerId, machine }),
  /** Read-only. "Match a colour": mixes of the loaded filaments nearest a colour. */
  sliceMixMatch: (target: string) => invoke<MixMatch>('slice_mix_match', { target }),
  /** Read-only. The file's objects, so a mix can go on chosen objects. */
  sliceMixObjects: (modelPath: string, plate: PlateInput | null) => invoke<MixView>('slice_mix_objects', { modelPath, plate }),
  /** Read-only. The printer's Spoolman spools; null when it has none. */
  spoolmanSpools: (printerId: string) => invoke<SpoolList | null>('spoolman_spools', { printerId }),
  /** WRITES ONE preset to the hub's My presets from a spool. Call it from the spool's button only. */
  spoolMakePreset: (printerId: string, printerName: string, spoolId: number) =>
    invoke<SpoolPresetMade>('spool_make_preset', { printerId, printerName, spoolId }),
  /** Read-only. Whether the hub has the filament profile finder (only an older hub, with no route, says no). */
  filamentProfilesAvailable: (printerId: string | null) => invoke<boolean>('filament_profiles_available', { printerId }),
  /** Read-only. Search OrcaSlicer's bundled filament profiles, every vendor. From the search button or Enter only. */
  filamentProfilesSearch: (query: string, printerId: string | null) => invoke<ProfileFinderView>('filament_profiles_search', { query, printerId }),
  /** WRITES ONE preset to the hub's My presets from a found profile. Call it from the row's Import button only. */
  filamentProfileImport: (printerId: string, printerName: string, profile: string, vendor: string | null) =>
    invoke<ProfileImported>('filament_profile_import', { printerId, printerName, profile, vendor }),
  /** WRITES a new design (create, keep the picture, replace its step with the logo). Call it from Make the logo only. */
  cadMakeLogo: (name: string, bytes: number[], width: number, printerId: string | null) =>
    invoke<CadWorkbench>('cad_make_logo', { name, bytes, width, printerId }),
  /** Read-only. The open design's logo colours and heads; null for a design that is not a logo. */
  cadLogoColours: (printerId: string | null, printerName: string | null) => invoke<LogoColours | null>('cad_logo_colours', { printerId, printerName }),
  /** Read-only. Where a slice is. */
  slicingJob: (jobId: string, printerName: string) => invoke<SliceJob>('slicing_job', { jobId, printerName }),
  /** Lists a finished slice's G-code in the hub's queue. Starts nothing. */
  slicingAddToQueue: (jobId: string, printerId: string, modelName: string) =>
    invoke<SliceQueued>('slicing_add_to_queue', { jobId, printerId, modelName }),
  /** The fixed words of the Calibrate card and screen. Sends nothing. */
  calibrationWords: () => invoke<CalibrationWords>('calibration_words'),
  /** Opens the Calibrate screen: the printer's filaments, then the tests the hub offers. READS ONLY. */
  calibrationOpen: (printerId: string, printerName: string) => invoke<CalibrationScreen>('calibration_open', { printerId, printerName }),
  /** Asks for the tests again (another filament, or Try again). READS ONLY. */
  calibrationTests: (printerId: string, printerName: string, filaments: CalibrationFilament[], filament: string | null) =>
    invoke<CalibrationScreen>('calibration_tests', { printerId, printerName, filaments, filament }),
  /** What is wrong with the values typed for a test, and why Slice is off. Sends nothing. */
  calibrationCheck: (test: CalibrationTest, values: Record<string, string>, filament: string | null, printerName: string, slicing: boolean) =>
    invoke<CalibrationCheck>('calibration_check', { test, values, filament, printerName, slicing }),
  /** SLICES A CALIBRATION TEST on the hub's Mac (CPU-heavy). PRINTS NOTHING. Call it from the Slice click and nowhere else. */
  calibrationStart: (printerId: string, printerName: string, test: CalibrationTest, filament: string | null, values: Record<string, string>) =>
    invoke<CalibrationStarted>('calibration_start', { printerId, printerName, test, filament, values }),
  /** Read-only. Where a calibration slice is. */
  calibrationJob: (jobId: string, printerName: string) => invoke<CalibrationJob>('calibration_job', { jobId, printerName }),
  /** Lists a finished calibration test in the hub's queue, from the customer's own click. Starts nothing. */
  calibrationAddToQueue: (jobId: string, printerId: string, printerName: string, testName: string) =>
    invoke<CalibrationQueued>('calibration_add_to_queue', { jobId, printerId, printerName, testName }),
  /** Read-only. The Library's STL and 3MF models, in the hub's order. */
  modelworkLibrary: () => invoke<ModelLibrary>('modelwork_library'),
  /** READS one Library model (CPU-heavy on the hub's Mac, up to two minutes). Call it from a click and nowhere else. */
  modelworkInspect: (modelId: string, modelName: string) =>
    invoke<ModelInspection>('modelwork_inspect', { modelId, modelName }),
  /** SAVES A NEW Library model made from a 3MF and the typed steps (CPU-heavy). Call it from one button and nowhere else. */
  modelworkEdit: (modelId: string, modelName: string, name: string, steps: ModelDraftStep[]) =>
    invoke<ModelEditDone>('modelwork_edit', { modelId, modelName, name, steps }),
  /** READS one model for loose pieces (the hub reads the whole file). Call it from a click and nowhere else. */
  fuseInspect: (path: string) => invoke<FuseInspection>('fuse_inspect', { path }),
  /** WRITES A NEW 3MF with the loose pieces fused (the original is not changed). Call it from one button and nowhere else. */
  fuseApply: (path: string) => invoke<FuseDone>('fuse_apply', { path }),
  /** The words every shape screen shows. No hub call. */
  shapesWords: () => invoke<ShapesWords>('shapes_words'),
  /** Opens the shape library (READS it from the hub). `haveVersion`/`have` are the pictures this window already holds. */
  shapesLoad: (haveVersion: string | null, have: string[]) => invoke<ShapesLoad>('shapes_load', { haveVersion, have }),
  /** Asks the hub, in the background, whether its library differs from the copy on screen (READS). Call it after `shapesLoad` says `fromCopy`. */
  shapesRefresh: (haveVersion: string | null, have: string[]) => invoke<ShapesRefresh>('shapes_refresh', { haveVersion, have }),
  /** The next page of shape pictures (READS). Ask again as `next` says. */
  shapesPictures: () => invoke<ShapesPictures>('shapes_pictures'),
  /** What the picker shows for what is typed and which category is chosen. No hub call. */
  shapesBrowse: (query: string, category: string | null) => invoke<ShapesBrowse>('shapes_browse', { query, category }),
  /** The settings screen for one shape at its defaults. No hub call. */
  shapesOpen: (shapeId: string) => invoke<ShapeEditor>('shapes_open', { shapeId }),
  /** One change to the settings (or `{ op: 'none' }` to redraw). No hub call. */
  shapesEdit: (shapeId: string, values: ShapeValues, edit: ShapeEdit) => invoke<ShapeEditor>('shapes_edit', { shapeId, values, edit }),
  /** The live 3D preview: a READ on the hub, nothing is saved. `previousRadius` is the size the camera was last framed for. */
  shapesPreview: (shapeId: string, values: ShapeValues, previousRadius: number | null) =>
    invoke<ShapePreview>('shapes_preview', { shapeId, values, previousRadius }),
  /** One thing done on the sketch pad, and what the drawing looks like now. No hub call. */
  shapesSketch: (shapeId: string, param: string, points: ShapePoint[], snap: number, action: SketchAction) =>
    invoke<SketchView>('shapes_sketch', { shapeId, param, points, snap, action }),
  /** Whether Build it is lit, and why not. No hub call. */
  shapesBuildBar: (shapeId: string, values: ShapeValues, name: string, refusal: string | null, building: boolean) =>
    invoke<ShapeBuildBar>('shapes_build_bar', { shapeId, values, name, refusal, building }),
  /** SAVES A NEW DESIGN in the hub's Library. Call it from the Build it button and nowhere else. */
  shapesBuild: (shapeId: string, values: ShapeValues, name: string) => invoke<ShapeBuilt>('shapes_build', { shapeId, values, name }),
  /** The words every workbench screen shows. No hub call. */
  cadWords: () => invoke<CadWords>('cad_words'),
  /** Your designs (READS the hub's list). */
  cadDesigns: () => invoke<CadDesigns>('cad_designs'),
  /** A blank design to build step by step. Nothing is sent to make it. */
  cadNew: () => invoke<CadWorkbench>('cad_new'),
  /** "Add another shape": the shape as set up becomes the first step of a new design. Saves nothing. */
  cadSeed: (shapeId: string, values: ShapeValues, name: string) => invoke<CadWorkbench>('cad_seed', { shapeId, values, name }),
  /** Opens a design (READS it and its versions). */
  cadOpen: (designId: string) => invoke<CadWorkbench>('cad_open', { designId }),
  /** What the screen shows now, for the step it has open. No hub call. */
  cadView: (selected: string | null) => invoke<CadWorkbench>('cad_view', { selected }),
  /** One change to the steps. Changes the draft in Rust; NOTHING is sent to the hub. */
  cadEdit: (edit: CadEdit, selected: string | null) => invoke<CadWorkbench>('cad_edit', { edit, selected }),
  /** The sketch pad's rules for an outline's corner points. No hub call. */
  cadSketch: (step: string, field: string, points: ShapePoint[], snap: number, action: SketchAction) =>
    invoke<SketchView>('cad_sketch', { step, field, points, snap, action }),
  /** The live picture of the steps as they stand: a READ, nothing is saved. */
  /** Open the constrained sketch editor on a step's sketch. No hub call. */
  cadSketchOpen: (step: string, field: string) => invoke<SketchEditorView>('cad_sketch_open', { step, field }),
  /** One action in the sketch editor; local. */
  cadSketchAct: (action: SketchEditAction) => invoke<SketchEditorView>('cad_sketch_act', { action }),
  /** Solve the open sketch on the hub (a read). */
  cadSketchSolve: () => invoke<SketchEditorView>('cad_sketch_solve'),
  /** Close the sketch editor; `keep` puts the sketch into the step (an edit, saved only by Save). */
  cadSketchClose: (keep: boolean, selected: string | null) => invoke<CadWorkbench>('cad_sketch_close', { keep, selected }),
  cadPreview: (previousRadius: number | null) => invoke<ShapePreview>('cad_preview', { previousRadius }),
  /** The picture of the saved version, as the hub built it (READS). */
  cadModel: (previousRadius: number | null) => invoke<ShapePreview>('cad_model', { previousRadius }),
  /** SAVES a new design, or ONE new version of this one. Call it from the Save button and nowhere else. */
  cadSave: (selected: string | null) => invoke<CadWorkbench>('cad_save', { selected }),
  /** SAVES ONE new version with an older version's steps. Call it from "Go back to this version" and nowhere else. */
  cadRevert: (to: string, selected: string | null) => invoke<CadWorkbench>('cad_revert', { to, selected }),
  /** A design's picture for a list: the newest version's model, framed for the window to draw (READS). */
  cadDesignPicture: (designId: string, revision: string) => invoke<ShapePicture>('cad_design_picture', { designId, revision }),
  /** Keeps a picture with the design on the hub and names it in the step. Direct connection only. */
  cadAsset: (step: string, field: string, bytes: number[], selected: string | null) => invoke<CadWorkbench>('cad_asset', { step, field, bytes, selected }),
  /** Writes the saved version's model into the Downloads folder (READS the hub). */
  cadExport: (format: string) => invoke<{ text: string; path: string }>('cad_export', { format }),
  /** Asks the slicer on the hub's Mac for a print time (`job` null starts it; otherwise follows it). */
  cadPrintTime: (job: string | null) => invoke<CadTime>('cad_print_time', { job }),
  /** Puts the saved version's model in the hub's Library so the Slice screen can open on it. */
  cadSlice: () => invoke<{ path: string; name: string }>('cad_slice'),
  /** The words the cut/add form shows. No hub call. */
  meshcombineWords: () => invoke<MeshWords>('meshcombine_words'),
  /** WRITES A NEW Library model (cut into, or add onto, this one; the original is not changed). Call it from one button and nowhere else. */
  meshcombineMake: (modelId: string, modelName: string, name: string, draft: MeshDraft) =>
    invoke<MeshDone>('meshcombine_make', { modelId, modelName, name, draft }),
  /** The words the measure panel and the STEP rows show. No hub call. */
  modelpickWords: () => invoke<PickWords>('modelpick_words'),
  /** READS a model (saves nothing). `sceneA` / `sceneB` are what the 3D view found; `holder` / `turn` are the placement it was drawn with: Rust turns them into plate millimetres. */
  modelworkMeasure: (modelId: string, sceneA: number[], sceneB: number[], holder: number[], turn: number, snap: boolean) =>
    invoke<MeasureView>('modelwork_measure', { modelId, sceneA, sceneB, holder, turn, snap }),
  /** WRITES A NEW Library model (a STEP file made into a printable STL; the STEP file is not changed). Call it from one button and nowhere else. */
  modelworkFromStep: (modelId: string, modelName: string) => invoke<MeshDone>('modelwork_from_step', { modelId, modelName }),
  /** Read-only, no model call. Whether an AI is set up on the hub, and what "Describe it" can and cannot do. */
  askCapabilities: () => invoke<AskCapabilities>('ask_capabilities'),
  /** One model call on the hub. Answers from what it recorded about one print; changes nothing. Call from a click. */
  askWhy: (attemptId: string, question: string) => invoke<AskWhy>('ask_why', { attemptId, question }),
  /** MINUTES LONG, and STORES a design on the hub when it succeeds. Call from one button and nowhere else. */
  askDesign: (request: string, printerId: string | null = null) => invoke<AskDesign>('ask_design', { request, printerId }),
  /** Deletes the design the AI just made (the hub refuses once it has been changed). */
  askDesignDiscard: (designId: string) => invoke<void>('ask_design_discard', { designId }),
  /** Every sentence of the several-designs screen. No hub call. */
  askOptionsWords: () => invoke<AskOptionsWords>('ask_options_words'),
  /** MINUTES LONG (a few designs, each built and checked). Holds the set on the hub until one is chosen. Call from one button and nowhere else. */
  askOptions: (request: string, answers: string | null, printerId: string | null = null) => invoke<AskOptions>('ask_options', { request, answers, printerId }),
  /** READS the model of one offered design and frames it for the window to draw. Saves nothing. */
  askOptionPicture: (optionSet: string, n: number) => invoke<ShapePicture>('ask_option_picture', { optionSet, n }),
  /** WRITES: the chosen option becomes a design. Sends one request however often it is pressed. Call from the option's button and nowhere else. */
  askOptionChoose: (optionSet: string, n: number) => invoke<AskOptionChosen>('ask_option_choose', { optionSet, n }),
  /** None of these, or leaving: throws away the set on offer (Rust holds which). Does nothing when none is held. */
  askOptionsDiscard: () => invoke<void>('ask_options_discard'),
  /** AI search, stage 1. One model call on the hub. Call from a click. */
  askSearch: (description: string) => invoke<AskSearch>('ask_search', { description }),
  /** AI search, stage 2: "More like this". Call from a click. */
  askSearchSimilar: (description: string, id: string) => invoke<AskSimilar>('ask_search_similar', { description, id }),
  /** Opens a result's own page in the computer's browser. Only an http(s) address is passed on. */
  askOpenLink: (url: string) => invoke<void>('ask_open_link', { url }),
  /** Read-only. Every print the hub is still waiting to hear about, newest first. */
  howWasItList: () => invoke<HowWasItView>('how_was_it_list'),
  /** Dismisses every waiting question older than a week on the hub, then returns the list again. */
  howWasItSkipOlder: () => invoke<HowWasItView>('how_was_it_skip_older'),
  /** `choice` is good, dismiss or a problem id. Stores the answer on the hub, THEN sends any photos (base64 JPEG). */
  howWasItAnswer: (printKey: string, choice: string, noteText: string, photos: string[]) =>
    invoke<HowWasItAnswer>('how_was_it_answer', { printKey, choice, noteText, photos }),
  /** Words only: the hub's AI reads what it recorded. Changes nothing on a printer. */
  howWasItDiagnose: (printKey: string) => invoke<HowWasItDiagnosis>('how_was_it_diagnose', { printKey }),
  /** The sentences about photos (how many were added, how many could not be read). */
  howWasItPhotoWords: (unreadable: number, added: number) =>
    invoke<HowWasItPhotoWords>('how_was_it_photo_words', { unreadable, added }),
  /** Opens Add printer on its "looking" screen. Sends nothing. */
  pairingBegin: () => invoke<PairingView>('pairing_begin'),
  /** Read-only: what the hub found on its network, its catalogue and the names already taken. */
  pairingSearch: () => invoke<PairingView>('pairing_search'),
  /** One move in the flow. Sends nothing. */
  pairingStep: (action: PairingAction) => invoke<PairingView>('pairing_step', { action }),
  /** "Pair": Rust checks what was typed, then adds the printer on the hub with the phone's body. */
  pairingSubmit: (credentials: Record<string, string>) => invoke<PairingView>('pairing_submit', { credentials }),
  /** "Done": renames and recolours the new printer, only if either changed. */
  pairingFinish: (name: string, colour: string) => invoke<PairingView>('pairing_finish', { name, colour }),
  /** Read-only. A printer's settings form. */
  printerSettingsOpen: (printerId: string) => invoke<PrinterSettingsForm>('printer_settings_open', { printerId }),
  /** One PATCH carrying only what changed. */
  printerSettingsApply: (
    printerId: string,
    name: string,
    colour: string,
    host: string,
    cameraPort: string,
    serial: string,
    accessCode: string,
  ) => invoke<PrinterSettingsForm>('printer_settings_apply', { printerId, name, colour, host, cameraPort, serial, accessCode }),
  /** Read-only. What Remove would delete and keep, both ways round. */
  printerRemoveOpen: (printerId: string) => invoke<RemoveView>('printer_remove_open', { printerId }),
  /** Removes the printer. Rust refuses unless `confirmed` is true, which only the confirmation's own button passes. */
  printerRemove: (printerId: string, keepHistory: boolean, confirmed: boolean) =>
    invoke<boolean>('printer_remove', { printerId, keepHistory, confirmed }),
  settingsPage: () => invoke<SettingsPage>('settings_page'),
  /** Opens a fixed page (privacy, terms, contact) by name. */
  settingsOpenLink: (which: string) => invoke<void>('settings_open_link', { which }),
  /** Read-only. The AI helpers and the Claude sign-in, from the hub. */
  aiHelpers: () => invoke<AiView>('ai_helpers'),
  /** Switch the subscription Claude on, or change its model. No key: there is no key parameter. */
  aiSave: (id: string, model: string) => invoke<AiView>('ai_save', { id, model }),
  aiMakeDefault: (id: string) => invoke<AiView>('ai_make_default', { id }),
  aiTest: (id: string) => invoke<AiView>('ai_test', { id }),
  /** Takes a helper off the hub. Only from the confirmation's own button. */
  aiRemove: (id: string, confirmed: boolean) => invoke<AiView>('ai_remove', { id, confirmed }),
  aiSignInStart: (signIn: string | null) => invoke<{ url: string | null; view: AiView }>('ai_sign_in_start', { signIn }),
  aiSignInFinish: (code: string) => invoke<AiView>('ai_sign_in_finish', { code }),
  aiSignInUse: (signIn: string) => invoke<AiView>('ai_sign_in_use', { signIn }),
  /** A code a phone types to pair with the same hub, exactly as the hub made it. */
  pairPhoneCode: () => invoke<PairCodeView>('pair_phone_code'),
  /** Read-only. The notes the assistant keeps between conversations. */
  memoryList: () => invoke<MemoryView>('memory_list'),
  /** "6.2 GB of 25 GB": the hub's print recordings, or null when the hub cannot say. */
  recordingSpace: () => invoke<string | null>('recording_space'),
  /** Deletes one note on the hub; it leaves the list only if the hub confirms. */
  memoryForget: (noteId: number) => invoke<MemoryForget>('memory_forget', { noteId }),
  /** Deletes every note. Rust refuses unless `confirmed` is true, which only the confirmation's button passes. */
  memoryForgetAll: (confirmed: boolean) => invoke<MemoryForget>('memory_forget_all', { confirmed }),
  /** Read-only. The conversations and the open one, every page joined. */
  chatOpen: () => invoke<ChatScreen>('chat_open'),
  /** A NEW conversation with this subject on the chip. Sends nothing until he does. */
  chatAskAbout: (subject: AskSubject) => invoke<ChatScreen>('chat_ask_about', { subject }),
  chatClearSubject: () => invoke<ChatScreen>('chat_clear_subject'),
  chatReload: () => invoke<ChatScreen>('chat_reload'),
  /** Asks the hub to stop the work in the open conversation. A 409 (nothing running) just re-reads it. */
  chatStop: () => invoke<ChatScreen>('chat_stop'),
  /** Opens a conversation, or null for a new one. */
  chatSelect: (threadId: string | null) => invoke<ChatScreen>('chat_select', { threadId }),
  /** Forgets one conversation on the hub. Call it only from the confirmation's own button. */
  chatDelete: (threadId: string) => invoke<ChatScreen>('chat_delete', { threadId }),
  /** Keeps what is typed, so a closed app does not lose it. */
  chatDraftSave: (text: string) => invoke<void>('chat_draft_save', { text }),
  /** The size check, BEFORE the file is read. Returns the sentence if it is refused, or null. */
  chatCheckAttachment: (sizeBytes: number, name: string | null = null) => invoke<string | null>('chat_check_attachment', { sizeBytes, name }),
  /** Read-only. A picture the assistant sent, as a data: URL. Rejects when the hub cannot give it. */
  chatImage: (threadId: string, attachmentId: string) => invoke<string>('chat_image', { threadId, attachmentId }),
  /** While Chat is open, a file dropped on the window is for the message being written (not the Library). */
  chatTakesDrops: (on: boolean) => invoke<void>('chat_takes_drops', { on }),
  /** The system Open panel: any kind of file (or photos and videos only), several at once, staged by path. */
  chatPickFiles: (pictures: boolean) => invoke<StagedFiles>('chat_pick_files', { pictures }),
  /** A shown picture or file: open it in its own app (an app or script is shown in Finder instead). */
  chatFileOpen: (f: ShownFile) => invoke<void>('chat_file_open', { threadId: f.threadId, attachmentId: f.attachmentId, name: f.name }),
  /** "Show in Finder". */
  chatFileReveal: (f: ShownFile) => invoke<void>('chat_file_reveal', { threadId: f.threadId, attachmentId: f.attachmentId, name: f.name }),
  /** "Save As…": the system Save panel. Where it was saved, or null when cancelled. */
  chatFileSave: (f: ShownFile) => invoke<string | null>('chat_file_save', { threadId: f.threadId, attachmentId: f.attachmentId, name: f.name }),
  /** "Share…": the system Share menu, at window point (x, y). */
  chatFileShare: (f: ShownFile, x: number, y: number) =>
    invoke<void>('chat_file_share', { threadId: f.threadId, attachmentId: f.attachmentId, name: f.name, x, y }),
  /** Says something to the assistant (minutes long). Never clears the words unless `keepText` is false. */
  /** `more`: further files on the same message (the hub's `files`). Left out, the send is exactly the one-file send. */
  chatSend: (
    message: string,
    attachment: ChatAttachmentOut | null,
    more: ChatAttachmentOut[] = [],
  ) => invoke<ChatSendOutcome>('chat_send', unset({ message, attachment, attachments: more.length ? more : undefined })),
  /** "Not now" or the card's one button. Sends nothing to the hub or a printer. */
  chatProposal: (proposalId: string, accept: boolean) => invoke<ChatProposalOutcome>('chat_proposal', { proposalId, accept }),
  /** Read-only. What a file view opens: the model, the layers, or a sentence saying there is neither. */
  viewerOpen: (source: ViewerSource, printerId: string | null) => invoke<ViewerOpen>('viewer_open', { source, printerId }),
  /** Read-only. The model's checked parts on the chosen printer's plate. */
  viewerModel: (target: ViewerModelTarget, printerId: string | null, remembered: string | null) =>
    invoke<ViewerModel>('viewer_model', { target, printerId, remembered }),
  /** Read-only. Another printer's plate under the same model. */
  viewerStage: (printerId: string, extent: ViewerExtent | null, coloursNeeded: number) =>
    invoke<ViewerStage>('viewer_stage', { printerId, extent, coloursNeeded }),
  /** Read-only. What each part starts as on this printer and the swatches to choose from. */
  viewerColours: (printerId: string | null, fileColours: (string | null)[]) =>
    invoke<ViewerColourPlan>('viewer_colours', { printerId, fileColours }),
  /** Read-only. A slice's layers, legend and bed; no geometry. */
  viewerLayers: (target: ViewerLayerTarget) => invoke<ViewerLayers>('viewer_layers', { target }),
  /** Read-only. One window of layers, as ready-placed segments. */
  viewerLayerWindow: (target: ViewerLayerTarget, from: number, loaded: number, travel: boolean, part = 0) =>
    invoke<ViewerWindow>('viewer_layer_window', { target, from, loaded, travel, part }),
  /** A typed layer number, or null when the print has no such layer. */
  /** Copies / fill the plate / size inside the viewer: the hub writes a new plate file. Never slices, never prints. */
  viewerCopies: (path: string, printerId: string, count: number, fill: boolean, scale: number) =>
    invoke<ViewerCopies>('viewer_copies', { path, printerId, count, fill, scale }),
  /** Read-only. Live layers: which layer of this file the printer is on now. */
  viewerLiveLayer: (printerId: string, file: string, count: number) =>
    invoke<ViewerLiveLayer>('viewer_live_layer', { printerId, file, count }),
  viewerJump: (text: string, count: number) => invoke<number | null>('viewer_jump', { text, count }),
  /** The layer preview's two handles: where they may be, what to say, and where the picture is cut. Nothing goes to the hub. */
  viewerRail: (target: ViewerLayerTarget, low: number, layer: number, single: boolean) =>
    invoke<ViewerRail>('viewer_rail', { target, low, layer, single }),
  // ---- Make (make.rs). Nothing here slices but makeSlice, and nothing here starts a print.
  makeHome: () => invoke<MakeHome>('make_home'),
  /** Read-only. The describe-it form's words and the printers to check against. */
  meshyForm: () => invoke<MeshyForm>('meshy_form'),
  /** Spends the customer's own Meshy credits. Called from one click and nowhere else. */
  meshyStart: (prompt: string, printerId: string | null) => invoke<MeshyJob>('meshy_start', { prompt, printerId }),
  /** Read-only. A job already running on the hub, if any. */
  meshyResume: () => invoke<MeshyJob | null>('meshy_resume'),
  /** Read-only. One ask about a running job; Rust says whether and when to ask again. */
  meshyPoll: (jobId: string, prompt: string, misses: number, asks: number) =>
    invoke<MeshyPoll>('meshy_poll', { jobId, prompt, misses, asks }),
  /** One inspect: reads the file, slices nothing. */
  makeOpen: (path: string, name: string) => invoke<MakeFlow>('make_open', { path, name }),
  /** "Open in Make for X": the colour question (nothing sent) or one apply with slice: false. */
  makePress: (session: number, action: string) => invoke<MakeFlow>('make_press', { session, action }),
  makeColour: (session: number, answer: string) => invoke<MakeFlow>('make_colour', { session, answer }),
  /** The sorter. Nothing is sent. */
  makeHand: (session: number, colour: number, tool: number) => invoke<MakeFlow>('make_hand', { session, colour, tool }),
  makeBack: (session: number) => invoke<MakeFlow>('make_back', { session }),
  makeOption: (session: number, option: string) => invoke<MakeFlow>('make_option', { session, option }),
  makeRetry: (session: number) => invoke<MakeFlow>('make_retry', { session }),
  /** A read. */
  makePoll: (session: number) => invoke<MakeFlow>('make_poll', { session }),
  /** THE one slice: the prepared file, exactly as prepared. */
  makeSlice: (session: number) => invoke<MakeFlow>('make_slice', { session }),
  /** Copies on the prepared plate, or fill it. Never slices. */
  makeCopies: (session: number, count: number | null, fill: boolean) => invoke<MakeFlow>('make_copies', { session, count, fill }),
  /** How many fit on each printer. A read; null on an older hub. */
  makeFits: (path: string) => invoke<Fits | null>('make_fits', { path }),
  /** "Prepare N for the X": N copies laid out for that printer in a new file, opened in the Prepare flow. Slices nothing. */
  makeFitsPrepare: (path: string, name: string, printer: string, count: number, scale?: number) =>
    invoke<MakeFlow>('make_fits_prepare', { path, name, printer, count, scale: scale ?? null }),
  /** How many fit at each size on one printer (make/sizes.rs). A read; ask a few sizes at a time to fill a table as it goes. */
  makeSizeTable: (path: string, printer: string, scales: number[], scale: number) =>
    invoke<SizeTable>('make_size_table', { path, printer, scales, scale }),
  /** About how long and heavy ONE piece is at each size, from a background slice on the hub. Ask again until `state` is not 'running'. */
  makeSizeEstimate: (path: string, printer: string, scale: number, scales: number[]) =>
    invoke<SizeEstimate>('make_size_estimate', { path, printer, scale, scales }),
  /** "Use M copies" under a plate that is too long. Never slices. */
  makeUseCopies: (session: number, count: number) => invoke<MakeFlow>('make_use_copies', { session, count }),
  /** The sliced file into the queue. Starts nothing. */
  makeQueue: (session: number, replaces: string | null = null, queue: string | null = null) => invoke<MakeFlow>('make_queue', { session, replaces, queue }),
  makeClose: (session: number) => invoke<boolean>('make_close', { session }),
  makeArrival: (fileName: string) => invoke<ArrivalWords>('make_arrival', { fileName }),
  /** A file from this computer into the Library (base64), then the Prepare flow on it. */
  makeImport: (fileName: string, data: string) => invoke<Arrived>('make_import', { fileName, data }),
  /** What happened outside the window (tray click, dropped model, printerpilot:// link), given once. Rust decided each. */
  outsideTake: () => invoke<OutsideAction[]>('outside_take'),
  /** "Add this link?": the phone's words, or a rejection sentence for a link it would not take. Sends nothing. */
  linkReview: (url: string) => invoke<LinkReview>('link_review', { url }),
  /** His Add: the link becomes a Library bookmark (`POST /v1/library/models`). Downloads nothing, prints nothing. */
  importLink: (url: string, clientId: string) => invoke<Arrived>('import_link', { url, clientId }),

  // ---- the one model page (`model_page.rs`) -----------------------------------------------------------------------
  /** The page as it was left, on this Mac or the phone. null: nothing kept. A read. */
  modelPageGet: (key: string) => invoke<KeptModelPage | null>('model_page_get', { key }),
  /** Keep the page's choices on the hub. Touches no printer. */
  modelPagePut: (key: string, page: ModelPageState) => invoke<boolean>('model_page_put', { key, page }),
  modelPageForget: (key: string) => invoke<boolean>('model_page_forget', { key }),
  /** What the printer reports is loaded now, its camera, and whether it can print now. A read. */
  modelPageLoaded: (printerId: string) => invoke<LoadedReport>('model_page_loaded', { printerId }),
  /** The file's colours and what each printer can do with it. A read: nothing is sliced. */
  modelPageInspect: (path: string) => invoke<ModelInspected>('model_page_inspect', { path }),
  /** SLICE FOR <PRINTER>: the only door to slicing on the model page. Call it from that button and nowhere else. */
  modelPageSlice: (a: {
    path: string
    name: string
    printerId: string
    printerName: string
    colourMap: Record<string, number> | null
    told: boolean
    edits: SettingEdits
    copies: number
    fill: boolean
    oneColour: boolean
    /** The print / filament profile he chose (hub `process` / `filament` on POST /v1/adapt/apply). null: the hub chooses. */
    process: string | null
    filament: string | null
  }) =>
    invoke<SliceRunView>('model_page_slice', {
      path: a.path,
      name: a.name,
      printerId: a.printerId,
      printerName: a.printerName,
      colourMap: a.colourMap,
      told: a.told,
      edits: a.edits,
      copies: a.copies,
      fill: a.fill,
      oneColour: a.oneColour,
      process: a.process,
      filament: a.filament,
    }),
  /** One step of a slicing run. A read until the hub is ready for the next step the run already asked for. */
  modelPagePoll: (run: number) => invoke<SliceRunView>('model_page_poll', { run }),
  /** Stop following a run. Nothing is sent to a printer. */
  modelPageCancel: (run: number) => invoke<SliceRunView>('model_page_cancel', { run }),
  /** The sliced file onto THIS printer's queue. Starts nothing. */
  modelPageQueue: (slicedJob: string, printerId: string, printerName: string) =>
    invoke<{ entryId: string; note: string }>('model_page_queue', { slicedJob, printerId, printerName }),
  /** A queued job's "Prepare again": which Library model to open the page on. null: it could not be told. A read. */
  modelPageSource: (entryId: string) => invoke<{ path: string; name: string } | null>('model_page_source', { entryId }),
  /** "Send again" on a stalled Owlka job card: the same request, never a second one. The hub's sentence back. */
  chatOwlkaResend: (jobId: string) => invoke<string>('chat_owlka_resend', { jobId }),
  /** He names a tab. Empty hands the name back to the hub. */
  chatRename: (threadId: string, title: string) => invoke<ChatScreen>('chat_rename', { threadId, title }),
  /** WRITES A NEW Library model: the clicked face laid on the bed (`lay_flat`). The original is not changed. From the
   *  "Lay this face flat" click and nowhere else. */
  modelLayFlat: (modelId: string, modelName: string, scenePoint: number[], sceneNormal: number[], holder: number[], turn: number) =>
    invoke<ModelEditDone>('model_lay_flat', { modelId, modelName, scenePoint, sceneNormal, holder, turn }),
  /** "Open in Owlka": opens the reference app on this computer. Rejects in words when it is not here. */
  openOwlka: () => invoke<void>('open_owlka'),
}

// ------------------------------------------------------------------- The one model page (`model_page.rs`)
/** The page's own state, kept on the hub per model (`/v1/model-page`). The phone writes the same shape. */
export interface ModelPageState {
  step: 'model' | 'settings' | 'preview'
  printer_id: string | null
  /** What he confirmed: this printer, these reported colours (by fingerprint), this match. Cleared when either changes. */
  confirmed: { printer_id: string; colours: string; map: Record<string, number>; at: string } | null
  /** File colour (1-based) -> head (0-based), as he set it or accepted it. */
  map: Record<string, number>
  /** He changed the hub's suggestion by hand. */
  told: boolean
  copies: number
  fill: boolean
  one_colour: boolean
  /** The settings he changed, key -> values. */
  settings: SettingEdits
  /** The print (process) profile he chose, by name, when he chose one. Sent as `process` on the prepare. */
  preset: string | null
  /** The filament profile he chose, by name, for every colour. Sent as `filament` on the prepare. */
  filament_preset: string | null
  /** The finished slice (adapt job id) and when, until a setting changes. */
  slice_job: string | null
  sliced_at: string | null
}
export interface KeptModelPage {
  state: ModelPageState
  updatedAt: string | null
}
export interface LoadedHead {
  tool: number
  label: string
  colour: string | null
  colourName: string | null
  material: string | null
  text: string
}
export interface LoadedReport {
  printerId: string
  printerName: string
  shortName: string
  heads: LoadedHead[]
  sentence: string | null
  fingerprint: string
  stateWord: string
  canStartNow: boolean
  whyNotNow: string | null
  cameraId: string | null
  cameraKeepTop?: boolean
  online: boolean
}
export interface FileColour {
  number: number
  colour: string | null
  name: string
}
export interface PrinterFit {
  printerId: string
  name: string
  fits: boolean
  note: string | null
  suggested: Record<string, number>
  basisSentence: string | null
  oneColourOffered: boolean
  machine: string | null
  process: string | null
}
export interface ModelInspected {
  colours: FileColour[]
  /** The project may list several colours; the number of the one the model prints in, when it is only one. */
  onlyColour?: number | null
  /** What that colour is made for ("PETG"), when the file says. */
  material?: string | null
  printers: PrinterFit[]
  fitsText: string
  sizeText: string | null
  designer: string | null
}
export interface SliceCheck {
  tone: 'good' | 'warning' | 'bad'
  text: string
  sub: string | null
}
export interface SlicePreview {
  slicedJob: string
  printerId: string
  printerName: string
  figures: { value: string; label: string }[]
  checks: SliceCheck[]
  bedC: number | null
  plate: string | null
  timeText: string | null
  /** The plate the slicer drew (a picture address). */
  picture: string
  layers: ViewerSource | null
}
export interface SliceRunView {
  run: number
  stage: 'preparing' | 'slicing' | 'done' | 'failed' | 'cancelled'
  line: string | null
  elapsed: string
  failure: string | null
  failedSetting: { key: string; search: string } | null
  preview: SlicePreview | null
}

// ------------------------------------------------------------------- Chat: a request handed to Owlka
export interface OwlkaJobStage {
  key: string
  label: string
  state: 'done' | 'current' | 'failed' | 'todo'
  note: string | null
}
export interface OwlkaJobCard {
  id: string
  title: string
  stages: OwlkaJobStage[]
  line: string | null
  lead: string | null
  tone: 'waiting' | 'failed' | 'stalled' | 'done' | 'working'
  canResend: boolean
  taskId: string | null
}

// ------------------------------------------------------------------- The assistant
// Written in Rust (`assistant.rs`), the same four asks the phone has. Execution is the hub's; `Ask.tsx` draws.

export interface AskCapabilities {
  aiReady: boolean
  /** Only set when the AI is not ready. */
  aiNote: string | null
  designCan: string | null
  designCannot: string[]
}
export interface AskWhy {
  answered: boolean
  answer: string
  /** What the answer rests on, so it can be checked. */
  facts: string[]
  footer: string
}
export interface AskCheck {
  sentence: string
  status: 'pass' | 'fail' | 'unknown'
}
export interface AskMadeDesign {
  design: string
  name: string
  summary: string | null
  ready: boolean
  size: string | null
  checks: AskCheck[]
  intent: string | null
  shapeName: string | null
  changes: string[]
  rationale: string | null
  undoLabel: string | null
}
export interface AskDesign {
  made: boolean
  message: string
  design: AskMadeDesign | null
}
export interface AskOptionsWords {
  title: string
  intro: string
  placeholder: string
  examples: string[]
  askLabel: string
  askingLabel: string
  doorLabel: string
  working: string
  refusedTitle: string
  differentLabel: string
  differentPlaceholder: string
  noneLabel: string
  chooseLabel: string
  choosingLabel: string
  pictureFailed: string
  noStepsNote: string
}
export interface AskOptionCard {
  n: number
  title: string
  /** "60 × 40 × 6 mm", off the built part. */
  size: string | null
  approach: string | null
  summary: string | null
}
export interface AskOptions {
  offered: boolean
  message: string
  optionSet: string | null
  options: AskOptionCard[]
  notes: string[]
  questions: string[]
  question: string | null
  otherwise: string | null
}
export interface AskOptionChosen {
  design: string
  name: string
  message: string
  hasSteps: boolean
  note: string | null
}
export interface AskSearchItem {
  id: string
  site: string
  title: string
  url: string
  summary: string | null
  designer: string | null
  figures: string | null
  reason: string | null
  direction: string | null
  timeNote: string | null
}
export type AskSearch =
  | { kind: 'spread'; description: string; overview: string; question: string; items: AskSearchItem[]; indexNote: string | null }
  | { kind: 'keyword'; notice: string; items: AskSearchItem[] }
  | { kind: 'nothing'; reason: string; note: string }
export type AskSimilar =
  | { kind: 'close'; overview: string; items: AskSearchItem[] }
  | { kind: 'problem'; reason: string }

// ------------------------------------------------------------------------------------- Make (make.rs)

export interface MakeDoorOption {
  id: string
  title: string
  blurb: string
  /** Set when this computer does not have it yet. Drawn as a card that says so, never as a button. */
  comingNext: string | null
}
export interface MakeDoor {
  id: string
  title: string
  blurb: string
  options: MakeDoorOption[]
}
export interface MakeHome {
  title: string
  doors: MakeDoor[]
}
// ------------------------------------------------------------------------------------- Use your Meshy account (meshy.rs)
// THE DESKTOP NEVER ASKS FOR A KEY. The Meshy door exists only when the hub already holds one.

export interface MeshyForm {
  title: string
  intro: string
  placeholder: string
  examples: string[]
  maxChars: number
  submitLabel: string
  startingText: string
  checkAgainstLabel: string
  showPrinterPicker: boolean
  printers: { id: string; name: string }[]
  defaultPrinter: string | null
}
export interface MeshyLine {
  check: string
  label: string
  tone: 'good' | 'warning' | 'bad' | 'neutral'
  sentence: string
}
export interface MeshyVerdict {
  headline: string
  tone: 'good' | 'warning' | 'bad' | 'neutral'
  summary: string
  measured: string | null
  bedNote: string | null
  checks: MeshyLine[]
}
export interface MeshyDone {
  title: string
  body: string
  libraryId: string | null
  /** The Library file, for its picture and the 3D viewer. */
  picturePath: string | null
  modelName: string
  openLabel: string
  verdict: MeshyVerdict | null
  credits: string | null
}
export interface MeshyFailed {
  title: string
  reason: string
  fix: string
  meshySaid: string
  againLabel: string
}
export interface MeshyJob {
  id: string
  phase: 'running' | 'done' | 'failed'
  prompt: string
  title: string
  message: string
  progress: number | null
  elapsedS: number
  keepGoingNote: string
  done: MeshyDone | null
  failed: MeshyFailed | null
}
export interface MeshyPoll {
  job: MeshyJob | null
  trouble: string | null
  misses: number
  asks: number
  lost: { title: string; message: string } | null
  /** Ask again after this long; null = stop asking. */
  againInMs: number | null
}

export interface MakeAction {
  id: string
  label: string
}
export interface MakeRow {
  printerId: string
  name: string
  note: string | null
  noteIsTheAnswer: boolean
  actions: MakeAction[]
}
export interface MakeTarget {
  slot: number
  label: string
  /** null: the printer cannot say. Drawn hollow with a "?", never as white. */
  colour: string | null
}
export interface MakeColourRow {
  slot: number
  label: string
  colour: string | null
  target: MakeTarget | null
  reason: string | null
}
export interface MakeColour {
  mode: 'shortfall' | 'suggestion' | 'hand'
  printerName: string
  title: string
  sentence: string | null
  stateNote: string | null
  paintedNote: string | null
  basis: string | null
  suggestionLabel: string | null
  rows: MakeColourRow[]
  targets: MakeTarget[]
  canMerge: boolean
  mergeCaption: string | null
  canSort: boolean
  sortLabel: string
  oneColour: boolean | null
  handNote: string | null
}
export interface MakeWorking {
  title: string
  elapsed: string
  message: string | null
  steps: { title: string; detail: string | null; done: boolean }[]
  note: string
}
export interface MakePlan {
  title: string
  prepared: boolean
  notSlicedYet: string | null
  picture: { path: string | null; address: string | null; caption: string }
  metrics: { value: string; label: string }[]
  changeCount: string | null
  bigChanges: string[]
  warnings: string[]
  /** Colour dots for some warnings: the hexes behind the colour NAMES in `text`. Absent on an older build. */
  warningColours?: { text: string; colours: string[] }[]
  sections: { title: string; rows: { title: string; why: string | null }[] }[]
  slicing: MakeWorking | null
  sliceProblem: string | null
  canSlice: boolean
  copies: {
    placed: number
    label: string
    note: string | null
    problem: string | null
    offer: number | null
    max: number
    plateNote: string | null
  } | null
  /** After a slice: over a day or one reel, and the most copies that would not be. */
  longPlate: { sentence: string; offer: number | null; offerLabel: string | null } | null
  queue: { label: string; done: boolean; note: string | null; problem: string | null } | null
  /** "View in 3D": the model the hub prepared. */
  viewModel: ViewerSource | null
  /** "See the layers": the sliced G-code, once there is one. */
  viewLayers: ViewerSource | null
  printerId: string | null
}
// ---- How many fit on each printer (make/fits.rs). The hub's `headline` is shown as written.
export type FitsPoint = [number, number]
export interface FitsPrinter {
  printerId: string
  name: string
  fits: number
  reason: string | null
  bed: { polygon: FitsPoint[]; width: number; depth: number; keptClear: { what: string; polygon: FitsPoint[] }[] } | null
  /** Numbered 1..N in the hub's layout order. */
  copies: { number: number; polygon: FitsPoint[] }[]
  keptClear: string[]
  estimateLine: string | null
  long: { why: string; suggest: number | null } | null
  canPrepare: boolean
}
export interface Fits {
  headline: string
  printers: FitsPrinter[]
  objectsPerCopy: number | null
  estimateNote: string | null
  /** The hub refused this file: its words, and no panel. */
  problem: string | null
}

// ---- Size vs. how many fit (make/sizes.rs). Joined into rows and put into words by sizeTableLogic.ts.
export interface SizeCount {
  scale: number
  fits: number
  largestMm: number | null
}
export interface SizeTable {
  rows: SizeCount[]
  /** The hub's one-line headline for the sizes it was asked about. */
  insight: string | null
  /** The hub's own sentence when it could not count. */
  problem: string | null
  /** An older hub with no such route: show nothing. */
  hidden: boolean
}
export interface SizeEstimateRow {
  scale: number
  /** Per piece. null = nothing to go on: a blank, never a guess. */
  grams: number | null
  seconds: number | null
  /** 'history' | 'calibrated' | 'slicer' | 'rough' */
  basis: string | null
  calibrated: boolean
}
export interface SizeEstimate {
  /** 'running' (ask again), 'done' or 'failed' (then `message` says why). */
  state: string
  message: string | null
  rows: SizeEstimateRow[]
  accuracy: string | null
}

export interface MakeFlow {
  session: number
  name: string
  path: string
  phase: 'loading' | 'offer' | 'unavailable' | 'working' | 'plan' | 'refused' | 'failed'
  loading: string | null
  sentence: string | null
  noOrigin: string | null
  rows: MakeRow[]
  colour: MakeColour | null
  working: MakeWorking | null
  plan: MakePlan | null
  refusal: { title: string; sentence: string; options: { option: string; label: string }[] } | null
  failure: string | null
  unavailable: string | null
  canGoBack: boolean
  tools: { canSliceYourself: boolean; sliceLabel: string; sliceNote: string; modelsLabel: string; modelsNote: string }
}
export interface ArrivalWords {
  name: string
  subtitle: string
  known: string[]
  unknown: string[]
  addLabel: string
  notNowLabel: string
  refused: string | null
}
export interface Arrived {
  addedLine: string
  name: string
  path: string | null
  flow: MakeFlow | null
}

/**
 * Turn whatever `invoke` rejected with into one readable sentence.
 *
 * Rust's command errors arrive as plain strings, and those strings are already the hub's own
 * words (`reason` + `fix`). Anything else is stringified rather than dropped: an error box with
 * nothing in it is worse than one with an ugly message.
 */
/** The sentence shown when the hub or the app fails in a way that has no words of its own. */
export const HUB_SNAG_WORDS = 'The hub could not do that just now. Try again in a moment.'
export const UNREADABLE_WORDS = 'The hub sent an answer this app could not read. Try again in a moment.'
export const APP_SNAG_WORDS = 'Something went wrong in the app. Try again.'

/** * PLAIN WORDS (review, section 2 problem 9): no HTTP number, exception name or decoder text reaches the screen.
 * Rust already writes plain sentences; this is the net under it for anything that still arrives raw. A sentence with none of
 * those shapes is returned untouched, so the hub's own words are never rewritten.
 */
export function plainWords(text: string): string {
  const t = text.trim()
  if (/\b(error decoding|expected value at|missing field|invalid type|unexpected end of|keyNotFound|CodingKeys|JSON)\b/i.test(t)) return UNREADABLE_WORDS
  if (/^(Type|Syntax|Reference|Range)?Error\b[:\s]/.test(t) || /\bis not a function\b|\bundefined is not\b|\bnull is not\b|^Failed to fetch\b|^NetworkError\b/.test(t)) return APP_SNAG_WORDS
  if (/\bHTTP\s*\d{3}\b|\(error \d{3}\)|\berror \d{3}\b|\bstatus (code )?\d{3}\b|\breturned an error \(\d{3}\)/i.test(t)) return HUB_SNAG_WORDS
  return text
}

export function message(e: unknown): string {
  if (typeof e === 'string') return plainWords(e)
  if (e instanceof Error) return plainWords(e.message)
  if (e && typeof e === 'object' && 'message' in e) return plainWords(String((e as { message: unknown }).message))
  return plainWords(String(e))
}

/** An approval card's headline. The hub's own, unless it is empty or an engineer's label ("Confirm: gcode"). */
export function cardTitle(c: { title: string }): string {
  const t = (c.title ?? '').trim()
  return t === '' || /^confirm\s*:/i.test(t) ? 'Please check this first' : t
}

// ------------------------------------------------------------------- The 3D viewer and the layer preview
// Written in Rust (`viewer.rs`): every request, every check and every sentence. `Viewer.tsx` draws with WebGL.

export type ViewerSource =
  /** `plate`: this file is the model behind a print on a printer; the viewer may ask the hub where each copy sits. */
  | { kind: 'path'; path: string; name: string; plate?: { printerId: string; file: string; startedAt?: string | null } }
  | { kind: 'adaptJob'; job: string; name: string }
  | { kind: 'sliceJob'; job: string; name: string }
  | { kind: 'queueEntry'; entry: string }
export interface ViewerModelTarget {
  path: string | null
  adaptJob: string | null
  name: string
}
/** `viewer/copies.rs`: what the viewer's copies control was told. */
export interface ViewerCopies {
  path: string | null
  placed: number
  label: string
  note: string | null
  problem: string | null
  offer: number | null
  unavailable: boolean
}
/** `viewer/live.rs`: the layer printing now (null when the printer is not printing this file), and what it can claim. */
export interface ViewerLiveLayer {
  layer: number | null
  sentence: string | null
  note: string | null
}
export interface ViewerLayerTarget {
  path: string | null
  job: string | null
  name: string
}
export interface ViewerTools {
  slicerLabel: string
  cadLabel: string
  slicePath: string | null
  sliceName: string
  slicerNote: string | null
  cadModelId: string | null
  cadLookLabel: string
  cadNewLabel: string
  cadNote: string | null
}
export interface ViewerOpen {
  heading: string
  model: ViewerModelTarget | null
  layers: ViewerLayerTarget | null
  first: 'model' | 'layers'
  printerId: string | null
  tools: ViewerTools
  nothing: string | null
  noWebgl: string
  note: string
}
export interface ViewerPlate {
  width: number
  depth: number
  source: string
  sentence: string
  tooBig: boolean
}
export interface ViewerCamera {
  position: [number, number, number]
  target: [number, number, number]
  fov: number
  minDistance: number
  maxDistance: number
  minPolar: number
  maxPolar: number
  near: number
  far: number
  sceneRadius: number
}
export interface ViewerExtent {
  width: number
  depth: number
  height: number
  minX: number
  minY: number
  minZ: number
}
export interface ViewerStage {
  printerId: string | null
  plate: ViewerPlate | null
  bedNote: string | null
  fitSentence: string | null
  colourSentence: string | null
  placement: { holder: [number, number, number]; turn: number }
  camera: ViewerCamera
}
export interface ViewerSwatch {
  hex: string
  name: string
}
/** `viewer.rs` `colours::ColourPlan`: Handy's "Customize colours" for one printer. */
export interface ViewerColourPlan {
  printerId: string | null
  printerName: string | null
  /** One per part: what is drawn before any choice (`colours::make_default`); null = the plain material. */
  defaults: (string | null)[]
  loaded: ViewerSwatch[]
  library: ViewerSwatch[]
  palette: ViewerSwatch[]
}
export interface ViewerPart {
  hex: string
  /** The part's own colour in the file; null when it has none. `hex` is what is drawn before any choice. */
  fileColour: string | null
  label: string
  vertexCount: number
  triangleCount: number
  /** base64 of little-endian f32 x, y, z (mm, Z up), checked by Rust. */
  vertices: string
  /** base64 of little-endian u32 triples, checked by Rust to be in range. */
  indices: string
}
export interface ViewerModel {
  heading: string
  parts: ViewerPart[]
  leftOut: string | null
  extent: ViewerExtent | null
  sizeText: string | null
  simplified: string | null
  coloursNeeded: number
  printers: { id: string; name: string; note: string | null }[]
  colours: ViewerColourPlan
  stage: ViewerStage
  problem: string | null
}
export interface ViewerLegendRow {
  key: number
  title: string
  hex: string
  lengthText: string
  shareText: string
  known: boolean
}
export interface ViewerLayers {
  heading: string
  layerCount: number
  layers: { top: string; bottom: string; sentence: string }[]
  lineType: ViewerLegendRow[]
  filament: ViewerLegendRow[]
  /** What the picture can be coloured by, with each legend's words. An older hub is offered Line type (and Filament). */
  schemes: ViewerScheme[]
  /** Floats per packed segment in this print's windows (9, plus one per number scheme). */
  stride: number
  /** Set while the hub reads a big file in the background: nothing else is filled in; ask again after `retryMs`. */
  reading: ViewerReading | null
  hasNumbers: boolean
  travel: ViewerLegendRow
  wipe: ViewerLegendRow
  hasTravel: boolean
  plate: ViewerPlate | null
  bedNote: string | null
  camera: ViewerCamera
  notes: string[]
  emptyLayer: string
}
export interface ViewerReading {
  /** "Reading the file: 43%". */
  text: string
  /** 0 to 1; null draws a bar that just moves. */
  progress: number | null
  reason: string | null
  retryMs: number
}
export interface ViewerGradient {
  stops: string[]
  low: string
  high: string
  barLabel: string
  /** The row for runs the file gives no number for; shown only when some are drawn. */
  noValue: ViewerLegendRow
}
export interface ViewerScheme {
  /** lineType, filament, speed, fan, temperature, flow, layerHeight, lineWidth or layerTime. */
  id: string
  title: string
  /** Which float of a packed segment holds this scheme's key. */
  field: number
  scalar: boolean
  heading: string
  footer: string
  rows: ViewerLegendRow[]
  /** Number schemes list only the steps that have something drawn. */
  onlyDrawn: boolean
  gradient: ViewerGradient | null
}
export interface ViewerRail {
  low: number
  layer: number
  single: boolean
  sentence: string
  band: string | null
  time: string | null
  /** The Z the picture is cut BELOW, or null for no cut from below. */
  clipLow: number | null
  onlyLabel: string
  lowLabel: string
  highLabel: string
}
export interface ViewerWindow {
  /** Floats per segment. */
  stride: number
  /** Set while the hub is still reading the file: no layers in this reply, ask for the same window again after `retryMs`. */
  reading: ViewerReading | null
  /** base64 of little-endian f32, `stride` per segment: x0, z0, x1, z1, y, width, thickness, line-type key, filament key, then a band key per number scheme. */
  segments: string
  segmentCount: number
  /** [layer number, index of its first segment]. */
  layerStarts: [number, number][]
  next: number | null
  /** When `next` is a layer still arriving in parts (a very dense one): which part to ask for. Null when `next` is a new layer. */
  nextPart: number | null
  loaded: number
  loadingText: string
  stillLoading: string
  notes: string[]
  problem: string | null
}

// ------------------------------------------------------------------- Macros and settings (`printer_source.rs`)

export interface SourceSecrets {
  show: boolean
  showLabel: string
  showNote: string
  shareOffered: boolean
  share: boolean
  shareLabel: string
  shareNote: string
}
export interface MacroRow {
  name: string
  subtitle: string | null
  description: string | null
  renamedNote: string | null
  gcode: string
  variablesHeading: string
  variables: string[]
}
export interface VendorCard {
  heading: string
  intro: string
  repos: { id: string; name: string; line: string }[]
  repoId: string
  placeholder: string
  button: string
  downloaded: { repo: string; path: string; line: string }[]
}
export interface SourceScreen {
  title: string
  none: { title: string; message: string } | null
  macros: { heading: string; rows: MacroRow[]; note: string | null } | null
  files: { heading: string; paths: string[] } | null
  vendor: VendorCard | null
  secrets: SourceSecrets
  /** The "Ask why it did something" card; null when there are no macros to ask about. */
  ask: { title: string; suggestions: string[] } | null
}
export interface ConfigFileView {
  path: string
  note: string | null
  text: string | null
  problem: string | null
}
export interface SourceFileView {
  path: string
  cite: string
  licence: string
  url: string
  text: string
  fetchedLine: string
}
export interface FetchedView {
  file: SourceFileView
  vendor: VendorCard | null
}

/** `outside.rs` `Action`: what a tray click, a dropped model or a `printerpilot://` link asks the window to do. */
export type OutsideAction =
  | { kind: 'openPrinter'; id: string }
  | { kind: 'openLibrary'; id: string }
  | { kind: 'dropped'; arrived: Arrived }
  | { kind: 'notice'; text: string; bad: boolean }
  /** A model page's link (a `printerpilot://import` link): ask "Add to Library?" (`LinkImport.tsx`). */
  | { kind: 'importLink'; url: string }
  | { kind: 'chatFiles'; staged: StagedFiles }

/** `outside::link_review`: the phone's words for a link before it is saved. */
export interface LinkReview {
  url: string
  site: string
  known: string[]
  unknown: string[]
  addButton: string
  notNowButton: string
}

// ------------------------------------------------------------------- OrcaSlicer's version, the 2.5 preview, colour mixing
// Written in Rust (`slicer_orca.rs`, `slice_mix.rs`). Every sentence is the hub's or decided there; this side draws.

export interface OrcaVersionNote {
  /** Slice is off while this is true (the hub would refuse the slice). */
  blocks: boolean
  title: string
  message: string
  fix: string | null
}
/** Whether "Mix a colour" is offered: the hub's `can_mix` (never the retired 2.5 preview). */
export interface OrcaMixing {
  available: boolean
  /** While not available: the hub's plain-English reason, shown instead of hiding the row. */
  reason: string | null
  fix: string | null
  /** The hub's `mix_engine` for the chosen printer: 'bambu_studio' on the H3C (not held up by the OrcaSlicer version). */
  engine?: string | null
}
export interface OrcaStatus {
  version: OrcaVersionNote | null
  /** Present only while the hub says the 2.5 preview is on. */
  preview: { title: string; hint: string; version: string | null; problem: OrcaVersionNote | null } | null
  /** Null when the hub does not say (too old, or no answer): nothing about mixing is shown. */
  mixing: OrcaMixing | null
  /** The "Compare settings" row (hub `can_compare`). Null from an older hub: no row. */
  compare: CompareOffer | null
}
/** "Compare with OrcaSlicer 2.4.2": slice on the other installed OrcaSlicer and list what came out different. */
export interface CompareOffer {
  title: string
  hint: string
  enabled: boolean
  /** While not enabled: the hub's plain-English reason. */
  reason: string | null
  fix: string | null
  /** Said before the click, e.g. that the other OrcaSlicer borrows this printer's presets. */
  note: string | null
}
export type PreviewFilter = 'all' | 'new' | 'changed' | 'removed'
export interface PreviewSettingRow {
  key: string
  label: string
  kind: 'new' | 'changed' | 'removed' | 'same'
  badge: string | null
  category: string | null
}
export interface PreviewList {
  title: string
  message: string
  note: string | null
  counts: string
  version: OrcaVersionNote | null
  rows: PreviewSettingRow[]
  shown: string | null
  empty: string | null
}
export interface CompareRow {
  id: string
  label: string
  normal: string
  preview: string
  change: string | null
  same: boolean
}
export interface CompareView {
  state: 'running' | 'done' | 'failed' | string
  title: string
  message: string | null
  normalTitle: string
  previewTitle: string
  rows: CompareRow[]
  sentences: string[]
  settings: { label: string; normal: string; preview: string }[]
  settingsCount: string | null
  note: string | null
}
export interface CompareStarted {
  compareId: string
  view: CompareView
}
export interface MixFilament {
  number: number
  colour: string | null
  /** "#1E88E5", or "no colour reported". */
  colourText: string
  label: string
  material: string | null
  chosen: boolean
  disabled: string | null
}
export interface MixShare {
  index: number
  number: number
  colour: string | null
  label: string
  /** "Head 2", or the tray's name ("AMS 1, slot 3") on a printer that slices per tray. */
  place?: string
  value: number
  valueText: string
  adjustable: boolean
}
export interface MixView {
  /** The mix's colour now, worked out in Rust on every change (no hub call), so the swatch follows the slider at once. */
  predictedLocal: string | null
  predictedGradient: { bottom: string; top: string } | null
  /** Why no colour is predicted (a filament's colour is unknown). Never a made-up grey. */
  predictedMissing: string | null
  title: string
  badge: string
  intro: string
  unavailable: string | null
  on: boolean
  filaments: MixFilament[]
  shares: MixShare[]
  canGradient: boolean
  gradient: { from: number; to: number; fromText: string; toText: string } | null
  fineLayers: boolean
  fineNote: string
  wholeModel: boolean
  /** A loose model on a printer that slices per tray (the H3C): one whole-model mix only, "Chosen objects" not offered. */
  wholeModelOnly?: boolean
  objects: { id: unknown; name: string; chosen: boolean }[]
  objectsProblem: string | null
  /** Why this mix cannot go with a slice yet; Slice is off while it is set. */
  problem: string | null
  note: string | null
  summary: string | null
}
export type MixChange =
  | { op: 'on' }
  | { op: 'off' }
  | { op: 'filament'; number: number }
  | { op: 'share'; index: number; value: number }
  | { op: 'gradient'; on: boolean }
  | { op: 'gradientEnd'; end: 'from' | 'to'; value: number }
  | { op: 'fineLayers'; on: boolean }
  | { op: 'wholeModel' }
  | { op: 'chosenObjects' }
  | { op: 'object'; id: unknown; on: boolean }
  | { op: 'use'; components: number[]; ratio: number[] }
export interface MixCheck {
  predicted: string | null
  predictedNote: string | null
  assumption: string | null
  estimate: string | null
  estimateNotes: string[]
  problem: string | null
}
export interface MixSuggestion {
  components: number[]
  ratio: number[]
  predicted: string | null
  swatches: (string | null)[]
  recipe: string
  closeness: string | null
  sentence: string | null
}
export interface MixMatch {
  target: string
  suggestions: MixSuggestion[]
  assumption: string | null
  empty: string | null
  /** Where the suggestions come from, in the hub's words (on the H3C: Bambu's own measured colour recipes). */
  basis?: string | null
  note?: string | null
  /** The suggestions are Bambu's measured recipes (`source: "bambu_recipes"`). */
  measured?: boolean
}
export interface MixReport {
  title: string
  swatches: { colour: string; label: string }[]
  lines: string[]
}

// ------------------------------------------------------------------- Spoolman spools (`spool_preset.rs`)
export interface SpoolRow {
  id: number
  title: string
  subtitle: string
  colour: string | null
  button: string | null
  whyNot: string | null
  presetName: string | null
}
export interface SpoolList {
  heading: string
  note: string | null
  spools: SpoolRow[]
}
export interface SpoolPresetMade {
  title: string
  name: string
  basedOn: string | null
  set: string[]
  notes: string[]
  whereText: string
}

// ------------------------------------------------------------------- A logo's colours (`cad/flow.rs`)
export interface LogoColourRow {
  colour: string
  title: string
  head: string
  reel: string | null
  reelColour: string | null
  words: string | null
  far: boolean
  area: string | null
}
export interface LogoColours {
  title: string
  rows: LogoColourRow[]
  now: LogoColourRow[]
  nowTitle: string | null
  nowNote: string | null
  useNow: { step: string; field: string; text: string; label: string } | null
  notes: string[]
  changeHint: string
}

// ------------------------------------------------------------------- Find a filament profile (`profile_finder.rs`)
export interface ProfileHit {
  name: string
  subtitle: string
  profile: string
  vendor: string | null
  nozzle: string | null
  bed: string[]
  materialFacts: string | null
  fit: string | null
  fits: boolean | null
  canImport: boolean
  notes: string[]
  also: string | null
}
export interface ProfileFinderView {
  title: string
  found: string
  note: string | null
  results: ProfileHit[]
  empty: string | null
}
export interface ProfileImported {
  title: string
  name: string
  basedOn: string | null
  copied: string[]
  adapted: string[]
  kept: string[]
  notes: string[]
  whereText: string
}

/** One file on a message: read by the webview (`dataB64`, small) or by Rust from its `path` (any size up to 4 GB). */
export type ChatAttachmentOut = { name: string; dataB64: string } | { name: string; path: string }
