// The printer page's panels, the Mac mirror of the iPhone's `PrinterPanels.swift`: temperature graph, bed mesh,
// macros and system, plus the heat presets / chamber row that sit inside the Temperatures card.
// (Files on this printer is `PrinterFiles` in `StartScreen.tsx`, which shares the writer below.)
//
// Every read goes through `panel_get` and every write through `panel_command` (`panels.rs`), which is the hub's
// state-bound command route; the hub decides every safety rule. A 404 from any read means THIS PRINTER DOES NOT HAVE
// that feature: the section is hidden, never an error box. The rules (grouping, presets, answering the hub's card for a
// decision the person just confirmed in the app) are in `panels.ts` and tested there.

import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { BedMeshMap, BedMeshScaleBar, BedMeshStatsCard } from './BedMeshMap'
import {
  api,
  cardTitle,
  message,
  type BedMeshData,
  type BedMeshDisplay,
  type BedMeshPick,
  type BedMeshSource,
  type CommandCatalog,
  type CommandOutcome,
  type ConfirmCard,
  type Endstops,
  type MeshProfiles,
  type PanelAction,
  type PanelPrinter,
  type SystemInfo,
  type TempHistory,
  type TempSensor,
} from './api'
import {
  COOL,
  PRESETS,
  addLocalSample,
  endstopLine,
  localSensors,
  macroAsk,
  macroDone,
  macroGroups,
  meshColour,
  meshKey,
  meshLegend,
  meshScene,
  type MeshSceneOptions,
  MESH_HOME_VIEW,
  type MeshStats,
  type MeshView,
  meshLoadLine,
  meshStats,
  meshSummary,
  offersPresets,
  offersSaveConfig,
  presetRequests,
  sendConfirmed,
  systemRows,
  type LocalSample,
  type Preset,
} from './panels'

const POLL_MS = 5000
const SLOW_POLL_MS = 15000

// ------------------------------------------------------------------------------------------------ shared pieces

/** What the panels need to know about the printer; read again every five seconds. */
export function usePanelPrinter(printerId: string): PanelPrinter | null {
  const [info, setInfo] = useState<PanelPrinter | null>(null)
  useEffect(() => {
    let live = true
    setInfo(null)
    const tick = () =>
      api
        .panelPrinter(printerId)
        .then((x) => live && setInfo(x))
        // The last good answer stays; the page above already shows a connection problem.
        .catch(() => {})
    void tick()
    const t = setInterval(tick, POLL_MS)
    return () => {
      live = false
      clearInterval(t)
    }
  }, [printerId])
  return info
}

