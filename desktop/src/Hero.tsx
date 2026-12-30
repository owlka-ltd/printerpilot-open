// The running-print card of the Printers screen, laid out the way the user drew it: the printer's photo is the hero on the LEFT
// with the model render under it (big enough to read); the camera is on the RIGHT, then the print's name, layer, time left and
// the Issues button; and the progress bar is the camera timeline (flags as ticks, draggable). That one card replaces the Cameras
// screen.
//
// This file draws. The words (state, layer, ETA, the print's name, the no-camera sentence, which Library model a print
// was made from) are decided in Rust; the one label written here is the Issues button's.
import { useEffect, useRef, useState } from 'react'
import { Picture } from './Picture'
import { OpensFullSize } from './OpensFullSize'
import { Recorded, REFRESH_MS, useStill, type CameraOpenAt } from './Cameras'
import { api, message, type CameraFlag, type CameraPlayback, type CameraTile, type KeptPrint, type ModelChoice, type PrinterCard } from './api'

/** How often the camera's still is asked for on the list. A still, not a stream. */
export const CARD_STILL_MS = 5000
/** How often the model is asked for again while the hub is still getting the print's file. */
export const FETCH_RETRY_MS = 5000

const PHOTOS = import.meta.glob('./assets/printers/*.jpg', { eager: true, query: '?url', import: 'default' }) as Record<string, string>

export function photoUrl(key: string | null): string | null {
  return key ? (PHOTOS[`./assets/printers/${key}.jpg`] ?? null) : null
}

function pillClass(label: string): string {
  const l = label.toLowerCase()
  if (l === 'printing') return 'printing'
  if (l === 'paused') return 'paused'
  if (l === 'error') return 'error'
  if (l === 'offline') return 'offline'
  return 'idle'
}

/** Compact state: a dot and the word. */
export function StateChip({ label }: { label: string }) {
  return (
    <span className={`state-chip ${pillClass(label)}`} data-testid="state-chip">
      <span className="dot" aria-hidden="true" />
      {label}
    </span>
  )
}

/** The printer's own photo; with none shipped for its model, the name on a plain tile, never a photo of another printer. */
export function PrinterPhoto({ p }: { p: PrinterCard }) {
  const url = photoUrl(p.photo_key)
  return (
    <div className="hero-photo" data-testid="hero-photo">
      {url ? <OpensFullSize src={url} alt={p.name} /> : <span className="pp-caption muted">{p.name}</span>}
    </div>
  )
}

/** True while this window is on screen. The card's camera is only asked for then. */
export function usePageVisible(): boolean {
  const [v, setV] = useState(() => document.visibilityState !== 'hidden')
  useEffect(() => {
    const f = () => setV(document.visibilityState !== 'hidden')
    document.addEventListener('visibilitychange', f)
    return () => document.removeEventListener('visibilitychange', f)
  }, [])
  return v
}

/** "Issues (N)": N is the flags that are not plain state changes. With none, but some notes, "No issues · M notes". */
export function issuesLabel(flags: Pick<CameraFlag, 'kind'>[]): string {
  const issues = flags.filter((f) => f.kind !== 'state').length
  const notes = flags.length - issues
  if (issues > 0) return `Issues (${issues})`
  if (notes > 0) return `No issues · ${notes} ${notes === 1 ? 'note' : 'notes'}`
  return 'No issues'
}

/**
 * The issues of a running print. With `onOpenAt` (review gap 8, the phone's IssuesSheet) every row is a button that opens
 * the camera at that moment, and "Open the camera at the first problem" leads.
 */
