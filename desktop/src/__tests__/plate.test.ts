// The skip-objects plate with many objects: framing, hit-testing at zoom, which numbers fit, and what Skip says.
import { describe, expect, it } from 'vitest'
import type { PlateObject } from '../api'
import {
  MAX_ZOOM,
  WHOLE_PLATE,
  clampViewport,
  matches,
  pickObject,
  pointInPolygon,
  skipPlan,
  visibleBadges,
  visibleLabels,
  zoomAt,
} from '../plate'

const W = 400
const H = 400

/** A square outline in plate space 0..1, centred on (cx, cy). */
function obj(n: number, cx: number, cy: number, half = 0.02, extra: Partial<PlateObject> = {}): PlateObject {
  const pts = [[cx - half, cy - half], [cx + half, cy - half], [cx + half, cy + half], [cx - half, cy + half]]
  return { name: `o${n}`, label: `Dragon ${n}`, number: n, points: pts.map((p) => p.join(',')).join(' '), cx, cy, skipped: false, current: false, ...extra }
}

function grid(count: number): PlateObject[] {
  const cols = Math.ceil(Math.sqrt(count))
  return Array.from({ length: count }, (_, i) => obj(i + 1, ((i % cols) + 0.5) / cols, (Math.floor(i / cols) + 0.5) / cols, 0.2 / cols))
}

describe('framing', () => {
  // MUTATION: drop the Math.min/Math.max clamp on x or y -> the bed pans off into empty space, red.
  it('never leaves the bed and never exceeds the maximum zoom', () => {
    const v = clampViewport({ zoom: 50, x: 900, y: -9000 }, W, H)
    expect(v.zoom).toBe(MAX_ZOOM)
    expect(v.x).toBe(0)
    expect(v.y).toBe(H * (1 - MAX_ZOOM))
    expect(zoomAt(WHOLE_PLATE, 0.2, 0, 0, W, H).zoom).toBe(1)
  })
  // MUTATION: use (ax - v.x) without dividing by v.zoom -> the point under the cursor drifts, red.
  it('keeps the point under the cursor still while zooming', () => {
    const before = { zoom: 2, x: -100, y: -50 }
    const after = zoomAt(before, 5, 200, 120, W, H)
    expect((200 - before.x) / before.zoom).toBeCloseTo((200 - after.x) / after.zoom, 6)
    expect((120 - before.y) / before.zoom).toBeCloseTo((120 - after.y) / after.zoom, 6)
  })
})

describe('hit-testing', () => {
  it('knows inside from outside', () => {
    const sq: [number, number][] = [[0, 0], [10, 0], [10, 10], [0, 10]]
    expect(pointInPolygon(sq, 5, 5)).toBe(true)
    expect(pointInPolygon(sq, 15, 5)).toBe(false)
    expect(pointInPolygon([[0, 0], [1, 1]], 0.5, 0.5)).toBe(false)
  })
  // MUTATION: make pointInPolygon return false -> the tap falls back to the nearest centre and picks the small neighbour, red.
  it('a tap inside an outline picks that object, not the object with the nearer centre', () => {
    const bar = obj(1, 0.25, 0.5, 0.02, { points: '0.05,0.48 0.45,0.48 0.45,0.52 0.05,0.52' })
    const near = obj(2, 0.43, 0.56, 0.01)
    expect(pickObject([bar, near], 0.44 * W, 0.51 * H, WHOLE_PLATE, W, H)).toBe('o1')
  })
  // MUTATION: ignore the viewport in pickObject (use sx/sy directly) -> the zoomed tap lands on the wrong object, red.
  it('follows zoom and pan', () => {
    const a = obj(1, 0.5, 0.5, 0.01)
    const b = obj(2, 0.52, 0.5, 0.01)
    const vp = zoomAt(WHOLE_PLATE, 6, 0.51 * W, 0.5 * H, W, H)
    const screen = (o: PlateObject): [number, number] => [o.cx * W * vp.zoom + vp.x, o.cy * H * vp.zoom + vp.y]
    expect(pickObject([a, b], ...screen(a), vp, W, H)).toBe('o1')
    expect(pickObject([a, b], ...screen(b), vp, W, H)).toBe('o2')
    // Inside a's outline but beyond the centre fallback's reach, so only the outline test can find it.
    // The zoom is about a corner, so the picture is shifted a long way and screen != picture coordinates.
    const far = zoomAt(WHOLE_PLATE, 6, 0.2 * W, 0.2 * H, W, H)
    const ax = a.cx * W * far.zoom + far.x
    const ay = a.cy * H * far.zoom + far.y
    expect(pickObject([a, b], ax + 22, ay, far, W, H)).toBe('o1')
  })
  // MUTATION: drop the `if (best.skipped) return null` -> a skipped object can be picked again, red.
  it('a skipped object cannot be picked and does not hand its tap to a neighbour', () => {
    const skipped = obj(1, 0.5, 0.5, 0.05, { skipped: true })
    const live = obj(2, 0.58, 0.5, 0.01)
    expect(pickObject([skipped, live], 0.5 * W, 0.5 * H, WHOLE_PLATE, W, H)).toBeNull()
    expect(pickObject([skipped, live], 0.58 * W, 0.5 * H, WHOLE_PLATE, W, H)).toBe('o2')
  })
  // MUTATION: drop the `d < radius` test -> a tap in empty bed picks something, red.
  it('the nearest-centre fallback is a few screen units, and tightens as you zoom', () => {
    const a = obj(1, 0.5, 0.5, 0.002)
    expect(pickObject([a], 0.5 * W + 10, 0.5 * H, WHOLE_PLATE, W, H)).toBe('o1')
    expect(pickObject([a], 0.5 * W + 60, 0.5 * H, WHOLE_PLATE, W, H)).toBeNull()
    const vp = zoomAt(WHOLE_PLATE, 4, 0.5 * W, 0.5 * H, W, H)
    const s = a.cx * W * vp.zoom + vp.x
    expect(pickObject([a], s + 10, 0.5 * H * 0 + a.cy * H * vp.zoom + vp.y, vp, W, H)).toBe('o1')
    expect(pickObject([a], s + 40, a.cy * H * vp.zoom + vp.y, vp, W, H)).toBeNull()
  })
})

