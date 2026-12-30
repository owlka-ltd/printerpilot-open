// The printer's control panel, in every state the phone offers it (`PrinterControlCards.swift`): temperatures,
// fans, the light and the emergency stop whenever the printer is reachable; pause and resume, cancel, speed, flow,
// Z offset and skipping objects while a print is running or paused. Used on the printer screen AND on the job
// screen for a print that is running now, so both show the same thing.
//
// This file renders and nothing else. WHAT is offered (which controls, the Bambu speed names, the heater
// labels, the ceilings) and HOW a request is built are decided in Rust (`controls.rs`); every safety rule is
// the hub's. The only things decided here are the two questions the app asks in its own words before it sends
// anything (cancel, skip objects), and which card to show: the hub's own, whenever it asks.
//
// After every send, and after a "the printer changed" answer, the printer is read again, so the screen shows
// the printer's real values and never the number that was typed.

import { useCallback, useEffect, useRef, useState } from 'react'
import {
  api,
  cardTitle,
  message,
  type CommandOutcome,
  type ConfirmCard,
  type ControlRequest,
  type ControlsView,
  type HeaterView,
  type CommandCatalog,
  type ObjectsView,
  type PlateObject,
} from './api'
import {
  BADGE_H,
  BADGE_W,
  ENDS_PRINT_WARNING,
  WHOLE_PLATE,
  clampViewport,
  drawOrder,
  matches,
  parsePoints,
  pickObject,
  reveal,
  skipPlan,
  visibleBadges,
  visibleLabels,
  zoomAt,
  type SkipPlan,
  type Viewport,
} from './plate'

const POLL_MS = 5000

type Banner = { tone: 'good' | 'bad' | 'warn'; text: string }
type Pending = { request: ControlRequest; token: string; card: ConfirmCard; keepLine?: string }
type Ask = { request: ControlRequest; title: string; body: string; yes: string; no: string }

/** The Emergency stop's own question, asked in the app the moment the button is pressed (no hub card follows). */
export const ESTOP_TITLE = 'Emergency stop?'
export const ESTOP_BODY = 'Everything stops at once. The print is lost and the printer needs a restart before it can print again.'

function sentText(r: ControlRequest): string {
  switch (r.kind) {
    case 'pause': return 'Paused.'
    case 'resume': return 'Resumed.'
    case 'stop': return 'The print was cancelled.'
    case 'speed': return 'Speed set.'
    case 'flow': return 'Flow set.'
    case 'nozzle':
    case 'bed': return 'Temperature set.'
    case 'fan': return 'Fan set.'
    case 'light': return r.flash ? 'The light is flashing.' : 'Light changed.'
    case 'jog': return 'Moved.'
    case 'home': return 'Homed.'
    case 'extrude': return r.length > 0 ? 'Filament pushed.' : 'Filament pulled back.'
    case 'calibrate': return 'Calibration started.'
    case 'emergencyStop': return 'Emergency stop sent. The printer needs a firmware restart before it can print again.'
    case 'zOffset': return 'Z offset changed.'
    case 'skipObjects': return 'Those objects will be skipped.'
    case 'slotColour': return 'Colour sent. The printer will confirm it.'
  }
}

/** A value from the printer, with a draft the customer edits and an Apply that sends it. */
function SliderRow(props: {
  label: string
  live: number | null
  min: number
  max: number
  step: number
  unit: string
  busy: boolean
  onApply: (v: number) => void
}) {
  const { label, live, min, max, step, unit, busy, onApply } = props
  const [draft, setDraft] = useState<number>(live ?? 100)
  // The draft follows the PRINTER's value, never the other way round.
  useEffect(() => {
    if (live !== null) setDraft(live)
  }, [live])
  return (
    <div className="ctl-row">
      <span className="pp-caption muted ctl-label">{label}</span>
      <span className="pp-body ctl-live">{live === null ? 'not reported' : `${live}${unit}`}</span>
      <input
        type="range"
        aria-label={label}
        min={min}
        max={max}
        step={step}
        value={draft}
        onChange={(e) => setDraft(Number(e.target.value))}
      />
      <span className="pp-body ctl-draft">{draft}{unit}</span>
      <button className="secondary" disabled={busy || draft === live} onClick={() => onApply(draft)}>
        Apply
      </button>
    </div>
  )
}