export function IssuesSheet({ flags, name, onClose, onOpenAt }: { flags: CameraFlag[]; name: string; onClose: () => void; onOpenAt?: (at: CameraOpenAt) => void }) {
  const issues = flags.filter((f) => f.kind !== 'state')
  const notes = flags.filter((f) => f.kind === 'state')
  const row = (f: CameraFlag, i: number) => {
    const body = (
      <>
        <div className="pp-micro">
          {f.kindLabel} {f.layerText && <span className="muted">{f.layerText}</span>} <span className="muted">{f.timeText}</span>
        </div>
        <div className="pp-body selectable">{f.text}</div>
      </>
    )
    return onOpenAt ? (
      <button key={i} className={`card camera-flag kind-${f.kind}`} style={{ textAlign: 'left', width: '100%' }} onClick={() => onOpenAt(f.atMs)} aria-label={`Open the camera at ${f.timeText}: ${f.text}`} data-testid="issue-row">
        {body}
      </button>
    ) : (
      <div key={i} className={`card camera-flag kind-${f.kind}`} data-testid="issue-row">
        {body}
      </div>
    )
  }
  return (
    <div className="sheet-back" role="dialog" aria-modal="true" aria-label={`Issues on ${name}`} data-testid="issues-sheet">
      <div className="sheet">
        <div className="row-between">
          <h2 className="pp-title" style={{ margin: 0 }}>
            {name}
          </h2>
          <button className="secondary" onClick={onClose} data-testid="close-issues">
            Close
          </button>
        </div>
        <div className="stack" style={{ marginTop: 12 }}>
          {onOpenAt && flags.some((f) => f.isProblem) && (
            <button className="secondary" style={{ color: 'var(--danger)', fontWeight: 600 }} onClick={() => onOpenAt('first')} data-testid="issues-first-problem">
              ⚑ Open the camera at the first problem
            </button>
          )}
          {issues.map(row)}
          {notes.length > 0 && <h3 className="group-heading">Notes</h3>}
          {notes.map(row)}
          {flags.length === 0 && <div className="pp-body muted">Nothing has been flagged on this print.</div>}
        </div>
      </div>
    </div>
  )
}

