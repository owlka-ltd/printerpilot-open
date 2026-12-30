// The Models screen: look inside a model in the Library (its parts, sizes, colours, whether each is watertight) and,
// for a 3MF, stretch a part or cut a hole in it. An edit is saved as a NEW Library model; the original is never changed.
//
// It touches no printer. It has no Start, Pause or Cancel.
//
// Looking inside and making a change are CPU-heavy on the Mac the hub runs on (a sandbox, one job at a time, up to two
// minutes). So each begins in ONE place: the click on a model, and the click on "Make the change". Nothing here reads a
// model on load, on a timer, on a retry, or on a change of choice. The Library LIST is read once when the screen opens
// (and again after a change is saved, to show the new model).
//
// This file renders and nothing else. Every sentence, the numbers, the choices and the request itself are decided in
// Rust (`modelwork.rs`). The form holds what was typed as TEXT and sends it; this file parses no number. A refusal is the
// hub's own sentence, shown whole.

import { useCallback, useEffect, useRef, useState } from 'react'
import {
  api,
  printedAt,
  message,
  type FuseDone,
  type FuseInspection,
  type MeshDone,
  type MeshDraft,
  type ModelChoice,
  type ModelColourRow,
  type ModelDraftStep,
  type ModelEditDone,
  type ModelEditForm,
  type ModelInspection,
  type ModelLibrary,
  type ModelPartRow,
  type PickWords,
} from './api'
import { AddTo } from './AddTo'
import { LibraryDesigns } from './Workbench'
import Lists from './Lists'
import { MeshCombine, MeshDoneCard } from './MeshCombine'
import { ModelMeasure } from './ModelMeasure'
import { ViewButton, ViewerSheet, type GoTo } from './Viewer'

function Swatch({ colour }: { colour: string | null }) {
  // `colour` is #RRGGBB or null: Rust drops anything else, so nothing the hub sent is ever put in a style unchecked.
  if (!colour) return null
  return <span className="mw-swatch" style={{ background: colour }} aria-hidden="true" />
}

function Colours({ rows }: { rows: ModelColourRow[] }) {
  return (
    <div className="mw-colours">
      {rows.map((c) => (
        <span key={c.label} className="pp-caption mw-colour">
          <Swatch colour={c.colour} />
          {c.label}
          {c.area && ` · ${c.area}`}
        </span>
      ))}
    </div>
  )
}

function Part({ p, n }: { p: ModelPartRow; n: number }) {
  if (p.unreadable !== null) {
    return (
      <div className="card mw-part" data-testid={`model-part-${n}`}>
        <span className="pp-body-medium selectable">{p.name}</span>
        <span className="pp-caption tone-warning selectable" data-testid="model-part-unreadable">
          {p.unreadable}
        </span>
      </div>
    )
  }
  return (
    <div className="card mw-part" data-testid={`model-part-${n}`}>
      <div className="row-between">
        <span className="pp-body-medium selectable">
          {p.index !== null && `${p.index}. `}
          {p.name}
        </span>
        {p.role && <span className="pp-caption-semi tone-warning">{p.role}</span>}
      </div>
      <div className="pp-caption muted">
        {[p.size, p.faces, p.volume && `Volume ${p.volume}`].filter(Boolean).join(' · ')}
      </div>
      <div className={`pp-caption ${p.watertight === false ? 'tone-bad' : 'tone-good'}`}>
        {p.watertight === true && 'Watertight'}
        {p.watertight === false && `Not watertight${p.gaps ? `: ${p.gaps}` : ''}`}
      </div>
      {p.extruder && (
        <div className="pp-caption muted">
          <Swatch colour={p.colour} />
          {p.extruder}
        </div>
      )}
      {p.colours.length > 0 && <Colours rows={p.colours} />}
      {p.approximate && <div className="pp-caption muted">{p.approximate}</div>}
      {p.bounds && <div className="pp-caption muted selectable">Lies at {p.bounds}</div>}
    </div>
  )
}