function HeaterRow({ h, busy, onSet }: { h: HeaterView; busy: boolean; onSet: (target: number) => void }) {
  const [draft, setDraft] = useState<string>(h.target !== null ? String(Math.round(h.target)) : '')
  useEffect(() => {
    setDraft(h.target !== null ? String(Math.round(h.target)) : '')
  }, [h.target])
  const n = Number(draft)
  const valid = draft.trim() !== '' && Number.isFinite(n) && n >= 0 && n <= h.max
  const now = h.current !== null ? `${Math.round(h.current)}°` : 'no reading'
  const goal = h.target === null ? '' : h.target <= 0 ? ', heater off' : `, target ${Math.round(h.target)}°`
  return (
    <div className="ctl-row">
      <span className="pp-caption muted ctl-label">{h.label}</span>
      <span className="pp-body ctl-live">{now}{goal}</span>
      <input
        type="number"
        aria-label={`${h.label} target`}
        min={0}
        max={h.max}
        step={1}
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        className="ctl-number"
      />
      <button className="secondary" disabled={busy || !valid} onClick={() => onSet(n)}>
        Set
      </button>
      <button className="secondary" disabled={busy} onClick={() => onSet(0)}>
        Off
      </button>
      {draft.trim() !== '' && !valid && <span className="pp-caption muted">0 to {h.max}° only.</span>}
    </div>
  )
}

const PLATE_H = 360

