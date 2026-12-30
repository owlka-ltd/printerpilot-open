// COPIES, FILL THE PLATE AND SIZE, INSIDE THE 3D VIEWER (review gap 7; the phone's `Viewer/CopiesModel.swift`). Asking
// re-renders the plate and does nothing else: the hub lays the copies out on the chosen printer's bed and writes a new plate
// file, which the viewer then shows (and "Slicer settings" opens on). Nothing is sliced here; nothing goes to a printer.
// More than fit is not an error screen: the hub's words, and "Use N" with the number that does fit.
import { useEffect, useRef, useState } from 'react'
import { api, message, type ViewerCopies, type ViewerExtent } from './api'

/** The phone's range and its pause after the last tap (a run of "+" is one question, not nine). */
export const COPIES_MAX = 400
export const COPIES_DEBOUNCE_MS = 450
/** Size steps: 10% at a time, from a quarter of the file's own size to four times it. */
export const SCALE_MIN = 0.25
export const SCALE_MAX = 4
export const stepScale = (s: number, dir: 1 | -1) => Math.min(SCALE_MAX, Math.max(SCALE_MIN, Math.round((s + dir * 0.1) * 10) / 10))
export const sizeWords = (e: ViewerExtent | null, s: number) =>
  e ? `${Math.round(e.width * s)} × ${Math.round(e.depth * s)} × ${Math.round(e.height * s)} mm` : null

export function CopiesBar({
  path,
  printerId,
  printerName,
  extent,
  onPlate,
}: {
  /** The model as the customer opened it: every ask starts from this file, never from a plate already made. */
  path: string
  printerId: string | null
  printerName: string | null
  extent: ViewerExtent | null
  /** The plate to show: the hub's new file, or null for the model as it was. */
  onPlate: (plate: { path: string; placed: number } | null) => void
}) {
  const [wanted, setWantedState] = useState(1)
  const [scale, setScaleState] = useState(1)
  // The newest values, so presses that land before a redraw still count up from each other (eight presses are eight).
  const now = useRef({ wanted: 1, scale: 1 })
  const setWanted = (n: number) => {
    now.current.wanted = n
    setWantedState(n)
  }
  const setScale = (n: number) => {
    now.current.scale = n
    setScaleState(n)
  }
  const [said, setSaid] = useState<ViewerCopies | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  const ask = useRef(0)
  useEffect(() => () => clearTimeout(timer.current), [])
  // Another printer is another bed: start again from one copy at the file's own size.
  useEffect(() => {
    setWanted(1)
    setScale(1)
    setSaid(null)
    setProblem(null)
  }, [printerId])

  const send = (count: number, fill: boolean, s: number) => {
    // A direct ask (Fill the plate, Use N, or the debounce firing) replaces any +/- or size press still waiting: without
    // this a "-" then "Fill the plate" inside the debounce sent the stale count AFTER the fill and his filled plate went
    // back to one copy (Mac UX sweep).
    clearTimeout(timer.current)
    if (!printerId) return
    const me = ++ask.current
    setBusy(true)
    setProblem(null)
    api
      .viewerCopies(path, printerId, count, fill, s)
      .then((r) => {
        if (me !== ask.current) return
        setSaid(r)
        if (r.path) {
          setWanted(r.placed)
          onPlate(r.placed === 1 && Math.abs(s - 1) < 1e-9 ? null : { path: r.path, placed: r.placed })
        }
      })
      .catch((e) => me === ask.current && setProblem(message(e)))
      .finally(() => me === ask.current && setBusy(false))
  }
  const later = (count: number, s: number) => {
    clearTimeout(timer.current)
    timer.current = setTimeout(() => send(count, false, s), COPIES_DEBOUNCE_MS)
  }
  const setCount = (delta: number) => {
    const c = Math.min(COPIES_MAX, Math.max(1, now.current.wanted + delta))
    setWanted(c)
    later(c, now.current.scale)
  }
  const setSize = (s: number) => {
    setScale(s)
    later(now.current.wanted, s)
  }

  if (said?.unavailable) return null
  if (!printerId) {
    return (
      <div className="viewer-copies pp-caption muted" data-testid="viewer-copies-bar">
        Choose a printer above to set copies, fill its plate or change the size.
      </div>
    )
  }
  return (
    <div className="viewer-copies" data-testid="viewer-copies-bar">
      <div className="pp-micro muted">COPIES ON THE {printerName?.toUpperCase() ?? 'PLATE'}</div>
      <div className="viewer-step">
        <button className="secondary" aria-label="One copy fewer" disabled={wanted <= 1} onClick={() => setCount(-1)}>
          −
        </button>
        <span className="pp-body-medium" data-testid="viewer-copies-count">
          {wanted === 1 ? '1 copy' : `${wanted} copies`}
        </span>
        <button className="secondary" aria-label="One copy more" disabled={wanted >= COPIES_MAX} onClick={() => setCount(1)}>
          +
        </button>
        {/* NEVER greyed while a plate is laying out: a browser drops a press on a disabled button without a word, so a press
            just after "+" or "-" did nothing. The newest ask wins (`ask.current`), so it is safe to take it at any time. */}
        <button className="secondary" onClick={() => send(1, true, now.current.scale)} data-testid="viewer-fill">
          Fill the plate
        </button>
      </div>
      <div className="pp-micro muted" style={{ marginTop: 6 }}>SIZE</div>
      <div className="viewer-step">
        <button className="secondary" aria-label="Smaller" disabled={scale <= SCALE_MIN} onClick={() => setSize(stepScale(now.current.scale, -1))}>
          −
        </button>
        <span className="pp-body-medium" data-testid="viewer-size">
          {Math.round(scale * 100)}%
        </span>
        <button className="secondary" aria-label="Bigger" disabled={scale >= SCALE_MAX} onClick={() => setSize(stepScale(now.current.scale, 1))}>
          +
        </button>
        {scale !== 1 && (
          <button className="secondary" onClick={() => setSize(1)} data-testid="viewer-size-reset">
            Original size
          </button>
        )}
      </div>
      {sizeWords(extent, scale) && <div className="pp-caption muted">{sizeWords(extent, scale)}</div>}
      {busy && (
        <div className="pp-caption muted">
          <span className="spinner" /> Laying out the plate…
        </div>
      )}
      {said?.note && !busy && <div className="pp-caption selectable" data-testid="viewer-copies-note">{said.note}</div>}
      {(said?.problem || problem) && !busy && (
        <div className="pp-caption bad-text selectable" role="alert" data-testid="viewer-copies-problem">
          {said?.problem ?? problem}{' '}
          {said?.offer && (
            <button className="secondary sm" onClick={() => send(said.offer!, false, now.current.scale)} data-testid="viewer-copies-offer">
              Use {said.offer}
            </button>
          )}
        </div>
      )}
      <div className="pp-caption muted">Nothing is sliced here. Slice it from Slicer settings when it looks right.</div>
    </div>
  )
}