function Inspection({ v }: { v: ModelInspection }) {
  return (
    <div className="mw-inspection" data-testid="model-inspection">
      <h2 className="pp-title selectable" style={{ margin: 0 }}>
        {v.title}
      </h2>
      {v.subtitle && <div className="pp-caption muted selectable">{v.subtitle}</div>}
      <div className="pp-caption muted">{v.frameNote}</div>
      <div className="slice-tiles">
        {v.tiles.map((t) => (
          <div key={t.id} className="card slice-tile" data-testid={`model-tile-${t.id}`}>
            <span className="pp-caption muted">{t.label}</span>
            <span className="pp-body-medium">{t.value}</span>
          </div>
        ))}
      </div>
      {v.slicerNote && <div className="notice pp-body selectable">{v.slicerNote}</div>}
      {v.warnings.map((w, i) => (
        <div key={i} className="notice bad pp-body selectable" data-testid="model-warning">
          {w}
        </div>
      ))}
      {v.notes.map((w, i) => (
        <div key={i} className="notice pp-body selectable">
          {w}
        </div>
      ))}
      {v.colours.length > 0 && (
        <>
          <h3 className="group-heading">Colours</h3>
          <Colours rows={v.colours} />
        </>
      )}
      <h3 className="group-heading">{v.parts.length === 1 ? 'Part' : 'Parts'}</h3>
      <div className="stack" data-testid="model-parts">
        {v.parts.map((p, i) => (
          <Part key={i} p={p} n={i + 1} />
        ))}
      </div>
    </div>
  )
}

/** What a new change starts as. These are the form's own starting TEXT, not computed values. */
const blankStep = (form: ModelEditForm): ModelDraftStep => ({
  op: 'scale',
  part: form.parts[0]?.value ?? '1',
  axis: 'z',
  by: 'size',
  amount: '',
  extruder: '',
  zone: 'auto',
  across: '',
  up: '',
  size: '',
  shape: 'hex',
  reach: 'depth',
  distance: '',
  direction: '+',
  wallExtruder: '',
})