/** Polls one panel read. `found` false = this printer does not have it. */
function usePanelRead<T>(printerId: string, read: () => Promise<{ ok: boolean; found: boolean; body: T | null; message: string | null }>, every: number, deps: unknown[] = []) {
  const [state, setState] = useState<{ found: boolean; body: T | null; message: string | null } | null>(null)
  const [tick, setTick] = useState(0)
  const readRef = useRef(read)
  readRef.current = read
  useEffect(() => {
    let live = true
    setState(null)
    const go = () =>
      readRef
        .current()
        .then((r) => live && setState({ found: r.found, body: r.ok ? r.body : null, message: r.message }))
        .catch((e) => live && setState((s) => ({ found: true, body: s?.body ?? null, message: message(e) })))
    void go()
    const t = every > 0 ? setInterval(go, every) : undefined
    return () => {
      live = false
      if (t) clearInterval(t)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [printerId, tick, every, ...deps])
  return { state, reload: useCallback(() => setTick((n) => n + 1), []) }
}

type Banner = { tone: 'good' | 'bad' | 'warn'; text: string }
type HubCard = { action: PanelAction; args: Record<string, unknown>; token: string; card: ConfirmCard; done: string }
type Ask = { title: string; body: string; yes: string; no: string; then: () => void }

/**
 * One section's way of writing. `run` sends one request; `confirmed` = the app has just asked the person about exactly
 * this (delete, a macro that asked, save config), so the hub's card is answered at once. Otherwise the hub's own card
 * is shown, in its words. `ui` is the banner, the app's question and the hub's card.
 */
export function useWriter(printerId: string, expectState: string | undefined, onSent?: () => void) {
  const [banner, setBanner] = useState<Banner | null>(null)
  const [busy, setBusy] = useState(false)
  const [card, setCard] = useState<HubCard | null>(null)
  const [ask, setAsk] = useState<Ask | null>(null)
  const mounted = useRef(true)
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
    }
  }, [])

  const settle = (o: CommandOutcome, action: PanelAction, args: Record<string, unknown>, done: string): boolean => {
    if (!mounted.current) return false
    switch (o.kind) {
      case 'sent':
        setCard(null)
        setBanner({ tone: 'good', text: o.response ? `${done} ${o.response}` : done })
        onSent?.()
        return true
      case 'stateChanged':
        setCard(null)
        setBanner({ tone: 'warn', text: o.message })
        return false
      case 'needsConfirm':
        setCard({ action, args, token: o.token, card: o.card, done })
        return false
      case 'refused':
      case 'killSwitch':
        setCard(null)
        setBanner({ tone: 'bad', text: o.message })
        return false
    }
  }

  const run = async (action: PanelAction, args: Record<string, unknown>, done: string, opts: { confirmed?: boolean; token?: string | null } = {}): Promise<boolean> => {
    if (!expectState) {
      setBanner({ tone: 'bad', text: 'The app does not know what state the printer is in yet, so nothing was sent.' })
      return false
    }
    setBusy(true)
    setBanner(null)
    try {
      const send = (token: string | null) => api.panelCommand(printerId, expectState, action, args, token)
      const outcome = opts.token ? await send(opts.token) : opts.confirmed ? await sendConfirmed(send) : await send(null)
      return settle(outcome, action, args, done)
    } catch (e) {
      if (mounted.current) setBanner({ tone: 'bad', text: message(e) })
      return false
    } finally {
      if (mounted.current) setBusy(false)
    }
  }

  /** Several writes in order; stops at the first that does not go through. */
  const runAll = async (requests: { action: PanelAction; args: Record<string, unknown> }[], done: string) => {
    for (const [i, r] of requests.entries()) {
      if (!(await run(r.action, r.args, done, { confirmed: false }))) return
      if (i < requests.length - 1) setBanner(null)
    }
  }

  const ui: ReactNode = (
    <>
      {banner && (
        <div className={`notice ${banner.tone === 'good' ? 'good' : 'bad'} pp-body selectable`} role="status" style={{ marginTop: 8 }}>
          {banner.text}
        </div>
      )}
      {ask && (
        <div className="sheet-back" role="dialog" aria-modal="true" aria-label={ask.title}>
          <div className="sheet">
            <div className="pp-title">{ask.title}</div>
            <p className="pp-body selectable">{ask.body}</p>
            <div className="ctl-buttons">
              <button
                className="primary"
                disabled={busy}
                onClick={() => {
                  const a = ask
                  setAsk(null)
                  a.then()
                }}
              >
                {ask.yes}
              </button>
              <button className="secondary" onClick={() => setAsk(null)}>{ask.no}</button>
            </div>
          </div>
        </div>
      )}
      {card && (
        <div className="sheet-back" role="dialog" aria-modal="true" aria-label={cardTitle(card.card)}>
          <div className="sheet">
            <div className="pp-title">{cardTitle(card.card)}</div>
            {card.card.whatHappens && <p className="pp-body selectable">{card.card.whatHappens}</p>}
            {card.card.whyRisky && (
              <p className="pp-body selectable">
                <strong>Why we are asking: </strong>
                {card.card.whyRisky}
              </p>
            )}
            <div className="ctl-buttons">
              <button
                className="primary"
                disabled={busy}
                onClick={() => {
                  const c = card
                  setCard(null)
                  void run(c.action, c.args, c.done, { token: c.token })
                }}
              >
                Do it
              </button>
              <button
                className="secondary"
                onClick={() => {
                  setCard(null)
                  setBanner({ tone: 'warn', text: 'Cancelled. Nothing was sent.' })
                }}
              >
                Cancel
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  )

  return { run, runAll, busy, banner, setBanner, ui, ask: (a: Ask) => setAsk(a) }
}

export type Writer = ReturnType<typeof useWriter>

// ------------------------------------------------------------------------------------------------ temperatures

const KIND_COLOUR: Record<string, string> = {
  nozzle: 'var(--danger)',
  bed: 'var(--info-blue)',
  chamber: 'var(--mint)',
  other: 'var(--muted)',
}
const GW = 420
const GH = 170
const GPAD = { l: 40, r: 10, t: 8, b: 22 }

function TempChart({ sensors, spanLabel }: { sensors: TempSensor[]; spanLabel: string }) {
  const all = sensors.flatMap((s) => [...s.temps, ...(s.targets ?? [])]).filter((v): v is number => typeof v === 'number')
  if (all.length === 0) return <div className="pp-body muted">No readings yet.</div>
  const lo = Math.max(0, Math.floor((Math.min(...all) - 5) / 10) * 10)
  const hi = Math.max(lo + 10, Math.ceil((Math.max(...all) + 5) / 10) * 10)
  const n = Math.max(...sensors.map((s) => s.temps.length), 2)
  const px = (i: number) => GPAD.l + (i / (n - 1)) * (GW - GPAD.l - GPAD.r)
  const py = (v: number) => GH - GPAD.b - ((v - lo) / (hi - lo)) * (GH - GPAD.t - GPAD.b)
  const line = (vals: (number | null)[]) => {
    // A gap (null) breaks the line rather than drawing a slope across it.
    const parts: string[] = []
    let cur: string[] = []
    vals.forEach((v, i) => {
      if (typeof v === 'number') cur.push(`${px(i)},${py(v)}`)
      else if (cur.length) { parts.push(cur.join(' ')); cur = [] }
    })
    if (cur.length) parts.push(cur.join(' '))
    return parts
  }
  const ticks = [lo, lo + (hi - lo) / 2, hi]
  return (
    <div>
      <svg viewBox={`0 0 ${GW} ${GH}`} role="img" aria-label="Temperatures over time" className="chart-svg">
        {ticks.map((t) => (
          <g key={t}>
            <line x1={GPAD.l} x2={GW - GPAD.r} y1={py(t)} y2={py(t)} className="grid" />
            <text x={GPAD.l - 6} y={py(t) + 3} textAnchor="end" className="tick">{Math.round(t)}°</text>
          </g>
        ))}
        {sensors.map((s) => {
          const colour = KIND_COLOUR[s.kind] ?? KIND_COLOUR.other
          return (
            <g key={s.id}>
              {s.targets && line(s.targets).map((pts, i) => (
                <polyline key={`t${i}`} points={pts} fill="none" stroke={colour} strokeWidth={1} strokeDasharray="4 3" opacity={0.6} />
              ))}
              {line(s.temps).map((pts, i) => (
                <polyline key={`v${i}`} points={pts} fill="none" stroke={colour} strokeWidth={2} />
              ))}
            </g>
          )
        })}
      </svg>
      <div className="ctl-buttons">
        {sensors.map((s) => (
          <span key={s.id} className="pp-caption muted">
            <span className="swatch" style={{ background: KIND_COLOUR[s.kind] ?? KIND_COLOUR.other }} /> {s.label}
          </span>
        ))}
        <span className="pp-caption muted">{spanLabel}</span>
      </div>
    </div>
  )
}

export function TempGraphSection({ printerId, info }: { printerId: string; info: PanelPrinter | null }) {
  const { state } = usePanelRead<TempHistory>(printerId, () => api.panelGet<TempHistory>(printerId, 'temps', { seconds: 600 }), POLL_MS)
  const [samples, setSamples] = useState<LocalSample[]>([])
  useEffect(() => setSamples([]), [printerId])
  // The page's own samples, one per refresh of the printer's readings: only drawn when the hub keeps no history.
  useEffect(() => {
    if (info) setSamples((s) => addLocalSample(s, { nozzle: info.nozzleC, bed: info.bedC }))
  }, [info])
  if (!state) return null
  if (state.found && state.body && state.body.sensors.length > 0) {
    return (
      <div className="card detail-card" data-testid="temp-graph">
        <div className="pp-headline">Temperature graph</div>
        <TempChart sensors={state.body.sensors} spanLabel="Last 10 minutes" />
      </div>
    )
  }
  if (state.found) return null // the hub answered but has no readings: nothing honest to draw
  const sensors = localSensors(samples)
  return (
    <div className="card detail-card" data-testid="temp-graph">
      <div className="pp-headline">Temperature graph</div>
      <TempChart sensors={sensors} spanLabel="Since you opened this page" />
      <div className="pp-caption muted">This printer keeps no temperature history, so this graph starts when you opened the page.</div>
    </div>
  )
}

/** Inside the Temperatures card: the chamber reading, and heat presets when nothing is printing. */
export function TempExtras({ printerId, info }: { printerId: string; info: PanelPrinter | null }) {
  const w = useWriter(printerId, info?.expectState)
  if (!info) return null
  const chamber = info.chamber
  const apply = (preset: Preset) => void w.runAll(presetRequests(info, preset), preset.name === 'Cool' ? 'Cooling down.' : `Heating for ${preset.name}.`)
  return (
    <>
      {chamber && chamber.current !== null && (
        <div className="fact" style={{ marginTop: 8 }}>
          <span className="pp-caption muted">Chamber</span>
          <span className="pp-body">{Math.round(chamber.current)}°C</span>
        </div>
      )}
      {offersPresets(info) && (
        <div style={{ marginTop: 10 }} data-testid="heat-presets">
          <div className="pp-caption muted">Heat up for</div>
          <div className="ctl-buttons">
            {PRESETS.map((p) => (
              <button key={p.name} className="secondary" disabled={w.busy} onClick={() => apply(p)} title={`Nozzle ${p.nozzle}°C, bed ${p.bed}°C`}>
                {p.name} {p.nozzle}/{p.bed}
              </button>
            ))}
            <button className="secondary" disabled={w.busy} onClick={() => apply(COOL)}>Cool</button>
          </div>
        </div>
      )}
      {w.ui}
    </>
  )
}

// ------------------------------------------------------------------------------------------------ bed mesh

/** Draws the surface into `canvas` (sized by the caller): the same 3D shape the phone's sheet shows, as flat quads painted back to front.
 *  Measured points, when given, are painted in the same back-to-front order so a hill hides the dots behind it. */
function drawMeshSurface(canvas: HTMLCanvasElement, mesh: number[][], stats: MeshStats, view: MeshView, opts: MeshSceneOptions = {}) {
  const ctx = canvas.getContext?.('2d')
  if (!ctx) return false
  ctx.clearRect(0, 0, canvas.width, canvas.height)
  const { quads, dots } = meshScene(mesh, stats, view, canvas.width, canvas.height, 0.06, 70, opts)
  const dia = Math.min(Math.max(Math.sqrt((canvas.width * canvas.height) / Math.max(dots.length, 1)) * 0.28, 2.5), 7)
  let d = 0
  const paintDots = (upTo: number) => {
    for (; d < dots.length && dots[d].depth <= upTo; d++) {
      ctx.beginPath()
      ctx.arc(dots[d].x, dots[d].y, dia / 2, 0, Math.PI * 2)
      ctx.fillStyle = 'rgb(38, 38, 38)'
      ctx.fill()
    }
  }
  dots.sort((p, q) => p.depth - q.depth)
  for (const q of quads) {
    paintDots(q.depth)
    const [r, g, b] = meshColour(q.value, stats.lowest, stats.highest).match(/\d+/g)!.map(Number)
    const fill = `rgb(${Math.round(r * q.shade)}, ${Math.round(g * q.shade)}, ${Math.round(b * q.shade)})`
    ctx.beginPath()
    q.corners.forEach(([x, y], i) => (i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y)))
    ctx.closePath()
    ctx.fillStyle = fill
    ctx.strokeStyle = fill // a hairline of the same colour hides the seams between neighbouring quads
    ctx.lineWidth = 0.6
    ctx.fill()
    ctx.stroke()
  }
  paintDots(Infinity)
  return true
}

