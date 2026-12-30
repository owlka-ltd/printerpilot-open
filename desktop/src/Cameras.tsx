// The full camera view (the grid of cameras is gone: every camera lives on its printer's card now), ONE camera screen where live is the right-hand end of the
// timeline and everything to its left is what the hub recorded. This file draws. The words, the window of pictures
// asked for, the position of every red mark and the jump targets are all decided in Rust (`cameras.rs`).
//
// Rules from the user, kept here: pictures are never gated on; the whole index is never fetched (the screen holds one twenty-minute
// window and slides it with Earlier / Later); and when a picture cannot be shown the screen SAYS so in the hub's words, never a
// blank box.
import { useCallback, useEffect, useRef, useState } from 'react'
import { api, message, type CameraFocus, type CameraPlayback, type CameraTile } from './api'
import { usePageVisible } from './Hero'
import './home/home.css'
import { clockSeconds } from './home/freshness'
import { panBy, useLiveCamera, ZOOM_MAX, ZOOM_NONE, zoomAt, zoomText, type Zoom } from './liveCamera'

export const REFRESH_MS = 15000

/** One still from a camera, kept fresh. The last picture stays on screen; a problem is said beneath it. */
export function useStill(cameraId: string, every: number, enabled: boolean, noPicture: string) {
  const [src, setSrc] = useState<string | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  useEffect(() => {
    if (!enabled) return
    let live = true
    let timer: ReturnType<typeof setTimeout> | undefined
    const tick = async () => {
      try {
        const s = await api.printerSnapshot(cameraId)
        if (!live) return
        setSrc(s)
        setProblem(s ? null : noPicture)
      } catch (e) {
        if (live) setProblem(message(e))
      }
      // The next ask starts after this one ends, so a slow camera is never asked twice at once.
      if (live) timer = setTimeout(tick, every)
    }
    void tick()
    return () => {
      live = false
      if (timer) clearTimeout(timer)
    }
  }, [cameraId, every, enabled, noPicture])
  return { src, problem }
}

/**
 * THE LIVE PICTURE, full size: the hub's live stream (`liveCamera.ts`), zoomable and pannable like the phone's full-screen
 * camera. Scroll or pinch to zoom where the pointer is, drag to move round, double-click (or Fit) to go back. A drop keeps
 * the last picture, greyed, with its time; a refusal shows the hub's own reason and fix.
 */
