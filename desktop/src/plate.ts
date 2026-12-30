// The skip-objects plate: framing, hit-testing, number badges and what Skip says. Pure, so it is unit-tested apart from
// the drawing (plate.test.ts). The same rules as the iPhone's ObjectSkipView (BedMap, BedViewport, SkipPlan).
import type { PlateObject } from './api'

/** Where the zoomed picture sits: a point of the unzoomed picture is drawn at `base * zoom + (x, y)`. Units: the SVG's. */
export interface Viewport {
  zoom: number
  x: number
  y: number
}
export const MAX_ZOOM = 10
export const WHOLE_PLATE: Viewport = { zoom: 1, x: 0, y: 0 }

/** Keeps the picture covering the whole frame, so the bed can never be panned off into empty space. */
export function clampViewport(v: Viewport, w: number, h: number): Viewport {
  const zoom = Math.min(Math.max(v.zoom, 1), MAX_ZOOM)
  return { zoom, x: Math.min(0, Math.max(w * (1 - zoom), v.x)), y: Math.min(0, Math.max(h * (1 - zoom), v.y)) }
}

/** The same view at `zoom`, with the picture point under (ax, ay) staying put. */
export function zoomAt(v: Viewport, zoom: number, ax: number, ay: number, w: number, h: number): Viewport {
  const z = Math.min(Math.max(zoom, 1), MAX_ZOOM)
  const bx = (ax - v.x) / v.zoom
  const by = (ay - v.y) / v.zoom
  return clampViewport({ zoom: z, x: ax - bx * z, y: ay - by * z }, w, h)
}

export type Pt = [number, number]

/** "x,y x,y ..." (plate space 0..1) as points in a w by h frame. */
export function parsePoints(points: string, w: number, h: number): Pt[] {
  return points
    .split(' ')
    .filter(Boolean)
    .map((p) => {
      const [x, y] = p.split(',').map(Number)
      return [x * w, y * h] as Pt
    })
}

/** Ray casting. A shape of fewer than three points contains nothing. */
export function pointInPolygon(poly: Pt[], x: number, y: number): boolean {
  if (poly.length < 3) return false
  let inside = false
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const [xi, yi] = poly[i]
    const [xj, yj] = poly[j]
    if (yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside
  }
  return inside
}

/**
 * What a click at (sx, sy) (frame units, as drawn) lands on: the object whose OUTLINE holds it, else the nearest centre
 * within `radius` frame units. The radius is in what is drawn, so zooming in tightens it on the bed. A skipped object is
 * not pickable, but a click inside one is still a hit on it: it returns null rather than handing the click to a neighbour.
 */
export function pickObject(objects: PlateObject[], sx: number, sy: number, v: Viewport, w: number, h: number, radius = 16): string | null {
  const bx = (sx - v.x) / v.zoom
  const by = (sy - v.y) / v.zoom
  const inside = objects.filter((o) => pointInPolygon(parsePoints(o.points, w, h), bx, by))
  if (inside.length > 0) {
    const d = (o: PlateObject) => Math.hypot(o.cx * w - bx, o.cy * h - by)
    const best = inside.reduce((a, b) => (d(b) < d(a) ? b : a))
    return best.skipped ? null : best.name
  }
  let best: [string, number] | null = null
  for (const o of objects) {
    if (o.skipped) continue
    const d = Math.hypot(o.cx * w * v.zoom + v.x - sx, o.cy * h * v.zoom + v.y - sy)
    if (d < radius && (best === null || d < best[1])) best = [o.name, d]
  }
  return best ? best[0] : null
}

export const BADGE_W = 20
export const BADGE_H = 18

interface Rect {
  x: number
  y: number
  w: number
  h: number
}
const overlaps = (a: Rect, b: Rect) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h

/** Picked first, then the one printing, then by number; skipped last. A crowded map keeps these numbers. */
export function drawOrder(objects: PlateObject[], picked: string[]): PlateObject[] {
  const rank = (o: PlateObject) => (picked.includes(o.name) ? 0 : o.current ? 1 : o.skipped ? 3 : 2)
  return [...objects].sort((a, b) => rank(a) - rank(b) || a.number - b.number)
}

/**
 * Which numbers fit at this zoom. A number that would sit on another is not drawn (a dot is, so the object is still
 * there); zoom in and it appears. Badges are a fixed size on screen, which is what keeps them legible at any zoom.
 */
