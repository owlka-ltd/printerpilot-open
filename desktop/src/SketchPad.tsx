// THE SKETCH PAD: a 2D outline where you add, move and delete points, for the shapes that start from a drawing. The Mac twin of the
// phone's `SketchPadView`.
//
// This file draws and reports pointer positions in millimetres. EVERY decision is Rust's (`shapes/sketch.rs`): what a click does
// (a point goes INTO a nearby line, or on the end), snapping, the hub's limits, whether the outline crosses itself, and every
// sentence. It sends nothing to the hub: the pad is a screen over a list of points until "Done" hands them back.
//
// Undo, redo and the zoom are the pad's own: they are about the pointer and the glass, not about the drawing's rules.

import { useCallback as useCb, useEffect, useMemo, useRef, useState } from 'react'
import {
  api,
  message,
  type ShapePoint,
  type ShapesWords,
  type SketchAction,
  type SketchEditAction,
  type SketchEditorView,
  type SketchTool,
  type SketchView,
} from './api'

const W = 640
const H = 480
const UNDO_LIMIT = 80

type Drag = { startX: number; startY: number; moved: boolean; hit: Promise<number | null>; dragging: number | null; at: [number, number] }

export function SketchPad({
  shapeId,
  paramName,
  sketch,
  title,
  startPoints,
  lineWidth,
  words,
  onDone,
  onCancel,
}: {
  shapeId: string
  paramName: string
  /** Rules from somewhere other than a shape's own setting (an outline in a step): given, the shape and setting names are not used. */
  sketch?: (points: ShapePoint[], snap: number, action: SketchAction) => Promise<SketchView>
  title: string
  startPoints: ShapePoint[]
  /** The width of the line to be printed, for an open drawing that has one. */
  lineWidth: number | null
  words: ShapesWords
  onDone: (points: ShapePoint[]) => void
  onCancel: () => void
}) {
  const w = words.sketch
  const [view, setView] = useState<SketchView | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [undo, setUndo] = useState<ShapePoint[][]>([])
  const [redo, setRedo] = useState<ShapePoint[][]>([])
  const [selected, setSelected] = useState<number | null>(null)
  const [snapOn, setSnapOn] = useState(true)
  const [zoom, setZoom] = useState(1)
  const [numbers, setNumbers] = useState(false)
  const original = useRef(startPoints)
  const latest = useRef<SketchView | null>(null)
  const svg = useRef<SVGSVGElement | null>(null)
  const drag = useRef<Drag | null>(null)
  const seq = useRef(0)
  const snap = snapOn ? w.snapMm : 0

  const points = view?.points ?? startPoints

  /** Ask Rust. Only the newest answer is used: a drag asks dozens of times a second. */
  const run = async (action: SketchAction, from?: ShapePoint[]): Promise<SketchView | null> => {
    const mine = action.op === 'hit' ? seq.current : ++seq.current
    try {
      const at = from ?? latest.current?.points ?? startPoints
      const v = sketch ? await sketch(at, snap, action) : await api.shapesSketch(shapeId, paramName, at, snap, action)
      if (mine !== seq.current && action.op !== 'hit') return null
      if (action.op !== 'hit') {
        latest.current = v
        setView(v)
      }
      setError(null)
      return v
    } catch (e) {
      setError(message(e))
      return null
    }
  }

  useEffect(() => {
    void run({ op: 'view' }, startPoints)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const pushUndo = () => {
    const now = latest.current?.points
    if (!now) return
    setUndo((u) => [...u, now].slice(-UNDO_LIMIT))
    setRedo([])
  }

  // ------------------------------------------------------------------ where the glass meets the millimetres
  const profile = view?.mode === 'profile'
  const span = profile ? 140 : 160
  const scale = (Math.min(W, H) / span) * zoom
  const origin: [number, number] = profile ? [W * 0.16, H * 0.86] : [W / 2, H / 2]
  const toScreen = (p: ShapePoint): [number, number] => [origin[0] + p[0] * scale, origin[1] - p[1] * scale]
  const toMm = (sx: number, sy: number): [number, number] => [(sx - origin[0]) / scale, (origin[1] - sy) / scale]
  /** A pointer event as a position in the drawing's own units, and how many millimetres one screen pixel is here. */
  const locate = (e: React.PointerEvent | React.MouseEvent) => {
    const r = svg.current?.getBoundingClientRect()
    const ratio = r && r.width > 0 ? r.width / W : 1
    const sx = ((e.clientX - (r?.left ?? 0)) / ratio)
    const sy = ((e.clientY - (r?.top ?? 0)) / ratio)
    return { mm: toMm(sx, sy), mmPerPx: 1 / (scale * ratio) }
  }

  const onDown = (e: React.PointerEvent) => {
    if (numbers) return
    ;(e.currentTarget as Element).setPointerCapture?.(e.pointerId)
    const { mm, mmPerPx } = locate(e)
    const hit = run({ op: 'hit', x: mm[0], y: mm[1], radius: w.grabPx * mmPerPx }).then((v) => v?.index ?? null)
    const d: Drag = { startX: e.clientX, startY: e.clientY, moved: false, hit, dragging: null, at: mm }
    drag.current = d
    void hit.then((i) => {
      if (drag.current !== d || i === null) return
      d.dragging = i
      setSelected(i)
      pushUndo()
    })
  }

  const onMove = (e: React.PointerEvent) => {
    const d = drag.current
    if (!d || d.dragging === null) return
    if (Math.hypot(e.clientX - d.startX, e.clientY - d.startY) > 3) d.moved = true
    const { mm } = locate(e)
    void run({ op: 'move', index: d.dragging, x: mm[0], y: mm[1] })
  }

  const onUp = async (e: React.PointerEvent) => {
    const d = drag.current
    if (!d) return
    const { mm, mmPerPx } = locate(e)
    await d.hit
    drag.current = null
    if (d.dragging !== null) {
      // a tap on a point, not a drag: nothing to undo
      if (!d.moved) setUndo((u) => u.slice(0, -1))
      return
    }
    if (Math.hypot(e.clientX - d.startX, e.clientY - d.startY) > 8) return
    pushUndo()
    const v = await run({ op: 'add', x: mm[0], y: mm[1], tolerance: w.linePx * mmPerPx })
    if (v?.index != null) setSelected(v.index)
    else setUndo((u) => u.slice(0, -1))
  }

  // ------------------------------------------------------------------ the tools
  const replace = async (next: ShapePoint[]) => {
    await run({ op: 'replace', points: next })
    setSelected(null)
  }
  const doUndo = () => {
    const last = undo[undo.length - 1]
    if (!last || !latest.current) return
    setUndo(undo.slice(0, -1))
    setRedo([...redo, latest.current.points])
    void replace(last)
  }
  const doRedo = () => {
    const next = redo[redo.length - 1]
    if (!next || !latest.current) return
    setRedo(redo.slice(0, -1))
    setUndo([...undo, latest.current.points])
    void replace(next)
  }
  const doDelete = async () => {
    if (selected === null) return
    pushUndo()
    await run({ op: 'remove', index: selected })
    setSelected(null)
  }
  const startAgain = () => {
    pushUndo()
    void replace(original.current)
  }
  const clearAll = async () => {
    pushUndo()
    await run({ op: 'clear' })
    setSelected(null)
  }

  const tool = (label: string, enabled: boolean, onClick: () => void, glyph: string) => (
    <button className="secondary sketch-tool" disabled={!enabled} onClick={onClick} aria-label={label} title={label} data-testid={`sketch-tool-${label}`}>
      {glyph}
    </button>
  )

  // ------------------------------------------------------------------ the picture
  const grid = useMemo(() => {
    const [mmLeft, mmTop] = toMm(0, 0)
    const [mmRight, mmBottom] = toMm(W, H)
    const lines: { key: string; x1: number; y1: number; x2: number; y2: number; strong: boolean }[] = []
    const fine = scale * 10 > 7
    for (let i = Math.floor(mmLeft / 10) - 1; i <= Math.ceil(mmRight / 10) + 1; i++) {
      if (!fine && i % 5 !== 0) continue
      const x = origin[0] + i * 10 * scale
      lines.push({ key: `v${i}`, x1: x, y1: 0, x2: x, y2: H, strong: i % 5 === 0 })
    }
    for (let j = Math.floor(mmBottom / 10) - 1; j <= Math.ceil(mmTop / 10) + 1; j++) {
      if (!fine && j % 5 !== 0) continue
      const y = origin[1] - j * 10 * scale
      lines.push({ key: `h${j}`, x1: 0, y1: y, x2: W, y2: y, strong: j % 5 === 0 })
    }
    return lines
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scale, origin[0], origin[1]])

  const screenPts = points.map(toScreen)
  const outline = (view?.curve ?? points).map(toScreen)
  const asPath = (pts: [number, number][], close: boolean) => pts.map((p, i) => `${i ? 'L' : 'M'}${p[0].toFixed(1)} ${p[1].toFixed(1)}`).join(' ') + (close && pts.length >= 3 ? ' Z' : '')
  const bad = new Set(view?.problem?.segments ?? [])
  const closed = view?.closed ?? true

  return (
    <div className="sheet-back" data-testid="sketch-pad">
      <div className="sheet sketch-sheet" role="dialog" aria-label={title}>
        <div className="row-between">
          <span className="pp-headline">{title}</span>
          <span className="sketch-modes viewer-segmented">
            <button className="secondary" aria-pressed={!numbers} onClick={() => setNumbers(false)} data-testid="sketch-mode-draw">
              {w.draw}
            </button>
            <button className="secondary" aria-pressed={numbers} onClick={() => setNumbers(true)} data-testid="sketch-mode-numbers">
              {w.numbers}
            </button>
          </span>
        </div>

        {!numbers && (
          <svg
            ref={svg}
            className="sketch-canvas"
            viewBox={`0 0 ${W} ${H}`}
            role="img"
            aria-label={w.canvasLabel}
            data-testid="sketch-canvas"
            onPointerDown={onDown}
            onPointerMove={onMove}
            onPointerUp={(e) => void onUp(e)}
            onWheel={(e) => setZoom((z) => Math.min(6, Math.max(0.4, z * (e.deltaY < 0 ? 1.1 : 0.9))))}
          >
            {grid.map((g) => (
              <line key={g.key} x1={g.x1} y1={g.y1} x2={g.x2} y2={g.y2} className={g.strong ? 'sk-grid strong' : 'sk-grid'} />
            ))}
            <line x1={origin[0]} y1={0} x2={origin[0]} y2={H} className={profile ? 'sk-axis profile' : 'sk-axis'} />
            {profile && view?.profileNote && (
              <text x={origin[0] + 8} y={16} className="sk-note">
                {view.profileNote}
              </text>
            )}
            {points.length === 0 && (
              <text x={W / 2} y={H / 2} textAnchor="middle" className="sk-hint">
                {w.emptyHint}
              </text>
            )}
            {profile && points.length >= 3 && <path d={asPath(screenPts.map((p) => [2 * origin[0] - p[0], p[1]] as [number, number]), true)} className="sk-mirror" />}
            {points.length >= 2 && (
              <>
                {!closed && lineWidth !== null && <path d={asPath(outline, false)} className="sk-width" style={{ strokeWidth: Math.max(2, lineWidth * scale) }} />}
                <path d={asPath(outline, closed)} className={closed && bad.size === 0 && points.length >= 3 ? 'sk-line filled' : 'sk-line'} />
              </>
            )}
            {[...bad].map((i) => {
              const a = screenPts[i]
              const b = screenPts[(i + 1) % screenPts.length]
              return a && b ? <line key={`bad${i}`} x1={a[0]} y1={a[1]} x2={b[0]} y2={b[1]} className="sk-bad" data-testid="sketch-bad-line" /> : null
            })}
            {screenPts.map((p, i) => (
              <g key={i} data-testid={`sketch-point-${i + 1}`}>
                <circle cx={p[0]} cy={p[1]} r={i === selected ? 10 : 7} className={i === selected ? 'sk-dot selected' : 'sk-dot'} />
                <text x={p[0]} y={p[1] - (i === selected ? 18 : 15)} textAnchor="middle" className="sk-num">
                  {i + 1}
                </text>
              </g>
            ))}
          </svg>
        )}

        {numbers && view && (
          <div className="sketch-numbers" data-testid="sketch-numbers">
            {view.points.map((p, i) => (
              <div key={`${i}-${p[0]}-${p[1]}`} className="row-between sketch-number-row">
                <span className="pp-body-medium">Point {i + 1}</span>
                {(['across', 'back'] as const).map((axis) => (
                  <label key={axis} className="sketch-field">
                    <input
                      type="text"
                      inputMode="decimal"
                      defaultValue={String(p[axis === 'across' ? 0 : 1])}
                      aria-label={`Point ${i + 1} ${axis === 'across' ? w.across : w.back}`}
                      data-testid={`sketch-${axis}-${i + 1}`}
                      onKeyDown={(e) => e.key === 'Enter' && (e.target as HTMLInputElement).blur()}
                      onBlur={(e) => {
                        const text = e.target.value
                        if (text.trim() === String(p[axis === 'across' ? 0 : 1])) return
                        pushUndo()
                        void run({ op: 'coordinate', index: i, axis, text })
                      }}
                    />
                    <span className="pp-caption muted">{axis === 'across' ? w.across : w.back}</span>
                  </label>
                ))}
                <button
                  className="secondary"
                  disabled={!view.canRemove}
                  onClick={() => {
                    pushUndo()
                    void run({ op: 'remove', index: i })
                  }}
                  data-testid={`sketch-delete-${i + 1}`}
                >
                  ✕
                </button>
              </div>
            ))}
            <button
              className="secondary"
              disabled={!view.canAdd}
              onClick={() => {
                pushUndo()
                void run({ op: 'addNext' })
              }}
              data-testid="sketch-add-next"
            >
              {w.addAPoint}
            </button>
            {view.note && <div className="pp-caption shape-bad">{view.note}</div>}
          </div>
        )}

        <div className="sketch-status">
          {view?.problem ? (
            <div className={view.problem.segments.length ? 'pp-caption-semi shape-bad selectable' : 'pp-caption-semi muted selectable'} data-testid="sketch-problem">
              {view.problem.message}
            </div>
          ) : (
            view?.sizeText && (
              <div className="pp-caption-semi" data-testid="sketch-size">
                {view.sizeText}
              </div>
            )
          )}
          {view && (
            <div className="pp-caption muted" data-testid="sketch-count">
              {view.countText}
            </div>
          )}
          {error && (
            <div className="pp-caption shape-bad" role="alert">
              {error}
            </div>
          )}
        </div>

        <div className="sketch-tools">
          {tool(w.undo, undo.length > 0, doUndo, '↶')}
          {tool(w.redo, redo.length > 0, doRedo, '↷')}
          {tool(w.deletePoint, selected !== null && !!view?.canRemove, () => void doDelete(), '−')}
          {tool(snapOn ? w.snapOn : w.snapOff, true, () => setSnapOn((s) => !s), snapOn ? '▦' : '▢')}
          {tool(w.startAgain, JSON.stringify(points) !== JSON.stringify(original.current), startAgain, '⟲')}
          {tool(w.clearAll, points.length > 0, () => void clearAll(), '✕')}
          {tool(w.fit, zoom !== 1, () => setZoom(1), '⤢')}
        </div>

        <div className="row-between" style={{ marginTop: 12 }}>
          <button className="secondary" onClick={onCancel} data-testid="sketch-cancel">
            {w.cancel}
          </button>
          <button className="primary" disabled={!view?.canFinish} onClick={() => view && onDone(view.points)} data-testid="sketch-done">
            {w.done}
          </button>
        </div>
      </div>
    </div>
  )
}

// =====================================================================================================================
// THE CONSTRAINED SKETCH EDITOR (extrude / revolve steps). Lines, arcs and circles held by the hub's rules and measurements.
//
// Rust (`cad/sketch_edit.rs`) holds the working sketch and decides everything: what a click does with each tool, what is under
// the pointer, snapping, which rules fit the selection, each new measurement's starting number, where every label sits, and
// every sentence. This draws `SketchEditorView` and reports pointer positions in millimetres. The glass (zoom and pan) is its own.
//
// THE HUB SOLVES, NEVER WHILE DRAGGING. A drag moves the point locally (Rust, no hub); once the drawing settles
// (`SKETCH_SOLVE_SETTLE_MS` after the last change, and only with the pointer up) the editor asks Rust to solve on the hub, a
// read. An answer for an older drawing is dropped by Rust, and the editor asks again.
// =====================================================================================================================


/** How long the drawing must hold still before the hub is asked to solve it. */
export const SKETCH_SOLVE_SETTLE_MS = 220
const EW = 900
const EH = 600
const GRAB_PX = 9

type Glass = { cx: number; cy: number; scale: number }

function fitGlass(b: [number, number, number, number], side: boolean): Glass {
  const [l, f, r, k] = b
  const w = Math.max(r - l, 20)
  const h = Math.max(k - f, 20)
  const scale = Math.min(EW / (w * 1.6), EH / (h * 1.6))
  const cx = side ? Math.max((l + r) / 2, w * 0.3) : (l + r) / 2
  return { cx, cy: (f + k) / 2, scale }
}

/** A grid step that is never closer than 8 px on screen: 1, 2, 5, 10, 20, 50 ... mm. */
function gridStep(scale: number): number {
  for (const s of [1, 2, 5, 10, 20, 50, 100, 200]) if (s * scale >= 8) return s
  return 500
}

export function SketchEditor({
  step,
  field,
  onDone,
  onCancel,
}: {
  step: string
  field: string
  /** Done: Rust has put the sketch into the step; the workbench takes the view it answered. */
  onDone: () => void
  onCancel: () => void
}) {
  const [view, setView] = useState<SketchEditorView | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [glass, setGlass] = useState<Glass | null>(null)
  const [editing, setEditing] = useState<string | null>(null)
  const [editText, setEditText] = useState('')
  const svg = useRef<SVGSVGElement | null>(null)
  const latest = useRef<SketchEditorView | null>(null)
  const seq = useRef(0)
  const solveTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const solveOwed = useRef(false)
  const lastGen = useRef<number | null>(null)
  const down = useRef<{ sx: number; sy: number; mm: [number, number]; mode: 'none' | 'drag' | 'pan'; moved: boolean; shift: boolean; g: Glass } | null>(null)
  const alive = useRef(true)
  useEffect(() => () => void (alive.current = false), [])

  const take = useCb((v: SketchEditorView) => {
    latest.current = v
    setView(v)
    setGlass((g) => g ?? fitGlass(v.bounds, v.side))
  }, [])

  const solveNow = useCb(async () => {
    solveTimer.current = null
    if (down.current?.mode === 'drag' || latest.current?.dragging) {
      solveOwed.current = true
      return
    }
    const mine = ++seq.current
    try {
      const v = await api.cadSketchSolve()
      if (!alive.current || mine !== seq.current) return
      lastGen.current = v.generation
      take(v)
      setError(null)
      // Rust dropped an answer for an older drawing: ask again for this one.
      if (v.badge.state === 'checking') schedule()
    } catch (e) {
      if (alive.current) setError(message(e))
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [take])

  const schedule = useCb(() => {
    if (solveTimer.current) clearTimeout(solveTimer.current)
    solveTimer.current = setTimeout(() => void solveNow(), SKETCH_SOLVE_SETTLE_MS)
  }, [solveNow])

  useEffect(() => () => void (solveTimer.current && clearTimeout(solveTimer.current)), [])

  /** One action, newest answer wins. A changed drawing (a new generation) is solved once it settles. */
  const act = useCb(
    async (a: SketchEditAction): Promise<SketchEditorView | null> => {
      const mine = ++seq.current
      try {
        const v = await api.cadSketchAct(a)
        if (!alive.current) return null
        if (mine === seq.current) take(v)
        setError(null)
        if (lastGen.current !== null && v.generation !== lastGen.current) {
          lastGen.current = v.generation
          if (v.dragging) solveOwed.current = true
          else schedule()
        } else if (solveOwed.current && !v.dragging) {
          solveOwed.current = false
          schedule()
        }
        return v
      } catch (e) {
        if (alive.current) setError(message(e))
        return null
      }
    },
    [take, schedule],
  )

  useEffect(() => {
    let live = true
    api
      .cadSketchOpen(step, field)
      .then((v) => {
        if (!live) return
        lastGen.current = v.generation
        take(v)
        void solveNow()
      })
      .catch((e) => live && setError(message(e)))
    return () => {
      live = false
    }
  }, [step, field, take, solveNow])

  // ------------------------------------------------------------------ keys: tools, escape, delete, undo
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null
      if (t && (t.tagName === 'INPUT' || t.tagName === 'SELECT' || t.tagName === 'TEXTAREA')) return
      const v = latest.current
      if (!v) return
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'z') {
        e.preventDefault()
        void act({ op: e.shiftKey ? 'redo' : 'undo' })
        return
      }
      if (e.key === 'Escape') {
        e.preventDefault()
        void act({ op: 'finish' })
        return
      }
      if (e.key === 'Delete' || e.key === 'Backspace') {
        if (v.canDelete) {
          e.preventDefault()
          void act({ op: 'delete' })
        }
        return
      }
      const tool = v.tools.find((x) => x.key.toLowerCase() === e.key.toLowerCase())
      if (tool && !e.metaKey && !e.ctrlKey) void act({ op: 'tool', tool: tool.tool })
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [act])

  if (!view || !glass) {
    return (
      <div className="sheet-back" data-testid="sketch-editor">
        <div className="sheet sketch-editor-sheet">
          {error ? (
            <>
              <div className="pp-caption-semi shape-bad selectable" role="alert">
                {error}
              </div>
              <button className="secondary" onClick={onCancel}>
                Close
              </button>
            </>
          ) : (
            <span className="spinner" />
          )}
        </div>
      </div>
    )
  }

  // ------------------------------------------------------------------ millimetres and the glass
  const toScreen = (p: [number, number]): [number, number] => [EW / 2 + (p[0] - glass.cx) * glass.scale, EH / 2 - (p[1] - glass.cy) * glass.scale]
  const locate = (e: { clientX: number; clientY: number }) => {
    const r = svg.current?.getBoundingClientRect()
    const ratio = r && r.width > 0 ? r.width / EW : 1
    const sx = (e.clientX - (r?.left ?? 0)) / ratio
    const sy = (e.clientY - (r?.top ?? 0)) / ratio
    return { sx, sy, mm: [glass.cx + (sx - EW / 2) / glass.scale, glass.cy - (sy - EH / 2) / glass.scale] as [number, number], radius: GRAB_PX / (glass.scale * ratio) }
  }

  const onDown = (e: React.PointerEvent) => {
    if (e.button !== 0 && e.button !== 1) return
    ;(e.currentTarget as Element).setPointerCapture?.(e.pointerId)
    const { mm } = locate(e)
    down.current = { sx: e.clientX, sy: e.clientY, mm, mode: e.button === 1 ? 'pan' : 'none', moved: false, shift: e.shiftKey, g: glass }
  }
  const onMove = (e: React.PointerEvent) => {
    const d = down.current
    const { mm, radius } = locate(e)
    if (!d) {
      if (view.tool !== 'select') void act({ op: 'probe', x: mm[0], y: mm[1], radius })
      return
    }
    if (!d.moved && Math.hypot(e.clientX - d.sx, e.clientY - d.sy) > 3) {
      d.moved = true
      if (d.mode === 'none' && view.tool === 'select') {
        const r = locate({ clientX: d.sx, clientY: d.sy }).radius
        void act({ op: 'dragBegin', x: d.mm[0], y: d.mm[1], radius: r }).then((v) => {
          if (down.current === d) d.mode = v?.dragging ? 'drag' : 'pan'
        })
        d.mode = 'drag'
      } else if (d.mode === 'none') d.mode = 'pan'
    }
    if (!d.moved) return
    if (d.mode === 'drag') void act({ op: 'dragTo', x: mm[0], y: mm[1] })
    else if (d.mode === 'pan') {
      const r = svg.current?.getBoundingClientRect()
      const ratio = r && r.width > 0 ? r.width / EW : 1
      setGlass({ ...d.g, cx: d.g.cx - (e.clientX - d.sx) / ratio / d.g.scale, cy: d.g.cy + (e.clientY - d.sy) / ratio / d.g.scale })
    }
  }
  const onUp = (e: React.PointerEvent) => {
    const d = down.current
    down.current = null
    if (!d) return
    const { mm, radius } = locate(e)
    if (d.moved) {
      if (d.mode === 'drag') void act({ op: 'dragEnd' })
      return
    }
    if (view.tool === 'select') void act({ op: 'select', x: mm[0], y: mm[1], radius, add: d.shift })
    else void act({ op: 'place', x: mm[0], y: mm[1], radius })
  }
  const onWheel = (e: React.WheelEvent) => {
    const { sx, sy } = locate(e)
    const k = Math.exp(-e.deltaY * 0.0015)
    setGlass((g) => {
      if (!g) return g
      const scale = Math.min(200, Math.max(0.2, g.scale * k))
      const mx = g.cx + (sx - EW / 2) / g.scale
      const my = g.cy - (sy - EH / 2) / g.scale
      return { scale, cx: mx - (sx - EW / 2) / scale, cy: my + (sy - EH / 2) / scale }
    })
  }

  // ------------------------------------------------------------------ the picture
  const step_ = gridStep(glass.scale)
  const [mmL, mmT] = [glass.cx - EW / 2 / glass.scale, glass.cy + EH / 2 / glass.scale]
  const [mmR, mmB] = [glass.cx + EW / 2 / glass.scale, glass.cy - EH / 2 / glass.scale]
  const gridLines: { k: string; x1: number; y1: number; x2: number; y2: number; major: boolean }[] = []
  for (let i = Math.floor(mmL / step_); i <= Math.ceil(mmR / step_); i++) {
    const [x] = toScreen([i * step_, 0])
    gridLines.push({ k: `v${i}`, x1: x, y1: 0, x2: x, y2: EH, major: i % 5 === 0 })
  }
  for (let j = Math.floor(mmB / step_); j <= Math.ceil(mmT / step_); j++) {
    const [, y] = toScreen([0, j * step_])
    gridLines.push({ k: `h${j}`, x1: 0, y1: y, x2: EW, y2: y, major: j % 5 === 0 })
  }
  const origin = toScreen([0, 0])
  const pathOf = (pts: [number, number][]) => pts.map((p, i) => { const s = toScreen(p); return `${i ? 'L' : 'M'}${s[0].toFixed(1)} ${s[1].toFixed(1)}` }).join(' ')
  const ruleSelected = view.dimensions.find((d) => d.selected) ?? null
  const badgeClass = { exact: 'good', under: 'warn', over: 'bad', failed: 'bad', refused: 'bad', checking: 'quiet', unknown: 'quiet', empty: 'quiet' }[view.badge.state]

  const startEdit = (rule: string, text: string) => {
    setEditing(rule)
    setEditText(text)
  }
  const commitEdit = () => {
    const rule = editing
    setEditing(null)
    if (rule) void act({ op: 'setValue', rule, text: editText })
  }

  return (
    <div className="sheet-back" data-testid="sketch-editor">
      <div className="sheet sketch-editor-sheet" role="dialog" aria-label={view.title}>
        <div className="row-between">
          <span className="pp-headline">{view.title}</span>
          <span className={`sk2-badge ${badgeClass}`} data-testid="sketch-dof" data-state={view.badge.state} title={view.badge.words}>
            {view.badge.label}
          </span>
        </div>
        <div className="sk2-body">
          <div className="sk2-tools" role="toolbar" aria-label="Drawing tools">
            {view.tools.map((t) => (
              <button
                key={t.tool}
                className={view.tool === t.tool ? 'primary sk2-tool' : 'secondary sk2-tool'}
                aria-pressed={view.tool === t.tool}
                title={`${t.label} (${t.key})`}
                onClick={() => void act({ op: 'tool', tool: t.tool as SketchTool })}
                data-testid={`sketch-tool-${t.tool}`}
              >
                {t.label}
                <span className="sk2-key">{t.key}</span>
              </button>
            ))}
            <hr />
            <button className="secondary sk2-tool" disabled={!view.canUndo} onClick={() => void act({ op: 'undo' })} data-testid="sketch-undo">
              Undo
            </button>
            <button className="secondary sk2-tool" disabled={!view.canRedo} onClick={() => void act({ op: 'redo' })} data-testid="sketch-redo">
              Redo
            </button>
            <button className="secondary sk2-tool" disabled={!view.canDelete} onClick={() => void act({ op: 'delete' })} data-testid="sketch-delete">
              Delete
            </button>
            <button className="secondary sk2-tool" aria-pressed={view.snap} onClick={() => void act({ op: 'snap', on: !view.snap })} data-testid="sketch-snap">
              {view.snap ? 'Grid snap on' : 'Grid snap off'}
            </button>
            <button className="secondary sk2-tool" onClick={() => setGlass(fitGlass(view.bounds, view.side))} data-testid="sketch-fit">
              Fit
            </button>
            <button className="secondary sk2-tool" disabled={!view.canStartAgain} onClick={() => void act({ op: 'startAgain' })} data-testid="sketch-start-again">
              Start again
            </button>
          </div>

          <svg
            ref={svg}
            className={`sk2-canvas tool-${view.tool}`}
            viewBox={`0 0 ${EW} ${EH}`}
            role="img"
            aria-label="Sketch"
            data-testid="sketch-editor-canvas"
            onPointerDown={onDown}
            onPointerMove={onMove}
            onPointerUp={onUp}
            onPointerLeave={() => view.probe && void act({ op: 'view' })}
            onWheel={onWheel}
          >
            {gridLines.map((g) => (
              <line key={g.k} x1={g.x1} y1={g.y1} x2={g.x2} y2={g.y2} className={g.major ? 'sk2-grid major' : 'sk2-grid'} />
            ))}
            <line x1={0} y1={origin[1]} x2={EW} y2={origin[1]} className="sk2-axis" />
            <line x1={origin[0]} y1={0} x2={origin[0]} y2={EH} className={view.side ? 'sk2-axis spin' : 'sk2-axis'} data-testid={view.side ? 'sketch-spin-axis' : undefined} />
            {view.side && (
              <text x={origin[0] + 6} y={16} className="sk2-axis-note">
                {view.axes}
              </text>
            )}
            {view.entities.map((en) => (
              <path
                key={en.id}
                d={pathOf(en.path)}
                className={`sk2-entity ${en.selected ? 'selected' : ''} ${en.free ? 'free' : ''}`}
                data-testid={`sketch-entity-${en.id}`}
              >
                <title>{en.id}</title>
              </path>
            ))}
            {view.probe && view.probe.ghost.length >= 2 && <path d={pathOf(view.probe.ghost)} className="sk2-ghost" />}
            {view.probe && (() => {
              const [x, y] = toScreen(view.probe.at)
              return (
                <g className="sk2-probe" data-testid="sketch-probe">
                  <circle cx={x} cy={y} r={view.probe.point ? 8 : 4} className={view.probe.point ? 'on-point' : ''} />
                  {view.probe.hv && (
                    <text x={x + 10} y={y - 8} className="sk2-glyph-text">
                      {view.probe.hv === 'horizontal' ? 'H' : 'V'}
                    </text>
                  )}
                </g>
              )
            })()}
            {view.dimensions.map((d) => {
              const a = toScreen(d.from)
              const b = toScreen(d.to)
              const n: [number, number] = [d.normal[0], -d.normal[1]]
              const off = d.kind === 'radius' || d.kind === 'diameter' || d.kind === 'angle' ? 0 : 18 + (d.level ?? 0) * 26
              const a2: [number, number] = [a[0] + n[0] * off, a[1] + n[1] * off]
              const b2: [number, number] = [b[0] + n[0] * off, b[1] + n[1] * off]
              const lx = (a2[0] + b2[0]) / 2 + n[0] * 12
              const ly = (a2[1] + b2[1]) / 2 + n[1] * 12
              const label = d.linked ? `${d.text}  = ${d.linked}` : d.text
              const w = Math.max(44, label.length * 7.2 + 14)
              return (
                <g key={d.rule} className={`sk2-dim ${d.selected ? 'selected' : ''} ${d.conflict ? 'conflict' : ''}`} data-testid={`sketch-dim-${d.rule}`}>
                  {off > 0 && (
                    <>
                      <line x1={a[0]} y1={a[1]} x2={a2[0]} y2={a2[1]} className="sk2-witness" />
                      <line x1={b[0]} y1={b[1]} x2={b2[0]} y2={b2[1]} className="sk2-witness" />
                    </>
                  )}
                  {(a2[0] !== b2[0] || a2[1] !== b2[1]) && <line x1={a2[0]} y1={a2[1]} x2={b2[0]} y2={b2[1]} className="sk2-dimline" markerStart="url(#sk2-arrow)" markerEnd="url(#sk2-arrow)" />}
                  {editing === d.rule ? (
                    <foreignObject x={lx - 60} y={ly - 14} width={120} height={28}>
                      <input
                        className="sk2-dim-input"
                        autoFocus
                        value={editText}
                        aria-label={`${d.rule} measurement`}
                        data-testid={`sketch-dim-input-${d.rule}`}
                        onChange={(e) => setEditText(e.target.value)}
                        onPointerDown={(e) => e.stopPropagation()}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter') commitEdit()
                          if (e.key === 'Escape') {
                            e.preventDefault()
                            setEditing(null)
                          }
                        }}
                        onBlur={commitEdit}
                      />
                    </foreignObject>
                  ) : (
                    <g
                      className="sk2-dim-label"
                      onPointerDown={(e) => e.stopPropagation()}
                      onPointerUp={(e) => e.stopPropagation()}
                      onClick={(e) => {
                        if (d.selected && !e.shiftKey) startEdit(d.rule, d.linked ?? d.editText)
                        else void act({ op: 'selectRule', id: d.rule, add: e.shiftKey })
                      }}
                      onDoubleClick={() => startEdit(d.rule, d.linked ?? d.editText)}
                      data-testid={`sketch-dim-label-${d.rule}`}
                    >
                      <title>{d.title}</title>
                      <rect x={lx - w / 2} y={ly - 11} width={w} height={22} rx={6} />
                      <text x={lx} y={ly + 4} textAnchor="middle">
                        {label}
                      </text>
                    </g>
                  )}
                </g>
              )
            })}
            {view.glyphs.map((g, i) => {
              const [x, y] = toScreen(g.at)
              const gx = x + 12 + g.stack * 18
              const gy = y - 16
              return (
                <g
                  key={`${g.rule}-${i}`}
                  className={`sk2-glyph ${g.selected ? 'selected' : ''} ${g.conflict ? 'conflict' : ''}`}
                  onPointerDown={(e) => e.stopPropagation()}
                  onPointerUp={(e) => e.stopPropagation()}
                  onClick={(e) => void act({ op: 'selectRule', id: g.rule, add: e.shiftKey })}
                  data-testid={`sketch-glyph-${g.rule}`}
                >
                  <title>{g.title}</title>
                  <rect x={gx - 8} y={gy - 8} width={16} height={16} rx={4} />
                  <text x={gx} y={gy + 4} textAnchor="middle" className="sk2-glyph-text">
                    {g.symbol}
                  </text>
                </g>
              )
            })}
            {view.points.map((p) => {
              const [x, y] = toScreen(p.at)
              return (
                <g key={p.id} data-testid={`sketch-pt-${p.id}`}>
                  <circle cx={x} cy={y} r={p.selected ? 6 : 4.5} className={`sk2-pt ${p.selected ? 'selected' : ''} ${p.free ? 'free' : ''} ${p.fixed ? 'fixed' : ''} ${p.openEnd ? 'open' : ''} ${p.inChain ? 'chain' : ''}`}>
                    <title>{p.id}</title>
                  </circle>
                </g>
              )
            })}
            <defs>
              <marker id="sk2-arrow" viewBox="0 0 10 10" refX="5" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                <path d="M0 0 L10 5 L0 10 z" className="sk2-arrow" />
              </marker>
            </defs>
          </svg>

          <div className="sk2-side">
            <div className="pp-caption muted selectable" data-testid="sketch-dof-words">
              {view.badge.words}
            </div>
            <div className="pp-caption" data-testid="sketch-tool-hint">
              {view.toolHint}
            </div>
            {view.shapeNote && (
              <div className="pp-caption muted selectable" data-testid="sketch-shape-note">
                {view.shapeNote}
              </div>
            )}
            <div className="group-heading">Rules</div>
            {view.paletteHint && <div className="pp-caption muted">{view.paletteHint}</div>}
            <div className="sk2-palette" data-testid="sketch-palette">
              {view.palette.map((r) => (
                <button key={r.rule} className="secondary sk2-rule" title={r.what} onClick={() => void act({ op: 'addRule', rule: r.rule })} data-testid={`sketch-rule-${r.rule}`}>
                  <span className="sk2-rule-symbol" aria-hidden="true">
                    {r.symbol}
                  </span>
                  <span>
                    <span className="pp-body-medium">{r.title}</span>
                    {r.reading && <span className="pp-caption muted"> {r.reading}</span>}
                    <br />
                    <span className="pp-micro muted">{r.what}</span>
                  </span>
                </button>
              ))}
            </div>
            {ruleSelected && (
              <div className="card sk2-measure" data-testid="sketch-measure">
                <div className="pp-caption muted">{ruleSelected.title}</div>
                <div className="row-between">
                  <button className="secondary" onClick={() => startEdit(ruleSelected.rule, ruleSelected.linked ?? ruleSelected.editText)} data-testid="sketch-measure-edit">
                    {ruleSelected.text}
                  </button>
                  {view.variables.length > 0 && (
                    <select
                      aria-label="Follows a variable"
                      value={ruleSelected.linked ?? ''}
                      onChange={(e) => void act({ op: 'link', rule: ruleSelected.rule, formula: e.target.value || null })}
                      data-testid="sketch-measure-link"
                    >
                      <option value="">No variable</option>
                      {ruleSelected.linked && !view.variables.includes(ruleSelected.linked) && <option value={ruleSelected.linked}>= {ruleSelected.linked}</option>}
                      {view.variables.map((n) => (
                        <option key={n} value={n}>
                          = {n}
                        </option>
                      ))}
                    </select>
                  )}
                </div>
              </div>
            )}
            {view.selectionText && <div className="pp-caption muted">{view.selectionText}</div>}
            {view.note && (
              <div className="pp-caption-semi selectable" role="status" data-testid="sketch-note">
                {view.note}
              </div>
            )}
            {view.openNote && (
              <div className="pp-caption shape-bad selectable" data-testid="sketch-open-note">
                {view.openNote}
              </div>
            )}
            {error && (
              <div className="pp-caption shape-bad selectable" role="alert">
                {error}
              </div>
            )}
            <div className="pp-micro muted">{view.countsText}</div>
          </div>
        </div>
        <div className="row-between">
          <button className="secondary" onClick={onCancel} data-testid="sketch-editor-cancel">
            Cancel
          </button>
          <button className="primary" onClick={onDone} data-testid="sketch-editor-done">
            Done
          </button>
        </div>
      </div>
    </div>
  )
}
