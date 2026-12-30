// The rules for pictures, kept pure so a test can pin them. And the standing rule: the MODEL RENDER is the picture of every job
// and file row; the camera is never a row picture.
import type { PictureOut } from './api'

/** What a row or tile says when the hub has no model render for it (and sent a camera frame, or nothing, instead). */
export const NO_RENDER_SENTENCE = 'No model picture for this yet.'

/**
 * What a ROW/TILE picture may show. A camera frame (an older hub still answers source "camera") is how the plate
 * LOOKED, not the model, so it is treated as no picture at all: no data, the hub's sentence or ours. Never a camera still.
 */
export function rowPicture(out: PictureOut): PictureOut {
  if (out.source === 'camera') {
    return { dataUrl: null, source: null, reason: out.reason ?? NO_RENDER_SENTENCE, pending: false }
  }
  return out
}

export type WhatOpens = 'viewer' | 'lightbox' | 'none'

/**
 * What a click on a picture opens. The 3D viewer where the screen already has a way to open one for this thing
 * (`viewerAvailable`); otherwise the full-size lightbox (photos, frames, remote images, renders with no mesh).
 * Nothing only when there is no picture to open.
 */
export function whatOpens(p: { hasPicture: boolean; viewerAvailable: boolean }): WhatOpens {
  if (!p.hasPicture) return 'none'
  return p.viewerAvailable ? 'viewer' : 'lightbox'
}

export const MIN_ZOOM = 1
export const MAX_ZOOM = 8
export const DOUBLE_CLICK_ZOOM = 2.5

export function clampZoom(z: number): number {
  if (!Number.isFinite(z)) return MIN_ZOOM
  return Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, z))
}

/** Wheel: scrolling up (negative deltaY) zooms in. */
export function zoomAfterWheel(z: number, deltaY: number): number {
  return clampZoom(z * Math.exp(-deltaY * 0.0015))
}

/** Double-click: fit -> zoomed in, anything zoomed -> back to fit. */
export function zoomAfterDoubleClick(z: number): number {
  return z > MIN_ZOOM + 0.01 ? MIN_ZOOM : DOUBLE_CLICK_ZOOM
}

/** Pinch: the zoom scales with the ratio of the finger distances. */
export function zoomAfterPinch(startZoom: number, startDist: number, dist: number): number {
  if (startDist <= 0) return startZoom
  return clampZoom(startZoom * (dist / startDist))
}

/** Pan only exists while zoomed; at fit the picture is centred. */
export function panAtZoom(z: number, pan: { x: number; y: number }): { x: number; y: number } {
  return z <= MIN_ZOOM + 0.01 ? { x: 0, y: 0 } : pan
}