export function visibleBadges(objects: PlateObject[], picked: string[], v: Viewport, w: number, h: number): Set<string> {
  const taken: Rect[] = []
  const shown = new Set<string>()
  for (const o of drawOrder(objects, picked)) {
    const cx = o.cx * w * v.zoom + v.x
    const cy = o.cy * h * v.zoom + v.y
    const r = { x: cx - BADGE_W / 2, y: cy - BADGE_H / 2, w: BADGE_W, h: BADGE_H }
    if (cx < -10 || cy < -10 || cx > w + 10 || cy > h + 10) continue
    if (taken.some((t) => overlaps(t, r))) continue
    taken.push(r)
    shown.add(o.name)
  }
  return shown
}

/** Names that fit beside their badge. Only from zoom 2: before that the map is for finding and the list is for reading. */
export function visibleLabels(objects: PlateObject[], picked: string[], v: Viewport, w: number, h: number, badges: Set<string>): Set<string> {
  if (v.zoom < 2) return new Set()
  const taken: Rect[] = objects
    .filter((o) => badges.has(o.name))
    .map((o) => ({ x: o.cx * w * v.zoom + v.x - BADGE_W / 2, y: o.cy * h * v.zoom + v.y - BADGE_H / 2, w: BADGE_W, h: BADGE_H }))
  const shown = new Set<string>()
  for (const o of drawOrder(objects.filter((x) => badges.has(x.name)), picked)) {
    const lw = o.label.length * 5.6 + 8
    const r = { x: o.cx * w * v.zoom + v.x - lw / 2, y: o.cy * h * v.zoom + v.y + BADGE_H / 2 + 1, w: lw, h: 13 }
    if (r.x < 0 || r.y < 0 || r.x + r.w > w || r.y + r.h > h) continue
    if (taken.some((t) => overlaps(t, r))) continue
    taken.push(r)
    shown.add(o.name)
  }
  return shown
}

/** A view that has `o` in sight: unchanged if it already is, else centred on it at the same zoom. */
export function reveal(o: PlateObject, v: Viewport, w: number, h: number): Viewport {
  const sx = o.cx * w * v.zoom + v.x
  const sy = o.cy * h * v.zoom + v.y
  if (sx >= 24 && sx <= w - 24 && sy >= 24 && sy <= h - 24) return v
  return clampViewport({ zoom: v.zoom, x: w / 2 - o.cx * w * v.zoom, y: h / 2 - o.cy * h * v.zoom }, w, h)
}

/** True when `q` is the number, or part of the label or name. Empty matches everything. */
export function matches(o: PlateObject, q: string): boolean {
  const t = q.trim().toLowerCase()
  return t === '' || String(o.number) === t || o.label.toLowerCase().includes(t) || o.name.toLowerCase().includes(t)
}

export type Verdict = 'nothing' | 'ok' | 'endsPrint'

export interface SkipPlan {
  targets: PlateObject[]
  verdict: Verdict
  button: string
  title: string
  body: string
}

export const ENDS_PRINT_WARNING =
  'That would skip everything left on the plate, which ends the print. Use Stop if that is what you want.'

/** What Skip would do, in words, and whether it is allowed. An already-skipped object is never a target. */
export function skipPlan(picked: string[], objects: PlateObject[], listing = 8): SkipPlan {
  const targets = objects.filter((o) => picked.includes(o.name) && !o.skipped).sort((a, b) => a.number - b.number)
  const left = objects.filter((o) => !o.skipped).length
  const verdict: Verdict = targets.length === 0 ? 'nothing' : targets.length >= left ? 'endsPrint' : 'ok'
  const one = targets.length === 1
  const named = targets.slice(0, listing).map((o) => `#${o.number} ${o.label}`).join(', ')
  const more = targets.length > listing ? ` and ${targets.length - listing} more` : ''
  return {
    targets,
    verdict,
    button: one ? `Skip ${targets[0].label}` : `Skip ${targets.length} objects`,
    title: one ? `Skip ${targets[0].label}?` : `Skip ${targets.length} objects?`,
    body: `${named}${more}. The printer leaves ${one ? 'it' : 'them'} out for the rest of this print. This cannot be undone for this print.`,
  }
}