describe('numbers on a crowded plate', () => {
  // MUTATION: remove the overlap test in visibleBadges -> all 100 are "visible" at zoom 1, red.
  it('100 copies cannot all show a number flat; a picked one always does; zoomed in they all do', () => {
    const os = grid(100)
    const flat = visibleBadges(os, [], WHOLE_PLATE, 150, 150)
    expect(flat.size).toBeGreaterThan(0)
    expect(flat.size).toBeLessThan(100)
    expect(visibleBadges(os, ['o58'], WHOLE_PLATE, 150, 150).has('o58')).toBe(true)
    const vp = zoomAt(WHOLE_PLATE, 4, 20, 20, 150, 150)
    const onScreen = os.filter((o) => {
      const x = o.cx * 150 * vp.zoom + vp.x
      const y = o.cy * 150 * vp.zoom + vp.y
      return x >= 0 && y >= 0 && x <= 150 && y <= 150
    })
    expect(onScreen.length).toBeGreaterThan(1)
    const shown = visibleBadges(onScreen, [], vp, 150, 150)
    expect(shown.size).toBe(onScreen.length)
  })
  // MUTATION: remove the `v.zoom < 2` guard -> names show on the flat map, red.
  it('names appear only when zoomed in', () => {
    const os = grid(30)
    const b = visibleBadges(os, [], WHOLE_PLATE, W, H)
    expect(visibleLabels(os, [], WHOLE_PLATE, W, H, b).size).toBe(0)
    const vp = zoomAt(WHOLE_PLATE, 3, 200, 200, W, H)
    expect(visibleLabels(os, [], vp, W, H, visibleBadges(os, [], vp, W, H)).size).toBeGreaterThan(0)
  })
})

describe('the list', () => {
  it('finds by number or by label', () => {
    const os = grid(30)
    expect(os.filter((o) => matches(o, '7')).map((o) => o.number)).toContain(7)
    expect(os.filter((o) => matches(o, 'dragon 12')).map((o) => o.number)).toEqual([12])
    expect(os.filter((o) => matches(o, ' ')).length).toBe(30)
    expect(os.filter((o) => matches(o, 'zebra')).length).toBe(0)
  })
})

describe('what Skip says and refuses', () => {
  const os = grid(30)
  // MUTATION: make the one-object button the count form -> red.
  it('the button names exactly what it will skip', () => {
    expect(skipPlan(['o3'], os).button).toBe('Skip Dragon 3')
    expect(skipPlan(['o1', 'o2', 'o3', 'o4'], os).button).toBe('Skip 4 objects')
    expect(skipPlan(['o3'], os).title).toBe('Skip Dragon 3?')
  })
  // MUTATION: drop "cannot be undone for this print" or the names from the body -> red.
  it('the confirmation names them and says it cannot be undone', () => {
    const p = skipPlan(['o3', 'o7'], os)
    expect(p.body).toContain('#3 Dragon 3')
    expect(p.body).toContain('#7 Dragon 7')
    expect(p.body).toContain('cannot be undone for this print')
    expect(skipPlan(os.slice(0, 12).map((o) => o.name), os).body).toContain('and 4 more')
  })
  // MUTATION: `>=` -> `>` in skipPlan -> the last object becomes skippable, red.
  it('never skips the last remaining object, never an already skipped one', () => {
    const five = grid(5)
    expect(skipPlan(five.map((o) => o.name), five).verdict).toBe('endsPrint')
    expect(skipPlan(five.slice(0, 4).map((o) => o.name), five).verdict).toBe('ok')
    const oneLeft = five.map((o, i) => (i < 4 ? { ...o, skipped: true } : o))
    expect(skipPlan(['o5'], oneLeft).verdict).toBe('endsPrint')
    expect(skipPlan(['o1'], oneLeft).verdict).toBe('nothing')
    expect(skipPlan(['o1'], oneLeft).targets).toEqual([])
    expect(skipPlan([], five).verdict).toBe('nothing')
  })
})
