// The parts the home screen and the printer page share: the printer photo, the model render (model first, the user's rule), the
// camera box (paused while off screen; greyed with its time when the news is stale), the flagged timeline, the state pill and the
// freshness line.
import { useEffect, useRef, useState } from 'react'
import { api, message, type CameraFlag, type CameraPlayback, type CameraTile, type KeptPrint, type ModelChoice, type PrinterCard } from '../api'
import { Recorded, REFRESH_MS } from '../Cameras'
import { useLiveCamera } from '../liveCamera'
import { photoUrl, usePageVisible } from '../Hero'
import { Picture } from '../Picture'
import { clock, clockSeconds, type PrinterFresh } from './freshness'
import { finishShown } from './truth'

/** True while the element is on screen. Off-screen cameras pause, so three cameras cannot slow the home screen. */
export function useOnScreen<T extends Element>(): [React.RefObject<T | null>, boolean] {
  const ref = useRef<T | null>(null)
  const [on, setOn] = useState(true)
  useEffect(() => {
    const el = ref.current
    if (!el || typeof IntersectionObserver === 'undefined') return
    const io = new IntersectionObserver((entries) => setOn(entries.some((e) => e.isIntersecting)))
    io.observe(el)
    return () => io.disconnect()
  }, [])
  return [ref, on]
}

export function Photo({ p, w, h }: { p: Pick<PrinterCard, 'photo_key' | 'name'>; w: number; h: number }) {
  const url = photoUrl(p.photo_key)
  return (
    <div className="rd-pic rd-pphoto" style={{ width: w, height: h }} data-testid="rd-photo">
      {url ? <img src={url} alt={p.name} /> : <span className="rd-cap" style={{ padding: 6, textAlign: 'center' }}>{p.name}</span>}
    </div>
  )
}

/**
 * The model the printer is making: the model's own render first (never a rainbow). A click opens it in Make; while the
 * hub is still getting the file it says so with a spinner and asks again; with no match it says why and offers to open
 * Make anyway, never a dead end. (The old hero card's behaviour, kept: hero.test.tsx and kept-print.test.tsx.)
 */