export function ObjectsPicker(props: {
  printerId: string
  busy: boolean
  onSkip: (plan: SkipPlan) => void
  reloadKey: number
}) {
  const { printerId, busy, onSkip, reloadKey } = props
  const [v, setV] = useState<ObjectsView | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [picked, setPicked] = useState<string[]>([])
  const [vp, setVp] = useState<Viewport>(WHOLE_PLATE)
  const [query, setQuery] = useState('')
  const svgRef = useRef<SVGSVGElement | null>(null)
  const drag = useRef<{ x: number; y: number; vp: Viewport; moved: boolean } | null>(null)
  const rowRefs = useRef<Record<string, HTMLLabelElement | null>>({})
  useEffect(() => {
    let live = true
    setPicked([])
    setVp(WHOLE_PLATE)
    api
      .printerObjects(printerId)
      .then((x) => {
        if (live) {
          setV(x)
          setProblem(null)
        }
      })
      .catch((e) => live && setProblem(message(e)))
    return () => {
      live = false
    }
  }, [printerId, reloadKey])
  const W = v ? Math.round(PLATE_H * v.aspect) : 1
  // The wheel zooms about the pointer. It is attached by hand because React's own onWheel is passive and cannot stop the page scrolling.
  useEffect(() => {
    const el = svgRef.current
    if (!el || !v) return
    const onWheel = (e: WheelEvent) => {
      e.preventDefault()
      const [ax, ay] = toFrame(el, e.clientX, e.clientY, W)
      setVp((cur) => zoomAt(cur, cur.zoom * (e.deltaY < 0 ? 1.2 : 1 / 1.2), ax, ay, W, PLATE_H))
    }
    el.addEventListener('wheel', onWheel, { passive: false })
    return () => el.removeEventListener('wheel', onWheel)
  }, [v, W])
  if (problem) return <div className="pp-body selectable" role="alert">{problem}</div>
  if (!v) return <div className="pp-body muted"><span className="spinner" /> Reading the plate…</div>
  if (v.objects.length === 0) return <div className="pp-body muted">{v.note}</div>
  const objects = [...v.objects].sort((a, b) => a.number - b.number)
  const plan = skipPlan(picked, objects)
  const toggle = (name: string, skipped: boolean, fromMap: boolean) => {
    if (skipped) return
    const adding = !picked.includes(name)
    setPicked((p) => (p.includes(name) ? p.filter((x) => x !== name) : [...p, name]))
    if (!adding) return
    const o = objects.find((x) => x.name === name)
    if (!o) return
    if (fromMap) rowRefs.current[name]?.scrollIntoView?.({ block: 'nearest' })
    else setVp((cur) => reveal(o, cur, W, PLATE_H))
  }
  const centre = (z: number) => setVp((cur) => zoomAt(cur, cur.zoom * z, W / 2, PLATE_H / 2, W, PLATE_H))
  const badges = visibleBadges(objects, picked, vp, W, PLATE_H)
  const labels = visibleLabels(objects, picked, vp, W, PLATE_H, badges)
  const shown = objects.filter((o) => matches(o, query))
  const cls = (o: PlateObject) => `${o.skipped ? 'skipped' : ''}${o.current ? ' current' : ''}${picked.includes(o.name) ? ' picked' : ''}`
  return (
    <div>
      <div className="plate-wrap">
        <svg
          ref={svgRef}
          viewBox={`0 0 ${W} ${PLATE_H}`}
          className="plate-svg"
          role="img"
          aria-label="Objects on the plate"
          onPointerDown={(e) => {
            ;(e.currentTarget as Element).setPointerCapture?.(e.pointerId)
            drag.current = { x: e.clientX, y: e.clientY, vp, moved: false }
          }}
          onPointerMove={(e) => {
            const d = drag.current
            if (!d) return
            if (!d.moved && Math.hypot(e.clientX - d.x, e.clientY - d.y) < 4) return
            d.moved = true
            const k = W / (svgRef.current?.getBoundingClientRect().width || W)
            setVp(clampViewport({ ...d.vp, x: d.vp.x + (e.clientX - d.x) * k, y: d.vp.y + (e.clientY - d.y) * k }, W, PLATE_H))
          }}
          onPointerUp={(e) => {
            const d = drag.current
            drag.current = null
            if (!d || d.moved || !svgRef.current) return
            const [sx, sy] = toFrame(svgRef.current, e.clientX, e.clientY, W)
            const name = pickObject(objects, sx, sy, vp, W, PLATE_H)
            if (name) toggle(name, false, true)
          }}
          onDoubleClick={(e) => {
            if (!svgRef.current) return
            const [sx, sy] = toFrame(svgRef.current, e.clientX, e.clientY, W)
            setVp((cur) => (cur.zoom > 1.01 ? WHOLE_PLATE : zoomAt(cur, 3, sx, sy, W, PLATE_H)))
          }}
        >
          <rect x={0} y={0} width={W} height={PLATE_H} className="plate-bed" />
          <g transform={`translate(${vp.x} ${vp.y}) scale(${vp.zoom})`}>
            {[...objects].sort((a, b) => Number(b.skipped) - Number(a.skipped)).map((o) => {
              const pts = parsePoints(o.points, W, PLATE_H)
              const xs = pts.map((p) => p[0])
              const ys = pts.map((p) => p[1])
              return (
                <g key={o.name} className={`plate-obj ${cls(o)}`}>
                  <title>{`${o.number}. ${o.label}${o.skipped ? ' (skipped)' : o.current ? ' (printing now)' : ''}`}</title>
                  {pts.length >= 3 ? (
                    <polygon points={pts.map((p) => p.join(',')).join(' ')} vectorEffect="non-scaling-stroke" />
                  ) : (
                    <circle cx={o.cx * W} cy={o.cy * PLATE_H} r={8 / vp.zoom} />
                  )}
                  {o.skipped && pts.length >= 3 && (
                    <path
                      className="plate-cross"
                      vectorEffect="non-scaling-stroke"
                      d={`M${Math.min(...xs)},${Math.min(...ys)}L${Math.max(...xs)},${Math.max(...ys)}M${Math.max(...xs)},${Math.min(...ys)}L${Math.min(...xs)},${Math.max(...ys)}`}
                    />
                  )}
                </g>
              )
            })}
          </g>
          {[...drawOrder(objects, picked)].reverse().map((o) => {
            const sx = o.cx * W * vp.zoom + vp.x
            const sy = o.cy * PLATE_H * vp.zoom + vp.y
            if (sx < -10 || sy < -10 || sx > W + 10 || sy > PLATE_H + 10) return null
            return (
              <g key={o.name} className={`plate-badge ${cls(o)}`} transform={`translate(${sx} ${sy})`} pointerEvents="none">
                {badges.has(o.name) ? (
                  <>
                    <rect x={-BADGE_W / 2} y={-BADGE_H / 2} width={BADGE_W} height={BADGE_H} rx={6} />
                    <text y={4} textAnchor="middle">{o.skipped ? '✕' : o.number}</text>
                    {labels.has(o.name) && (
                      <text y={BADGE_H / 2 + 9} textAnchor="middle" className="plate-name">{o.label}</text>
                    )}
                  </>
                ) : (
                  <circle r={3} />
                )}
              </g>
            )
          })}
        </svg>
        <div className="plate-zoom" role="group" aria-label="Zoom the plate">
          <button className="secondary" aria-label="Zoom out" onClick={() => centre(1 / 1.6)}>−</button>
          <button className="secondary" aria-label="Zoom in" onClick={() => centre(1.6)}>+</button>
          <button className="secondary" aria-label="Show the whole plate" disabled={vp.zoom === 1} onClick={() => setVp(WHOLE_PLATE)}>
            Reset
          </button>
        </div>
      </div>
      <div className="plate-legend pp-caption muted">
        <span className="dot current" /> Printing now <span className="dot picked" /> Picked <span className="dot skipped" /> Skipped
        <span className="dot" /> Waiting. Scroll or pinch to zoom, drag to move, double-click to zoom in.
      </div>
      {objects.length > 20 && (
        <input
          type="search"
          className="ctl-number plate-search"
          aria-label="Find an object by number or name"
          placeholder="Find an object by number or name"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
      )}
      <div className="lines plate-list" style={{ marginTop: 8 }}>
        {shown.map((o) => (
          <label key={o.name} className={`ctl-check pp-body plate-row ${cls(o)}`} ref={(el) => { rowRefs.current[o.name] = el }}>
            <input
              type="checkbox"
              checked={picked.includes(o.name)}
              disabled={o.skipped || busy}
              onChange={() => toggle(o.name, o.skipped, false)}
            />
            <span className="plate-num">{o.number}</span>
            <span className="selectable">{o.label}</span>
            {o.skipped && <span className="pp-caption muted"> Skipped</span>}
            {o.current && !o.skipped && <span className="pp-caption muted"> Printing now</span>}
          </label>
        ))}
        {shown.length === 0 && <div className="pp-body muted">No object matches “{query}”.</div>}
      </div>
      {plan.verdict === 'endsPrint' && (
        <div className="pp-caption" role="alert" style={{ marginTop: 8, color: 'var(--danger)' }}>{ENDS_PRINT_WARNING}</div>
      )}
      <div style={{ marginTop: 10 }}>
        <button className="secondary" disabled={busy || plan.verdict !== 'ok'} onClick={() => onSkip(plan)}>
          {plan.verdict === 'nothing' ? 'Skip' : plan.button}
        </button>
      </div>
    </div>
  )
}

