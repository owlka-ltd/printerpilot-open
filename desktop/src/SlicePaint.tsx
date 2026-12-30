// PAINT ON THE MODEL (slice C3): OrcaSlicer's support, seam, colour and fuzzy-skin painting, from the slice screen. The Mac twin of the
// phone's `SlicePaintView.swift`.
//
// This file draws and passes pointer positions on. Everything else is Rust's (`slice_paint.rs`): the words, which brushes are offered,
// the strokes (held there, so they survive this screen closing and go with the next slice), the colours, and the conversion of a
// picked scene point into the plate millimetres the hub speaks. The 3D view finds the point under the pointer (`Stage3D.pickAt`) and
// paints the skin Rust describes (`Stage3D.setPaint`). NOTHING HERE SLICES AND NOTHING WRITES: opening the screen is one read of the
// hub; the brush, the drag, Undo and Clear send nothing. The strokes go with the Slice button.
//
// A drag is sent in batches in the order it happened, one call at a time: a press starts a stroke, moves extend it, and the release
// ends it. The left button paints; the right button turns the model (the phone's two fingers); the scroll wheel zooms; and the switch
// "Turn the model instead of painting" gives the left button back to turning, for a trackpad with no right button.

import { useCallback, useEffect, useRef, useState } from 'react'
import { api, message, type PaintPlace, type PaintRow, type PaintView, type PlateInput, type SettingsFor, type ViewerModel } from './api'
import { Canvas, useStage } from './Viewer'

type Point = [number, number, number]
type Phase = 'began' | 'moved' | 'ended'

