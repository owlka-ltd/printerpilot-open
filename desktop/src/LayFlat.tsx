// LAY FLAT on the model page (redesign, mac-07 "Change the model"): the Mac twin of the phone's Lay flat mode in
// `ModelWorkCanvas.swift`. The model in 3D; click the face that should sit on the bed; "Lay this face flat" turns it so.
//
// This file draws and counts clicks. The 3D view hands over the SCENE point and the face's normal (`Stage3D.pickAt`); Rust
// (`modelpick.rs`) puts both in the plate frame and sends the hub's own `lay_flat` step (`POST /v1/cad/model/edit`), which
// saves a NEW Library model; the original is not changed. Nothing is sent on a click on the model, only on the button, and a
// second press while one is being made is ignored. It touches no printer.
import { useEffect, useRef, useState } from 'react'
import { api, message, type ModelChoice, type ViewerModel } from './api'
import { Canvas, useStage } from './Viewer'

type Hit = { point: [number, number, number]; normal: [number, number, number] }

const DRAG_PX = 5
export const LAY_FLAT_HELP = 'Click the face that should sit on the bed.'
export const LAY_FLAT_READY = 'Lay this face flat turns the model so that face sits on the bed. It is saved as a new model; your original is not changed.'

export default function LayFlat({ model, onDone, onClose }: { model: ModelChoice; onDone: (saved: ModelChoice) => void; onClose: () => void }) {
  const host = useRef<HTMLDivElement | null>(null)
  const { stage, failed } = useStage(host)
  const [view, setView] = useState<ViewerModel | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [hit, setHit] = useState<Hit | null>(null)
  const [busy, setBusy] = useState(false)
  const busyRef = useRef(false)
  const [error, setError] = useState<string | null>(null)
  const down = useRef<{ x: number; y: number } | null>(null)

  useEffect(() => {
    let live = true
    api
      .viewerModel({ path: model.path, adaptJob: null, name: model.name }, null, null)
      .then((m) => live && setView(m))
      .catch((e) => live && setLoadError(message(e)))
    return () => {
      live = false
    }
  }, [model.path, model.name])

  useEffect(() => {
    if (!stage || !view || view.problem) return
    stage.setPlate(view.stage.plate, view.stage.camera.sceneRadius)
    stage.setCamera(view.stage.camera)
    stage.setModel(view.parts, view.stage.placement.holder, view.stage.placement.turn)
  }, [stage, view])
  useEffect(() => {
    stage?.setMarks(hit ? [hit.point] : [])
  }, [stage, hit])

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
      if (busyRef.current) return
      const h = stage.pickAt(e.clientX, e.clientY)
      if (h) {
        setHit(h)
        setError(null)
      }
    }
    el.addEventListener('mousedown', onDown)
    el.addEventListener('click', onClick)
    return () => {
      el.removeEventListener('mousedown', onDown)
      el.removeEventListener('click', onClick)
    }
  })

  const lay = () => {
    const p = view?.stage.placement
    if (!hit || !p || busyRef.current) return
    busyRef.current = true
    setBusy(true)
    setError(null)
    api
      .modelLayFlat(model.id, model.name, hit.point, hit.normal, p.holder, p.turn)
      .then((d) => onDone(d.saved))
      .catch((e) => setError(message(e)))
      .finally(() => {
        busyRef.current = false
        setBusy(false)
      })
  }

  return (
    <div className="card" data-testid="lay-flat">
      <div className="row">
        <div className="h3 grow">Lay flat</div>
        <button className="btn sec sm" onClick={onClose} disabled={busy} data-testid="lay-flat-close">
          Close
        </button>
      </div>
      <div className="cap" style={{ fontSize: 13, margin: '4px 0 10px' }} data-testid="lay-flat-note">
        {hit ? LAY_FLAT_READY : LAY_FLAT_HELP}
      </div>
      {loadError && !view ? (
        <div className="cap" role="alert">
          {loadError}
        </div>
      ) : view?.problem ? (
        <div className="cap" role="alert">
          {view.problem}
        </div>
      ) : (
        <div style={{ height: 320 }}>
          <Canvas hostRef={host} failed={failed} noWebgl="This computer could not start 3D drawing." busy={!view ? 'Your Mac is reading the model…' : null} />
        </div>
      )}
      {error && (
        <div className="cap selectable" role="alert" style={{ color: 'var(--rd-dangerink)', marginTop: 8 }}>
          {error}
        </div>
      )}
      <button className="btn" style={{ marginTop: 10, width: '100%' }} disabled={!hit || busy || !view} onClick={lay} data-testid="lay-flat-go">
        {busy ? 'Turning it…' : 'Lay this face flat'}
      </button>
    </div>
  )
}