/** A pointer position as a point of the SVG's own frame (viewBox units), however the page has scaled it. */
function toFrame(el: Element, clientX: number, clientY: number, w: number): [number, number] {
  const r = el.getBoundingClientRect()
  const k = w / (r.width || w)
  return [(clientX - r.left) * k, (clientY - r.top) * k]
}

type Send = (r: ControlRequest) => Promise<void> | void

/** The phone's Movement card: step pickers, a jog pad, home buttons, Home all. */
export function MotionCard({ m, busy, send }: { m: NonNullable<ControlsView['motion']>; busy: boolean; send: Send }) {
  const [xy, setXy] = useState(m.xyDefault)
  const [z, setZ] = useState(m.zDefault)
  const jog = (axis: 'X' | 'Y' | 'Z', d: number, label: string) => (
    <button className="secondary jog" disabled={busy} aria-label={label} onClick={() => send({ kind: 'jog', axis, distance: d })}>
      {label}
    </button>
  )
  return (
    <div className="lines" style={{ marginTop: 12 }}>
      <div className="pp-caption muted">Movement</div>
      <div className="ctl-row">
        <span className="pp-caption muted ctl-label">XY step</span>
        <div className="ctl-buttons" role="group" aria-label="XY step">
          {m.xySteps.map((s) => (
            <button key={s} className={s === xy ? 'primary' : 'secondary'} aria-pressed={s === xy} onClick={() => setXy(s)}>{s} mm</button>
          ))}
        </div>
      </div>
      <div className="ctl-row">
        <span className="pp-caption muted ctl-label">Z step</span>
        <div className="ctl-buttons" role="group" aria-label="Z step">
          {m.zSteps.map((s) => (
            <button key={s} className={s === z ? 'primary' : 'secondary'} aria-pressed={s === z} onClick={() => setZ(s)}>{s} mm</button>
          ))}
        </div>
      </div>
      <div className="jog-pad">
        <div className="ctl-buttons">{jog('Y', xy, `Y +${xy}`)}</div>
        <div className="ctl-buttons">
          {jog('X', -xy, `X -${xy}`)}
          <button className="secondary" disabled={busy} onClick={() => send({ kind: 'home', axes: 'XY' })}>Home XY</button>
          {jog('X', xy, `X +${xy}`)}
        </div>
        <div className="ctl-buttons">{jog('Y', -xy, `Y -${xy}`)}</div>
        <div className="ctl-buttons" style={{ marginTop: 8 }}>
          {jog('Z', z, `Z +${z}`)}
          <button className="secondary" disabled={busy} onClick={() => send({ kind: 'home', axes: 'Z' })}>Home Z</button>
          {jog('Z', -z, `Z -${z}`)}
        </div>
      </div>
      <div className="ctl-buttons" style={{ marginTop: 8 }}>
        <button className="secondary" disabled={busy} onClick={() => send({ kind: 'home', axes: 'ALL' })}>Home all</button>
      </div>
    </div>
  )
}

