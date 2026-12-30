// THE LIVE CAMERA on the Mac (review gap 10: it was "a still every 2 seconds"). Rust reads the hub's MJPEG stream
// (`live_camera.rs`) and hands this screen the newest picture only; through the relay it is fresh snapshots and the badge
// says how often. The phone's `LiveCameraLoader`, in behaviour:
//  * it runs only while the picture is on screen and the window is visible (off-screen cameras pause);
//  * a drop keeps the LAST picture, greyed, with its time ("Connecting"), never blanks it and never calls it live;
//  * a refusal shows the hub's own reason and fix.
// Zoom and pan for the full-screen camera are the pure functions at the bottom.
import { Channel, invoke } from '@tauri-apps/api/core'
import { useEffect, useState } from 'react'

export type LiveEvent =
  | { kind: 'frame'; src: string; at: number; badge: string }
  | { kind: 'connecting' }
  | { kind: 'unavailable'; reason: string; fix: string | null }

export interface LiveCam {
  src: string | null
  /** When the picture on screen arrived (ms). */
  at: number | null
  /** live: pictures arriving. connecting: opening or reopening, the picture (if any) is the last one. paused: off screen.
   *  unavailable: the hub said why there is no picture. */
  state: 'connecting' | 'live' | 'paused' | 'unavailable'
  badge: string | null
  reason: string | null
  fix: string | null
}

/** The newest picture each camera gave during this app run, so a camera reopens on it at once (marked not live). */
const lastFrame = new Map<string, { src: string; at: number }>()
export const forgetLastFrames = () => lastFrame.clear()

export const liveApi = {
  open: (cameraId: string, note: string | null, onEvent: (e: LiveEvent) => void) => {
    const ch = new Channel<LiveEvent>(onEvent)
    return invoke<number>('camera_live_open', { cameraId, note, onEvent: ch })
  },
  close: (id: number) => invoke<boolean>('camera_live_close', { id }),
}

export function useLiveCamera(cameraId: string, note: string | null, enabled: boolean): LiveCam {
  const remembered = cameraId ? lastFrame.get(cameraId) : undefined
  const [cam, setCam] = useState<LiveCam>({
    src: remembered?.src ?? null,
    at: remembered?.at ?? null,
    state: enabled ? 'connecting' : 'paused',
    badge: null,
    reason: null,
    fix: null,
  })
  useEffect(() => {
    if (!cameraId) return
    const last = lastFrame.get(cameraId)
    if (!enabled) {
      setCam((c) => ({ ...c, src: c.src ?? last?.src ?? null, at: c.at ?? last?.at ?? null, state: c.state === 'unavailable' ? c.state : 'paused' }))
      return
    }
    let alive = true
    let id: number | null = null
    setCam((c) => ({ ...c, src: c.src ?? last?.src ?? null, at: c.at ?? last?.at ?? null, state: 'connecting' }))
    const onEvent = (e: LiveEvent) => {
      if (!alive) return
      if (e.kind === 'frame') {
        lastFrame.set(cameraId, { src: e.src, at: e.at })
        setCam({ src: e.src, at: e.at, state: 'live', badge: e.badge, reason: null, fix: null })
      } else if (e.kind === 'connecting') {
        setCam((c) => (c.state === 'connecting' ? c : { ...c, state: c.state === 'unavailable' && !c.src ? 'unavailable' : 'connecting' }))
      } else {
        // A definite refusal blanks to the hub's words; the last picture is not shown as if it were current.
        setCam({ src: null, at: null, state: 'unavailable', badge: null, reason: e.reason, fix: e.fix })
      }
    }
    try {
      liveApi
        .open(cameraId, note, onEvent)
        .then((n) => {
          if (alive) id = n
          else void liveApi.close(n)
        })
        .catch((e) => alive && setCam((c) => ({ ...c, state: 'unavailable', src: null, reason: String(e), fix: null })))
    } catch {
      setCam((c) => ({ ...c, state: 'unavailable', src: null, reason: 'This window cannot show the live camera.', fix: null }))
    }
    return () => {
      alive = false
      if (id !== null) void liveApi.close(id)
    }
  }, [cameraId, note, enabled])
  return cam
}

// ------------------------------------------------------------------------------------------- zoom and pan

export interface Zoom {
  scale: number
  x: number
  y: number
}
export const ZOOM_NONE: Zoom = { scale: 1, x: 0, y: 0 }
export const ZOOM_MAX = 6

/** Keeps the picture covering its box: no empty edges when zoomed, nothing off-centre at 1x. */
export function clampZoom(z: Zoom, w: number, h: number): Zoom {
  const scale = Math.min(Math.max(z.scale, 1), ZOOM_MAX)
  const maxX = ((scale - 1) * w) / 2
  const maxY = ((scale - 1) * h) / 2
  return { scale, x: Math.min(Math.max(z.x, -maxX), maxX), y: Math.min(Math.max(z.y, -maxY), maxY) }
}

/** Zooms by `factor` keeping the point under the pointer (px from the box's centre) where it is. */
export function zoomAt(z: Zoom, factor: number, px: number, py: number, w: number, h: number): Zoom {
  const scale = Math.min(Math.max(z.scale * factor, 1), ZOOM_MAX)
  const k = scale / z.scale
  return clampZoom({ scale, x: px - (px - z.x) * k, y: py - (py - z.y) * k }, w, h)
}

export function panBy(z: Zoom, dx: number, dy: number, w: number, h: number): Zoom {
  return clampZoom({ ...z, x: z.x + dx, y: z.y + dy }, w, h)
}

/** "2.5×", for the zoom readout. */
export const zoomText = (z: Zoom) => `${Math.round(z.scale * 10) / 10}×`