/** Pictures already drawn, by mesh content: one drawing per distinct mesh per run, however often the page polls or reopens. */
const meshPictures = new Map<string, string>()

/** The colour key: a bar from the lowest point to the highest, with low / flat / high in millimetres under it. */
function MeshLegendBar({ stats }: { stats: MeshStats }) {
  const legend = meshLegend(stats.lowest, stats.highest)
  const stops = Array.from({ length: 13 }, (_, i) => meshColour(stats.lowest + (stats.range * i) / 12, stats.lowest, stats.highest))
  return (
    <div data-testid="mesh-legend" style={{ marginTop: 8 }}>
      <div style={{ position: 'relative', height: 10, borderRadius: 3, background: `linear-gradient(to right, ${stops.join(', ')})` }}>
        {legend.flatPosition !== null && (
          <div style={{ position: 'absolute', left: `${legend.flatPosition * 100}%`, top: 0, bottom: 0, width: 2, background: 'var(--muted, #667)' }} />
        )}
      </div>
      <div className="row-between pp-caption muted" style={{ marginTop: 3 }}>
        <span>{legend.lowText}</span>
        <span>{legend.flatText}</span>
        <span>{legend.highText}</span>
      </div>
    </div>
  )
}

/** The still picture on the printer page: drawn once per mesh into an image, shown with its colour key. It has no drag of its own, so
 *  the page scrolls under the pointer; clicking it opens the turnable view. */
