// The slice screen: pick a printer and its profiles, slice, see what came out, list it in the queue.
//
// It mirrors the phone's slice flow: the printer and profiles, the Plate section (`SlicePlate.tsx`), "All settings"
// (`SlicerSettings.tsx`), the customer's saved presets, "Ask for a change" (`SliceAsk.tsx`) and, after a slice, the plan card
// that says what the changes did (`SlicePlan.tsx`). The layer preview is `Viewer.tsx`, opened from a finished slice. With no
// changes the request is the plain slice; with changes it carries them as `overrides`; with the plate touched, a `plate`.
//
// "Ask for a change" is its own click, on its own button, and the hub's assistant STARTS ONE SLICE with what it applied (the
// box says so). Every other path to a slice is the Slice button.
//
// It has NO Start, Pause or Cancel: starting a print is the user's alone, on every surface. The one thing it does after a
// slice is "Add to queue", which lists the file and starts nothing.
//
// A slice is CPU-heavy on the Mac the hub runs on, so it begins in ONE place: the click on the Slice button.
// Nothing here slices on load, on a timer, on a retry or on a change of choice.
//
// This file renders and nothing else. Every sentence, the defaults, the numbers and which profile is
// "made for a different nozzle" are decided in Rust (`slicing.rs`). A refusal is the hub's own sentence.

import { useCallback, useEffect, useRef, useState } from 'react'
import {
  api,
  message,
  type AskDone,
  type AskState,
  type AskWords,
  type FileRow,
  type PlanView,
  type PlateView,
  type SavedPresets,
  type SettingEdits,
  type SliceJob,
  type PaintRow,
  type SliceObjectsRow,
  type SlicePicks,
  type SliceQueued,
  type SliceSetup,
  type SliceStarted,
  type MixView,
  type OrcaStatus,
} from './api'
import Calibration, { CalibrationEntry } from './Calibration'
import { AskBox, AskedCard, AskRow, RefusalText } from './SliceAsk'
import SlicePlan from './SlicePlan'
import SliceObjects from './SliceObjects'
import SlicePaint from './SlicePaint'
import SlicePlate from './SlicePlate'
import SlicerSettings from './SlicerSettings'
import SliceMix, { MixReportCard, MixRow, MixUnavailableRow, useMixCheck } from './SliceMix'
import OrcaPreview, { CompareSection, OrcaVersionBanner, PreviewEntry } from './SliceOrca'
import ProfileFinder from './ProfileFinder'
import type { MixCheck, TraysView } from './api'
import { TrayOptionButton } from './TrayPicker'
import { sliceDefaults, sliceTrays } from './trayPick'
import { ViewerSheet, type GoTo } from './Viewer'

/** How often a running slice is asked about. */
const POLL_MS = 1000

/** The assistant's part of the screen: what the box needs and what its card shows. */
interface AskProps {
  words: AskWords | null
  open: boolean
  working: boolean
  problem: string | null
  asked: AskState | null
  note: string | null
  onToggle: () => void
  onAsk: (text: string) => void
  onUndo: () => void
  onApply: (key: string) => void
  onLeave: (key: string) => void
}

