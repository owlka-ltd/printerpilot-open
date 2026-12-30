// THE 3D VIEWER AND THE LAYER PREVIEW, opened from every file view (Files, Models, Queue, and a finished slice).
// Port of the phone's ModelViewerView + LayerPreviewView, with FileTools' "Slicer settings" / "CAD options" bar beside it.
//
// Every request, check and sentence is Rust's (`viewer.rs`); this file holds what is on screen and hands numbers to
// `scene3d.ts`, which draws with WebGL. When WebGL cannot start, or there is nothing to draw, it says so in words:
// a blank canvas is never the answer.

import { createContext, useContext, useEffect, useMemo, useRef, useState } from 'react'
import {
  api,
  message,
  type FileRow,
  type ViewerColourPlan,
  type ViewerLayers,
  type ViewerLayerTarget,
  type ViewerLiveLayer,
  type ViewerExtent,
  type ViewerModel,
  type ViewerModelTarget,
  type ViewerOpen,
  type ViewerRail,
  type ViewerReading,
  type ViewerSource,
  type ViewerStage,
  type ViewerTools,
  type ViewerWindow,
} from './api'
import Slice from './Slice'
import { LayerRail } from './LayerRail'
import { colourMap, Legend, schemeById, SchemePicker } from './LayerColours'
import { copiesView, parsePlateLayout, frameCopies, type PlateLayout, type PlateRef } from './plateLayout'
import * as Colours from './viewerColours'
import { CopiesBar } from './ViewerCopies'
import { isModelPath } from './modelResolver'
import { nextAsk } from './layerWindows'

/** Where "CAD options" goes: the Models screen on one Library model, or Make to design a new shape. */
export type GoTo = (screen: 'models' | 'make', modelId?: string) => void

/** The app's own route for "CAD options", so a screen deep inside another (Make's Prepare flow) need not pass it down. */
export const ViewerGo = createContext<GoTo | undefined>(undefined)

const REMEMBERED = 'viewer.lastPrinterId'
const remembered = () => {
  try {
    return localStorage.getItem(REMEMBERED)
  } catch {
    return null
  }
}

const memory = (): Colours.Store | null => {
  try {
    return localStorage
  } catch {
    return null
  }
}

type Engine = typeof import('./scene3d')

/** The scene, made once per canvas. `failed` is true when WebGL would not start. */
export function useStage(host: React.RefObject<HTMLDivElement | null>) {
  const [stage, setStage] = useState<import('./scene3d').Stage3D | null>(null)
  const [engine, setEngine] = useState<Engine | null>(null)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    let live = true
    let made: import('./scene3d').Stage3D | null = null
    import('./scene3d')
      .then((e) => {
        if (!live || !host.current) return
        try {
          made = new e.Stage3D(host.current)
          setEngine(e)
          setStage(made)
        } catch {
          setFailed(true)
        }
      })
      .catch(() => live && setFailed(true))
    return () => {
      live = false
      made?.dispose()
    }
  }, [host])
  return { stage, engine, failed }
}

export function Canvas({
  hostRef,
  failed,
  noWebgl,
  busy,
  progress = null,
  overlay,
}: {
  hostRef: React.RefObject<HTMLDivElement | null>
  failed: boolean
  noWebgl: string
  busy: string | null
  /** 0 to 1 while the hub reads a big file; null for a spinner alone. */
  progress?: number | null
  overlay?: React.ReactNode
}) {
  return (
    <div className="viewer-canvas" data-testid="viewer-canvas">
      {failed ? (
        <div className="viewer-say pp-body selectable" role="alert" data-testid="viewer-no-webgl">
          {noWebgl}
        </div>
      ) : (
        <div ref={hostRef} className="viewer-host" />
      )}
      {busy && (
        <div className="viewer-busy pp-caption">
          <span className="spinner" /> {busy}
          {progress !== null && <progress max={1} value={progress} aria-label={busy} data-testid="viewer-reading-bar" />}
        </div>
      )}
      {overlay}
    </div>
  )
}


// ------------------------------------------------------------------------------------------ Customize colours

function Swatches({ list, onPick, testId }: { list: { hex: string; name: string }[]; onPick: (hex: string) => void; testId: string }) {
  return (
    <div className="viewer-swatches" data-testid={testId}>
      {list.map((w) => (
        <button key={w.hex + w.name} className="viewer-swatch" title={`${w.name} ${w.hex}`} aria-label={`${w.name} ${w.hex}`} onClick={() => onPick(w.hex)}>
          <span className="viewer-dot" style={{ background: w.hex }} />
          <span className="pp-micro">{w.name}</span>
        </button>
      ))}
    </div>
  )
}