/** The phone's Extrusion card: pull back 1 or 5 mm, push a chosen length, at a chosen speed. */
export function ExtrudeCard({ e, busy, send }: { e: NonNullable<ControlsView['extrude']>; busy: boolean; send: Send }) {
  const [length, setLength] = useState(e.lengthDefault)
  const [speed, setSpeed] = useState(e.speedDefault)
  return (
    <div className="lines" style={{ marginTop: 12 }}>
      <div className="pp-caption muted">Extrusion</div>
      <div className="ctl-buttons">
        {e.retracts.map((r) => (
          <button key={r} className="secondary" disabled={busy} onClick={() => send({ kind: 'extrude', length: r, speed })}>{r} mm</button>
        ))}
        <button className="secondary" disabled={busy} onClick={() => send({ kind: 'extrude', length, speed })}>+{length} mm</button>
      </div>
      <div className="ctl-row">
        <label className="pp-caption muted ctl-label" htmlFor="extrude-length">Length</label>
        <input id="extrude-length" type="range" min={e.lengthMin} max={e.lengthMax} step={1} value={length}
          onChange={(ev) => setLength(Number(ev.target.value))} />
        <span className="pp-caption muted">{length} mm</span>
      </div>
      <div className="ctl-row">
        <span className="pp-caption muted ctl-label">Speed</span>
        <div className="ctl-buttons" role="group" aria-label="Extrusion speed">
          {e.speeds.map((s) => (
            <button key={s} className={s === speed ? 'primary' : 'secondary'} aria-pressed={s === speed} onClick={() => setSpeed(s)}>{s} mm/s</button>
          ))}
        </div>
      </div>
    </div>
  )
}