function Setup({
  setup,
  problem,
  busy,
  onPrinter,
  onPick,
  onSlice,
  changedCount,
  onSettings,
  saved,
  activePresetId,
  onUseSaved,
  savedNote,
  plate,
  onPlateSet,
  onPlateReset,
  objects,
  painted,
  onObjects,
  ask,
  onCalibrate,
  orca,
  modelPath,
  mix,
  mixCheck,
  onOpenMix,
  onOpenPreview,
  canFindProfile,
  onFindProfile,
  trays,
}: {
  /** The "Trays" section on a printer that slices per tray (the H3C, `setup.trayMapped`); null everywhere else. */
  trays?: SliceTraysProps | null
  /** Which OrcaSlicer is installed, and the 2.5 preview (`slicer_orca.rs`). A mismatch turns Slice off with the hub's words. */
  orca: OrcaStatus | null
  /** The file being sliced: "Compare settings" slices it on a second OrcaSlicer. */
  modelPath: string
  /** The colour-mixing card, offered while the hub reports `can_mix` (`orca.mixing`, `slicer_orca.rs`; `slice_mix.rs`). */
  mix: MixView | null
  mixCheck: MixCheck | null
  onOpenMix: () => void
  onOpenPreview: () => void
  /** "Find a filament profile", present only when the hub has the finder. */
  canFindProfile: boolean
  onFindProfile: () => void
  /** The Objects row (one object's own settings and height ranges), as Rust words it. Opening it reads; nothing is sliced. */
  objects: SliceObjectsRow | null
  /** The "Painted" pill beside it (`slice_paint.rs`). */
  painted: PaintRow | null
  onObjects: () => void
  /** Opens Orca's calibration prints for the chosen printer (`Calibration.tsx`). Sends nothing. */
  onCalibrate: () => void
  plate: PlateView | null
  onPlateSet: (field: string, value: number) => void
  onPlateReset: () => void
  /** Everything the Ask row and the assistant's card need, held by the screen. */
  ask: AskProps
  changedCount: number
  onSettings: () => void
  saved: SavedPresets | null
  activePresetId: string | null
  onUseSaved: (id: string) => void
  savedNote: string | null
  setup: SliceSetup
  problem: string | null
  busy: boolean
  onPrinter: (id: string) => void
  onPick: (id: 'machine' | 'process' | 'filament', name: string) => void
  onSlice: () => void
}) {
  // Slice is off, with the reason beside it, while the installed OrcaSlicer is not the one the settings are for (the hub would
  // refuse), or while the mix cannot be sent as chosen.
  const heldBack = orca?.version?.blocks
    ? 'Slicing is off until OrcaSlicer matches: see the note above.'
    : mix?.on && mix.problem
      ? mix.problem
      : trays
        ? trayHeldBack(trays)
        : null
  const chosenOf = (k: string) => setup.presets.find((l) => l.id === k)?.chosen ?? null
  const [cm, cp, cf] = [chosenOf('machine'), chosenOf('process'), chosenOf('filament')]
  const compareTarget = setup.printerId && cm && cp && cf ? { printerId: setup.printerId, machine: cm, process: cp, filament: cf } : null
  return (
    <div className="slice-setup" data-testid="slice-setup">
      <div className="pp-caption muted">{setup.subtitle}</div>

      <h3 className="group-heading">Printer</h3>
      <div className="stack">
        {setup.printers.map((p) => (
          <button
            key={p.id}
            className="choice"
            aria-pressed={setup.printerId === p.id}
            data-testid={`slice-printer-${p.id}`}
            onClick={() => onPrinter(p.id)}
          >
            <span>
              <span className="pp-body-medium">{p.name}</span>
              {p.kind && (
                <>
                  <br />
                  <span className="pp-caption muted">{p.kind}</span>
                </>
              )}
            </span>
            {setup.printerId === p.id && <span aria-hidden="true">✓</span>}
          </button>
        ))}
      </div>

      {setup.presetsProblem && (
        <div className="notice bad pp-body selectable" role="alert" data-testid="slice-presets-problem">
          {setup.presetsProblem}
        </div>
      )}
      {setup.noProfiles && (
        <div className="card detail-card pp-body selectable" data-testid="slice-no-profiles">
          {setup.noProfiles}
        </div>
      )}

      {setup.presets.length > 0 && (
        <>
          <h3 className="group-heading">Presets</h3>
          <div className="stack">
            {setup.presets.map((l) => {
              const chosen = l.options.find((o) => o.name === l.chosen)
              return (
                <label key={l.id} className="card slice-preset">
                  <span className="pp-caption muted">{l.title}</span>
                  <select
                    value={l.chosen ?? ''}
                    aria-label={l.title}
                    data-testid={`slice-preset-${l.id}`}
                    onChange={(e) => onPick(l.id, e.target.value)}
                  >
                    {l.chosen === null && <option value="">Choose…</option>}
                    {l.options.map((o) => (
                      <option key={o.name} value={o.name}>
                        {o.name}
                      </option>
                    ))}
                  </select>
                  <span className="pp-caption muted">{l.countText}</span>
                  {chosen?.caution && <span className="pp-caption tone-warning">{chosen.caution}</span>}
                  {chosen?.unverified && <span className="pp-caption tone-warning">{chosen.unverified}</span>}
                </label>
              )
            })}
          </div>
        </>
      )}

      {setup.presets.length > 0 && trays && <SliceTrays {...trays} busy={busy} />}

      {setup.presets.length > 0 && plate && <SlicePlate view={plate} onSet={onPlateSet} onReset={onPlateReset} />}

      {setup.presets.length > 0 && (
        <>
          <h3 className="group-heading">Settings</h3>
          {saved && saved.presets.length > 0 && (
            <label className="card slice-preset">
              <span className="pp-caption muted">My saved presets</span>
              <select
                value={activePresetId ?? ''}
                aria-label="My saved presets"
                data-testid="slice-saved"
                onChange={(e) => e.target.value && onUseSaved(e.target.value)}
              >
                <option value="">Choose one…</option>
                {saved.presets.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name} · {p.summary}
                  </option>
                ))}
              </select>
            </label>
          )}
          {saved?.problem && <div className="pp-caption muted selectable" data-testid="slice-saved-problem">{saved.problem}</div>}
          {saved && !saved.problem && saved.presets.length === 0 && saved.noneText && (
            <div className="pp-caption muted selectable" data-testid="slice-saved-none">{saved.noneText}</div>
          )}
          {savedNote && <div className="pp-caption muted selectable" data-testid="slice-saved-note">{savedNote}</div>}
          {canFindProfile && (
            <button className="secondary" onClick={onFindProfile} data-testid="slice-find-profile">
              Find a filament profile
            </button>
          )}
          {orca?.mixing?.available && mix && <MixRow view={mix} check={mixCheck} onOpen={onOpenMix} />}
          {orca?.mixing && !orca.mixing.available && <MixUnavailableRow mixing={orca.mixing} />}
          {orca?.compare && (
            <CompareSection
              offer={orca.compare}
              modelPath={modelPath}
              plate={plate?.input ?? null}
              target={compareTarget}
              mixChosen={!!mix?.on}
            />
          )}
          {orca?.preview && <PreviewEntry preview={orca.preview} onOpen={onOpenPreview} />}
          {objects && (
            <button className="secondary slice-objects-row" onClick={onObjects} data-testid="slice-objects-row">
              <span>
                <span className="pp-body-medium">{objects.title}</span>
                <br />
                <span className="pp-caption muted" data-testid="slice-objects-subtitle">
                  {objects.subtitle}
                </span>
              </span>
              {objects.pill && (
                <span className="pill" data-testid="slice-objects-pill">
                  {objects.pill}
                </span>
              )}
              {painted?.pill && (
                <span className="pill" data-testid="slice-paint-pill">
                  {painted.pill}
                </span>
              )}
            </button>
          )}
          <button className="secondary" onClick={onSettings} data-testid="slice-all-settings">
            All settings{changedCount > 0 ? ` (${changedCount} changed)` : ''}
          </button>
          {ask.words && (
            <AskRow
              words={ask.words}
              disabled={setup.cannotSlice !== null || ask.working}
              open={ask.open}
              onToggle={ask.onToggle}
            />
          )}
          {ask.words && ask.open && <AskBox words={ask.words} working={ask.working} problem={ask.problem} onAsk={ask.onAsk} />}
          <AskedCard
            asked={ask.asked}
            note={ask.note}
            problem={ask.open ? null : ask.problem}
            busy={ask.working}
            onUndo={ask.onUndo}
            onApply={ask.onApply}
            onLeave={ask.onLeave}
          />
        </>
      )}

      {setup.printerId && <CalibrationEntry onOpen={onCalibrate} />}

      {problem && (
        <div className="notice bad pp-body selectable" role="alert" data-testid="slice-problem">
          <RefusalText text={problem} />
        </div>
      )}

      {orca?.version && <OrcaVersionBanner note={orca.version} />}
      <button className="primary" disabled={setup.cannotSlice !== null || busy || heldBack !== null} onClick={onSlice} data-testid="slice-button">
        {busy ? 'Starting…' : 'Slice'}
      </button>
      {/* The reason is not repeated when the card or the notice above already says it in the same words. */}
      {setup.cannotSlice && setup.cannotSlice !== setup.noProfiles && setup.cannotSlice !== setup.presetsProblem && (
        <div className="pp-caption muted selectable" data-testid="slice-disabled-reason">
          {setup.cannotSlice}
        </div>
      )}
      {!setup.cannotSlice && heldBack && (
        <div className="pp-caption muted selectable" data-testid="slice-held-reason">
          {heldBack}
        </div>
      )}
    </div>
  )
}