function Step({
  n,
  s,
  form,
  disabled,
  onChange,
  onRemove,
}: {
  n: number
  s: ModelDraftStep
  form: ModelEditForm
  disabled: boolean
  onChange: (s: ModelDraftStep) => void
  onRemove: () => void
}) {
  const set = <K extends keyof ModelDraftStep>(k: K, v: ModelDraftStep[K]) => onChange({ ...s, [k]: v })
  const axis = form.axes.find((a) => a.value === s.axis) ?? form.axes[0]
  const extruders = (
    <>
      <option value="">Let PrinterPilot choose</option>
      {form.extruders.map((e) => (
        <option key={e.value} value={e.value}>
          {e.label}
        </option>
      ))}
    </>
  )
  return (
    <div className="card mw-step" data-testid={`model-step-${n}`}>
      <div className="row-between">
        <span className="pp-headline">Change {n}</span>
        <button className="secondary" disabled={disabled} onClick={onRemove} aria-label={`Remove change ${n}`}>
          Remove
        </button>
      </div>
      <div className="mw-fields">
        <label>
          <span className="pp-caption muted">What to do</span>
          <select value={s.op} disabled={disabled} onChange={(e) => set('op', e.target.value as ModelDraftStep['op'])} data-testid={`model-step-${n}-op`}>
            <option value="scale">Stretch a part</option>
            <option value="hole">Cut a hole</option>
          </select>
        </label>
        <label>
          <span className="pp-caption muted">Part</span>
          <select value={s.part} disabled={disabled} onChange={(e) => set('part', e.target.value)} data-testid={`model-step-${n}-part`}>
            {form.parts.map((p) => (
              <option key={p.value} value={p.value}>
                {p.label}
              </option>
            ))}
          </select>
        </label>
        <label>
          <span className="pp-caption muted">{s.op === 'scale' ? 'Stretch along' : 'Cut along'}</span>
          <select value={s.axis} disabled={disabled} onChange={(e) => set('axis', e.target.value)} data-testid={`model-step-${n}-axis`}>
            {form.axes.map((a) => (
              <option key={a.value} value={a.value}>
                {a.label}
              </option>
            ))}
          </select>
        </label>
        {s.op === 'scale' ? (
          <>
            <label>
              <span className="pp-caption muted">Give</span>
              <select value={s.by} disabled={disabled} onChange={(e) => set('by', e.target.value as ModelDraftStep['by'])}>
                <option value="size">The length it should end up (mm)</option>
                <option value="factor">A multiple of its length</option>
              </select>
            </label>
            <label>
              <span className="pp-caption muted">{s.by === 'size' ? 'Length (mm)' : 'Multiple'}</span>
              <input value={s.amount} disabled={disabled} inputMode="decimal" onChange={(e) => set('amount', e.target.value)} data-testid={`model-step-${n}-amount`} />
            </label>
            <label>
              <span className="pp-caption muted">Stretch the colour</span>
              <select value={s.extruder} disabled={disabled} onChange={(e) => set('extruder', e.target.value)}>
                {extruders}
              </select>
            </label>
            <label>
              <span className="pp-caption muted">Which part of it</span>
              <select value={s.zone} disabled={disabled} onChange={(e) => set('zone', e.target.value as ModelDraftStep['zone'])}>
                <option value="auto">Let PrinterPilot choose a plain stretch</option>
                <option value="uniform">The whole region, evenly</option>
              </select>
            </label>
          </>
        ) : (
          <>
            <label>
              <span className="pp-caption muted">{axis.acrossLabel}</span>
              <input value={s.across} disabled={disabled} inputMode="decimal" onChange={(e) => set('across', e.target.value)} data-testid={`model-step-${n}-across`} />
            </label>
            <label>
              <span className="pp-caption muted">{axis.upLabel}</span>
              <input value={s.up} disabled={disabled} inputMode="decimal" onChange={(e) => set('up', e.target.value)} data-testid={`model-step-${n}-up`} />
            </label>
            <label>
              <span className="pp-caption muted">Shape</span>
              <select value={s.shape} disabled={disabled} onChange={(e) => set('shape', e.target.value as ModelDraftStep['shape'])}>
                <option value="hex">Hexagon</option>
                <option value="round">Round</option>
              </select>
            </label>
            <label>
              <span className="pp-caption muted">{s.shape === 'hex' ? 'Across the flats (mm)' : 'Diameter (mm)'}</span>
              <input value={s.size} disabled={disabled} inputMode="decimal" onChange={(e) => set('size', e.target.value)} data-testid={`model-step-${n}-size`} />
            </label>
            <label>
              <span className="pp-caption muted">Give</span>
              <select value={s.reach} disabled={disabled} onChange={(e) => set('reach', e.target.value as ModelDraftStep['reach'])}>
                <option value="depth">How deep it goes (mm)</option>
                <option value="end">Where it stops along {s.axis} (mm)</option>
              </select>
            </label>
            <label>
              <span className="pp-caption muted">{s.reach === 'depth' ? 'Depth (mm)' : `Stops at ${s.axis} (mm)`}</span>
              <input value={s.distance} disabled={disabled} inputMode="decimal" onChange={(e) => set('distance', e.target.value)} data-testid={`model-step-${n}-distance`} />
            </label>
            <label>
              <span className="pp-caption muted">Starts from</span>
              <select value={s.direction} disabled={disabled} onChange={(e) => set('direction', e.target.value as ModelDraftStep['direction'])}>
                <option value="+">The high side of {s.axis}</option>
                <option value="-">The low side of {s.axis}</option>
              </select>
            </label>
            <label>
              <span className="pp-caption muted">Colour of the hole's walls</span>
              <select value={s.wallExtruder} disabled={disabled} onChange={(e) => set('wallExtruder', e.target.value)}>
                {extruders}
              </select>
            </label>
          </>
        )}
      </div>
    </div>
  )
}