export default function LiveControls({ printerId, onChanged }: { printerId: string; onChanged?: () => void }) {
  const [view, setView] = useState<ControlsView | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [banner, setBanner] = useState<Banner | null>(null)
  const [busy, setBusy] = useState(false)
  const [pending, setPending] = useState<Pending | null>(null)
  const [ask, setAsk] = useState<Ask | null>(null)
  const [showObjects, setShowObjects] = useState(false)
  const [objectsKey, setObjectsKey] = useState(0)
  // The command that makes the current Z offset permanent, when the printer has one (`z_offset_save` of the catalog).
  const [keepLine, setKeepLine] = useState<string | null>(null)
  const mounted = useRef(true)

  const reload = useCallback(async () => {
    try {
      const v = await api.printerControls(printerId)
      if (!mounted.current) return
      setView(v)
      setLoadError(null)
    } catch (e) {
      if (mounted.current) setLoadError(message(e))
    }
  }, [printerId])

  useEffect(() => {
    mounted.current = true
    setView(null)
    setBanner(null)
    setPending(null)
    setAsk(null)
    void reload()
    const t = setInterval(reload, POLL_MS)
    return () => {
      mounted.current = false
      clearInterval(t)
    }
  }, [printerId, reload])

  useEffect(() => {
    let live = true
    setKeepLine(null)
    api
      .panelGet<CommandCatalog>(printerId, 'catalog')
      .then((r) => live && setKeepLine(r.ok && r.body ? r.body.z_offset_save : null))
      .catch(() => {})
    return () => {
      live = false
    }
  }, [printerId])

  /** "Keep this offset": sent directly (no question of our own); any card the hub raises mid-print is shown as the hub wrote it. */
  const keepOffset = async (line: string, token: string | null = null) => {
    if (!view) return
    setBusy(true)
    setBanner(null)
    try {
      const o = await api.panelCommand(printerId, view.expectState, 'gcode', { line }, token)
      if (!mounted.current) return
      if (o.kind === 'needsConfirm') {
        setPending({ request: { kind: 'zOffset', mm: 0 }, token: o.token, card: o.card, keepLine: line })
      } else if (o.kind === 'sent') {
        setPending(null)
        setBanner({ tone: 'good', text: 'Kept. It becomes permanent the next time the printer saves its settings, which restarts it.' })
      } else {
        setPending(null)
        setBanner({ tone: o.kind === 'stateChanged' ? 'warn' : 'bad', text: o.message })
      }
    } catch (e) {
      if (mounted.current) setBanner({ tone: 'bad', text: message(e) })
    } finally {
      if (mounted.current) setBusy(false)
    }
    await reload()
  }

  /** Send one request. `confirmed` = the app has just asked about this exact request; `token` = resend after a card. */
  const send = async (request: ControlRequest, confirmed = false, token: string | null = null) => {
    if (!view) return
    setBusy(true)
    setBanner(null)
    let outcome: CommandOutcome
    try {
      outcome = await api.printerCommand(printerId, view.expectState, request, token, confirmed)
    } catch (e) {
      if (mounted.current) {
        setBanner({ tone: 'bad', text: message(e) })
        setBusy(false)
      }
      return
    }
    if (!mounted.current) return
    switch (outcome.kind) {
      case 'sent':
        setPending(null)
        setBanner({ tone: 'good', text: outcome.response ? `${sentText(request)} ${outcome.response}` : sentText(request) })
        if (request.kind === 'skipObjects') setObjectsKey((k) => k + 1)
        break
      case 'stateChanged':
        setPending(null)
        setBanner({ tone: 'warn', text: outcome.message })
        break
      case 'needsConfirm':
        // The hub's own decision, shown as the hub put it. Do it resends the identical request with the token.
        setPending({ request, token: outcome.token, card: outcome.card })
        break
      case 'refused':
      case 'killSwitch':
        setPending(null)
        setBanner({ tone: 'bad', text: outcome.message })
        break
    }
    setBusy(false)
    // The printer's real values, whatever happened.
    await reload()
    onChanged?.()
  }

  if (!view) {
    return loadError ? (
      <div className="card detail-card">
        <div className="pp-headline">Controls</div>
        <div className="pp-body selectable" role="alert" style={{ marginTop: 6 }}>{loadError}</div>
      </div>
    ) : null
  }
  if (!view.offered) return null

  const anyControl =
    view.canPause || view.canResume || view.canStop || view.canEmergencyStop || view.motion || view.extrude ||
    view.calibrations.length > 0 || view.idleOnlyNote || view.speed || view.flow || view.heaters.length > 0 ||
    view.fans.length > 0 || view.light || view.zOffset || view.canSkipObjects
  if (!anyControl) return null

  return (
    <div className="card detail-card controls">
      <div className="pp-headline">Controls</div>

      {banner && (
        <div className={`notice ${banner.tone === 'good' ? 'good' : 'bad'} pp-body selectable`} role="status" style={{ marginTop: 8 }}>
          {banner.text}
        </div>
      )}
      {loadError && <div className="pp-caption muted" style={{ marginTop: 6 }}>{loadError} What is below is the last answer.</div>}

      {(view.canPause || view.canResume || view.canStop) && (
        <div className="ctl-buttons" style={{ marginTop: 10 }}>
          {view.canPause && <button className="secondary" disabled={busy} onClick={() => send({ kind: 'pause' })}>Pause</button>}
          {view.canResume && <button className="primary" disabled={busy} onClick={() => send({ kind: 'resume' })}>Resume</button>}
          {view.canStop && (
            <button
              className="secondary"
              disabled={busy}
              onClick={() =>
                setAsk({
                  request: { kind: 'stop' },
                  title: 'Cancel this print?',
                  body: 'Cancel this print? It cannot be undone.',
                  yes: 'Cancel the print',
                  no: 'Keep printing',
                })
              }
            >
              Cancel print
            </button>
          )}
        </div>
      )}

      {view.speed && view.speed.kind === 'slider' && (
        <SliderRow
          label="Speed"
          live={view.speed.currentPct}
          min={view.speed.min}
          max={view.speed.max}
          step={view.speed.step}
          unit="%"
          busy={busy}
          onApply={(v) => send({ kind: 'speed', pct: v })}
        />
      )}
      {view.speed && view.speed.kind === 'levels' && (
        <div className="ctl-row">
          <span className="pp-caption muted ctl-label">Speed</span>
          <div className="ctl-buttons">
            {view.speed.levels.map((l) => (
              <button
                key={l.label}
                className={l.current ? 'primary' : 'secondary'}
                aria-pressed={l.current}
                disabled={busy}
                onClick={() => send({ kind: 'speed', pct: l.pct })}
              >
                {l.label} {l.pct}%
              </button>
            ))}
          </div>
        </div>
      )}
      {view.flow && (
        <SliderRow
          label="Flow"
          live={view.flow.currentPct}
          min={view.flow.min}
          max={view.flow.max}
          step={1}
          unit="%"
          busy={busy}
          onApply={(v) => send({ kind: 'flow', pct: v })}
        />
      )}

      {view.heaters.length > 0 && (
        // More than three nozzles (the H3C has nine) lay out as a grid of tiles; three or fewer draw as before.
        <div className={view.heaters.filter((h) => h.heater === 'nozzle').length > 3 ? 'lines heaters-grid' : 'lines'} style={{ marginTop: 12 }} data-testid="heaters">
          <div className="pp-caption muted">Temperatures</div>
          {view.heaters.map((h) => (
            <HeaterRow
              key={`${h.heater}-${h.tool ?? ''}-${h.label}`}
              h={h}
              busy={busy}
              onSet={(t) => send(h.heater === 'bed' ? { kind: 'bed', target: t } : { kind: 'nozzle', tool: h.tool, target: t })}
            />
          ))}
        </div>
      )}

      {view.fans.length > 0 && (
        <div className="lines" style={{ marginTop: 12 }}>
          <div className="pp-caption muted">Fans</div>
          {view.fans.map((f) =>
            f.controllable ? (
              <SliderRow
                key={f.name}
                label={f.label}
                live={f.pct}
                min={0}
                max={100}
                step={5}
                unit="%"
                busy={busy}
                onApply={(v) => send({ kind: 'fan', name: f.name, pct: v })}
              />
            ) : (
              <div className="ctl-row" key={f.name}>
                <span className="pp-caption muted ctl-label">{f.label}</span>
                <span className="pp-body">{f.pct === null ? 'not reported' : `${f.pct}%`}</span>
                <span className="pp-caption muted">The printer controls this one itself.</span>
              </div>
            ),
          )}
        </div>
      )}

      {view.light && (
        <div className="ctl-row" style={{ marginTop: 12 }}>
          <span className="pp-caption muted ctl-label">Light</span>
          {view.light.on !== null && <span className="pp-body ctl-live">{view.light.on ? 'On' : 'Off'}</span>}
          <div className="ctl-buttons">
            {view.light.on === null ? (
              <>
                <button className="secondary" disabled={busy} onClick={() => send({ kind: 'light', on: true })}>Light on</button>
                <button className="secondary" disabled={busy} onClick={() => send({ kind: 'light', on: false })}>Light off</button>
              </>
            ) : (
              <button className="secondary" disabled={busy} onClick={() => send({ kind: 'light', on: !view.light!.on })}>
                {view.light.on ? 'Turn off' : 'Turn on'}
              </button>
            )}
            {view.light.canFlash && (
              <button className="secondary" disabled={busy} onClick={() => send({ kind: 'light', on: true, flash: true })}>
                Flash
              </button>
            )}
          </div>
        </div>
      )}

      {view.idleOnlyNote && (
        <div className="notice pp-caption" role="note" style={{ marginTop: 12 }}>
          Moving, extruding and calibrating: {view.idleOnlyNote}
        </div>
      )}

      {view.motion && <MotionCard m={view.motion} busy={busy} send={send} />}
      {view.extrude && <ExtrudeCard e={view.extrude} busy={busy} send={send} />}
      {view.calibrations.length > 0 && (
        <div className="lines" style={{ marginTop: 12 }}>
          <div className="pp-caption muted">Calibration</div>
          <div className="ctl-buttons">
            {view.calibrations.map((c) => (
              <button
                key={c.kind}
                className="secondary"
                disabled={busy}
                onClick={() =>
                  setAsk({ request: { kind: 'calibrate', calibration: c.kind }, title: c.question, body: c.detail, yes: 'Run', no: 'Cancel' })
                }
              >
                {c.title}
              </button>
            ))}
          </div>
        </div>
      )}

      {view.canEmergencyStop && (
        <div className="ctl-row" style={{ marginTop: 12 }}>
          <span className="pp-caption muted ctl-label">Emergency</span>
          <div className="ctl-buttons">
            {/* Asked HERE, at once, with no hub round trip; Yes sends M112 marked as confirmed in the app, which the hub
                sends straight away (instantly, no card, two taps always). */}
            <button
              className="secondary danger"
              disabled={busy}
              data-testid="live-estop"
              onClick={() =>
                setAsk({ request: { kind: 'emergencyStop' }, title: ESTOP_TITLE, body: ESTOP_BODY, yes: 'Emergency stop', no: 'Cancel' })
              }
            >
              Emergency stop
            </button>
          </div>
          <span className="pp-caption muted">Always asks you first. The printer needs a firmware restart afterwards.</span>
        </div>
      )}

      {view.zOffset && (
        <div className="lines" style={{ marginTop: 12 }}>
          <div className="pp-caption muted">Z offset (first layer height)</div>
          <div className="pp-body">{view.zOffset.line}</div>
          <div className="ctl-buttons">
            {[...view.zOffset.steps].reverse().map((s) => (
              <button key={`c${s}`} className="secondary" disabled={busy} onClick={() => send({ kind: 'zOffset', mm: -s })}>
                Closer {s.toFixed(2)}
              </button>
            ))}
            {view.zOffset.steps.map((s) => (
              <button key={`f${s}`} className="secondary" disabled={busy} onClick={() => send({ kind: 'zOffset', mm: s })}>
                Further {s.toFixed(2)}
              </button>
            ))}
          </div>
          {keepLine && (
            <div style={{ marginTop: 6 }}>
              <button className="secondary" disabled={busy} onClick={() => void keepOffset(keepLine)}>
                Keep this offset for future prints
              </button>
              <div className="pp-caption muted">
                This becomes permanent the next time the printer saves its settings, and saving restarts the printer.
              </div>
            </div>
          )}
        </div>
      )}

      {view.canSkipObjects && (
        <div style={{ marginTop: 12 }}>
          <div className="row-between">
            <span className="pp-caption muted">Skip objects</span>
            <button className="linklike" onClick={() => setShowObjects((s) => !s)}>
              {showObjects ? 'Hide' : 'Show the plate'}
            </button>
          </div>
          {showObjects && (
            <ObjectsPicker
              printerId={printerId}
              busy={busy}
              reloadKey={objectsKey}
              onSkip={(plan) =>
                setAsk({
                  request: { kind: 'skipObjects', names: plan.targets.map((o) => o.name) },
                  title: plan.title,
                  body: plan.body,
                  yes: plan.targets.length === 1 ? 'Skip it' : 'Skip them',
                  no: 'Not now',
                })
              }
            />
          )}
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
                  void send(a.request, true)
                }}
              >
                {ask.yes}
              </button>
              <button className="secondary" onClick={() => setAsk(null)}>{ask.no}</button>
            </div>
          </div>
        </div>
      )}

      {pending && (
        <div className="sheet-back" role="dialog" aria-modal="true" aria-label={cardTitle(pending.card)}>
          <div className="sheet">
            <div className="pp-title">{cardTitle(pending.card)}</div>
            {pending.card.whatHappens && <p className="pp-body selectable">{pending.card.whatHappens}</p>}
            {pending.card.whyRisky && (
              <p className="pp-body selectable">
                <strong>Why we are asking: </strong>
                {pending.card.whyRisky}
              </p>
            )}
            <div className="ctl-buttons">
              <button
                className="primary"
                disabled={busy}
                onClick={() => {
                  const p = pending
                  setPending(null)
                  if (p.keepLine) void keepOffset(p.keepLine, p.token)
                  else void send(p.request, false, p.token)
                }}
              >
                Do it
              </button>
              <button
                className="secondary"
                onClick={() => {
                  setPending(null)
                  setBanner({ tone: 'warn', text: 'Cancelled. Nothing was sent.' })
                }}
              >
                Cancel
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