export function MeshPreview({ mesh, stats, onOpen }: { mesh: number[][]; stats: MeshStats; onOpen: () => void }) {
  const key = meshKey(mesh)
  const [src, setSrc] = useState<string | null>(() => meshPictures.get(key) ?? null)
  useEffect(() => {
    const hit = meshPictures.get(key)
    if (hit) return setSrc(hit)
    // Drawn after the page has painted, so opening the page never waits on it.
    const t = setTimeout(() => {
      const canvas = document.createElement('canvas')
      canvas.width = 1000
      canvas.height = 460
      if (!drawMeshSurface(canvas, mesh, stats, MESH_HOME_VIEW)) return
      const url = canvas.toDataURL('image/png')
      meshPictures.set(key, url)
      setSrc(url)
    }, 0)
    return () => clearTimeout(t)
    // `mesh` and `stats` are new objects on every poll; the key is what says whether the picture would differ.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key])
  return (
    <div data-testid="mesh-preview">
      <button
        className="linklike"
        style={{ display: 'block', width: '100%', padding: 0, textDecoration: 'none' }}
        onClick={onOpen}
        aria-label={`Bed mesh. ${meshSummary(stats)} Open the 3D view.`}
        data-testid="mesh-open"
      >
        <div style={{ height: 190, display: 'grid', placeItems: 'center' }}>
          {src ? <div role="img" aria-label="The bed mesh in 3D" data-testid="mesh-picture" style={{ width: '100%', height: 190, backgroundImage: `url(${src})`, backgroundSize: 'contain', backgroundRepeat: 'no-repeat', backgroundPosition: 'center' }} /> : <div className="pp-caption muted">Drawing the bed…</div>}
        </div>
        <MeshLegendBar stats={stats} />
      </button>
    </div>
  )
}

/** The bed screen, the phone's `BedMeshScreen`: the surface in 3D (drag to turn it) or as a flat map (click a cell for its height), the
 *  probe's measured points on it, five numbers and a sentence, tilt taken away on request, and the bed compared with the bed when an
 *  earlier print began (`printerId` given: it asks the hub's ledger, only when "Compare" is used). READ ONLY: it sends nothing to a printer. */
export function MeshDialog({ data, printerId, onClose }: { data: BedMeshData; printerId?: string; onClose: () => void }) {
  const ref = useRef<HTMLCanvasElement | null>(null)
  const [kind, setKind] = useState<'surface' | 'map'>('surface')
  const [source, setSource] = useState<BedMeshSource>('smoothed')
  const [showPoints, setShowPoints] = useState(true)
  const [removeTilt, setRemoveTilt] = useState(false)
  const [heightScale, setHeightScale] = useState(1)
  const [picked, setPicked] = useState<BedMeshPick | null>(null)
  const [shown, setShown] = useState<BedMeshDisplay | null | 'failed'>(null)
  const [heightWords, setHeightWords] = useState('')
  const [options, setOptions] = useState<{ attemptId: string; title: string }[] | null>(null)
  const [choosing, setChoosing] = useState(false)
  const [lookingUp, setLookingUp] = useState(false)
  const [comparing, setComparing] = useState<{ attemptId: string; title: string; mesh: BedMeshData } | null>(null)
  const [compareProblem, setCompareProblem] = useState<string | null>(null)
  const [view, setView] = useState<MeshView>(MESH_HOME_VIEW)
  const [zoom, setZoom] = useState(1)
  const drag = useRef<{ x: number; y: number } | null>(null)

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation()
        onClose()
      }
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [onClose])

  // Everything drawn for this choice of options comes from Rust, once per change.
  useEffect(() => {
    let live = true
    api
      .bedMeshDisplay(data, source, removeTilt, comparing?.mesh ?? null, comparing ? `the start of the print on ${comparing.title}` : null)
      .then((d) => live && setShown(d ?? 'failed'))
      .catch(() => live && setShown('failed'))
    return () => {
      live = false
    }
  }, [data, source, removeTilt, comparing])
  useEffect(() => setPicked(null), [source, removeTilt, comparing])

  const display = shown && shown !== 'failed' ? shown : null
  useEffect(() => {
    if (!display) return
    let live = true
    api.bedMeshHeightWords(display.exaggeration, heightScale).then((w) => live && setHeightWords(w)).catch(() => live && setHeightWords(''))
    return () => {
      live = false
    }
  }, [display, heightScale])

  const stats: MeshStats | null = useMemo(() => (display ? meshStats(display.mesh.mesh) : null), [display])
  useEffect(() => {
    const canvas = ref.current
    if (canvas && display && stats && kind === 'surface') {
      drawMeshSurface(canvas, display.mesh.mesh, stats, view, {
        heightScale,
        points: showPoints ? display.points : [],
        extent: { min: display.mesh.min, max: display.mesh.max },
      })
    }
  }, [display, stats, view, kind, heightScale, showPoints])

  const lookUp = async () => {
    if (!printerId) return
    setCompareProblem(null)
    if (options === null) {
      setLookingUp(true)
      try {
        const got = await api.bedMeshEarlier(printerId)
        setOptions(got.items)
        if (got.problem) return setCompareProblem(got.problem)
      } catch {
        return setCompareProblem("The hub couldn't list this printer's earlier prints just now.")
      } finally {
        setLookingUp(false)
      }
    }
    setChoosing(true)
  }
  const choose = async (e: { attemptId: string; title: string }) => {
    setChoosing(false)
    setCompareProblem(null)
    setPicked(null)
    try {
      const got = await api.bedMeshCompare(data, source, removeTilt, e.attemptId)
      setCompareProblem(got.problem ?? got.note)
      if (got.earlier) setComparing({ attemptId: e.attemptId, title: e.title, mesh: got.earlier })
    } catch {
      setCompareProblem('The bed for that print couldn\'t be loaded.')
    }
  }

  return (
    <div
      className="lightbox-back"
      role="dialog"
      aria-modal="true"
      aria-label="Bed mesh"
      data-testid="mesh-dialog"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose()
      }}
    >
      <button className="lightbox-close secondary" onClick={onClose} data-testid="mesh-close">
        Close
      </button>
      <div style={{ background: 'var(--surface, #fff)', borderRadius: 12, padding: 14, width: 'min(94vw, 880px)', maxHeight: '92vh', overflowY: 'auto' }}>
        {display ? (
          <>
            <div className="ctl-buttons" role="group" aria-label="View">
              <button className={kind === 'surface' ? '' : 'secondary'} aria-pressed={kind === 'surface'} onClick={() => setKind('surface')} data-testid="bed-view-3d">3D</button>
              <button className={kind === 'map' ? '' : 'secondary'} aria-pressed={kind === 'map'} onClick={() => setKind('map')} data-testid="bed-view-map">Flat map</button>
            </div>
            <div style={{ marginTop: 10 }}>
              {kind === 'surface' ? (
                <canvas
                  ref={ref}
                  width={1200}
                  height={760}
                  role="img"
                  data-testid="bed-surface"
                  aria-label="A 3D view of the bed's flatness. Drag to turn it, scroll to zoom, double-click to reset."
                  style={{ width: `min(86vw, ${Math.round(760 * zoom)}px)`, maxHeight: '60vh', touchAction: 'none', cursor: 'grab', display: 'block', margin: '0 auto' }}
                  onPointerDown={(e) => {
                    drag.current = { x: e.clientX, y: e.clientY }
                    e.currentTarget.setPointerCapture?.(e.pointerId)
                  }}
                  onPointerMove={(e) => {
                    const d = drag.current
                    if (!d) return
                    drag.current = { x: e.clientX, y: e.clientY }
                    setView((v) => ({ yaw: v.yaw - (e.clientX - d.x) * 0.008, pitch: Math.min(1.5, Math.max(0.05, v.pitch + (e.clientY - d.y) * 0.008)) }))
                  }}
                  onPointerUp={() => (drag.current = null)}
                  onWheel={(e) => setZoom((z) => Math.min(2, Math.max(0.5, z * (e.deltaY < 0 ? 1.1 : 1 / 1.1))))}
                  onDoubleClick={() => {
                    setView(MESH_HOME_VIEW)
                    setZoom(1)
                  }}
                />
              ) : (
                <BedMeshMap shown={display} showPoints={showPoints} picked={picked} onPick={setPicked} />
              )}
            </div>
            <div style={{ marginTop: 10 }}><BedMeshScaleBar shown={display} /></div>

            <div className="lines" style={{ marginTop: 12 }}>
              {display.hasProbed && (
                <>
                  <div className="ctl-buttons" role="group" aria-label="Surface">
                    <button className={source === 'smoothed' ? '' : 'secondary'} aria-pressed={source === 'smoothed'} onClick={() => setSource('smoothed')} data-testid="bed-source-smoothed">Smoothed</button>
                    <button className={source === 'probed' ? '' : 'secondary'} aria-pressed={source === 'probed'} onClick={() => setSource('probed')} data-testid="bed-source-probed">Probed only</button>
                  </div>
                  <div className="pp-caption muted" data-testid="bed-source-note">{display.sourceNote}</div>
                  <label className="pp-body" style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                    <input type="checkbox" checked={showPoints} disabled={display.isDifference} onChange={(e) => setShowPoints(e.target.checked)} data-testid="bed-show-points" />
                    Show the measured points
                  </label>
                  {display.isDifference && (
                    <div className="pp-caption muted">Measured points are not drawn while comparing: the picture is the change between two surfaces.</div>
                  )}
                </>
              )}
              <label className="pp-body" style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                <input type="checkbox" checked={removeTilt} onChange={(e) => setRemoveTilt(e.target.checked)} data-testid="bed-remove-tilt" />
                Remove tilt
              </label>
              <div className="pp-caption muted">Takes away the bed's overall lean (the best-fit flat plane) to show its own shape: bowls, ridges, a low corner.</div>
              {kind === 'surface' && (
                <div>
                  <div className="row-between">
                    <span className="pp-body">Height scale</span>
                    <span className="pp-caption muted" data-testid="bed-height-words">{heightWords}</span>
                  </div>
                  <input type="range" min={0.25} max={4} step={0.05} value={heightScale} onChange={(e) => setHeightScale(Number(e.target.value))} aria-label="Height scale" data-testid="bed-height-scale" style={{ width: '100%' }} />
                </div>
              )}
              {printerId && (
                <div>
                  <div className="row-between">
                    <button className="secondary" disabled={lookingUp} onClick={() => void lookUp()} data-testid="bed-compare">
                      {lookingUp ? 'Looking up earlier prints…' : comparing ? `Comparing with ${comparing.title}` : "Compare with an earlier print's bed"}
                    </button>
                    {comparing && (
                      <button
                        className="linklike"
                        data-testid="bed-compare-stop"
                        onClick={() => {
                          setComparing(null)
                          setCompareProblem(null)
                        }}
                      >
                        Stop
                      </button>
                    )}
                  </div>
                  {choosing && options && (
                    <div className="lines" style={{ marginTop: 6 }} data-testid="bed-compare-list">
                      <div className="pp-caption muted">Compare with the bed when this print began</div>
                      {options.map((o) => (
                        <button key={o.attemptId} className="secondary" onClick={() => void choose(o)}>{o.title}</button>
                      ))}
                      <button className="linklike" onClick={() => setChoosing(false)}>Cancel</button>
                    </div>
                  )}
                  {compareProblem && <div className="pp-caption muted" style={{ marginTop: 6 }} data-testid="bed-compare-problem">{compareProblem}</div>}
                </div>
              )}
            </div>

            <div style={{ marginTop: 12 }}><BedMeshStatsCard shown={display} /></div>
            <div className="pp-body" style={{ marginTop: 10 }} data-testid="bed-summary">{display.summary}</div>
            <div className="pp-caption muted">The 3D height is exaggerated so the shape is visible. The millimetres are real.</div>
            {display.profile && <div className="pp-caption muted">Profile: {display.profile}</div>}
          </>
        ) : shown === 'failed' ? (
          <div data-testid="bed-none">
            <div className="pp-body">
              {comparing ? "That print's mesh covers a different part of the bed from today's, so there is nothing to compare." : 'There is no bed mesh to show.'}
            </div>
            {comparing && <button className="secondary" style={{ marginTop: 8 }} onClick={() => setComparing(null)}>Stop comparing</button>}
          </div>
        ) : (
          <div className="pp-caption muted">Drawing the bed…</div>
        )}
      </div>
    </div>
  )
}