function EditForm({
  form,
  busy,
  error,
  onMake,
}: {
  form: ModelEditForm
  busy: boolean
  error: string | null
  onMake: (name: string, steps: ModelDraftStep[]) => void
}) {
  const [steps, setSteps] = useState<ModelDraftStep[]>([blankStep(form)])
  const [name, setName] = useState('')
  return (
    <div className="mw-edit" data-testid="model-edit-form">
      <h3 className="group-heading">Change this model</h3>
      <div className="stack">
        {steps.map((s, i) => (
          <Step
            key={i}
            n={i + 1}
            s={s}
            form={form}
            disabled={busy}
            onChange={(ns) => setSteps(steps.map((x, j) => (j === i ? ns : x)))}
            onRemove={() => setSteps(steps.filter((_, j) => j !== i))}
          />
        ))}
      </div>
      <div className="mw-actions">
        <button className="secondary" disabled={busy || steps.length >= form.maxSteps} onClick={() => setSteps([...steps, blankStep(form)])}>
          Add a change
        </button>
        <input
          className="mw-name"
          value={name}
          disabled={busy}
          placeholder="Name for the new model (optional)"
          aria-label="Name for the new model"
          onChange={(e) => setName(e.target.value)}
        />
        <button className="primary" disabled={busy} onClick={() => onMake(name, steps)} data-testid="model-edit-button">
          {busy ? 'Working…' : 'Make the change'}
        </button>
      </div>
      <div className="pp-caption muted">
        This saves a new model in your Library and leaves the original as it is. It takes a while on a big model, up to two minutes. Nothing is sent
        to a printer.
      </div>
      {error && (
        <div className="notice bad pp-body selectable" role="alert" data-testid="model-edit-error">
          {error}
        </div>
      )}
    </div>
  )
}

/** "Fix loose pieces": a check on a click, and, for a 3MF that needs it, a fuse on a click. The hub's words are shown whole. */
function LoosePieces({
  checking,
  fusing,
  found,
  error,
  fused,
  fuseError,
  onCheck,
  onFuse,
}: {
  checking: boolean
  fusing: boolean
  found: FuseInspection | null
  error: string | null
  fused: FuseDone | null
  fuseError: string | null
  onCheck: () => void
  onFuse: () => void
}) {
  return (
    <div className="mw-loose" data-testid="fuse-panel">
      <h3 className="group-heading">Fix loose pieces</h3>
      <div className="pp-caption muted">
        Some models are built from separate pieces that only touch at their edges, and can split along those lines. Checking changes nothing and
        sends nothing to a printer.
      </div>
      <div className="mw-actions">
        <button className="secondary" disabled={checking || fusing} onClick={onCheck} data-testid="fuse-check-button">
          {checking ? 'Checking…' : found ? 'Check again' : 'Check for loose pieces'}
        </button>
      </div>
      {error && (
        <div className="notice bad pp-body selectable" role="alert" data-testid="fuse-inspect-error">
          {error}
        </div>
      )}
      {found && (
        <div className={`notice pp-body ${found.needed ? '' : 'good'}`} data-testid="fuse-found">
          <div className="pp-headline selectable">{found.headline}</div>
          {found.details.map((d, i) => (
            <div key={i} className="pp-body selectable" style={{ marginTop: 6 }}>
              {d}
            </div>
          ))}
          {found.offer && (
            <div className="pp-body selectable" style={{ marginTop: 8 }} data-testid="fuse-offer">
              {found.offer}
            </div>
          )}
          {found.applyNote && (
            <div className="pp-caption muted selectable" style={{ marginTop: 8 }} data-testid="fuse-stl-note">
              {found.applyNote}
            </div>
          )}
          {found.canApply && !fused && (
            <div className="mw-actions" style={{ marginTop: 10 }}>
              <button className="primary" disabled={fusing || checking} onClick={onFuse} data-testid="fuse-apply-button">
                {fusing ? 'Fusing…' : 'Fuse them'}
              </button>
              <span className="pp-caption muted">Makes a new file. Your original is not changed. It can take a minute or two.</span>
            </div>
          )}
        </div>
      )}
      {fuseError && (
        <div className="notice bad pp-body selectable" role="alert" data-testid="fuse-apply-error">
          {fuseError}
        </div>
      )}
      {fused && (
        <div className={`notice ${fused.tone === 'good' ? 'good' : fused.tone === 'warn' ? 'bad' : ''}`} data-testid="fuse-done" data-verified={fused.verified}>
          <div className="pp-headline">{fused.title}</div>
          {fused.lines.map((l, i) => (
            <div key={i} className="pp-body selectable" style={{ marginTop: 6 }}>
              {l}
            </div>
          ))}
          {fused.file && (
            <div className="pp-caption muted selectable" style={{ marginTop: 8 }}>
              The new file is on the computer running your hub: {fused.file}
            </div>
          )}
          <div className="pp-caption muted" style={{ marginTop: 4 }}>
            {fused.originalNote}
          </div>
        </div>
      )}
    </div>
  )
}