// ------------------------------------------------------------------------------------- trays (the H3C)

/** How many colours this slice has. The Mac's Slice screen sends ONE filament preset (painting and colour mixing are refused
 * for a printer sliced by Bambu Studio), so a slice from here is one colour; the rows follow this count, never fewer than 1. */
export const SLICE_COLOURS = 1

export interface SliceTraysProps {
  /** The `/trays` answer; null while it is being read. */
  view: TraysView | null
  /** One tray slot per colour, in colour order; null = not chosen. */
  chosen: (number | null)[]
  onPick: (colour: number, slot: number) => void
}

/** Why Slice is off on a tray-mapped printer, or null when every colour has a tray. One line. */
export function trayHeldBack(t: SliceTraysProps): string | null {
  if (!t.view) return 'Reading which trays are loaded…'
  if (t.view.problem) return t.view.problem
  return sliceTrays(t.chosen, t.view.trays) ? null : 'Choose a loaded tray for every colour to slice.'
}

function SliceTrays({ view, chosen, onPick, busy }: SliceTraysProps & { busy: boolean }) {
  return (
    <>
      <h3 className="group-heading">Trays</h3>
      <div className="stack" data-testid="slice-trays">
        {view?.problem ? (
          <div className="pp-caption muted selectable" data-testid="slice-trays-problem">
            {view.problem}
          </div>
        ) : (
          chosen.map((c, i) => (
            <div className="card slice-preset" key={i} data-testid={`slice-tray-row-${i}`}>
              <span className="pp-caption muted">Colour {i + 1}: prints from</span>
              <div className="tray-options">
                {(view?.trays ?? []).map((t) => (
                  <TrayOptionButton
                    key={t.slot}
                    tray={t}
                    chosen={c === t.slot}
                    reason={t.addressable ? null : "The printer didn't say what kind of AMS this tray is in, so it can't be used from here."}
                    disabled={busy}
                    testId={`slice-tray-${i}-${t.slot}`}
                    onPick={() => onPick(i, t.slot)}
                  />
                ))}
              </div>
            </div>
          ))
        )}
      </div>
    </>
  )
}

function Running({ v }: { v: Extract<SliceJob, { kind: 'running' }> }) {
  return (
    <div className="card detail-card slice-running" data-testid="slice-running">
      <div className="row-between">
        <span className="pp-headline">
          <span className="spinner" /> {v.title}
        </span>
        <span className="pp-caption-semi muted">{v.elapsed}</span>
      </div>
      {v.progress !== null && (
        <div className="bar" aria-label={`${Math.round(v.progress * 100)}% sliced`} data-testid="slice-bar">
          <span style={{ width: `${v.progress * 100}%` }} />
        </div>
      )}
      {v.message && <div className="pp-caption muted selectable">{v.message}</div>}
      {v.baselineNote && <div className="pp-caption muted">{v.baselineNote}</div>}
      <div className="pp-caption muted">{v.closingNote}</div>
    </div>
  )
}

function Done({
  v,
  queue,
  queueError,
  queueing,
  onQueue,
  plan,
  ask,
}: {
  /** What the changes did, or the note that the hub has none. Null until asked, and for a slice that owes none. */
  plan: PlanView | null
  ask: AskProps
  v: Extract<SliceJob, { kind: 'done' }>
  queue: SliceQueued | null
  queueError: string | null
  queueing: boolean
  onQueue: () => void
}) {
  return (
    <div className="slice-done" data-testid="slice-done">
      <div className="card detail-card">
        <div className="pp-headline" data-testid="slice-done-title">
          {v.title}
        </div>
      </div>
      <AskedCard
        asked={ask.asked}
        note={ask.note}
        problem={ask.problem}
        busy={ask.working}
        onUndo={ask.onUndo}
        onApply={ask.onApply}
        onLeave={ask.onLeave}
      />
      <div className="slice-tiles">
        {v.tiles.map((t) => (
          <div key={t.id} className="card slice-tile" data-testid={`slice-metric-${t.id}`}>
            <div className="pp-caption muted">{t.label}</div>
            <div className="pp-headline">{t.value}</div>
          </div>
        ))}
      </div>
      {v.warnings.length > 0 && (
        <div className="notice" data-testid="slice-warnings">
          {v.warnings.map((w, i) => (
            <div key={i} className="pp-caption selectable">
              {w}
            </div>
          ))}
        </div>
      )}
      {v.mix && <MixReportCard report={v.mix} />}
      {plan && <SlicePlan plan={plan} />}
      {queue ? (
        <div className="notice good" data-testid="slice-queued">
          <div className="pp-headline">{queue.title}</div>
          <div className="pp-caption muted">{queue.text}</div>
        </div>
      ) : v.canQueue ? (
        <>
          <button className="primary" disabled={queueing} onClick={onQueue} data-testid="slice-add-to-queue">
            {queueing ? 'Adding…' : 'Add to queue'}
          </button>
          {queueError && (
            <div className="pp-caption-semi queue-problem selectable" role="alert" data-testid="slice-queue-problem">
              {queueError}
            </div>
          )}
        </>
      ) : (
        <div className="pp-caption queue-problem selectable" data-testid="slice-no-gcode">
          {v.noGcode}
        </div>
      )}
    </div>
  )
}