export function BedMeshSection({ printerId, info }: { printerId: string; info: PanelPrinter | null }) {
  const mesh = usePanelRead<BedMeshData>(printerId, () => api.panelGet<BedMeshData>(printerId, 'mesh'), SLOW_POLL_MS)
  const profiles = usePanelRead<MeshProfiles>(printerId, () => api.panelGet<MeshProfiles>(printerId, 'meshProfiles'), SLOW_POLL_MS)
  const reloadAll = () => {
    mesh.reload()
    profiles.reload()
  }
  const w = useWriter(printerId, info?.expectState, reloadAll)
  const [open3d, setOpen3d] = useState(false)
  if (!mesh.state || !profiles.state) return null
  // Neither route exists: this printer does not measure its bed. Say so in words (More > Bed mesh opens this on its own,
  // so drawing nothing left an empty panel); never draw it flat.
  if (!mesh.state.found && !profiles.state.found) {
    return (
      <div className="pp-body muted" data-testid="bed-mesh-none">
        This printer does not report a bed mesh.
      </div>
    )
  }
  const data = mesh.state.body
  const stats = meshStats(data?.mesh)
  const list = profiles.state.body
  const notPrinting = !!info && !info.active && !info.offline
  const canMeasure = !!info && info.free && info.capabilities.includes('calibrate')
  return (
    <div className="card detail-card" data-testid="bed-mesh">
      <div className="pp-headline">Bed mesh</div>
      {data && stats ? (
        <>
          <div style={{ marginTop: 8 }}><MeshPreview mesh={data.mesh} stats={stats} onOpen={() => setOpen3d(true)} /></div>
          {open3d && <MeshDialog data={data} printerId={printerId} onClose={() => setOpen3d(false)} />}
          <div className="pp-caption muted" style={{ marginTop: 6 }}>
            Blue is lower than flat, red is higher. Click the picture for the 3D view, the flat map and the numbers.
            {(list?.active ?? data.profile) && ` Loaded profile: ${list?.active ?? data.profile}.`}
          </div>
          <div className="pp-caption muted">{meshSummary(stats)}</div>
        </>
      ) : (
        <div className="pp-body muted" style={{ marginTop: 6 }}>
          {mesh.state.found ? 'The printer has no bed measurement loaded.' : 'This printer does not report a bed mesh.'}
        </div>
      )}
      {list && list.profiles.length > 0 && (
        <div className="lines" style={{ marginTop: 10 }}>
          <div className="pp-caption muted">Saved profiles</div>
          {list.profiles.map((p) => (
            <div className="row-between" key={p.name} style={{ gap: 10 }}>
              <span className="pp-body selectable">
                {p.name}
                <span className="pp-caption muted"> · {p.range_mm.toFixed(3)} mm · {p.cols} by {p.rows}</span>
                {list.active === p.name && <span className="pp-caption muted"> · loaded</span>}
              </span>
              {notPrinting && list.active !== p.name && (
                <button className="secondary" disabled={w.busy} onClick={() => void w.run('gcode', { line: meshLoadLine(p.name) }, `Loaded ${p.name}.`)}>
                  Load
                </button>
              )}
            </div>
          ))}
        </div>
      )}
      {canMeasure && (
        <div style={{ marginTop: 10 }}>
          <button
            className="secondary"
            disabled={w.busy}
            onClick={() =>
              w.ask({
                title: 'Measure the bed again?',
                body: 'The printer will heat up, probe the bed and move around for a few minutes. Nothing is printed.',
                yes: 'Measure the bed',
                no: 'Not now',
                then: () => void w.run('calibrate', { kind: 'bed_mesh' }, 'The printer is measuring the bed.', { confirmed: true }),
              })
            }
          >
            Measure the bed again
          </button>
        </div>
      )}
      {w.ui}
    </div>
  )
}