export default function SlicePaint({
  modelPath,
  plate,
  target,
  onRow,
  onClose,
}: {
  modelPath: string
  plate: PlateInput | null
  target: SettingsFor
  /** The slice screen's "Painted" pill, as it is after each change. */
  onRow: (row: PaintRow) => void
  onClose: () => void
}) {
  const host = useRef<HTMLDivElement | null>(null)
  const { stage, failed } = useStage(host)
  const [model, setModel] = useState<ViewerModel | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [pv, setPv] = useState<PaintView | null>(null)
  const [openError, setOpenError] = useState<string | null>(null)
  const [turning, setTurning] = useState(false)
  const place = useRef<PaintPlace | null>(null)
  const placement = model?.stage.placement
  place.current = placement ? { holder: placement.holder as Point, turn: placement.turn } : null

  const took = useCallback(
    (v: PaintView) => {
      setPv(v)
      onRow(v.row)
      return v
    },
    [onRow],
  )

  // The model as the 3D view draws it, with no printer: the plain placement, in the plate frame the strokes are sent in.
  useEffect(() => {
    let live = true
    api
      .viewerModel({ path: modelPath, adaptJob: null, name: modelPath.split('/').pop() || modelPath }, null, null)
      .then((m) => live && setModel(m))
      .catch((e) => live && setLoadError(message(e)))
    return () => {
      live = false
    }
  }, [modelPath])

  useEffect(() => {
    if (!stage || !model || model.problem) return
    stage.setPlate(model.stage.plate, model.stage.camera.sceneRadius)
    stage.setCamera(model.stage.camera)
    stage.setModel(model.parts, model.stage.placement.holder, model.stage.placement.turn)
  }, [stage, model])

  // ONE read of the hub once the model is placed (the placement is what puts the paint where it was painted).
  const opened = useRef<string | null>(null)
  useEffect(() => {
    if (!model || model.problem) return
    const key = `${modelPath}|${plate?.options.plate ?? 0}`
    if (opened.current === key) return
    opened.current = key
    setOpenError(null)
    api
      .slicePaintOpen(target, modelPath, plate, { holder: model.stage.placement.holder as Point, turn: model.stage.placement.turn })
      .then(took)
      .catch((e) => setOpenError(message(e)))
  }, [model, modelPath, plate, target, took])

  // The skin follows what Rust says is painted (after the model is there: its meshes are what the skin covers).
  useEffect(() => {
    if (stage && model && !model.problem && pv) stage.setPaint(pv.dabs)
  }, [stage, model, pv])

  useEffect(() => {
    stage?.setBrushMode(!turning)
  }, [stage, turning])

  // ---- the drag: a queue of touches, sent one at a time in order, consecutive moves joined ----
  const queue = useRef<{ phase: Phase; points: Point[] }[]>([])
  const sending = useRef(false)
  const pump = useCallback(() => {
    if (sending.current) return
    const next = queue.current.shift()
    const p = place.current
    if (!next || !p) return
    sending.current = true
    api
      .slicePaintTouch(next.phase, next.points, p)
      .then(took)
      .catch((e) => setOpenError(message(e)))
      .finally(() => {
        sending.current = false
        pump()
      })
  }, [took])
  const send = useCallback(
    (phase: Phase, points: Point[]) => {
      const last = queue.current[queue.current.length - 1]
      if (phase === 'moved' && last?.phase === 'moved') last.points.push(...points)
      else queue.current.push({ phase, points })
      pump()
    },
    [pump],
  )

  // Pointer events, so a mouse, a pen and a finger all paint the same way: the left button, the pen tip, or ONE finger. A second
  // finger ends the stroke and turns the model (the phone's two fingers; `Stage3D.setBrushMode`). The right button turns it too.
  const drawing = useRef<number | null>(null)
  useEffect(() => {
    const el = host.current
    if (!el || !stage) return
    const fingers = new Set<number>()
    const end = () => {
      if (drawing.current === null) return
      drawing.current = null
      send('ended', [])
    }
    const onDown = (e: PointerEvent) => {
      if (e.pointerType === 'touch') {
        fingers.add(e.pointerId)
        if (fingers.size > 1) return end()
      }
      if (e.button !== 0 || turning || !place.current || drawing.current !== null) return
      const hit = stage.pickAt(e.clientX, e.clientY)
      if (!hit) return
      drawing.current = e.pointerId
      send('began', [hit.point])
    }
    const onMove = (e: PointerEvent) => {
      if (drawing.current === null || e.pointerId !== drawing.current) return
      const hit = stage.pickAt(e.clientX, e.clientY)
      if (hit) send('moved', [hit.point])
    }
    const onUp = (e: PointerEvent) => {
      fingers.delete(e.pointerId)
      if (e.pointerId === drawing.current) end()
    }
    el.addEventListener('pointerdown', onDown)
    el.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
    window.addEventListener('pointercancel', onUp)
    return () => {
      el.removeEventListener('pointerdown', onDown)
      el.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
      window.removeEventListener('pointercancel', onUp)
    }
  }, [stage, turning, send])

  const brush = (change: Parameters<typeof api.slicePaintBrush>[0]) => {
    const p = place.current
    if (p) api.slicePaintBrush(change, p).then(took).catch((e) => setOpenError(message(e)))
  }
  const act = (f: (p: PaintPlace) => Promise<PaintView>) => {
    const p = place.current
    if (p) f(p).then(took).catch((e) => setOpenError(message(e)))
  }

  const problem = loadError ?? model?.problem ?? openError
  return (
    <div className="ss slice-paint" data-testid="slice-paint">
      <div className="row-between">
        <h3 className="group-heading" style={{ margin: 0 }}>
          {pv?.title ?? 'Paint'}
        </h3>
        <button className="secondary" onClick={onClose} data-testid="sp-done">
          Done
        </button>
      </div>

      {problem && (
        <div className="notice bad pp-body selectable" role="alert" data-testid="sp-problem">
          {problem}
        </div>
      )}

      <Canvas hostRef={host} failed={failed} noWebgl={pv?.no3d ?? 'This computer could not start 3D drawing.'} busy={!model || !pv ? (pv?.readingModel ?? 'Your Mac is reading the model…') : null} />

      {pv && (
        <div className="stack" data-testid="sp-controls">
          <div className="row" style={{ gap: 6, flexWrap: 'wrap' }} role="group" aria-label="Paint">
            {pv.kinds.map((k) => (
              <button key={k.id} className="choice" aria-pressed={pv.kind === k.id} onClick={() => brush({ kind: k.id })} data-testid={`sp-kind-${k.id}`}>
                {k.title}
              </button>
            ))}
          </div>
          <div className="row" style={{ gap: 6, flexWrap: 'wrap' }} role="group" aria-label="Brush">
            {pv.modes.map((m) => (
              <button key={m.id} className="choice" aria-pressed={pv.mode === m.id} onClick={() => brush({ mode: m.id })} data-testid={`sp-mode-${m.id}`}>
                {m.title}
              </button>
            ))}
          </div>
          {pv.filaments.length > 0 && (
            <div className="row" style={{ gap: 6, flexWrap: 'wrap' }} role="group" aria-label="Filament" data-testid="sp-filaments">
              {pv.filaments.map((f) => (
                <button
                  key={f.number}
                  className="choice"
                  aria-pressed={f.chosen}
                  aria-label={f.words + (f.chosen ? ', chosen' : '')}
                  onClick={() => brush({ filament: f.number })}
                  data-testid={`sp-filament-${f.number}`}
                >
                  <span className="sp-dot" style={{ background: f.colour }} /> {f.label}
                </button>
              ))}
            </div>
          )}
          <label className="pp-caption row" style={{ gap: 10, alignItems: 'center' }}>
            <span className="muted">{pv.brushLabel}</span>
            <input
              type="range"
              min={pv.radiusMin}
              max={pv.radiusMax}
              step={0.5}
              value={pv.radiusMm}
              onChange={(e) => brush({ radiusMm: Number(e.target.value) })}
              data-testid="sp-brush-size"
              style={{ flex: 1 }}
            />
            <span data-testid="sp-brush-text">{pv.brushText}</span>
          </label>
          <label className="pp-caption row" style={{ gap: 8 }}>
            <input type="checkbox" checked={turning} onChange={(e) => setTurning(e.target.checked)} data-testid="sp-turn" />
            {pv.turnLabel}
          </label>
          <div className="pp-caption muted selectable" data-testid="sp-gesture">
            {pv.gesture}
          </div>
          <div className="stack" style={{ gap: 4 }} data-testid="sp-legend">
            {pv.legend.map((l) => (
              <div key={l.words} className="pp-caption row" style={{ gap: 6, alignItems: 'center' }}>
                <span className="sp-dot" style={{ background: l.colour }} /> {l.words}
              </div>
            ))}
          </div>
          <div className="row" style={{ gap: 10, alignItems: 'center' }}>
            <button className="secondary" disabled={!pv.canUndo} onClick={() => act((p) => api.slicePaintUndo(p))} data-testid="sp-undo">
              {pv.undo}
            </button>
            <button className="secondary" disabled={!pv.canClear} onClick={() => act((p) => api.slicePaintClear(p))} data-testid="sp-clear">
              {pv.clear}
            </button>
            <span style={{ flex: 1 }} />
            <span className="pp-caption muted" data-testid="sp-count">
              {pv.countText}
            </span>
          </div>
          {pv.problem && (
            <div className="pp-caption selectable notice bad" role="alert" data-testid="sp-note-problem">
              {pv.problem}
            </div>
          )}
          {pv.cutNote && (
            <div className="pp-caption muted" data-testid="sp-cut">
              {pv.cutNote}
            </div>
          )}
          <div className="pp-caption muted selectable" data-testid="sp-note">
            {pv.note}
          </div>
          <div className="pp-caption muted selectable" data-testid="sp-footnote">
            {pv.footnote}
          </div>
        </div>
      )}
    </div>
  )
}