/** Bambu Handy's "Customize colours": left, "file colour -> chosen colour" per part; right, what to choose from. It only
 *  changes what is drawn. Edits show live; Close puts back what was confirmed, Confirm keeps (and remembers) them. */
function ColourPanel({
  parts,
  plan,
  edit,
  onEdit,
  onConfirm,
  onClose,
}: {
  parts: { fileColour: string | null; label: string; hex: string }[]
  plan: ViewerColourPlan
  edit: Colours.ColourEdit
  onEdit: (e: Colours.ColourEdit) => void
  onConfirm: () => void
  onClose: () => void
}) {
  const [row, setRow] = useState(0)
  const shown = Colours.resolved(parts.map((p) => p.fileColour), edit, plan.defaults)
  const pick = (hex: string) => onEdit(Colours.setChoice(edit, row, hex))
  return (
    <div className="card viewer-colours stack" role="group" aria-label="Customize colours" data-testid="viewer-colour-panel">
      <div className="row-between">
        <div className="pp-body-medium">Customize colours</div>
        <button className="secondary" onClick={onClose} data-testid="viewer-colour-close">
          Close
        </button>
      </div>
      <div className="viewer-colour-cols">
        <div className="viewer-colour-rows" data-testid="viewer-colour-rows">
          {parts.map((p, i) => (
            <button key={i} className="viewer-legend-row as-button viewer-colour-row" aria-pressed={row === i} onClick={() => setRow(i)} data-testid={`viewer-colour-row-${i}`}>
              <span className="viewer-dot" style={{ background: p.hex }} />
              <span className="pp-caption">{p.label}</span>
              <span className="viewer-dot" style={{ background: shown[i] ?? p.hex }} data-testid={`viewer-colour-chosen-${i}`} data-hex={shown[i] ?? p.hex} />
            </button>
          ))}
        </div>
        <div className="viewer-colour-choices">
          {plan.loaded.length > 0 && (
            <>
              <div className="pp-micro muted">LOADED IN {(plan.printerName ?? 'YOUR PRINTER').toUpperCase()}</div>
              <Swatches list={plan.loaded} onPick={pick} testId="viewer-colour-loaded" />
            </>
          )}
          {plan.library.length > 0 && (
            <>
              <div className="pp-micro muted">FILAMENT LIBRARY</div>
              <Swatches list={plan.library} onPick={pick} testId="viewer-colour-library" />
            </>
          )}
          <div className="pp-micro muted">TRY OTHER COLOUR</div>
          <Swatches list={plan.palette} onPick={pick} testId="viewer-colour-palette" />
        </div>
      </div>
      <div className="pp-caption muted">This only changes the picture. The file and the print are not changed.</div>
      <div className="viewer-colour-actions">
        <button className="secondary" disabled={!Colours.isChanged(edit)} onClick={() => onEdit(Colours.reset())} data-testid="viewer-colour-reset">
          Reset
        </button>
        <button onClick={onConfirm} data-testid="viewer-colour-confirm">
          Confirm
        </button>
      </div>
    </div>
  )
}

// ------------------------------------------------------------------------------------------ the model

