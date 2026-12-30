// EVERY COPY ON THE PLATE is drawn, not just the first. The Mac half of the
// phone's PlateLayout.swift: the shape of the hub's answer to `GET /v1/print-files/plate`, and the arithmetic that turns "plate
// millimetres, y toward the back" into the viewer's scene (Y up, the plate in X/Z centred on the origin, the printer's FRONT toward
// +Z). Pure: no three.js, no hub.
//
// THREAT MODEL: ordinary use. A hub that answers nothing, an older hub, or a print that is a single object all leave the
// viewer drawing the model as it always did.
import type { ViewerCamera } from './api'

export interface PlateInstance {
  name: string
  /** Centre of the object's footprint, plate millimetres. Origin is the bed's FRONT-LEFT corner; y grows toward the BACK. */
  x: number
  y: number
  /** Counter-clockwise seen from above, degrees. */
  rotationDeg: number
  scale: number
  /** Cancelled mid-print: drawn flat grey so the plate matches what is really on the bed. */
  skipped: boolean
}

export interface PlateLayout {
  available: boolean
  why: string | null
  instances: PlateInstance[]
}

/** The print whose layout to ask the hub for. */
export interface PlateRef {
  printerId: string
  file: string
  startedAt?: string | null
}

const num = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null)

/**
 * The hub's answer, read defensively. One unusable instance is dropped, never the whole plate: a bad row must not turn
 * sixteen wyverns into none. Anything that is not an object is "no layout" (null).
 */
export function parsePlateLayout(raw: unknown): PlateLayout | null {
  if (!raw || typeof raw !== 'object') return null
  const r = raw as Record<string, unknown>
  const instances: PlateInstance[] = []
  if (Array.isArray(r.instances)) {
    for (const i of r.instances) {
      if (!i || typeof i !== 'object') continue
      const o = i as Record<string, unknown>
      const x = num(o.x)
      const y = num(o.y)
      if (x === null || y === null) continue
      const scale = num(o.scale)
      instances.push({
        name: typeof o.name === 'string' ? o.name : '',
        x,
        y,
        rotationDeg: num(o.rotation_deg) ?? 0,
        scale: scale !== null && scale > 0 ? scale : 1,
        skipped: o.skipped === true,
      })
    }
  }
  return { available: r.available === true, why: typeof r.why === 'string' ? r.why : null, instances }
}

/** True only when there is something to draw copies of: marked available, with at least two copies. */
export function drawsCopies(l: PlateLayout | null | undefined): l is PlateLayout {
  return !!l && l.available && l.instances.length >= 2
}

export function skippedCount(l: PlateLayout): number {
  return l.instances.filter((i) => i.skipped).length
}

/** The sentence under a plate of copies (the phone's `PlateCopiesNote`). */
export function copiesSentence(copies: number, skipped: number): string {
  const base = `${copies} copies on the plate, each where it prints.`
  return skipped > 0 ? `${base} ${skipped} skipped, shown in grey.` : base
}

export interface Bed {
  width: number
  depth: number
}

/** The middle of the copies' footprints: the scene's origin when there is no plate to centre on. */
export function middle(instances: PlateInstance[]): { x: number; y: number } {
  if (instances.length === 0) return { x: 0, y: 0 }
  let loX = Infinity, loY = Infinity, hiX = -Infinity, hiY = -Infinity
  for (const i of instances) {
    loX = Math.min(loX, i.x)
    loY = Math.min(loY, i.y)
    hiX = Math.max(hiX, i.x)
    hiY = Math.max(hiY, i.y)
  }
  return { x: (loX + hiX) / 2, y: (loY + hiY) / 2 }
}

/**
 * Where an instance's footprint centre lands in the scene: [x, 0, z]. The plate is centred on the origin, so the bed's
 * middle is the origin; Klipper's y grows toward the back, which is -Z in the scene.
 */
export function scenePosition(i: PlateInstance, bed: Bed | null, centre: { x: number; y: number }): [number, number, number] {
  const cx = bed ? bed.width / 2 : centre.x
  const cy = bed ? bed.depth / 2 : centre.y
  return [i.x - cx, 0, cy - i.y]
}

/** Rotation about the vertical (scene Y) axis in radians; positive is counter-clockwise seen from above, as the hub says. */
export function sceneRotation(i: PlateInstance): number {
  return (i.rotationDeg * Math.PI) / 180
}

/** A radius holding every copy: the farthest copy's centre from the origin plus the largest a copy can be. */
export function copiesRadius(instances: PlateInstance[], bed: Bed | null, copyDiagonal: number): number {
  const mid = middle(instances)
  let r = 0
  for (const i of instances) {
    const [x, , z] = scenePosition(i, bed, mid)
    r = Math.max(r, Math.hypot(x, z) + (copyDiagonal * i.scale) / 2)
  }
  return r
}

/**
 * The camera, pulled back when the copies reach further than the scene the hub framed, so every copy is in view. A camera
 * that already holds them is returned unchanged (same object).
 */
export function frameCopies(cam: ViewerCamera, radius: number): ViewerCamera {
  if (!(radius > cam.sceneRadius) || !(cam.sceneRadius > 0)) return cam
  const k = radius / cam.sceneRadius
  const [tx, ty, tz] = cam.target
  const [px, py, pz] = cam.position
  return {
    ...cam,
    position: [tx + (px - tx) * k, ty + (py - ty) * k, tz + (pz - tz) * k],
    minDistance: cam.minDistance,
    maxDistance: cam.maxDistance * k,
    far: cam.far * k,
    sceneRadius: radius,
  }
}

/** What the viewer does when a print's plate has copies on it: all of it decided here, so a test pins it. */
export interface CopiesView {
  instances: PlateInstance[]
  bed: Bed
  sentence: string
  /** A radius holding every copy, for the camera. */
  radius: number
}

/**
 * The copies to draw, or null (the viewer is left exactly as it always was). Copies need a plate to be placed on: with
 * no known bed there is nothing to measure "front-left corner" from, so the single model is drawn.
 */
export function copiesView(
  layout: PlateLayout | null | undefined,
  bed: Bed | null,
  extent: { width: number; depth: number; height: number } | null,
): CopiesView | null {
  if (!drawsCopies(layout) || !bed) return null
  const diagonal = extent ? Math.hypot(extent.width, extent.depth, extent.height) : 0
  return {
    instances: layout.instances,
    bed,
    sentence: copiesSentence(layout.instances.length, skippedCount(layout)),
    radius: Math.max(copiesRadius(layout.instances, bed, diagonal), Math.hypot(bed.width, bed.depth) / 2),
  }
}