export function Live({ cameraId, note, noPicture }: { cameraId: string; note: string | null; noPicture: string }) {
  const visible = usePageVisible()
  const cam = useLiveCamera(cameraId, note, visible)
  const box = useRef<HTMLDivElement | null>(null)
  const [z, setZ] = useState<Zoom>(ZOOM_NONE)
  const drag = useRef<{ x: number; y: number } | null>(null)
  const gestureBase = useRef(1)
  const size = () => {
    const r = box.current?.getBoundingClientRect()
    return { w: r?.width || 1, h: r?.height || 1, cx: (r?.left ?? 0) + (r?.width ?? 0) / 2, cy: (r?.top ?? 0) + (r?.height ?? 0) / 2 }
  }
  useEffect(() => {
    // WebKit (the Mac) reports a trackpad pinch as gesture events; Chromium (Windows) as a wheel with ctrlKey, handled below.
    const el = box.current
    if (!el) return
    const start = (e: Event) => {
      e.preventDefault()
      gestureBase.current = 1
    }
    const change = (e: Event) => {
      e.preventDefault()
      const g = e as Event & { scale?: number; clientX?: number; clientY?: number }
      const s = size()
      const f = (g.scale ?? 1) / gestureBase.current
      gestureBase.current = g.scale ?? 1
      setZ((cur) => zoomAt(cur, f, (g.clientX ?? s.cx) - s.cx, (g.clientY ?? s.cy) - s.cy, s.w, s.h))
    }
    el.addEventListener('gesturestart', start)
    el.addEventListener('gesturechange', change)
    return () => {
      el.removeEventListener('gesturestart', start)
      el.removeEventListener('gesturechange', change)
    }
  }, [])
  // A wheel over the picture zooms it; the page does not scroll underneath (a non-passive listener, so it can say no).
  useEffect(() => {
    const el = box.current
    if (!el) return
    const wheel = (e: WheelEvent) => {
      e.preventDefault()
      const s = size()
      const f = Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.002))
      setZ((cur) => zoomAt(cur, f, e.clientX - s.cx, e.clientY - s.cy, s.w, s.h))
    }
    el.addEventListener('wheel', wheel, { passive: false })
    return () => el.removeEventListener('wheel', wheel)
  }, [])
  const step = (f: number) => {
    const s = size()
    setZ((cur) => zoomAt(cur, f, 0, 0, s.w, s.h))
  }
  const greyed = cam.state !== 'live'
  const tag =
    cam.state === 'live'
      ? `${cam.badge ?? 'Live'} · ${cam.at ? clockSeconds(cam.at) : ''}`
      : cam.src
        ? `${cam.state === 'paused' ? 'Paused' : 'Connecting'} · last picture ${cam.at ? clockSeconds(cam.at) : ''}`
        : null
  return (
    <div>
      <div
        ref={box}
        className={`rewind-frame live-zoom${z.scale > 1 ? ' zoomed' : ''}`}
        data-testid="live-camera"
        data-state={cam.state}
        data-zoom={z.scale.toFixed(2)}
        onPointerDown={(e) => {
          // A press on the zoom buttons is a press on a BUTTON: capturing the pointer here would take its click away, so
          // once zoomed in, Zoom in / Zoom out / Fit could not be clicked at all (Mac sweep).
          if (z.scale <= 1 || (e.target as HTMLElement).closest?.('button')) return
          drag.current = { x: e.clientX, y: e.clientY }
          ;(e.currentTarget as HTMLElement).setPointerCapture?.(e.pointerId)
        }}
        onPointerMove={(e) => {
          const d = drag.current
          if (!d) return
          const s = size()
          setZ((cur) => panBy(cur, e.clientX - d.x, e.clientY - d.y, s.w, s.h))
          drag.current = { x: e.clientX, y: e.clientY }
        }}
        onPointerUp={() => (drag.current = null)}
        onPointerCancel={() => (drag.current = null)}
        onDoubleClick={() => setZ(ZOOM_NONE)}
      >
        {cam.src ? (
          <img
            src={cam.src}
            alt={greyed ? 'Last picture' : 'Live picture'}
            draggable={false}
            className={greyed ? 'live-greyed' : undefined}
            style={{ transform: `translate(${z.x}px, ${z.y}px) scale(${z.scale})` }}
          />
        ) : cam.state === 'unavailable' ? (
          <span className="pp-body camera-problem selectable" role="alert" data-testid="camera-unavailable">
            <b>Can’t show this camera.</b> {cam.reason ?? noPicture} {cam.fix ?? ''}
          </span>
        ) : (
          <span className="pp-caption" style={{ color: '#cfd6d2' }}>
            <span className="spinner" /> Connecting
          </span>
        )}
        {tag && (
          <div className={`live-tag${greyed ? ' grey' : ''}`} data-testid="live-tag">
            <i />
            {tag}
          </div>
        )}
        {cam.src && (
          <div className="live-zoom-tools">
            <button className="secondary sm" aria-label="Zoom out" onClick={() => step(1 / 1.5)} disabled={z.scale <= 1}>
              −
            </button>
            <span className="pp-caption" data-testid="zoom-text">{zoomText(z)}</span>
            <button className="secondary sm" aria-label="Zoom in" onClick={() => step(1.5)} disabled={z.scale >= ZOOM_MAX}>
              +
            </button>
            <button className="secondary sm" onClick={() => setZ(ZOOM_NONE)} disabled={z.scale <= 1}>
              Fit
            </button>
          </div>
        )}
      </div>
      {note && <div className="pp-caption muted">{note}</div>}
      {cam.src && <div className="pp-caption muted">Scroll or pinch to zoom, drag to look round, double-click to fit.</div>}
    </div>
  )
}

/** Where the camera screen opens: live (absent), the first problem, or the moment of one issue (ms). */
export type CameraOpenAt = 'first' | number

/** A recorded picture. A thumbnail while the slider moves, the sharp one when it stops. */
export function Recorded({ job, at, thumb, noFrame }: { job: string; at: string; thumb: boolean; noFrame: string }) {
  const [src, setSrc] = useState<string | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  useEffect(() => {
    let live = true
    setProblem(null)
    api
      .jobPicture(job, at, thumb)
      .then((s) => {
        if (!live) return
        setSrc(s)
        if (!s) setProblem(noFrame)
      })
      .catch((e) => live && setProblem(message(e)))
    return () => {
      live = false
    }
  }, [job, at, thumb, noFrame])
  return (
    <div className="rewind-frame">
      {src && !problem ? <img src={src} alt={`Recorded picture from ${at}`} style={{ opacity: thumb ? 0.85 : 1 }} /> : problem ? <span className="pp-body camera-problem selectable" role="alert">{problem}</span> : <span className="spinner" />}
    </div>
  )
}