function ModelPane({
  target,
  printerId,
  noWebgl,
  plateOf,
  onPrinter,
}: {
  target: ViewerModelTarget
  printerId: string | null
  noWebgl: string
  plateOf?: PlateRef
  /** Told which printer's plate is shown (and the model's size), for the copies control above. */
  onPrinter?: (p: { id: string | null; name: string | null; extent: ViewerExtent | null }) => void
}) {
  const host = useRef<HTMLDivElement | null>(null)
  const { stage, failed } = useStage(host)
  const [model, setModel] = useState<ViewerModel | null>(null)
  const [plate, setPlate] = useState<ViewerStage | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [switching, setSwitching] = useState(false)
  // Handy's colours: the default for each part and the swatches on offer, what he changed it to, and what he last confirmed.
  const [plan, setPlan] = useState<ViewerColourPlan | null>(null)
  const [edit, setEdit] = useState<Colours.ColourEdit>({})
  const confirmed = useRef<Colours.ColourEdit>({})
  const [colouring, setColouring] = useState(false)
  const fileKey = target.path ?? target.adaptJob ?? target.name
  // A print with several objects on its plate: where each copy sits. Any failure, an older hub or a single object leaves
  // the viewer drawing the model once, as it always did.
  const [layout, setLayout] = useState<PlateLayout | null>(null)
  useEffect(() => {
    if (!plateOf) return
    let live = true
    let timer: ReturnType<typeof setTimeout> | undefined
    setLayout(null)
    // A dropped or slow answer is asked again (three more times): one failed request must not turn sixteen copies into one.
    const ask = (retriesLeft: number) =>
      api
        .plateLayout(plateOf.printerId, plateOf.file, plateOf.startedAt ?? null)
        .then((raw) => live && setLayout(parsePlateLayout(raw)))
        .catch(() => {
          if (live && retriesLeft > 0) timer = setTimeout(() => ask(retriesLeft - 1), 1500)
        })
    ask(3)
    return () => {
      live = false
      if (timer) clearTimeout(timer)
    }
  }, [plateOf?.printerId, plateOf?.file, plateOf?.startedAt])
  const copies = useMemo(
    () => copiesView(layout, plate?.plate ? { width: plate.plate.width, depth: plate.plate.depth } : null, model?.extent ?? null),
    [layout, plate, model],
  )

  useEffect(() => {
    let live = true
    setModel(null)
    setPlan(null)
    setColouring(false)
    setError(null)
    api
      .viewerModel(target, printerId, remembered())
      .then((m) => {
        if (!live) return
        setModel(m)
        setPlate(m.stage)
        setPlan(m.colours)
      })
      .catch((e) => live && setError(message(e)))
    return () => {
      live = false
    }
  }, [target.path, target.adaptJob, printerId])

  const shownPrinter = plate?.printerId ?? null
  useEffect(() => {
    if (!model) return
    onPrinter?.({ id: shownPrinter, name: model.printers.find((p) => p.id === shownPrinter)?.name ?? null, extent: model.extent ?? null })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shownPrinter, model])

  const fileColours = useMemo(() => (model?.parts ?? []).map((p) => p.fileColour), [model])
  // His remembered choice for THIS file on THIS printer comes back whenever the printer's plan does.
  useEffect(() => {
    if (!plan) return
    const mem = memory()
    const e = mem && plan.printerId ? Colours.load(mem, fileKey, plan.printerId, fileColours) : {}
    confirmed.current = e
    setEdit(e)
  }, [plan, fileKey, fileColours])

  // What is drawn: his choice, else the plan's default for the part, else the file's own colour.
  const drawn = useMemo(() => {
    if (!model) return []
    const r = Colours.resolved(fileColours, edit, plan?.defaults)
    return model.parts.map((p, i) => ({ ...p, hex: r[i] ?? p.hex }))
  }, [model, plan, edit, fileColours])
  const drawnKey = drawn.map((p) => p.hex).join(',')

  // The plate and the camera, when the model or the plate changes (a recolour must not move the camera).
  useEffect(() => {
    if (!stage || !model || !plate || model.problem) return
    // Drawing the copies as sliced: they already fit the plate, so no red "too big" rim, and the camera holds them all.
    stage.setPlate(copies && plate.plate ? { ...plate.plate, tooBig: false } : plate.plate, plate.camera.sceneRadius)
    stage.setCamera(copies ? frameCopies(plate.camera, copies.radius) : plate.camera)
  }, [stage, model, plate, copies])

  // The model, again whenever a colour changes.
  useEffect(() => {
    if (!stage || !model || !plate || model.problem) return
    if (copies) stage.setCopies(drawn, model.extent, copies.instances, copies.bed)
    else stage.setModel(drawn, plate.placement.holder, plate.placement.turn)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stage, model, plate, drawnKey, copies])

  const confirm = () => {
    const mem = memory()
    if (mem && plan?.printerId) Colours.save(mem, edit, fileKey, plan.printerId, fileColours)
    confirmed.current = edit
    setColouring(false)
  }
  const closeColours = () => {
    setEdit(confirmed.current)
    setColouring(false)
  }

  const choose = (id: string) => {
    if (!model || !id) return
    try {
      localStorage.setItem(REMEMBERED, id)
    } catch {
      /* not remembered: still used now */
    }
    setSwitching(true)
    setColouring(false)
    api
      .viewerColours(id, fileColours)
      .then(setPlan)
      .catch((e) => setError(message(e)))
    api
      .viewerStage(id, model.extent, model.coloursNeeded)
      .then(setPlate)
      .catch((e) => setError(message(e)))
      .finally(() => setSwitching(false))
  }

  if (error && !model) {
    return (
      <div className="notice bad pp-body selectable" role="alert" data-testid="viewer-model-error">
        {error}
      </div>
    )
  }
  if (model?.problem) {
    return (
      <div className="notice bad pp-body selectable" role="alert" data-testid="viewer-model-problem">
        {model.problem}
      </div>
    )
  }

  return (
    <div className="viewer-pane">
      <Canvas
        hostRef={host}
        failed={failed}
        noWebgl={noWebgl}
        busy={!model ? 'Your Mac is reading the model…' : switching ? 'Changing printer…' : null}
        overlay={
          stage && model ? (
            <button className="secondary viewer-reset" onClick={() => stage.resetView()} data-testid="viewer-reset">
              Reset view
            </button>
          ) : null
        }
      />
      {model && plate && (
        <div className="viewer-side">
          <label className="pp-caption muted" htmlFor="viewer-printer">
            Plate
          </label>
          <select
            id="viewer-printer"
            value={plate.printerId ?? ''}
            onChange={(e) => choose(e.target.value)}
            disabled={switching}
            data-testid="viewer-printer"
          >
            <option value="">{model.printers.length === 0 ? 'No printers yet' : 'Choose a printer…'}</option>
            {model.printers.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
          {plate.plate && <div className="pp-caption muted">{plate.plate.sentence}</div>}
          {plate.bedNote && <div className="pp-caption muted selectable">{plate.bedNote}</div>}
          {copies && (
            <div className="pp-caption muted selectable" data-testid="viewer-copies">
              {copies.sentence}
            </div>
          )}
          {!copies && plate.fitSentence && (
            <div className={`pp-caption selectable ${plate.plate?.tooBig ? 'bad-text' : 'muted'}`} data-testid="viewer-fit">
              {plate.fitSentence}
            </div>
          )}
          {plate.colourSentence && <div className="pp-caption tone-warning selectable">{plate.colourSentence}</div>}
          {model.sizeText && <div className="pp-caption muted">Size {model.sizeText}</div>}
          {model.simplified && <div className="pp-caption muted">{model.simplified}</div>}
          {model.leftOut && <div className="pp-caption tone-warning">{model.leftOut}</div>}
          {error && <div className="pp-caption bad-text selectable">{error}</div>}
          <div className="viewer-legend" data-testid="viewer-parts">
            {model.parts.map((p, i) => (
              <div key={i} className="viewer-legend-row">
                <span className="viewer-dot" style={{ background: drawn[i]?.hex ?? p.hex }} />
                <span className="pp-caption">{p.label}</span>
              </div>
            ))}
          </div>
          {plan && (
            <button className="secondary" aria-pressed={colouring} onClick={() => (colouring ? closeColours() : setColouring(true))} data-testid="viewer-colours">
              Colours
            </button>
          )}
          {plan && colouring && (
            <ColourPanel parts={model.parts} plan={plan} edit={edit} onEdit={setEdit} onConfirm={confirm} onClose={closeColours} />
          )}
        </div>
      )}
    </div>
  )
}

// ------------------------------------------------------------------------------------------ the layers

/** Follow a printer while it prints this file (Mainsail's live view): the printer and the file name it reports. */
export interface LiveFollow {
  printerId: string
  file: string
}
/** How often the live view asks the printer which layer it is on (the phone's `livePollInterval`). */
export const LIVE_LAYER_MS = 3000

function LayersPane({ target, noWebgl, live, firstScheme }: { target: ViewerLayerTarget; noWebgl: string; live?: LiveFollow | null; firstScheme?: string }) {
  const host = useRef<HTMLDivElement | null>(null)
  const { stage, engine, failed } = useStage(host)
  const [view, setView] = useState<ViewerLayers | null>(null)
  const [error, setError] = useState<string | null>(null)
  // While the hub reads a big file in the background: how far it has got. Rust decides when to ask again and when to give up.
  const [reading, setReading] = useState<ViewerReading | null>(null)
  // Filament colour first where the opener asks for it (a print or a file on a printer); line type is one pick away.
  const [schemeId, setSchemeId] = useState(firstScheme ?? 'lineType')
  const [liveAt, setLiveAt] = useState<ViewerLiveLayer | null>(null)
  const [travel, setTravel] = useState(false)
  const [loaded, setLoaded] = useState(0)
  const [loading, setLoading] = useState<string | null>(null)
  const [stillLoading, setStillLoading] = useState<string | null>(null)
  const [notes, setNotes] = useState<string[]>([])
  const [problem, setProblem] = useState<string | null>(null)
  // The rail's two handles (1-based), "This layer only", and what Rust last said about them.
  const [low, setLow] = useState(1)
  const [layer, setLayer] = useState(1)
  const [single, setSingle] = useState(false)
  const [rail, setRail] = useState<ViewerRail | null>(null)
  const [follow, setFollow] = useState(true)
  const [only, setOnly] = useState<number | null>(null)
  const [drawn, setDrawn] = useState<ReadonlySet<number>>(new Set())
  const [jumpText, setJumpText] = useState('')
  const meshes = useRef<import('./scene3d').LayerMeshes | null>(null)
  const railSeq = useRef(0)
  const scheme = view ? schemeById(view.schemes, schemeId) : undefined
  // The scheme as it is NOW, for the loading loop: each window rebuilds every layer, so one captured when the load began
  // would repaint the layers in the old colours after he switched while it was still loading.
  const schemeNow = useRef(scheme)
  schemeNow.current = scheme

  useEffect(() => {
    let live = true
    let timer: ReturnType<typeof setTimeout> | undefined
    setView(null)
    setError(null)
    setReading(null)
    const ask = () =>
      api
        .viewerLayers(target)
        .then((v) => {
          if (!live) return
          if (v.reading) {
            setReading(v.reading)
            timer = setTimeout(ask, v.reading.retryMs)
          } else {
            setReading(null)
            setView(v)
          }
        })
        .catch((e) => live && setError(message(e)))
    ask()
    return () => {
      live = false
      if (timer) clearTimeout(timer)
    }
  }, [target.path, target.job])

  // Move the handles. Shown at once, then corrected by Rust (the bottom handle cannot pass the top one); a late answer to an
  // older move is ignored.
  const moveRail = (l: number, h: number, s: boolean) => {
    setLow(l)
    setLayer(h)
    setSingle(s)
    const id = ++railSeq.current
    api
      .viewerRail(target, l, h, s)
      .then((r) => {
        if (id !== railSeq.current) return
        setRail(r)
        setLow(r.low)
        setLayer(r.layer)
        setSingle(r.single)
      })
      .catch(() => {})
  }

  // The rail's words as soon as the print is known: both handles at the ends (the whole print), as the phone opens.
  useEffect(() => {
    if (view) moveRail(1, view.layerCount, false)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [view])

  // Load every window, drawing as each arrives. Starts again when travel moves are switched on or off.
  useEffect(() => {
    if (!stage || !engine || !view) return
    let live = true
    let timer: ReturnType<typeof setTimeout> | undefined
    const m = new engine.LayerMeshes(view.layerCount, view.stride)
    meshes.current?.dispose()
    meshes.current = m
    stage.setPlate(view.plate, view.camera.sceneRadius)
    stage.setLayers(m)
    stage.setCamera(view.camera)
    setNotes([])
    setProblem(null)
    setLoaded(0)
    setFollow(true)
    setLow(1)
    setSingle(false)
    ;(async () => {
      let from: number | null = 1
      let part = 0
      let got = 0
      while (from !== null && live) {
        setLoading(got === 0 ? 'Reading the layers…' : null)
        const w: ViewerWindow | null = await api.viewerLayerWindow(target, from, got, travel, part).catch((e) => {
          if (live) setProblem(message(e))
          return null
        })
        if (!w || !live) break
        if (w.reading) {
          // The hub is still reading the file: say how far, and ask for the same window again.
          setReading(w.reading)
          await new Promise((done) => (timer = setTimeout(done, w.reading!.retryMs)))
          continue
        }
        setReading(null)
        m.add(w.segments, w.layerStarts)
        const s = schemeNow.current
        if (s) m.build(s.field, colourMap(s, view.travel, view.wipe))
        setDrawn(new Set(m.keys()))
        got = w.loaded
        setLoaded(got)
        setLoading(w.loadingText || null)
        setStillLoading(w.stillLoading)
        if (w.notes.length) setNotes((n) => [...new Set([...n, ...w.notes])])
        if (w.problem) setProblem(w.problem)
        stage.request()
        const go = nextAsk(w)
        from = go ? go.from : null
        part = go ? go.part : 0
      }
      if (live) setLoading(null)
    })()
    return () => {
      live = false
      if (timer) clearTimeout(timer)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stage, engine, view, travel])

  // Recolour without reloading: the segments already here carry a key for every scheme, so this asks the hub for nothing.
  useEffect(() => {
    if (!view || !scheme || !meshes.current || loaded === 0) return
    meshes.current.build(scheme.field, colourMap(scheme, view.travel, view.wipe))
    setDrawn(new Set(meshes.current.keys()))
    setOnly(null)
    stage?.request()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [schemeId])

  // LIVE: ask the printer which layer it is on, every few seconds, for as long as the view is open.
  useEffect(() => {
    if (!live || !view) return
    let alive = true
    const ask = () =>
      api
        .viewerLiveLayer(live.printerId, live.file, view.layerCount)
        .then((l) => alive && setLiveAt(l))
        .catch((e) => alive && setLiveAt((cur) => (cur?.layer ? cur : { layer: null, sentence: null, note: `Couldn\u2019t ask the printer where it is. ${message(e)}` })))
    void ask()
    const t = setInterval(ask, LIVE_LAYER_MS)
    return () => {
      alive = false
      clearInterval(t)
    }
  }, [live?.printerId, live?.file, view])

  // While loading, the view follows the top of what has arrived; following a print, the layer printing now. Either way,
  // only until he moves a handle himself ("Follow the print" brings it back).
  const liveLayer = liveAt?.layer ?? null
  useEffect(() => {
    if (!follow) return
    // The layer printing now, even before every window has arrived: the rail says where the printer is, and the picture
    // fills in up to it as the layers load.
    if (live && liveLayer) moveRail(1, liveLayer, false)
    else if (loaded > 0) moveRail(low, loaded, single)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loaded, follow, liveLayer])

  useEffect(() => {
    meshes.current?.showUpTo(layer)
    meshes.current?.setLowCut(rail?.clipLow ?? null)
    stage?.request()
  }, [layer, rail, loaded, stage, schemeId])

  useEffect(() => {
    meshes.current?.isolate(only)
    stage?.request()
  }, [only, stage, loaded])

  if (error) {
    return (
      <div className="notice bad pp-body selectable" role="alert" data-testid="viewer-layers-error">
        {error}
      </div>
    )
  }

  const row = view?.layers[layer - 1]
  const go = (n: number) => {
    setFollow(false)
    moveRail(low, Math.min(Math.max(n, 1), view?.layerCount ?? 1), single)
  }
  const busy = reading ? reading.text : !view ? 'Your Mac is reading the slice…' : loading

  return (
    <div className="viewer-pane">
      <Canvas
        hostRef={host}
        failed={failed}
        noWebgl={noWebgl}
        busy={busy}
        progress={reading?.progress ?? null}
        overlay={
          view && !failed ? (
            <>
              <LayerRail
                count={view.layerCount}
                low={low}
                layer={layer}
                single={single}
                top={row?.top ?? ''}
                bottom={row?.bottom ?? ''}
                lowLabel={rail?.lowLabel ?? `Lowest layer shown: ${low}`}
                highLabel={rail?.highLabel ?? `Highest layer shown: ${layer}`}
                onChange={(l, h) => {
                  setFollow(false)
                  moveRail(l, h, single)
                }}
              />
              {stage && (
                <button className="secondary viewer-reset" onClick={() => stage.resetView()}>
                  Reset view
                </button>
              )}
            </>
          ) : null
        }
      />
      {!view && reading?.reason && (
        <div className="viewer-side">
          <div className="pp-caption muted selectable" data-testid="viewer-reading-reason">
            {reading.reason}
          </div>
        </div>
      )}
      {view && scheme && (
        <div className="viewer-side">
          {live && (
            <div className="viewer-live" data-testid="layers-live">
              <div className="row-between">
                <span className="pp-micro">
                  <i className={`viewer-live-dot${liveLayer ? ' on' : ''}`} /> {liveLayer ? 'LIVE' : 'NOT PRINTING'}
                </span>
                {liveLayer && !follow && (
                  <button className="secondary sm" onClick={() => setFollow(true)} data-testid="layers-follow">
                    Follow the print
                  </button>
                )}
              </div>
              {liveAt?.sentence && (
                <div className="pp-body-medium" data-testid="layers-live-sentence">
                  {liveAt.sentence}
                </div>
              )}
              {!liveAt && <div className="pp-caption muted">Asking the printer where it is…</div>}
              {liveAt?.note && <div className="pp-caption muted selectable">{liveAt.note}</div>}
            </div>
          )}
          <div className="viewer-step">
            <button className="secondary" aria-label="One layer down" disabled={layer <= 1} onClick={() => go(layer - 1)}>
              −
            </button>
            <div className="pp-caption viewer-step-sentence" data-testid="viewer-layer-sentence">
              {rail?.sentence ?? row?.sentence}
            </div>
            <button className="secondary" aria-label="One layer up" disabled={layer >= view.layerCount} onClick={() => go(layer + 1)}>
              +
            </button>
          </div>
          {rail?.band && (
            <div className="pp-caption muted" data-testid="viewer-layer-band">
              {rail.band}
            </div>
          )}
          {rail?.time && (
            <div className="pp-caption" data-testid="viewer-layer-time">
              {rail.time}
            </div>
          )}
          <label className="pp-caption viewer-check">
            <input
              type="checkbox"
              checked={single}
              onChange={(e) => {
                setFollow(false)
                moveRail(low, layer, e.target.checked)
              }}
              data-testid="viewer-layer-only"
            />{' '}
            {rail?.onlyLabel ?? 'This layer only'}
          </label>
          {layer > loaded && loaded > 0 && stillLoading && <div className="pp-caption muted">{stillLoading}</div>}
          <form
            className="viewer-jump"
            onSubmit={(e) => {
              e.preventDefault()
              api.viewerJump(jumpText, view.layerCount).then((n) => n !== null && go(n))
            }}
          >
            <input value={jumpText} onChange={(e) => setJumpText(e.target.value)} placeholder="Go to layer" aria-label="Go to layer" />
            <button className="secondary" type="submit">
              Go
            </button>
          </form>
          <SchemePicker
            schemes={view.schemes}
            value={scheme.id}
            onPick={(id) => {
              setSchemeId(id)
            }}
          />
          {view.hasTravel && (
            <label className="pp-caption viewer-check">
              <input type="checkbox" checked={travel} onChange={(e) => setTravel(e.target.checked)} /> Show travel moves
            </label>
          )}
          <Legend scheme={scheme} drawn={drawn} only={only} onOnly={setOnly} extra={travel ? [view.travel, view.wipe] : []} />
          {view.plate ? (
            <div className="pp-caption muted">{view.plate.sentence}</div>
          ) : (
            view.bedNote && <div className="pp-caption muted">{view.bedNote}</div>
          )}
          {[...view.notes, ...notes].map((n) => (
            <div key={n} className="pp-caption muted selectable">
              {n}
            </div>
          ))}
          {problem && (
            <div className="pp-caption bad-text selectable" role="alert">
              {problem}
            </div>
          )}
        </div>
      )}
    </div>
  )
}

// ------------------------------------------------------------------------------------------ the tools bar

function ToolsBar({ tools, onGo }: { tools: ViewerTools; onGo?: GoTo }) {
  const [open, setOpen] = useState<'slice' | 'cad' | null>(null)
  const row: FileRow | null = tools.slicePath
    ? { path: tools.slicePath, name: tools.sliceName, detail: '', kind: null, kindWord: null, hasThumbnail: false, readyToPrint: false, canSlice: true }
    : null
  return (
    <div className="viewer-tools">
      <div className="viewer-tools-row">
        <button className="secondary" aria-pressed={open === 'slice'} onClick={() => setOpen(open === 'slice' ? null : 'slice')} data-testid="viewer-tools-slicer">
          {tools.slicerLabel}
        </button>
        <button className="secondary" aria-pressed={open === 'cad'} onClick={() => setOpen(open === 'cad' ? null : 'cad')} data-testid="viewer-tools-cad">
          {tools.cadLabel}
        </button>
      </div>
      {open === 'slice' &&
        (row ? (
          <div className="card viewer-tools-panel">
            <Slice row={row} onGo={onGo} />
          </div>
        ) : (
          <div className="notice pp-body selectable">{tools.slicerNote}</div>
        ))}
      {open === 'cad' && (
        <div className="card viewer-tools-panel stack">
          <button
            className="choice"
            disabled={!tools.cadModelId || !onGo}
            onClick={() => tools.cadModelId && onGo?.('models', tools.cadModelId)}
            data-testid="viewer-cad-look"
          >
            <span>
              <span className="pp-body-medium">{tools.cadLookLabel}</span>
              {tools.cadNote && (
                <>
                  <br />
                  <span className="pp-caption muted">{tools.cadNote}</span>
                </>
              )}
            </span>
            <span aria-hidden="true">›</span>
          </button>
          <button className="choice" disabled={!onGo} onClick={() => onGo?.('make')} data-testid="viewer-cad-new">
            <span className="pp-body-medium">{tools.cadNewLabel}</span>
            <span aria-hidden="true">›</span>
          </button>
        </div>
      )}
    </div>
  )
}

// ------------------------------------------------------------------------------------------ the sheet

/** The viewer, as a sheet over whichever screen opened it. */
export function ViewerSheet({
  source,
  printerId = null,
  onClose,
  onGo,
  live = null,
  firstScheme,
}: {
  source: ViewerSource
  printerId?: string | null
  onClose: () => void
  onGo?: GoTo
  /** Follow this printer while it prints the file: opens on the layer printing now. */
  live?: LiveFollow | null
  /** The colour scheme the layers open in ("filament" for a print or a printer's file). */
  firstScheme?: string
}) {
  const [open, setOpen] = useState<ViewerOpen | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [pane, setPane] = useState<'model' | 'layers'>('model')
  // COPIES, FILL AND SIZE (review gap 7): what is shown may be a plate the hub just laid out from this model. The copies
  // control always asks from the model as opened; the plate it gets back is what is drawn and what the slicer opens on.
  const [shown, setShown] = useState<ViewerSource>(source)
  const [platePrinter, setPlatePrinter] = useState<{ id: string | null; name: string | null; extent: ViewerExtent | null }>({ id: null, name: null, extent: null })
  const baseExtent = useRef<ViewerExtent | null>(null)
  // The printer a plate was laid out for: the plate opens on it. Set only when a plate is made, so choosing a printer in
  // the model pane never makes the pane read the model again.
  const [plateFor, setPlateFor] = useState<string | null>(null)
  const sourceKey = JSON.stringify(source)
  useEffect(() => {
    setShown(source)
    setPlateFor(null)
    baseExtent.current = null
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sourceKey])
  const copiesPath = source.kind === 'path' && !source.plate && isModelPath(source.path) ? source.path : null

  useEffect(() => {
    let live = true
    api
      .viewerOpen(shown, plateFor ?? printerId)
      .then((o) => {
        if (!live) return
        setOpen(o)
        setPane(o.first)
      })
      .catch((e) => live && setError(message(e)))
    return () => {
      live = false
    }
    // The source is a fresh object on every render of the opener; its JSON is what identifies it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [JSON.stringify(shown), printerId])

  useEffect(() => {
    const esc = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      e.preventDefault() // escape.ts stands aside
      onClose()
    }
    window.addEventListener('keydown', esc)
    return () => window.removeEventListener('keydown', esc)
  }, [onClose])

  const appGo = useContext(ViewerGo)
  const outer = onGo ?? appGo
  const go: GoTo | undefined = outer
    ? (s, id) => {
        onClose()
        outer(s, id)
      }
    : undefined

  return (
    <div className="sheet-back viewer-back" role="dialog" aria-modal="true" aria-label="3D view">
      <div className="sheet viewer-sheet">
        <div className="row-between">
          <h2 className="pp-title selectable" style={{ margin: 0 }}>
            {open?.heading ?? 'Opening…'}
          </h2>
          <button className="secondary" onClick={onClose} data-testid="viewer-close">
            Close
          </button>
        </div>
        {error && (
          <div className="notice bad pp-body selectable" role="alert" style={{ marginTop: 14 }}>
            {error}
          </div>
        )}
        {open && (
          <>
            <div className="viewer-head">
              {open.model && open.layers && (
                <div className="viewer-segmented" role="tablist">
                  <button className="secondary" aria-pressed={pane === 'layers'} onClick={() => setPane('layers')} data-testid="viewer-tab-layers">
                    Layers
                  </button>
                  <button className="secondary" aria-pressed={pane === 'model'} onClick={() => setPane('model')} data-testid="viewer-tab-model">
                    Model
                  </button>
                </div>
              )}
              <ToolsBar tools={open.tools} onGo={go} />
            </div>
            {copiesPath && pane === 'model' && !open.nothing && (
              <CopiesBar
                path={copiesPath}
                printerId={platePrinter.id}
                printerName={platePrinter.name}
                extent={baseExtent.current ?? platePrinter.extent}
                onPlate={(p) => {
                  setPlateFor(platePrinter.id)
                  setShown(p ? { kind: 'path', path: p.path, name: `${source.kind === 'path' ? source.name : ''} ×${p.placed}` } : source)
                }}
              />
            )}
            {open.nothing ? (
              <div className="notice pp-body selectable" data-testid="viewer-nothing">
                {open.nothing}
              </div>
            ) : pane === 'layers' && open.layers ? (
              <LayersPane key={`l-${open.layers.path ?? open.layers.job}`} target={open.layers} noWebgl={open.noWebgl} live={live} firstScheme={firstScheme} />
            ) : open.model ? (
              <ModelPane
                key={`m-${open.model.path ?? open.model.adaptJob}`}
                target={open.model}
                printerId={plateFor ?? open.printerId}
                noWebgl={open.noWebgl}
                plateOf={source.kind === 'path' ? source.plate : undefined}
                onPrinter={(p) => {
                  if (shown.kind === 'path' && source.kind === 'path' && shown.path === source.path && p.extent) baseExtent.current = p.extent
                  setPlatePrinter(p)
                }}
              />
            ) : null}
          </>
        )}
      </div>
    </div>
  )
}

/** The button every file view carries. The words say which view it opens. */
export function ViewButton({ gcode, onClick, testId }: { gcode: boolean; onClick: () => void; testId?: string }) {
  return (
    <button className="secondary" onClick={onClick} data-testid={testId ?? 'open-viewer'}>
      {gcode ? 'See the layers' : 'View in 3D'}
    </button>
  )
}
