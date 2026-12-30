// Every copy on the plate (build 38). The pure half: the hub's answer, where each copy stands in the viewer's scene, the
// sentence, the camera. The scene builder (copies3d.ts) is exercised without WebGL in copies3d.test.ts.
import { describe, expect, it } from 'vitest'
import type { ViewerCamera } from '../api'
import { copiesRadius, copiesSentence, copiesView, drawsCopies, frameCopies, parsePlateLayout, sceneRotation, scenePosition, skippedCount } from '../plateLayout'

const wire = {
  available: true, scale: 0.6, height: 21.86, source: { path: '/m/dragon.3mf', name: 'dragon' },
  instances: [
    { name: 'a', x: 50, y: 40, rotation_deg: 0, scale: 0.6, skipped: false, polygon: [] },
    { name: 'b', x: 100, y: 40, rotation_deg: 90, scale: 0.6, skipped: true },
    { name: 'c', x: 150, y: 120 },
  ],
}

describe('reading the hub answer', () => {
  // MUTATION: make parsePlateLayout keep a row whose x is missing -> red.
  it('keeps good instances, drops an unusable one, defaults the optional fields', () => {
    const l = parsePlateLayout({ ...wire, instances: [...wire.instances, { name: 'bad', y: 3 }, 'junk', null] })!
    expect(l.instances.map((i) => i.name)).toEqual(['a', 'b', 'c'])
    expect(l.instances[1]).toMatchObject({ rotationDeg: 90, skipped: true, scale: 0.6 })
    expect(l.instances[2]).toMatchObject({ rotationDeg: 0, scale: 1, skipped: false })
  })
  it('anything that is not an object is no layout', () => {
    expect(parsePlateLayout(null)).toBeNull()
    expect(parsePlateLayout('404')).toBeNull()
  })
  // MUTATION: change `>= 2` to `>= 1`, or drop the `available` test -> red.
  it('draws copies only when available and there are at least two', () => {
    expect(drawsCopies(parsePlateLayout(wire))).toBe(true)
    expect(drawsCopies(parsePlateLayout({ ...wire, available: false }))).toBe(false)
    expect(drawsCopies(parsePlateLayout({ ...wire, instances: wire.instances.slice(0, 1) }))).toBe(false)
    expect(drawsCopies(parsePlateLayout({ available: true }))).toBe(false)
    expect(drawsCopies(null)).toBe(false)
  })
})

describe('the sentence', () => {
  // MUTATION: drop the `skipped > 0` guard, or change the wording -> red.
  it('says how many copies, and how many are skipped only when some are', () => {
    expect(copiesSentence(16, 0)).toBe('16 copies on the plate, each where it prints.')
    expect(copiesSentence(16, 3)).toBe('16 copies on the plate, each where it prints. 3 skipped, shown in grey.')
    expect(skippedCount(parsePlateLayout(wire)!)).toBe(1)
  })
})

describe('where a copy stands in the scene', () => {
  const bed = { width: 220, depth: 220 }
  const mid = { x: 0, y: 0 }
  // MUTATION: use `i.y - cy` (forget that y grows toward the back) -> red.
  it('plate origin is the front-left corner, y toward the back is -Z (the front is +Z)', () => {
    const at = (x: number, y: number) => scenePosition({ name: '', x, y, rotationDeg: 0, scale: 1, skipped: false }, bed, mid)
    expect(at(0, 0)).toEqual([-110, 0, 110]) // front-left corner
    expect(at(220, 220)).toEqual([110, 0, -110]) // back-right corner
    expect(at(110, 110)).toEqual([0, 0, 0])
  })
  it('without a bed the copies are centred on their own middle', () => {
    const l = parsePlateLayout(wire)!
    const [p0] = [scenePosition(l.instances[0], null, { x: 100, y: 80 })]
    expect(p0).toEqual([-50, 0, 40])
  })
  // MUTATION: negate the angle -> red.
  it('rotation is counter-clockwise seen from above, in radians', () => {
    expect(sceneRotation({ name: '', x: 0, y: 0, rotationDeg: 90, scale: 1, skipped: false })).toBeCloseTo(Math.PI / 2)
  })
  it('a quarter turn counter-clockwise takes the +X axis toward the back (-Z), as the hub means it', () => {
    // three.js rotation.y = +90 degrees sends +X to -Z; -Z is the back of the plate.
    const t = sceneRotation({ name: '', x: 0, y: 0, rotationDeg: 90, scale: 1, skipped: false })
    expect([Math.cos(t), -Math.sin(t)].map((v) => Math.round(v))).toEqual([0, -1])
  })
})

describe('the viewer plan for a plate of copies', () => {
  const bed = { width: 220, depth: 220 }
  const ext = { width: 30, depth: 40, height: 20 }
  // MUTATION: return a plan when bed is null -> red.
  it('is null (the viewer as it always was) with no layout, one copy, a refusing hub, or no known bed', () => {
    expect(copiesView(null, bed, ext)).toBeNull()
    expect(copiesView(parsePlateLayout({ available: false, why: 'x' }), bed, ext)).toBeNull()
    expect(copiesView(parsePlateLayout({ ...wire, instances: wire.instances.slice(0, 1) }), bed, ext)).toBeNull()
    expect(copiesView(parsePlateLayout(wire), null, ext)).toBeNull()
  })
  it('carries the sentence and a radius that holds the plate and every copy', () => {
    const v = copiesView(parsePlateLayout(wire), bed, ext)!
    expect(v.sentence).toBe('3 copies on the plate, each where it prints. 1 skipped, shown in grey.')
    expect(v.instances).toHaveLength(3)
    expect(v.radius).toBeGreaterThanOrEqual(Math.hypot(220, 220) / 2)
  })
  it('radius grows with how far the farthest copy is from the middle', () => {
    const l = parsePlateLayout({ available: true, instances: [{ x: 0, y: 0 }, { x: 440, y: 0 }] })!
    expect(copiesRadius(l.instances, bed, 10)).toBeGreaterThan(copiesRadius(l.instances.map((i) => ({ ...i, x: i.x / 4 })), bed, 10))
  })
})

describe('the camera holds every copy', () => {
  const cam: ViewerCamera = { position: [0, 100, 300], target: [0, 0, 0], fov: 40, minDistance: 10, maxDistance: 1000, minPolar: 0, maxPolar: 1.5, near: 0.1, far: 5000, sceneRadius: 200 }
  // MUTATION: return `cam` always -> red.
  it('pulls back in proportion when the copies reach further than the framed scene', () => {
    const c = frameCopies(cam, 400)
    expect(c.position).toEqual([0, 200, 600])
    expect(c.sceneRadius).toBe(400)
    expect(c.maxDistance).toBe(2000)
  })
  it('leaves a camera that already holds them alone', () => {
    expect(frameCopies(cam, 150)).toBe(cam)
  })
})