/** `initialModel` + `openRequested`: arrived from a click on a running print's model render. The render click IS a user
 *  click, so it carries an explicit "open this" intent (`openRequested`), consumed ONCE here: the model is read exactly as
 *  if it had been clicked in the list, with the "Opening …" spinner shown while the hub works. Reading is CPU-heavy on the
 *  hub's Mac, so plain navigation to this screen (no intent) reads nothing (pinned in `lib.rs`).
 *  `openModel`: "CAD options" on a file view landed here on that Library model; it is marked in the list, likewise unread. */
export default function Models({
  initialModel = null,
  openModel = null,
  openRequested = null,
  printedScale = null,
  onOpenConsumed,
  onGo,
  onOpenDesign,
}: {
  initialModel?: ModelChoice | null
  openModel?: string | null
  openRequested?: ModelChoice | null
  /** The fraction the print this model was opened from was made at (0.6 = 60%): said next to the name as "Printed at 60%". */
  printedScale?: number | null
  onOpenConsumed?: () => void
  onGo?: GoTo
  /** A design in the Library opens in the step workbench (Make). */
  onOpenDesign?: (id: string) => void
} = {}) {
  /** The chosen model in 3D, over this screen. Reads only. */
  const [viewing, setViewing] = useState(false)
  const [lib, setLib] = useState<ModelLibrary | null>(null)
  const [libError, setLibError] = useState<string | null>(null)
  const [chosen, setChosen] = useState<ModelChoice | null>(initialModel)
  const [looking, setLooking] = useState(false)
  const [view, setView] = useState<ModelInspection | null>(null)
  const [viewError, setViewError] = useState<string | null>(null)
  const [making, setMaking] = useState(false)
  const [editError, setEditError] = useState<string | null>(null)
  const [done, setDone] = useState<ModelEditDone | null>(null)
  const [checking, setChecking] = useState(false)
  const [fusing, setFusing] = useState(false)
  const [found, setFound] = useState<FuseInspection | null>(null)
  const [foundError, setFoundError] = useState<string | null>(null)
  const [fused, setFused] = useState<FuseDone | null>(null)
  const [fuseError, setFuseError] = useState<string | null>(null)
  const [combining, setCombining] = useState(false)
  const [meshError, setMeshError] = useState<string | null>(null)
  const [meshDone, setMeshDone] = useState<MeshDone | null>(null)
  /** The words of Measure and of the STEP rows (`modelpick.rs`). Read once; no hub call. */
  const [pick, setPick] = useState<PickWords | null>(null)
  /** The model whose Measure panel is open. Choosing another model closes it. */
  const [measureFor, setMeasureFor] = useState<string | null>(null)
  /** Which STEP file is being made printable, and the hub's words if it refused. */
  const [importing, setImporting] = useState<string | null>(null)
  const [stepError, setStepError] = useState<string | null>(null)
  /** Set synchronously, so two clicks before a render are one request. */
  const importingNow = useRef(false)
  const printedLabel = printedAt(printedScale)
  /** Bumped on every click that starts a read, so a slow answer for a model the customer has left is dropped. A dropped
   *  ANSWER never leaves its busy flag set: every `finally` below clears its own flag unconditionally, or a model opened
   *  mid-call (a click on a print's render) would leave the spinner up and every button disabled for good. `looking` is
   *  the exception: two reads may overlap, so only the latest clears it. */
  const ask = useRef(0)

  const loadLibrary = useCallback(() => {
    // The words of Measure and of the STEP rows: Rust's, no hub call, so asking again with the list costs nothing.
    api.modelpickWords().then(setPick).catch(() => setPick(null))
    api
      .modelworkLibrary()
      .then((l) => {
        setLib(l)
        setLibError(null)
      })
      .catch((e) => setLibError(message(e)))
  }, [])
  // The list is read once, when the screen opens. Never on a timer: the models do not change under the customer.
  useEffect(loadLibrary, [loadLibrary])

  const working = looking || making || checking || fusing || combining || importing !== null

  const clearFuse = () => {
    setFound(null)
    setFoundError(null)
    setFused(null)
    setFuseError(null)
  }

  const checkLoose = () => {
    if (!chosen || checking || fusing || combining || importing) return
    const mine = ++ask.current
    setChecking(true)
    setFound(null)
    setFoundError(null)
    setFused(null)
    setFuseError(null)
    api
      .fuseInspect(chosen.path)
      .then((f) => ask.current === mine && setFound(f))
      .catch((e) => ask.current === mine && setFoundError(message(e)))
      .finally(() => setChecking(false))
  }

  const fuseThem = () => {
    if (!chosen || !found?.canApply || checking || fusing || combining || importing) return
    const mine = ++ask.current
    setFusing(true)
    setFuseError(null)
    api
      .fuseApply(chosen.path)
      .then((d) => ask.current === mine && setFused(d))
      .catch((e) => ask.current === mine && setFuseError(message(e)))
      .finally(() => setFusing(false))
  }

  const lookInside = (m: ModelChoice) => {
    const mine = ++ask.current
    setChosen(m)
    setView(null)
    setViewError(null)
    setEditError(null)
    setDone(null)
    setMeshDone(null)
    setMeshError(null)
    setStepError(null)
    clearFuse()
    setLooking(true)
    api
      .modelworkInspect(m.id, m.name)
      .then((v) => ask.current === mine && setView(v))
      .catch((e) => ask.current === mine && setViewError(message(e)))
      .finally(() => ask.current === mine && setLooking(false))
  }

  // The ONE effect that reads a model, and only because a click asked for it: `openRequested` is set solely by the click
  // on a print's render, and is consumed once (the ref survives a StrictMode double-run; the parent clears the intent).
  const consumedOpen = useRef(false)
  useEffect(() => {
    if (!openRequested || consumedOpen.current) return
    consumedOpen.current = true
    onOpenConsumed?.()
    lookInside(openRequested)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [openRequested])

  const make = (name: string, steps: ModelDraftStep[]) => {
    if (!chosen || making || checking || fusing || combining || importing) return
    const mine = ++ask.current
    setMaking(true)
    setEditError(null)
    setMeshDone(null)
    api
      .modelworkEdit(chosen.id, chosen.name, name, steps)
      .then((d) => {
        if (ask.current !== mine) return
        setDone(d)
        setView(d.result)
        // What is on screen is now the NEW model, so a further change must apply to it, not to the one it came from.
        setChosen(d.saved)
        clearFuse()
        // The new model is in the Library now: show it there. A failure to refresh is said by the list, not here.
        loadLibrary()
      })
      .catch((e) => ask.current === mine && setEditError(message(e)))
      .finally(() => setMaking(false))
  }

  /** "Make it": the ONE place the hub is asked to cut or add. The typed text goes to Rust, which reads it and refuses a bad number. */
  const makeMesh = (name: string, draft: MeshDraft) => {
    if (!chosen || looking || making || checking || fusing || combining || importing) return
    const mine = ++ask.current
    setCombining(true)
    setMeshError(null)
    api
      .meshcombineMake(chosen.id, chosen.name, name, draft)
      .then((d) => {
        if (ask.current !== mine) return
        setMeshDone(d)
        // What is on screen is now the NEW model, so a further change applies to it; what was read of the old one is stale.
        setChosen(d.saved)
        setView(null)
        setViewError(null)
        setEditError(null)
        setDone(null)
        clearFuse()
        // The new model is in the Library now: show it there.
        loadLibrary()
      })
      .catch((e) => ask.current === mine && setMeshError(message(e)))
      .finally(() => setCombining(false))
  }

  /** "Make printable": the ONE place the hub is asked to turn a STEP file into an STL. It saves a NEW Library model beside the
   *  STEP file, which is never written; the new model is then chosen and shown (not read: looking inside is a click of its own). */
  const makePrintable = (step: ModelChoice) => {
    if (importingNow.current || working) return
    importingNow.current = true
    const mine = ++ask.current
    setImporting(step.id)
    setStepError(null)
    api
      .modelworkFromStep(step.id, step.name)
      .then((d) => {
        if (ask.current !== mine) return
        setMeshDone(d)
        setChosen(d.saved)
        setView(null)
        setViewError(null)
        setEditError(null)
        setDone(null)
        setMeshError(null)
        clearFuse()
        loadLibrary()
      })
      .catch((e) => ask.current === mine && setStepError(message(e)))
      .finally(() => {
        importingNow.current = false
        setImporting(null)
      })
  }

  return (
    <>
      <div className="page-head">
        <h1 className="pp-large-title" style={{ margin: 0 }}>
          Models
        </h1>
        {lib && <span className="pp-caption muted">{lib.countText}</span>}
      </div>

      <Lists />

      {libError && (
        <div className="notice bad" role="alert" data-testid="model-library-error">
          <div className="pp-headline">Your Library isn't available</div>
          <div className="pp-body selectable" style={{ marginTop: 6 }}>
            {libError}
          </div>
          <div style={{ marginTop: 10 }}>
            <button className="secondary" onClick={loadLibrary}>
              Try again
            </button>
          </div>
        </div>
      )}

      {lib?.empty && (
        <div className="empty" data-testid="model-library-empty">
          <h2 className="pp-title">{lib.empty.title}</h2>
          <p className="pp-body muted">{lib.empty.message}</p>
        </div>
      )}

      {lib && (lib.models.length > 0 || lib.stepFiles.length > 0) && (
        <div className="mw-layout">
          <div className="stack mw-list" data-testid="model-list">
            {lib.models.map((m) => (
              <div key={m.id} className="model-row">
                <button
                  className="choice"
                  aria-pressed={chosen?.id === m.id}
                  aria-current={openModel === m.id && chosen?.id !== m.id ? 'true' : undefined}
                  // "CAD options" on a file view lands here on that model: it is brought into view and marked, and reading
                  // it still waits for his click, because looking inside a model is heavy work on the hub's Mac.
                  ref={openModel === m.id ? (el) => el?.scrollIntoView({ block: 'center' }) : undefined}
                  disabled={m.problem !== null || working}
                  data-testid={`model-${m.id}`}
                  onClick={() => lookInside(m)}
                >
                  <span>
                    <span className="pp-body-medium selectable">{m.name}</span>
                    {m.format && <span className="pp-caption-semi muted"> · {m.format}</span>}
                    <br />
                    <span className="pp-caption muted">{m.problem ?? m.detail}</span>
                  </span>
                </button>
                  <AddTo testId={`model-addto-${m.id}`} queue={{ libraryId: m.id }} list={{ libraryId: m.id }} />
              </div>
            ))}
            {lib.stepFiles.length > 0 && pick && (
              <div className="stack" data-testid="step-files">
                <div className="pp-caption-semi muted">{pick.stepSection}</div>
                <div className="pp-caption muted selectable">{pick.stepWords}</div>
                {lib.stepFiles.map((f) => (
                  <div key={f.id} className="model-row">
                    <div className="choice" data-testid={`step-${f.id}`}>
                      <span>
                        <span className="pp-body-medium selectable">{f.name}</span>
                        <br />
                        <span className="pp-caption muted">{f.detail}</span>
                      </span>
                    </div>
                    {importing === f.id ? (
                      <span className="spinner" data-testid={`step-working-${f.id}`} />
                    ) : (
                      <button className="secondary" disabled={working} onClick={() => makePrintable(f)} data-testid={`step-make-${f.id}`}>
                        {pick.stepButton}
                      </button>
                    )}
                  </div>
                ))}
                {importing && (
                  <div className="pp-caption muted" data-testid="step-working">
                    {pick.stepWorking}
                  </div>
                )}
                {stepError && (
                  <div className="notice bad pp-body selectable" role="alert" data-testid="step-error">
                    {stepError}
                  </div>
                )}
              </div>
            )}
            {lib.designs.length > 0 && onOpenDesign && <LibraryDesigns designs={lib.designs} onOpen={onOpenDesign} />}
            {lib.othersNote && <div className="pp-caption muted">{lib.othersNote}</div>}
            {lib.unreadableNote && <div className="pp-caption tone-warning">{lib.unreadableNote}</div>}
          </div>

          <div className="mw-detail">
            {!chosen && <div className="pp-body muted">Choose a model to see what is inside it.</div>}
            {!chosen && openModel && lib.models.some((m) => m.id === openModel) && (
              <div className="pp-caption muted" data-testid="model-opened-from-viewer">
                The model you were looking at is marked in the list. Choose it to look inside and change it.
              </div>
            )}
            {chosen && printedLabel && chosen.id === initialModel?.id && (
              <div className="row-between" data-testid="model-heading">
                <span className="pp-headline selectable">{chosen.name}</span>
                <span className="pp-caption-semi muted" data-testid="printed-at">
                  {printedLabel}
                </span>
              </div>
            )}
            {chosen && chosen.path && (
              <div>
                <ViewButton gcode={false} onClick={() => setViewing(true)} testId="model-open-viewer" />
              </div>
            )}
            {chosen && chosen.path && pick && (
              <div>
                <button
                  className="secondary"
                  aria-pressed={measureFor === chosen.id}
                  onClick={() => setMeasureFor(measureFor === chosen.id ? null : chosen.id)}
                  data-testid="model-measure-open"
                >
                  {pick.measureButton}
                </button>
              </div>
            )}
            {chosen && chosen.path && pick && measureFor === chosen.id && <ModelMeasure key={`measure-${chosen.id}`} model={chosen} words={pick} />}
            {viewing && chosen && (
              <ViewerSheet
                source={{ kind: 'path', path: chosen.path, name: chosen.name }}
                onClose={() => setViewing(false)}
                onGo={onGo}
              />
            )}
            {looking && (
              <div className="card detail-card" data-testid="model-looking">
                <span className="spinner" /> Opening {chosen?.name}… Your Mac is reading it, and a big model can take a minute or two. You can keep using the rest of the app.
              </div>
            )}
            {viewError && (
              <div className="notice bad pp-body selectable" role="alert" data-testid="model-inspect-error">
                {viewError}
              </div>
            )}
            {meshDone && <MeshDoneCard d={meshDone} />}
            {chosen && (
              <MeshCombine
                key={`mesh-${chosen.id}`}
                tools={lib.models.filter((m) => m.problem === null && m.id !== chosen.id)}
                busy={working}
                working={combining}
                error={meshError}
                onMake={makeMesh}
              />
            )}
            {done && (
              <div className="notice good" data-testid="model-edit-done">
                <div className="pp-headline">{done.title}</div>
                <div className="pp-body selectable" style={{ marginTop: 6 }}>
                  {done.text}
                </div>
                {done.lines.map((l, i) => (
                  <div key={i} className="pp-body selectable" style={{ marginTop: 8 }}>
                    {l.text}
                    {l.warnings.map((w, j) => (
                      <div key={j} className="pp-caption tone-warning selectable">
                        {w}
                      </div>
                    ))}
                  </div>
                ))}
              </div>
            )}
            {view && <Inspection v={view} />}
            {view && chosen && (
              <LoosePieces
                key={`loose-${chosen.id}`}
                checking={checking || combining}
                fusing={fusing}
                found={found}
                error={foundError}
                fused={fused}
                fuseError={fuseError}
                onCheck={checkLoose}
                onFuse={fuseThem}
              />
            )}
            {view?.edit && <EditForm key={chosen?.id ?? 'none'} form={view.edit} busy={making || checking || fusing || combining} error={editError} onMake={make} />}
            {view && !view.edit && view.cannotEdit && (
              <div className="pp-caption muted selectable" data-testid="model-cannot-edit">
                {view.cannotEdit}
              </div>
            )}
          </div>
        </div>
      )}
    </>
  )
}
