// MEASURE ON THE MODEL: the Library model in 3D, click two points on it, and the hub says how far apart they are. The Mac twin of the
// phone's Measure mode in `ModelWorkCanvas.swift` / `ModelWorkModel.measure()`.
//
// This file draws and counts clicks. It converts no point, rounds no number and writes no sentence: the 3D view hands over SCENE points
// (`Stage3D.pickAt`), and Rust (`modelpick.rs`) turns them into plate millimetres, asks the hub (`POST /v1/cad/model/measure`) and says
// the answer. The placement it sends back (`holder`, `turn`) is the one Rust chose for the picture, so the two cannot drift.
//
// A measure READS the model and saves nothing; it addresses no printer. It begins at the click on the second point, or at the snap
// switch once two points are down, and nowhere else: not on open, not on a timer, not on a retry. A second click while one is being
// asked for is ignored, so a double click is one question.

import { useEffect, useRef, useState } from 'react'
import { api, message, type MeasureView, type ModelChoice, type PickWords, type ViewerModel } from './api'
import { Canvas, useStage } from './Viewer'

type Point = [number, number, number]

/** A click that moved more than this many pixels between press and release was a drag (turning the model), not a pick. */
const DRAG_PX = 5

export function ModelMeasure({ model, words }: { model: ModelChoice; words: PickWords }) {
  const host = useRef<HTMLDivElement | null>(null)
  const { stage, failed } = useStage(host)
  const [view, setView] = useState<ViewerModel | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [a, setA] = useState<Point | null>(null)
  const [b, setB] = useState<Point | null>(null)
  const [snap, setSnap] = useState(false)
  const [asking, setAsking] = useState(false)
  const [result, setResult] = useState<MeasureView | null>(null)
  const [error, setError] = useState<string | null>(null)
  /** Set synchronously, so two clicks in one frame cannot both pass the "not asking" check before a render. */
  const busy = useRef(false)
  /** Bumped on every question, so a slow answer for points the customer has since replaced is dropped. */
  const ask = useRef(0)
  const down = useRef<{ x: number; y: number } | null>(null)

  useEffect(() => {
    let live = true
    // The model as the 3D view draws it, with no printer: the placement is then the plain one (nothing is turned to fit a plate).
    api
      .viewerModel({ path: model.path, adaptJob: null, name: model.name }, null, null)
      .then((m) => live && setView(m))
      .catch((e) => live && setLoadError(message(e)))
    return () => {
      live = false
    }
  }, [model.path, model.name])

  const placement = view?.stage.placement

  // The model and the plate, once both are here.
  useEffect(() => {
    if (!stage || !view || view.problem) return
    stage.setPlate(view.stage.plate, view.stage.camera.sceneRadius)
    stage.setCamera(view.stage.camera)
    stage.setModel(view.parts, view.stage.placement.holder, view.stage.placement.turn)
  }, [stage, view])

  useEffect(() => {
    stage?.setMarks([a, b].filter((p): p is Point => p !== null))
  }, [stage, a, b])

  const measure = (from: Point, to: Point, withSnap: boolean) => {
    if (!placement || busy.current) return
    const mine = ++ask.current
    busy.current = true
    setAsking(true)
    setError(null)
    setResult(null)
    api
      .modelworkMeasure(model.id, from, to, placement.holder, placement.turn, withSnap)
      .then((r) => ask.current === mine && setResult(r))
      .catch((e) => ask.current === mine && setError(message(e)))
      .finally(() => {
        if (ask.current === mine) {
          busy.current = false
          setAsking(false)
        }
      })
  }

  /** The phone's rule: the first click (or the first after an answer) starts a pair; the second asks the hub. */
  const picked = (p: Point) => {
    if (busy.current || !placement) return
    if (a === null || b !== null) {
      ask.current++
      setA(p)
      setB(null)
      setResult(null)
      setError(null)
    } else {
      setB(p)
      measure(a, p, snap)
    }
  }

  // A click that was not a drag. `mousedown` and `click` rather than pointer events: OrbitControls owns the pointer, and a browser
  // sends these two as well.
  useEffect(() => {
    const el = host.current
    if (!el || !stage) return
    const onDown = (e: MouseEvent) => {
      down.current = { x: e.clientX, y: e.clientY }
    }
    const onClick = (e: MouseEvent) => {
      const d = down.current
      down.current = null
      if (d && Math.hypot(e.clientX - d.x, e.clientY - d.y) > DRAG_PX) return
      const hit = stage.pickAt(e.clientX, e.clientY)
      if (hit) picked(hit.point)
    }
    el.addEventListener('mousedown', onDown)
    el.addEventListener('click', onClick)
    return () => {
      el.removeEventListener('mousedown', onDown)
      el.removeEventListener('click', onClick)
    }
  })

  const toggleSnap = (on: boolean) => {
    setSnap(on)
    // The phone asks again for the same two points with the switch changed.
    if (a && b) measure(a, b, on)
  }

  if (loadError && !view) {
    return (
      <div className="notice bad pp-body selectable" role="alert" data-testid="measure-load-error">
        {loadError}
      </div>
    )
  }
  if (view?.problem) {
    return (
      <div className="notice bad pp-body selectable" role="alert" data-testid="measure-problem">
        {view.problem}
      </div>
    )
  }

  const note = !a ? words.measureStart : !b ? words.measureFirst : null
  return (
    <div className="card detail-card stack" data-testid="measure-panel">
      <div className="pp-caption muted selectable">{words.measureHelp}</div>
      <Canvas hostRef={host} failed={failed} noWebgl={words.no3d} busy={!view ? words.readingModel : null} />
      <label className="pp-caption row" style={{ gap: 8 }}>
        <input type="checkbox" checked={snap} onChange={(e) => toggleSnap(e.target.checked)} disabled={asking} data-testid="measure-snap" />
        {words.snapLabel}
      </label>
      {note && (
        <div className="pp-body selectable" data-testid="measure-note">
          {note}
        </div>
      )}
      {asking && (
        <div className="pp-caption muted" data-testid="measure-asking">
          <span className="spinner" /> {words.measuring}
        </div>
      )}
      {!asking && result && (
        <div className="notice good" data-testid="measure-result">
          <div className="pp-title" data-testid="measure-distance">
            {result.distance}
          </div>
          <div className="pp-body muted" data-testid="measure-axes">
            {result.axes}
          </div>
          {result.snappedNote && (
            <div className="pp-caption muted" data-testid="measure-snapped">
              {result.snappedNote}
            </div>
          )}
        </div>
      )}
      {!asking && error && (
        <div className="notice bad pp-body selectable" role="alert" data-testid="measure-error">
          {error}
        </div>
      )}
    </div>
  )
}