// ------------------------------------------------------------------------------------------------ macros

export function MacrosSection({ printerId, info, onOpenConsole, onOpenSource }: { printerId: string; info: PanelPrinter | null; onOpenConsole: () => void; onOpenSource?: () => void }) {
  const { state } = usePanelRead<CommandCatalog>(printerId, () => api.panelGet<CommandCatalog>(printerId, 'catalog'), 0)
  const w = useWriter(printerId, info?.expectState)
  // The phone offers "Read what each macro does" whenever the printer declares macros, even with no buttons to show.
  const groups = state?.found && state.body ? macroGroups(state.body) : []
  const readIt = info?.sourceOffered && onOpenSource ? (
    <button className="linklike" style={{ marginTop: 10 }} onClick={onOpenSource}>
      Read what each macro does
    </button>
  ) : null
  if (groups.length === 0 && !readIt) {
    // More > Macros opens this on its own: once the hub has answered, a printer with none says so instead of an empty panel.
    return state ? (
      <div className="pp-body muted" data-testid="macros-none">
        This printer has no macros PrinterPilot can run.
      </div>
    ) : null
  }
  return (
    <div className="card detail-card" data-testid="macros">
      <div className="row-between">
        <div className="pp-headline">{groups.length === 0 ? 'Macros and console' : 'Macros'}</div>
        <button className="linklike" onClick={onOpenConsole}>Console</button>
      </div>
      {/* The result sits above the list: below a long list it was off screen, so a macro seemed to do nothing. */}
      {w.ui}
      {groups.map((g) => (
        <div key={g.kind} style={{ marginTop: 10 }}>
          <div className="pp-caption muted">{g.title}</div>
          <div className="ctl-buttons">
            {g.commands.map((c) => (
              <button
                key={c.name}
                className="secondary"
                disabled={w.busy || !info || info.offline}
                title={c.help || undefined}
                onClick={() => {
                  if (!c.asks_first) return void w.run('gcode', { line: c.name }, macroDone(c.name))
                  const q = macroAsk(c)
                  w.ask({ title: q.title, body: q.body, yes: 'Run it', no: 'Not now', then: () => void w.run('gcode', { line: c.name }, macroDone(c.name), { confirmed: true }) })
                }}
              >
                {c.name}
              </button>
            ))}
          </div>
        </div>
      ))}
      {readIt}
    </div>
  )
}