export function RunningCard({
  p,
  onOpenDetail,
  onOpenCamera,
  onOpenModel,
  onOpenKept,
  onOpenLibrary,
}: {
  p: PrinterCard
  onOpenDetail: (id: string) => void
  onOpenCamera: (t: CameraTile) => void
  onOpenModel: (m: ModelChoice, scale?: number | null) => void
  /** No model is linked but the hub kept the print's G-code: open that. */
  onOpenKept?: (k: KeptPrint) => void
  onOpenLibrary: () => void
}) {
  const visible = usePageVisible()
  const cam = p.camera
  const [tl, setTl] = useState<CameraPlayback | null>(null)
  const [index, setIndex] = useState(0)
  const [scrubbing, setScrubbing] = useState(false)
  const [sheet, setSheet] = useState(false)
  const [unsure, setUnsure] = useState<string | null>(null)

  // The timeline: one thinned answer per card (never the full index), refreshed while the window is visible and the
  // handle is not being dragged. A failed refresh keeps the last good one.
  useEffect(() => {
    if (!cam || !visible) return
    let live = true
    const load = () =>
      api
        .heroTimeline(p.id)
        .then((v) => live && !scrubbing && setTl(v))
        .catch(() => {})
    void load()
    const t = setInterval(load, REFRESH_MS)
    return () => {
      live = false
      clearInterval(t)
    }
  }, [p.id, cam, visible, scrubbing])

  const ready = tl?.phase === 'ready' && tl.selectedJob != null && tl.frames.length > 1
  const flags = tl?.phase === 'ready' ? tl.flags : []
  const frame = ready ? tl.frames[Math.min(index, tl.frames.length - 1)] : null
  const { src, problem } = useStill(cam?.cameraId ?? '', CARD_STILL_MS, !!cam && !cam.offline && visible && !scrubbing, 'The hub did not send a picture.')

  const release = () => {
    setScrubbing(false)
    if (tl) setIndex(tl.frames.length - 1)
  }

  // The hub may still be getting the print's file from the printer: say so with a spinner and ask again every few
  // seconds until it settles. Never "not available" wording while it is coming.
  const [coming, setComing] = useState<string | null>(null)
  const ask = useRef(0)
  useEffect(() => () => void (ask.current = -1), [])
  const clickRender = async () => {
    const me = ++ask.current
    setUnsure(null)
    setComing(null)
    for (;;) {
      try {
        const m = await api.modelForPrint(p.id, p.job_title ?? '')
        if (ask.current !== me) return
        if (m.kind === 'one') {
          setComing(null)
          onOpenModel(m.model, m.scale ?? null)
        } else if (m.kind === 'keptFile' && onOpenKept) {
          setComing(null)
          onOpenKept({ printerId: p.id, file: p.job_title ?? '', path: m.path, name: m.name, sourceSentence: m.sourceSentence })
        } else if (m.kind === 'fetching') {
          setComing(m.sentence)
          await new Promise((r) => setTimeout(r, FETCH_RETRY_MS))
          if (ask.current !== me) return
          continue
        } else {
          setComing(null)
          setUnsure(m.kind === 'unsure' ? m.sentence : 'Opening this print here is not available.')
        }
      } catch (e) {
        if (ask.current !== me) return
        setComing(null)
        setUnsure(message(e))
      }
      return
    }
  }

  return (
    <div className="card printer-card hero-card running" data-testid="hero-card">
      <div className="hero-head">
        <button className="hero-name" onClick={() => onOpenDetail(p.id)} aria-label={`${p.name}, open details`}>
          {p.colour && <span className="swatch" style={{ background: p.colour }} />}
          <span className="pp-headline">{p.name}</span>
        </button>
        <StateChip label={p.state_label} />
      </div>
      <div className="hero-body">
        <div className="hero-left" data-testid="hero-left">
          <PrinterPhoto p={p} />
          <button className="hero-render" onClick={() => void clickRender()} aria-label="Open this model in Make" data-testid="hero-render">
            <Picture of={{ printerJob: p.id }} kind="gcode" large opensItself />
          </button>
          {coming && (
            <div className="pp-caption muted selectable" role="status" data-testid="render-fetching">
              <span className="spinner" /> {coming}
            </div>
          )}
          {unsure && (
            <div className="pp-caption muted selectable" role="status" data-testid="render-unsure">
              {unsure}
              <div style={{ marginTop: 6 }}>
                <button className="secondary" onClick={onOpenLibrary} data-testid="open-make-anyway">
                  Open Make anyway
                </button>
              </div>
            </div>
          )}
        </div>
        <div className="hero-right" data-testid="hero-right">
          {cam ? (
            <button className="hero-camera" onClick={() => onOpenCamera(cam)} aria-label="Open the camera view" data-testid="hero-camera">
              {scrubbing && ready && tl.selectedJob && frame ? (
                <Recorded job={tl.selectedJob} at={frame.at} thumb noFrame={tl.noFrameText} />
              ) : (
                <div className="rewind-frame">
                  {cam.offline ? (
                    <span className="pp-body muted">Offline</span>
                  ) : src ? (
                    <img src={src} alt="Latest camera picture" />
                  ) : problem ? (
                    <span className="pp-caption camera-problem">{problem}</span>
                  ) : (
                    <span className="spinner" />
                  )}
                </div>
              )}
            </button>
          ) : (
            p.no_camera_text && (
              <div className="pp-caption muted" data-testid="no-camera">
                {p.no_camera_text}
              </div>
            )
          )}
          <div className="hero-facts">
            <div className="pp-headline" data-testid="hero-print-name">
              {p.print_name}
            </div>
            <div className="pp-body muted">{[p.layer_text, p.eta_text, p.percent !== null ? `${p.percent}%` : null].filter(Boolean).join(' · ')}</div>
            {(p.nozzle_c !== null || p.bed_c !== null) && (
              <div className="temps pp-caption muted">
                {p.nozzle_c !== null && <span>Nozzle {Math.round(p.nozzle_c)}°C</span>}
                {p.bed_c !== null && <span>Bed {Math.round(p.bed_c)}°C</span>}
              </div>
            )}
          </div>
          {ready ? (
            <div data-testid="hero-timeline-wrap">
              {scrubbing && frame && (
                <div className="pp-caption muted" role="status">
                  {[frame.timeText, frame.layer != null ? `Layer ${frame.layer}` : null, frame.stateWord].filter(Boolean).join(' · ')}
                </div>
              )}
              <div className="slider-wrap">
                <div className="ticks">
                  {tl.flags.map((f, i) => f.tick != null && <span key={i} className={`tick${f.kind === 'state' ? ' note' : ''}`} style={{ left: `${f.tick * 100}%` }} />)}
                </div>
                <input
                  type="range"
                  aria-label="Timeline"
                  min={0}
                  max={tl.frames.length - 1}
                  value={scrubbing ? index : tl.frames.length - 1}
                  onChange={(e) => {
                    setScrubbing(true)
                    setIndex(Number(e.target.value))
                  }}
                  onPointerUp={release}
                  onPointerCancel={release}
                  onKeyUp={release}
                  onBlur={release}
                  data-testid="hero-timeline"
                />
              </div>
            </div>
          ) : (
            p.percent !== null && (
              <div className="bar" aria-hidden="true" data-testid="plain-bar">
                <span style={{ width: `${p.percent}%` }} />
              </div>
            )
          )}
          {(ready || p.can_control) && (
            <div className="hero-buttons">
              {ready && (
                <button className="secondary" onClick={() => setSheet(true)} data-testid="issues-button">
                  {issuesLabel(flags)}
                </button>
              )}
              {/* Under Issues, and louder than it: the controls screen is the printer's page. */}
              {p.can_control && (
                <button className="primary" onClick={() => onOpenDetail(p.id)} aria-label={`Controls for ${p.name}`} data-testid="controls-button">
                  Controls
                </button>
              )}
            </div>
          )}
        </div>
      </div>
      {sheet && <IssuesSheet flags={flags} name={p.print_name ?? p.name} onClose={() => setSheet(false)} />}
    </div>
  )
}