function Failed({ v }: { v: Extract<SliceJob, { kind: 'failed' }> }) {
  return (
    <div className="slice-failed" data-testid="slice-failed">
      <div className="card detail-card">
        <div className="pp-headline queue-problem">{v.title}</div>
        <div className="pp-body selectable" style={{ marginTop: 8 }} data-testid="slice-failed-message">
          {v.message}
        </div>
        {v.said && (
          <div style={{ marginTop: 10 }} data-testid="slice-failed-said">
            <div className="pp-caption muted">Orca said</div>
            <pre className="slice-raw selectable">{v.said}</pre>
          </div>
        )}
      </div>
      {v.raw && (
        <details className="card detail-card" data-testid="slice-failed-raw">
          <summary className="pp-caption-semi">Everything Orca printed</summary>
          {v.raw.exitCode && (
            <div style={{ marginTop: 8 }}>
              <div className="pp-caption muted">Exit code</div>
              <pre className="slice-raw selectable">{v.raw.exitCode}</pre>
            </div>
          )}
          {v.raw.blocks.map((b) => (
            <div key={b.title} style={{ marginTop: 8 }}>
              <div className="pp-caption muted">{b.title}</div>
              <pre className="slice-raw selectable">{b.text}</pre>
              {b.clipped && <div className="pp-caption muted">{b.clipped}</div>}
            </div>
          ))}
        </details>
      )}
    </div>
  )
}

/** * `onSettled`: called once per file, when every read that decides this setup's SHAPE has answered (the setup, the plate, the
 * objects and paint rows, the Ask words, and for the chosen printer OrcaSlicer's status, the saved presets, filament profiles,
 * mixing and trays where they apply). A screen with rows UNDER the setup holds them until then, so they never move under his
 * pointer (the Design workbench's Versions: "Go back" moved 164 px as these arrived over 0.1 to 3 s).
 */