/** The full camera view for one printer: live, the recorded timeline, First problem, Jump to layer and the flags.
 *  Opened from the camera on a running print's card on the Printers screen. */
export function CameraScreen({ tile, onClose, openAt }: { tile: CameraTile; onClose: () => void; openAt?: CameraOpenAt }) {
  const [v, setV] = useState<CameraPlayback | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [index, setIndex] = useState(0)
  // Whether the handle sits at "now". Landing on the newest picture of a recording that is still running IS now.
  const [live, setLive] = useState(true)
  const [scrubbing, setScrubbing] = useState(false)
  const [layerText, setLayerText] = useState('')
  const [jumpNote, setJumpNote] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const job = useRef<string | null>(null)
  // "Open the camera at the first problem" / at an issue's moment (review gap 8): applied once, to the first answer.
  const pendingAt = useRef<CameraOpenAt | undefined>(openAt)
  // WHICH CAMERA THIS SCREEN SHOWS. Starts on the printer's own (cameras[0]); the switcher (drawn only when Rust sent
  // more than one choice) changes just this. Changing it never waits on a picture: the new camera shows its spinner.
  const [selectedId, setSelectedId] = useState(tile.cameraId)
  const picked = tile.choices.find((c) => c.cameraId === selectedId)
  const onExtra = picked?.extra ?? false
  const shownNote = picked ? picked.note : tile.note

  const load = useCallback(
    async (jobId: string | null, focus: CameraFocus, keepLive = false) => {
      setBusy(true)
      try {
        const next = await api.cameraPlayback(tile.printerId, jobId, focus)
        job.current = next.selectedJob
        setV(next)
        setError(null)
        setIndex(next.selectedIndex)
        setLive(keepLive || (focus.kind === 'latest' && next.running) ? true : false)
      } catch (e) {
        // A removed pairing, or the hub not answering at all. The live picture stays.
        setError(message(e))
      } finally {
        setBusy(false)
      }
    },
    [tile.printerId],
  )

  useEffect(() => {
    // Opening a camera lands on live, like the phone, even when the print has finished.
    void load(null, { kind: 'latest' }, true)
  }, [load])

  // A recording that is still growing is asked for its new end, only while the handle is at now.
  useEffect(() => {
    if (!live || !v?.running) return
    const t = setInterval(() => {
      if (!scrubbing) void load(job.current, { kind: 'latest' }, true)
    }, REFRESH_MS)
    return () => clearInterval(t)
  }, [live, v?.running, scrubbing, load])

  const place = (i: number) => {
    if (!v) return
    const n = Math.min(Math.max(i, 0), v.frames.length - 1)
    setIndex(n)
    setLive(v.running && n === v.frames.length - 1)
  }

  const backToLive = () => {
    const running = v?.recordings.find((r) => r.running)
    if (running && running.jobId !== v?.selectedJob) void load(running.jobId, { kind: 'latest' }, true)
    else if (v) {
      setIndex(v.frames.length - 1)
      setLive(true)
    }
  }

  const goFlag = (i: number) => {
    const f = v?.flags[i]
    if (!f) return
    if (f.index != null) place(f.index)
    else void load(job.current, { kind: 'around', atMs: f.atMs })
  }

  const jumpLayer = async () => {
    const n = parseInt(layerText.trim(), 10)
    if (!v || Number.isNaN(n)) return
    const r = await api.cameraJumpLayer(v.frames.map((f) => f.layer), n)
    setJumpNote(r.sentence)
    if (r.index != null) place(r.index)
    setLayerText('')
  }

  // The first answer has come: go to the moment the screen was opened for, once.
  useEffect(() => {
    const at = pendingAt.current
    if (!v || at === undefined) return
    pendingAt.current = undefined
    if (at === 'first') {
      if (v.firstProblem != null) goFlag(v.firstProblem)
    } else {
      const i = v.flags.findIndex((f) => f.atMs === at)
      if (i >= 0) goFlag(i)
      else void load(job.current, { kind: 'around', atMs: at })
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [v])

  const frame = v?.frames[index]
  const showLive = !v || v.phase !== 'ready' || (live && !scrubbing)
  const issues = v?.flags.filter((f) => f.kind !== 'state').length ?? 0
  const n = v?.frames.length ?? 0
  const pct = n > 1 ? (index / (n - 1)) * 100 : 100
  // THE CAMERA, FULL SIZE (mac-02 / phone-02 styling): the printer's page header, the picture with its Live mark and zoom,
  // then the flagged timeline exactly as on the printer card, "Back to live", First problem, Jump to layer and the flags.
  return (
    <div className="rd rd-main" data-testid="camera-screen" data-escape-scope>
      <div className="rd-top">
        <div className="rd-tt">
          <button className="rd-crumb" onClick={onClose}>
            {tile.printerName}
          </button>
          <span style={{ color: 'var(--muted)', display: 'flex' }}>›</span>
          <span>Camera</span>
        </div>
        <span className="rd-cap" style={{ fontSize: 13 }}>
          {tile.name !== 'Camera' ? `${tile.name} · ` : ''}
          {tile.stateWord}
        </span>
        <div style={{ flex: 1 }} />
        <button className="rd-btn sec" onClick={onClose} data-testid="close-camera" data-escape-close>
          Close camera
        </button>
      </div>
      <div className="rd-body">
        {tile.choices.length > 1 && (
          <div className="rd-sectabs" role="group" aria-label="Camera" data-testid="camera-switcher" style={{ marginBottom: 12, maxWidth: 420 }}>
            {tile.choices.map((c) => (
              <button
                key={c.cameraId}
                aria-current={c.cameraId === selectedId}
                aria-pressed={c.cameraId === selectedId}
                onClick={() => setSelectedId(c.cameraId)}
                data-testid={`camera-choice-${c.cameraId}`}
              >
                {c.name}
              </button>
            ))}
          </div>
        )}

        {error && (
          <div className="rd-notice bad selectable" role="alert" style={{ marginBottom: 12 }}>
            {error}
          </div>
        )}

        {!onExtra && v && v.recordings.length > 1 && (
          <div className="rd-row" style={{ marginBottom: 12 }}>
            <span className="rd-cap" style={{ fontSize: 13 }}>Recording</span>
            <select aria-label="Recording" value={v.selectedJob ?? ''} onChange={(e) => void load(e.target.value, { kind: 'latest' })} data-testid="recording-picker">
              {v.recordings.map((r) => (
                <option key={r.jobId} value={r.jobId}>
                  {r.title} · {r.outcomeWord}
                </option>
              ))}
            </select>
          </div>
        )}

        <div className="rd-card rd-cambox" style={{ padding: 16 }}>
          {onExtra ? (
            <>
              <Live key={selectedId} cameraId={selectedId} note={shownNote} noPicture="The hub did not send a picture." />
              <div className="rd-cap" data-testid="extra-camera-note">This camera is for looking at; it is not recorded.</div>
            </>
          ) : showLive || !frame || !v?.selectedJob ? (
            <Live key={selectedId} cameraId={selectedId} note={shownNote} noPicture={v?.noLiveText ?? 'The hub did not send a picture.'} />
          ) : (
            <div className="rd-camwrap">
              <Recorded job={v.selectedJob} at={frame.at} thumb={scrubbing} noFrame={v.noFrameText} />
              <div className="live-tag grey" data-testid="recorded-tag">
                <i />
                {[frame.timeText, frame.layer != null ? `Layer ${frame.layer}` : null].filter(Boolean).join(' · ')}
              </div>
            </div>
          )}

          {!onExtra && v && v.phase !== 'ready' && v.sentence && (
            <div className="rd-notice selectable" role="status" data-testid="camera-card" style={{ marginTop: 12 }}>
              <b>{v.title}</b> {v.sentence}
              {v.phase === 'failed' && v.canRetry && (
                <div style={{ marginTop: 8 }}>
                  <button className="rd-btn sm sec" onClick={() => void load(job.current, { kind: 'latest' }, true)}>
                    Try again
                  </button>
                </div>
              )}
            </div>
          )}

          {!onExtra && v?.phase === 'ready' && frame && (
            <>
              <div className="rd-row" style={{ marginTop: 14, justifyContent: 'space-between' }}>
                <div className="rd-sect" style={{ margin: 0 }}>
                  Timeline · drag to rewind
                </div>
                <span className="rd-cap" style={{ fontSize: 13 }}>
                  {live ? 'Now' : frame.timeText}
                  {frame.layer != null ? ` · Layer ${frame.layer}` : ''}
                  {frame.stateWord ? ` · ${frame.stateWord}` : ''}
                </span>
              </div>
              <div className="rd-tl" style={{ marginTop: 8 }}>
                <div className="trk" />
                <div className="fill" style={{ width: `${pct}%` }} />
                {v.flags.map(
                  (f, i) =>
                    f.tick != null && <div key={i} className={`flag${f.kind === 'state' ? ' note' : f.isProblem ? ' bad' : ''}`} style={{ left: `${f.tick * 100}%` }} title={`${f.timeText} ${f.text}`} />,
                )}
                <div className="knob" style={{ left: `${pct}%` }} />
                <input
                  type="range"
                  aria-label="Timeline"
                  min={0}
                  max={Math.max(n - 1, 0)}
                  value={index}
                  onChange={(e) => {
                    setScrubbing(true)
                    place(Number(e.target.value))
                  }}
                  onPointerUp={() => setScrubbing(false)}
                  onKeyUp={() => setScrubbing(false)}
                  onBlur={() => setScrubbing(false)}
                  data-testid="timeline"
                />
              </div>
              <div className="rd-row rd-cap" style={{ justifyContent: 'space-between', marginTop: 4, fontSize: 12 }}>
                <span>{v.frames[0]?.timeText}</span>
                <span>{v.spanText}</span>
                <span>{v.running ? 'Now' : v.frames[n - 1]?.timeText}</span>
              </div>
              <div className="rd-row" style={{ marginTop: 14, gap: 8, flexWrap: 'wrap' }}>
                <button className="rd-btn sm sec" aria-label="Previous picture" onClick={() => place(index - 1)} disabled={index <= 0}>
                  ‹
                </button>
                <button className="rd-btn sm sec" aria-label="Next picture" onClick={() => place(index + 1)} disabled={index >= n - 1}>
                  ›
                </button>
                {!live && (
                  <button className="rd-btn sm" onClick={backToLive} data-testid="back-to-live">
                    Back to live
                  </button>
                )}
                <button className="rd-btn sm sec" style={{ color: v.firstProblem != null ? 'var(--rd-dangerstrong)' : undefined }} disabled={v.firstProblem == null} onClick={() => v.firstProblem != null && goFlag(v.firstProblem)} data-testid="first-problem">
                  ⚑ First problem
                </button>
                <div style={{ flex: 1 }} />
                <input
                  aria-label="Layer number"
                  inputMode="numeric"
                  placeholder={v.layerRange ? `Layer ${v.layerRange[0]} to ${v.layerRange[1]}` : 'Layer'}
                  value={layerText}
                  onChange={(e) => setLayerText(e.target.value.replace(/[^0-9]/g, ''))}
                  onKeyDown={(e) => e.key === 'Enter' && void jumpLayer()}
                  style={{ width: 150, height: 32, borderRadius: 10 }}
                />
                <button className="rd-btn sm sec" disabled={!layerText || v.layerRange == null} onClick={() => void jumpLayer()}>
                  Jump to layer
                </button>
              </div>
              {jumpNote && <div className="rd-cap selectable" role="status" style={{ marginTop: 6 }}>{jumpNote}</div>}
            </>
          )}

          {!onExtra && v && v.phase !== 'failed' && v.window && (v.hasEarlier || v.hasLater) && (
            <div className="rd-row" style={{ marginTop: 10, justifyContent: 'space-between' }}>
              <button className="rd-btn sm sec" disabled={!v.hasEarlier || busy} onClick={() => (frame ? void load(job.current, { kind: 'earlier', fromMs: v.frames[0].atMs }) : v.window && void load(job.current, { kind: 'earlier', fromMs: v.window.fromMs }))}>
                Earlier
              </button>
              <button className="rd-btn sm sec" disabled={!v.hasLater || busy} onClick={() => (frame ? void load(job.current, { kind: 'later', toMs: v.frames[v.frames.length - 1].atMs }) : v.window?.toMs != null && void load(job.current, { kind: 'later', toMs: v.window.toMs }))}>
                Later
              </button>
            </div>
          )}
          {v?.note && <div className="rd-notice" style={{ marginTop: 10 }}>{v.note}</div>}
        </div>

        {!onExtra && v && v.flags.length > 0 && (
          <>
            <div className="rd-sect">{issues > 0 ? `Issues (${issues})` : 'Notes'}</div>
            <div className="rd-col" style={{ gap: 8 }}>
              {v.flags.map((f, i) => (
                <button key={i} className={`rd-card rd-flagrow kind-${f.kind}${f.isProblem ? ' bad' : ''}`} onClick={() => goFlag(i)} aria-label={`Go to ${f.timeText}: ${f.text}`}>
                  <span className="rd-flagmark">⚑</span>
                  <span className="rd-grow" style={{ textAlign: 'left' }}>
                    <span className="rd-cap" style={{ display: 'block' }}>
                      {[f.kindLabel, f.layerText, f.timeText].filter(Boolean).join(' · ')}
                    </span>
                    <span className="selectable">{f.text}</span>
                  </span>
                  <span className="rd-cap">›</span>
                </button>
              ))}
            </div>
          </>
        )}
      </div>
    </div>
  )
}