export function Render({
  printerId,
  file,
  w,
  h,
  onOpenModel,
  onOpenKept,
  onOpenLibrary,
}: {
  printerId: string
  file: string | null
  w: number | string
  h: number
  onOpenModel?: (m: ModelChoice, scale?: number | null) => void
  onOpenKept?: (k: KeptPrint) => void
  onOpenLibrary?: () => void
}) {
  const [coming, setComing] = useState<string | null>(null)
  const [unsure, setUnsure] = useState<string | null>(null)
  const ask = useRef(0)
  useEffect(() => () => void (ask.current = -1), [])
  const open = async () => {
    if (!onOpenModel) return
    const me = ++ask.current
    setUnsure(null)
    setComing(null)
    for (;;) {
      try {
        const m = await api.modelForPrint(printerId, file ?? '')
        if (ask.current !== me) return
        if (m.kind === 'one') {
          setComing(null)
          return onOpenModel(m.model, m.scale ?? null)
        }
        if (m.kind === 'keptFile' && onOpenKept) {
          setComing(null)
          return onOpenKept({ printerId, file: file ?? '', path: m.path, name: m.name, sourceSentence: m.sourceSentence })
        }
        if (m.kind === 'fetching') {
          setComing(m.sentence)
          await new Promise((r) => setTimeout(r, 5000))
          if (ask.current !== me) return
          continue
        }
        setComing(null)
        return setUnsure(m.kind === 'unsure' ? m.sentence : 'Opening this print here is not available.')
      } catch (e) {
        if (ask.current !== me) return
        setComing(null)
        return setUnsure(message(e))
      }
    }
  }
  return (
    <div className="rd-col" style={{ width: w, gap: 6, flex: 'none' }}>
      <button className="rd-pic rd-render" style={{ width: '100%', height: h }} onClick={() => void open()} aria-label="Open this model in Make" data-testid="hero-render">
        <Picture of={{ printerJob: printerId }} kind="gcode" large opensItself />
      </button>
      {coming && (
        <div className="rd-cap selectable" role="status" data-testid="render-fetching">
          <span className="spinner" /> {coming}
        </div>
      )}
      {unsure && (
        <div className="rd-cap selectable" role="status" data-testid="render-unsure">
          {unsure}
          {onOpenLibrary && (
            <div style={{ marginTop: 6 }}>
              <button className="rd-btn sm sec" onClick={onOpenLibrary} data-testid="open-make-anyway">
                Open Make anyway
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  )
}

/**
 * The camera. Live stills only while it is on screen and the window is visible; when the news is STALE it shows the
 * last frame greyed with its time ("Last frame · 21:41"), never as live.
 */
export function CameraBox({
  tile,
  h,
  stale,
  heardMs,
  scrubFrame,
  noCamera,
  onOpen,
}: {
  tile: CameraTile | null
  h: number
  stale: boolean
  heardMs: number | null
  /** While the timeline is dragged: the recorded frame, and its time and layer ("Tue 08:30:05 · Layer 120"). */
  scrubFrame?: { job: string; at: string; noFrame: string; words?: string } | null
  noCamera?: string | null
  onOpen?: () => void
}) {
  const [ref, onScreen] = useOnScreen<HTMLButtonElement>()
  const visible = usePageVisible()
  const enabled = !!tile && !tile.offline && onScreen && visible && !stale && !scrubFrame
  // THE LIVE STREAM (review gap 10), not a still every few seconds: only while on screen, the window is visible and the
  // news is fresh. Paused, it keeps the last picture greyed with its time.
  const cam = useLiveCamera(tile?.cameraId ?? '', tile?.note ?? null, enabled)
  if (!tile) {
    return (
      <div className="rd-pic rd-cam" style={{ width: '100%', height: h }} data-testid="rd-camera-none">
        <span className="rd-camtext">{noCamera ?? 'This printer has no camera.'}</span>
      </div>
    )
  }
  const live = enabled && cam.state === 'live'
  const words = stale
    ? `Last frame · ${clock(heardMs)}`
    : live
      ? `${cam.badge ?? 'Live'} · ${cam.at ? clockSeconds(cam.at) : ''}`
      : cam.state === 'paused' || !enabled
        ? `Paused · ${clock(cam.at)}`
        : `Connecting · last picture ${clock(cam.at)}`
  return (
    <button ref={ref} className={`rd-pic rd-cam${tile.keepTop ? ' keep-top' : ''}`} style={{ width: '100%', height: h }} onClick={onOpen} aria-label="Open the camera" data-testid="rd-camera" data-live={enabled ? 'yes' : 'no'} data-state={cam.state}>
      {scrubFrame ? (
        <Recorded job={scrubFrame.job} at={scrubFrame.at} thumb noFrame={scrubFrame.noFrame} />
      ) : cam.src ? (
        <img src={cam.src} alt="Camera" className={live ? undefined : 'live-greyed'} />
      ) : (
        <span className="rd-camtext">
          {tile.offline ? 'Offline' : stale ? `No picture since ${clock(heardMs)}` : cam.state === 'unavailable' ? [cam.reason, cam.fix].filter(Boolean).join(' ') : <span className="spinner" />}
        </span>
      )}
      {scrubFrame?.words && (
        // Dragging the timeline says WHEN and WHICH LAYER the rewound picture is from (the old hero card did; the redesign
        // computed the words in useTimeline and never drew them, found by the Mac sweep).
        <div className="rd-camtag grey" data-testid="scrub-tag">
          <i />
          {scrubFrame.words}
        </div>
      )}
      {!scrubFrame && cam.src && (
        <div className={`rd-camtag${live ? '' : ' grey'}`} data-testid="camera-tag">
          <i />
          {words}
        </div>
      )}
    </button>
  )
}

/** The flagged timeline in place of a progress bar. Dragging it rewinds the camera; letting go goes back to live. */
export function useTimeline(printerId: string, hasCamera: boolean) {
  const [tl, setTl] = useState<CameraPlayback | null>(null)
  const [index, setIndex] = useState<number | null>(null)
  const visible = usePageVisible()
  useEffect(() => {
    if (!hasCamera || !visible || index !== null) return
    let live = true
    const load = () =>
      api
        .heroTimeline(printerId)
        .then((v) => live && setTl(v))
        .catch(() => {})
    void load()
    const t = setInterval(load, REFRESH_MS)
    return () => {
      live = false
      clearInterval(t)
    }
  }, [printerId, hasCamera, visible, index])
  const ready = tl?.phase === 'ready' && !!tl.selectedJob && tl.frames.length > 1
  const frame = ready && index !== null ? tl.frames[Math.min(index, tl.frames.length - 1)] : null
  return {
    tl: ready ? tl : null,
    flags: (ready ? tl.flags : []) as CameraFlag[],
    scrub: frame && tl?.selectedJob ? { job: tl.selectedJob, at: frame.at, noFrame: tl.noFrameText, words: [frame.timeText, frame.layer != null ? `Layer ${frame.layer}` : null].filter(Boolean).join(' · ') } : null,
    index,
    setIndex,
  }
}

/** `reserve`: the camera's timeline may still arrive, so the plain bar takes the timeline's own box (26 px tall, 6 px above, the
 *  bar where the timeline's track is) and nothing under it moves when the timeline replaces it (14 px before). */
export function Timeline({ percent, t, paused = false, label, reserve = false }: { percent: number | null; t: ReturnType<typeof useTimeline>; paused?: boolean; label?: string; reserve?: boolean }) {
  const pct = Math.max(0, Math.min(100, percent ?? 0))
  if (!t.tl && reserve) {
    return (
      <div className="rd-tl" data-testid="rd-progress-box">
        <div className={`rd-bar${paused ? ' paused' : ''}`} style={{ position: 'absolute', left: 0, right: 0, top: 9 }} aria-label={`${pct}% done`} data-testid="rd-progress">
          <span style={{ width: `${pct}%` }} />
        </div>
      </div>
    )
  }
  if (!t.tl) {
    return (
      <div className={`rd-bar${paused ? ' paused' : ''}`} style={{ marginTop: 10 }} aria-label={`${pct}% done`} data-testid="rd-progress">
        <span style={{ width: `${pct}%` }} />
      </div>
    )
  }
  const n = t.tl.frames.length
  const release = () => t.setIndex(null)
  return (
    <div className="rd-tl" data-testid="rd-timeline">
      <div className="trk" />
      <div className="fill" style={{ width: `${pct}%` }} />
      {t.flags.map((f, i) => f.tick != null && <div key={i} className={`flag${f.kind === 'state' ? ' note' : ''}`} style={{ left: `${f.tick * 100}%` }} title={`${f.timeText} ${f.text}`} />)}
      <div className="knob" style={{ left: `${pct}%` }} />
      <input
        type="range"
        aria-label={label ?? 'Timeline. Drag to rewind the camera'}
        min={0}
        max={n - 1}
        value={t.index ?? n - 1}
        onChange={(e) => t.setIndex(Number(e.target.value))}
        onPointerUp={release}
        onKeyUp={release}
        onBlur={release}
      />
    </div>
  )
}

export type PillTone = 'ok' | 'warn' | 'bad' | 'grey' | 'blue'

export function StatePill({ tone, text }: { tone: PillTone; text: string }) {
  return (
    <span className={`rd-pill ${tone}`} data-testid="rd-pill">
      {tone !== 'grey' && <span className="rd-dot" />}
      {text}
    </span>
  )
}

export function FreshLine({ f }: { f: PrinterFresh | null }) {
  if (!f) return null
  return (
    <span className={`rd-fresh ${f.fresh}`} data-testid="rd-fresh">
      <i />
      {f.words}
    </span>
  )
}

/** "1 h 48 m" from an ISO finish time, counted from now. */
export function leftWords(etaIso: string | null | undefined, nowMs: number): string | null {
  if (!etaIso) return null
  const t = Date.parse(etaIso)
  if (Number.isNaN(t)) return null
  const mins = Math.max(0, Math.round((t - nowMs) / 60000))
  if (mins >= 60) return `${Math.floor(mins / 60)} h ${mins % 60} m`
  return `${mins} m`
}

export { message }

/** The objects read FAILED (Bambu: the hub has not kept the file yet): not "none", so skip stays offered. */
export const UNKNOWN_OBJECTS = -1

/** Skip is offered unless a SUCCESSFUL read found zero objects. Still loading (null) shows nothing, so nothing flashes. */
export function skipOffered(named: number | null): boolean {
  return named !== null && named !== 0
}

/**
 * How many objects the running file names (Klipper's EXCLUDE_OBJECT labels), or null while loading, or UNKNOWN_OBJECTS (-1) when the read failed. "Skip an object"
 * is only offered when the file names its objects, so the printer and the picture agree on which is which. A READ.
 */
export function useNamedObjects(printerId: string, enabled: boolean): number | null {
  const [n, setN] = useState<number | null>(null)
  useEffect(() => {
    if (!enabled || !printerId) return
    let live = true
    api
      .printerObjects(printerId)
      .then((v) => live && setN(v.objects.length))
      .catch(() => live && setN(UNKNOWN_OBJECTS))
    return () => {
      live = false
    }
  }, [printerId, enabled])
  return n
}

/** A finish two or more days off, on its own line under the figures. Draws nothing for today, tomorrow or no finish time.
 *  `rd-stat` so that stale news greys it with the other figures. */
export function FinishLine({ etaAt, now, stale }: { etaAt: string | null; now: number; stale: boolean }) {
  const line = etaAt ? finishShown(etaAt, now, stale).line : null
  if (!line) return null
  return (
    <div className="rd-stat" style={{ marginTop: 8 }} data-testid="finish-line">
      <b>{line}</b>
    </div>
  )
}