// ------------------------------------------------------------------------------------------------ system

export function SystemSection({ printerId, info }: { printerId: string; info: PanelPrinter | null }) {
  const { state, reload } = usePanelRead<SystemInfo>(printerId, () => api.panelGet<SystemInfo>(printerId, 'system'), SLOW_POLL_MS)
  const w = useWriter(printerId, info?.expectState, reload)
  const [endstops, setEndstops] = useState<{ text: string; bad: boolean } | null>(null)
  useEffect(() => setEndstops(null), [printerId])
  if (!state || !state.found || !state.body) return null
  const sys = state.body
  const rows = systemRows(sys)
  const check = async () => {
    setEndstops(null)
    try {
      const r = await api.panelGet<Endstops>(printerId, 'endstops')
      if (r.ok && r.body) setEndstops({ text: endstopLine(r.body.endstops), bad: false })
      else if (!r.found) setEndstops({ text: 'This printer cannot report its endstops.', bad: false })
      else setEndstops({ text: r.message ?? 'The printer would not say.', bad: true })
    } catch (e) {
      setEndstops({ text: message(e), bad: true })
    }
  }
  return (
    <div className="card detail-card" data-testid="system">
      <div className="pp-headline">System</div>
      {rows.length > 0 && (
        <div className="lines" style={{ marginTop: 8 }}>
          {rows.map((r) => (
            <div className="fact" key={r.label}>
              <span className="pp-caption muted">{r.label}</span>
              <span className="pp-body selectable">{r.value}</span>
            </div>
          ))}
        </div>
      )}
      {info?.free && (
        <div style={{ marginTop: 10 }}>
          <button className="secondary" onClick={() => void check()}>Check endstops</button>
          {endstops && (
            <div className={`pp-body selectable${endstops.bad ? ' tone-bad' : ''}`} role="status" style={{ marginTop: 6 }}>{endstops.text}</div>
          )}
        </div>
      )}
      {info && offersSaveConfig(sys, info) && (
        <div style={{ marginTop: 10 }}>
          <div className="pp-caption muted">The printer has settings waiting to be saved.</div>
          <button
            className="secondary"
            disabled={w.busy}
            onClick={() =>
              w.ask({
                title: 'Save changed settings and restart?',
                body: 'The printer saves its changed settings to its own config file and restarts. It is unavailable for a minute or so.',
                yes: 'Save and restart',
                no: 'Not now',
                then: () => void w.run('gcode', { line: 'SAVE_CONFIG' }, 'Saving. The printer is restarting.', { confirmed: true }),
              })
            }
          >
            Save changed settings and restart
          </button>
        </div>
      )}
      {w.ui}
    </div>
  )
}