export default function Slice({ row, onGo, onSettled }: { row: FileRow; onGo?: GoTo; onSettled?: () => void }) {
  /** The finished slice's layers, open over this screen. Reads only. */
  const [layers, setLayers] = useState(false)
  const [setup, setSetup] = useState<SliceSetup | null>(null)
  const [setupError, setSetupError] = useState<string | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [starting, setStarting] = useState(false)
  const [job, setJob] = useState<{ id: string; view: SliceJob; printerId: string; printerName: string; sentPlate: number } | null>(null)
  const [pollNote, setPollNote] = useState<string | null>(null)
  const [queue, setQueue] = useState<SliceQueued | null>(null)
  const [queueError, setQueueError] = useState<string | null>(null)
  const [queueing, setQueueing] = useState(false)
  // The customer's changes from "All settings", the saved presets, and which saved preset is in use.
  const [edits, setEdits] = useState<SettingEdits>({})
  const [showSettings, setShowSettings] = useState(false)
  // Orca's calibration prints, open over this screen for the chosen printer. Opening it sends nothing that writes.
  const [calibrating, setCalibrating] = useState<{ printerId: string; printerName: string } | null>(null)
  const [saved, setSaved] = useState<SavedPresets | null>(null)
  const [active, setActive] = useState<{ id: string; name: string } | null>(null)
  const [savedNote, setSavedNote] = useState<string | null>(null)
  // The Plate section, as Rust describes it. Choosing in it sends nothing.
  const [plate, setPlate] = useState<PlateView | null>(null)
  // The Objects row, and whether its screen is open. Rust holds the changes; this holds only what it said about them.
  const [objectsRow, setObjectsRow] = useState<SliceObjectsRow | null>(null)
  const [showObjects, setShowObjects] = useState(false)
  // Painting on the model, opened from the Objects screen. Rust holds the strokes; this holds the pill it described.
  const [paintRow, setPaintRow] = useState<PaintRow | null>(null)
  const [showPaint, setShowPaint] = useState(false)
  // Which OrcaSlicer, the 2.5 preview, and colour mixing (offered while the hub reports `can_mix`). Rust holds the mix.
  const [orca, setOrca] = useState<OrcaStatus | null>(null)
  const [showPreview, setShowPreview] = useState(false)
  const [mix, setMix] = useState<MixView | null>(null)
  const [showMix, setShowMix] = useState(false)
  // The filament profile finder: offered only when the hub has it (an older hub has no route).
  const [canFind, setCanFind] = useState(false)
  const [showFinder, setShowFinder] = useState(false)
  // "Ask for a change": the box, what the assistant did, and what the plan card says about the finished slice.
  const [askWords, setAskWords] = useState<AskWords | null>(null)
  const [askOpen, setAskOpen] = useState(false)
  const [askWorking, setAskWorking] = useState(false)
  const [askProblem, setAskProblem] = useState<string | null>(null)
  const [asked, setAsked] = useState<AskState | null>(null)
  const [askNote, setAskNote] = useState<string | null>(null)
  const [plan, setPlan] = useState<PlanView | null>(null)
  // The trays on a printer that slices per tray (the H3C): the `/trays` answer and the tray chosen for each colour.
  const [traysView, setTraysView] = useState<TraysView | null>(null)
  // Which first reads have answered (right or wrong), per file: `<path>|<read>`.
  const [answered, setAnswered] = useState<string[]>([])
  const mark = useCallback((path: string, read: string) => setAnswered((a) => (a.includes(`${path}|${read}`) ? a : [...a, `${path}|${read}`])), [])
  const [trayChoice, setTrayChoice] = useState<(number | null)[]>([])
  // The slice whose finish has been read once (to learn the plate count and fetch its plan).
  const finishedRead = useRef<string | null>(null)
  // An answer to an older choice must not overwrite a newer one.
  const asking = useRef(0)
  const plateSeq = useRef(0)

  const load = useCallback((printerId: string | null, picks: SlicePicks | null) => {
    const n = ++asking.current
    return api
      .slicingSetup(printerId, picks)
      .then((s) => {
        if (n !== asking.current) return
        setSetup(s)
        setSetupError(null)
      })
      .catch((e) => n === asking.current && setSetupError(message(e)))
  }, [])

  useEffect(() => {
    void load(null, null)
  }, [load, row.path])

  // A new file starts with its plate as in the file and nothing asked yet.
  useEffect(() => {
    const n = ++plateSeq.current
    setAsked(null)
    setAskNote(null)
    setAskProblem(null)
    setAskOpen(false)
    setPlan(null)
    api
      .slicePlateView(row.path, null)
      .then((v) => n === plateSeq.current && setPlate(v))
      .catch(() => n === plateSeq.current && setPlate(null))
      .finally(() => mark(row.path, 'plate'))
  }, [row.path, mark])
  // Object changes belong to ONE plate of ONE file: Rust drops them when either changes, and says what is left.
  const platePicked = plate?.input.options.plate ?? 0
  useEffect(() => {
    let live = true
    api
      .sliceObjectsRow(row.path, plate?.input ?? null)
      .then((r) => live && setObjectsRow(r))
      .catch(() => live && setObjectsRow(null))
      .finally(() => mark(row.path, 'objects'))
    api
      .slicePaintRow(row.path, plate?.input ?? null)
      .then((r) => live && setPaintRow(r))
      .catch(() => live && setPaintRow(null))
      .finally(() => mark(row.path, 'paint'))
    return () => {
      live = false
    }
  }, [row.path, platePicked]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    api
      .sliceAskWords()
      .then(setAskWords)
      .catch(() => setAskWords(null))
      .finally(() => mark(row.path, 'ask'))
    // Once: the words do not depend on the file (only the mark does, and a later file's setup has them already).
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  // The mixing card names the chosen printer's loaded filaments: read them when the printer or file changes (while the hub
  // can mix: `can_mix`, not the retired 2.5 preview, which hid mixing on every 2.5.1 hub).
  const mixPrinter = setup?.printerId ?? null
  // Asked FOR the chosen printer, and again when it changes: the H3C mixes with Bambu Studio, so its `can_mix` (and the reason
  // when it cannot) is its own, not the hub's OrcaSlicer answer.
  // Once the screen knows which printer (undefined until the setup is read, so the hub is not asked twice).
  const orcaFor = setup ? (setup.printerId ?? null) : undefined
  useEffect(() => {
    if (orcaFor === undefined) return
    let live = true
    api
      .slicerOrcaStatus(orcaFor)
      .then((o) => live && setOrca(o))
      .catch(() => live && setOrca(null))
      .finally(() => mark(row.path, 'orca'))
    return () => {
      live = false
    }
  }, [orcaFor])
  // Not while the installed OrcaSlicer is the wrong version: the hub refuses every slice then, so a mix could not be sent. A
  // printer Bambu Studio mixes for (the H3C) is not held up by that.
  const canMix = orca?.mixing?.available === true && (orca.mixing.engine === 'bambu_studio' || !orca.version?.blocks)
  const mixByTray = !!setup?.trayMapped
  useEffect(() => {
    if (!canMix || !mixPrinter) {
      setMix(null)
      return
    }
    let live = true
    api
      .sliceMixOpen(row.path, mixPrinter, mixByTray)
      .then((v) => live && setMix(v))
      .catch(() => live && setMix(null))
      .finally(() => mark(row.path, 'mix'))
    return () => {
      live = false
    }
  }, [canMix, mixPrinter, mixByTray, row.path])
  useEffect(() => {
    let live = true
    if (!mixPrinter) return
    api
      .filamentProfilesAvailable(mixPrinter)
      .then((ok) => live && setCanFind(ok))
      .catch(() => live && setCanFind(false))
      .finally(() => mark(row.path, 'find'))
    return () => {
      live = false
    }
  }, [mixPrinter])
  // The trays are read when a tray-mapped printer is chosen, and each colour starts on the matching loaded tray in order.
  const trayMapped = !!setup?.trayMapped
  useEffect(() => {
    setTraysView(null)
    setTrayChoice([])
    if (!trayMapped || !mixPrinter) return
    let live = true
    api
      .printerTrays(mixPrinter)
      .then((v) => {
        if (!live) return
        setTraysView(v)
        setTrayChoice(sliceDefaults(SLICE_COLOURS, v.trays))
      })
      .catch((e) => live && setTraysView({ trays: [], problem: message(e) }))
      .finally(() => mark(row.path, 'trays'))
    return () => {
      live = false
    }
  }, [trayMapped, mixPrinter])
  const mixMachine = setup?.presets.find((l) => l.id === 'machine')?.chosen ?? null
  const mixCheck = useMixCheck(mix, row.path, mixPrinter, mixMachine)

  const changePlate = (call: Promise<PlateView>) => {
    const n = ++plateSeq.current
    call.then((v) => n === plateSeq.current && setPlate(v)).catch(() => undefined)
  }
  const setPlateField = (field: string, value: number) => changePlate(api.slicePlateSet(row.path, plate?.input ?? null, field, value))
  const resetPlate = () => changePlate(api.slicePlateReset(row.path, plate?.input ?? null))

  const printerForSaved = setup?.printerId ?? null
  const rowPath = useRef(row.path)
  rowPath.current = row.path
  const loadSaved = useCallback((printerId: string) => {
    api
      .slicerMyPresets(printerId)
      .then(setSaved)
      .catch(() => setSaved(null))
      .finally(() => mark(rowPath.current, 'saved'))
  }, [mark])
  useEffect(() => {
    if (printerForSaved) loadSaved(printerForSaved)
  }, [printerForSaved, loadSaved])
  const has = (read: string) => answered.includes(`${row.path}|${read}`)
  const shapeSettled =
    (!!setup || !!setupError) &&
    has('plate') && has('objects') && has('paint') && has('ask') &&
    (!setup || (has('orca') && (!printerForSaved || has('saved')) && (!mixPrinter || has('find')) && (!canMix || has('mix')) && (!trayMapped || has('trays'))))
  const settledFor = useRef<string | null>(null)
  useEffect(() => {
    if (!shapeSettled || settledFor.current === row.path) return
    settledFor.current = row.path
    onSettled?.()
  }, [shapeSettled, row.path, onSettled])
  // The hub's list is the truth: a preset renamed in "All settings" keeps being the one in use under its new name, and one
  // deleted there is no longer in use. (A list that could not be read says nothing, so it changes nothing.)
  useEffect(() => {
    if (!saved || saved.problem) return
    setActive((a) => {
      if (!a) return a
      const now = saved.presets.find((p) => p.id === a.id)
      if (!now) return null
      return now.name === a.name ? a : { id: now.id, name: now.name }
    })
  }, [saved])

  const view = job?.view
  const running = view?.kind === 'running'
  useEffect(() => {
    if (!job || !running) return
    let live = true
    const t = setInterval(() => {
      api
        .slicingJob(job.id, job.printerName)
        .then((v) => {
          if (!live) return
          setPollNote(null)
          setJob((j) => (j && j.id === job.id ? { ...j, view: v } : j))
        })
        // One bad poll keeps the last good view on screen; Rust ends the wait after six in a row.
        .catch((e) => live && setPollNote(message(e)))
    }, POLL_MS)
    return () => {
      live = false
      clearInterval(t)
    }
  }, [job?.id, running, job?.printerName]) // eslint-disable-line react-hooks/exhaustive-deps

  const picksOf = (s: SliceSetup, id: string, name: string): SlicePicks => {
    const chosen = (k: string) => s.presets.find((l) => l.id === k)?.chosen ?? null
    return {
      machine: id === 'machine' ? name : chosen('machine'),
      process: id === 'process' ? name : chosen('process'),
      filament: id === 'filament' ? name : chosen('filament'),
      changed: id as SlicePicks['changed'],
    }
  }

  /** A slice began (from the Slice button, an ask, or an applied held change): follow it. */
  const startJob = (st: SliceStarted, printerId: string, printerName: string) => {
    setJob({ id: st.jobId, view: st.view, printerId, printerName, sentPlate: st.sentPlate })
    setQueue(null)
    setQueueError(null)
    setPollNote(null)
    setPlan(null)
    finishedRead.current = null
  }

  // B6 (review): `starting` is state, and two clicks in the same moment both read it as false before either has
  // re-rendered. A ref is set the instant the first click gets here, so the second is turned away and one slice starts.
  const sliceLock = useRef(false)
  const slice = () => {
    if (!setup || !setup.printerId || starting || sliceLock.current) return
    const chosen = (k: string) => setup.presets.find((l) => l.id === k)?.chosen
    const [machine, process, filament] = [chosen('machine'), chosen('process'), chosen('filament')]
    if (!machine || !process || !filament) return
    const printer = setup.printers.find((p) => p.id === setup.printerId)
    // A tray-mapped printer sends the tray chosen for each colour, and does not slice until every colour has one. Every
    // other printer sends exactly what it always sent.
    const trays = setup.trayMapped ? sliceTrays(trayChoice, traysView?.trays ?? []) : null
    if (setup.trayMapped && !trays) return
    sliceLock.current = true
    setStarting(true)
    setProblem(null)
    // With changes from "All settings" the slice carries them; with none it is the plain slice, request for request. The plate
    // goes along either way, and Rust sends a `plate` object only when something there was changed.
    const start =
      Object.keys(edits).length > 0
        ? api.slicingStartChanged(row.path, setup.printerId, machine, process, filament, edits, plate?.input ?? null, trays)
        : api.slicingStart(row.path, setup.printerId, machine, process, filament, plate?.input ?? null, trays)
    start
      .then((s) => startJob(s, setup.printerId!, printer?.name ?? ''))
      .catch((e) => setProblem(message(e)))
      .finally(() => {
        sliceLock.current = false
        setStarting(false)
      })
  }

  /** What an ask or an applied change did: the card, the customer's changes, the profiles, and the slice it started. */
  const took = (d: AskDone, printerId: string, printerName: string) => {
    setAsked(d.asked)
    setEdits(d.edits)
    setAskNote(null)
    if (d.picks) void load(printerId, d.picks)
    if (d.started) {
      setAskOpen(false)
      startJob(d.started, printerId, printerName)
    }
  }
  const chosenPresets = () => {
    if (!setup?.printerId) return null
    const c = (k: string) => setup.presets.find((l) => l.id === k)?.chosen
    const [machine, process, filament] = [c('machine'), c('process'), c('filament')]
    if (!machine || !process || !filament) return null
    const printer = setup.printers.find((p) => p.id === setup.printerId)
    return { printerId: setup.printerId, printerName: printer?.name ?? '', machine, process, filament }
  }
  const ask = (text: string) => {
    const c = chosenPresets()
    if (!c || askWorking || !text.trim()) return
    setAskWorking(true)
    setAskProblem(null)
    api
      .sliceAsk(row.path, c.printerId, c.machine, c.process, c.filament, edits, plate?.input ?? null, text, asked)
      .then((d) => took(d, c.printerId, c.printerName))
      .catch((e) => setAskProblem(message(e)))
      .finally(() => setAskWorking(false))
  }
  const applyHeld = (key: string) => {
    const c = job ? { printerId: job.printerId, printerName: job.printerName, ...presetsOfSetup() } : chosenPresets()
    if (!c || !asked || askWorking) return
    setAskWorking(true)
    setAskProblem(null)
    api
      .sliceAskApply(row.path, c.printerId, c.machine, c.process, c.filament, edits, plate?.input ?? null, asked, key)
      .then((d) => took(d, c.printerId, c.printerName))
      .catch((e) => setAskProblem(message(e)))
      .finally(() => setAskWorking(false))
  }
  const presetsOfSetup = () => {
    const c = (k: string) => setup?.presets.find((l) => l.id === k)?.chosen ?? ''
    return { machine: c('machine'), process: c('process'), filament: c('filament') }
  }
  const leaveOut = (key: string) => {
    if (!asked) return
    api
      .sliceAskLeaveOut(asked, key)
      .then(setAsked)
      .catch((e) => setAskProblem(message(e)))
  }
  const undoAsk = () => {
    if (!asked) return
    api
      .sliceAskUndo(asked, edits, job !== null)
      .then((u) => {
        setEdits(u.edits)
        setAsked(null)
        setAskNote(u.note)
        setAskProblem(null)
        if (u.picks && setup?.printerId) void load(setup.printerId, u.picks)
      })
      .catch((e) => setAskProblem(message(e)))
  }
  const askProps: AskProps = {
    words: askWords,
    open: askOpen,
    working: askWorking,
    problem: askProblem,
    asked,
    note: askNote,
    onToggle: () => setAskOpen((o) => !o),
    onAsk: ask,
    onUndo: undoAsk,
    onApply: applyHeld,
    onLeave: leaveOut,
  }

  // A finished slice is read once: an all-plates slice says how many plates the file has, and a slice that carried changes has
  // a plan card to show (or the hub's own reason it has none, as a note).
  const doneView = view?.kind === 'done' ? view : null
  useEffect(() => {
    if (!job || !doneView || finishedRead.current === job.id) return
    finishedRead.current = job.id
    api
      .slicePlateLearn(row.path, plate?.input ?? null, job.sentPlate, doneView.plateCount)
      .then(setPlate)
      .catch(() => undefined)
    if (doneView.planExpected) {
      const id = job.id
      api
        .slicePlan(id)
        .then((p) => finishedRead.current === id && setPlan(p))
        .catch((e) => finishedRead.current === id && setPlan({ kind: 'note', text: message(e) }))
    }
  }, [job?.id, doneView?.kind]) // eslint-disable-line react-hooks/exhaustive-deps

  const useSaved = (id: string) => {
    if (!setup?.printerId) return
    setProblem(null)
    api
      .slicerMyPresetUse(setup.printerId, id)
      .then((u) => {
        setEdits(u.edits)
        setActive({ id: u.id, name: u.name })
        setSavedNote(u.notes.length ? u.notes.join(' ') : null)
        void load(setup.printerId, u.picks)
      })
      .catch((e) => setProblem(message(e)))
  }

  const addToQueue = () => {
    if (!job || queueing) return
    setQueueing(true)
    setQueueError(null)
    api
      .slicingAddToQueue(job.id, job.printerId, row.name)
      .then(setQueue)
      .catch((e) => setQueueError(message(e)))
      .finally(() => setQueueing(false))
  }

  if (setupError && !setup) {
    return (
      <div className="notice bad pp-body selectable" role="alert" data-testid="slice-error">
        {setupError}
      </div>
    )
  }
  if (!setup) {
    return (
      <div className="muted pp-body">
        <span className="spinner" /> Asking your Mac what it can slice…
      </div>
    )
  }
  if (setup.blocked) {
    return (
      <div className="card detail-card" data-testid="slice-blocked">
        <div className="pp-headline">{setup.blocked.title}</div>
        <div className="pp-body muted selectable" style={{ marginTop: 6 }}>
          {setup.blocked.message}
        </div>
        <button className="secondary" style={{ marginTop: 10 }} onClick={() => void load(null, null)}>
          Try again
        </button>
      </div>
    )
  }

  if (showFinder && setup.printerId) {
    const printer = setup.printers.find((p) => p.id === setup.printerId)
    const pid = setup.printerId
    return <ProfileFinder printerId={pid} printerName={printer?.name ?? ''} onImported={() => loadSaved(pid)} onClose={() => setShowFinder(false)} />
  }

  if (showMix && mix) {
    return <SliceMix modelPath={row.path} plate={plate?.input ?? null} view={mix} check={mixCheck} onView={setMix} onClose={() => setShowMix(false)} />
  }

  if (showPreview && orca?.preview) {
    const chosen = (k: string) => setup.presets.find((l) => l.id === k)?.chosen ?? null
    const [m, p, f] = [chosen('machine'), chosen('process'), chosen('filament')]
    return (
      <OrcaPreview
        modelPath={row.path}
        plate={plate?.input ?? null}
        target={setup.printerId && m && p && f ? { printerId: setup.printerId, machine: m, process: p, filament: f } : null}
        problem={orca.preview.problem}
        onClose={() => setShowPreview(false)}
      />
    )
  }

  if (calibrating) {
    return <Calibration printerId={calibrating.printerId} printerName={calibrating.printerName} onClose={() => setCalibrating(null)} onGo={onGo} />
  }

  if (showPaint && setup.printerId) {
    const chosen = (k: string) => setup.presets.find((l) => l.id === k)?.chosen ?? ''
    return (
      <SlicePaint
        modelPath={row.path}
        plate={plate?.input ?? null}
        target={{ printerId: setup.printerId, machine: chosen('machine'), process: chosen('process'), filament: chosen('filament') }}
        onRow={setPaintRow}
        onClose={() => setShowPaint(false)}
      />
    )
  }

  if (showObjects && setup.printerId) {
    const chosen = (k: string) => setup.presets.find((l) => l.id === k)?.chosen ?? ''
    return (
      <SliceObjects
        modelPath={row.path}
        plate={plate?.input ?? null}
        target={{ printerId: setup.printerId, machine: chosen('machine'), process: chosen('process'), filament: chosen('filament') }}
        onRow={setObjectsRow}
        onPaint={() => setShowPaint(true)}
        onClose={() => setShowObjects(false)}
      />
    )
  }

  if (showSettings && setup.printerId) {
    const chosen = (k: string) => setup.presets.find((l) => l.id === k)?.chosen ?? ''
    return (
      <SlicerSettings
        target={{ printerId: setup.printerId, machine: chosen('machine'), process: chosen('process'), filament: chosen('filament') }}
        edits={edits}
        onEdits={setEdits}
        onClose={() => {
          setShowSettings(false)
          // Settings may have renamed or deleted saved presets: read the hub's list again for the chooser.
          if (setup.printerId) loadSaved(setup.printerId)
        }}
        activePreset={active}
        onSaved={(p) => {
          setActive({ id: p.id, name: p.name })
          if (setup.printerId) loadSaved(setup.printerId)
        }}
      />
    )
  }

  if (job && view) {
    return (
      <div className="slice-flow">
        {view.kind === 'running' && <Running v={view} />}
        {pollNote && view.kind === 'running' && (
          <div className="pp-caption muted selectable" data-testid="slice-poll-note">
            {pollNote}
          </div>
        )}
        {view.kind === 'done' && (
          <Done v={view} queue={queue} queueError={queueError} queueing={queueing} onQueue={addToQueue} plan={plan} ask={askProps} />
        )}
        {view.kind === 'done' && view.canQueue && (
          <button className="secondary" onClick={() => setLayers(true)} data-testid="slice-see-layers">
            See the layers
          </button>
        )}
        {layers && (
          <ViewerSheet
            source={{ kind: 'sliceJob', job: job.id, name: row.name }}
            printerId={job.printerId}
            onClose={() => setLayers(false)}
            onGo={onGo}
          />
        )}
        {view.kind === 'failed' && <Failed v={view} />}
        {view.kind === 'lost' && (
          <div className="card detail-card" data-testid="slice-lost">
            <div className="pp-headline">{view.title}</div>
            <div className="pp-body muted selectable" style={{ marginTop: 6 }}>
              {view.text}
            </div>
          </div>
        )}
        {view.kind !== 'running' && (
          <button className={view.kind === 'done' ? 'secondary' : 'primary'} onClick={() => setJob(null)} data-testid="slice-again">
            {view.kind === 'done' ? 'Change the printer or profiles and slice again' : 'Change the printer or profiles and try again'}
          </button>
        )}
      </div>
    )
  }

  return (
    <Setup
      setup={setup}
      problem={problem}
      busy={starting}
      onPrinter={(id) => {
        setEdits({})
        setActive(null)
        setSavedNote(null)
        // What the assistant did was done on the other printer's profiles; its undo no longer means anything.
        setAsked(null)
        setAskNote(null)
        void load(id, null)
      }}
      changedCount={Object.keys(edits).length}
      onSettings={() => setShowSettings(true)}
      saved={saved}
      activePresetId={active?.id ?? null}
      onUseSaved={useSaved}
      savedNote={savedNote}
      plate={plate}
      onPlateSet={setPlateField}
      onPlateReset={resetPlate}
      objects={objectsRow}
      painted={paintRow}
      onObjects={() => setShowObjects(true)}
      ask={askProps}
      onCalibrate={() => {
        const printer = setup.printers.find((p) => p.id === setup.printerId)
        if (setup.printerId) setCalibrating({ printerId: setup.printerId, printerName: printer?.name ?? '' })
      }}
      onPick={(id, name) => void load(setup.printerId, picksOf(setup, id, name))}
      onSlice={slice}
      orca={orca}
      modelPath={row.path}
      mix={mix}
      mixCheck={mixCheck}
      onOpenMix={() => setShowMix(true)}
      onOpenPreview={() => setShowPreview(true)}
      canFindProfile={canFind}
      onFindProfile={() => setShowFinder(true)}
      trays={
        setup.trayMapped
          ? { view: traysView, chosen: trayChoice, onPick: (i, slot) => setTrayChoice((c) => c.map((x, j) => (j === i ? slot : x))) }
          : null
      }
    />
  )
}
