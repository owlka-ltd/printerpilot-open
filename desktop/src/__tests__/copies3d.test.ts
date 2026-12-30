// The scene builder for a plate of copies, exercised WITHOUT WebGL: three.js objects are plain JS until a renderer draws
// them, so the copies can be counted and measured in the test runner.
import * as THREE from 'three'
import { describe, expect, it } from 'vitest'
import type { ViewerExtent, ViewerPart } from '../api'
import { buildCopies, COPY_NAME, SKIPPED_GREY, SKIPPED_NAME } from '../copies3d'
import type { PlateInstance } from '../plateLayout'

const b64 = (a: ArrayLike<number>, T: typeof Float32Array | typeof Uint32Array) => Buffer.from(new Uint8Array(new T(a as number[]).buffer)).toString('base64')
// A 10 x 20 x 30 box's corner triangle is enough: a part with real vertices and indices.
const part: ViewerPart = {
  hex: '#ff8800', fileColour: null, label: 'p', vertexCount: 4, triangleCount: 2,
  vertices: b64([0, 0, 0, 10, 0, 0, 10, 20, 0, 0, 20, 30], Float32Array),
  indices: b64([0, 1, 2, 0, 2, 3], Uint32Array),
}
const extent: ViewerExtent = { width: 10, depth: 20, height: 30, minX: 0, minY: 0, minZ: 0 }
const inst = (x: number, y: number, over: Partial<PlateInstance> = {}): PlateInstance => ({ name: '', x, y, rotationDeg: 0, scale: 0.5, skipped: false, ...over })

describe('the scene for a plate of copies', () => {
  const bed = { width: 200, depth: 200 }
  const instances = [inst(50, 50), inst(100, 100, { rotationDeg: 90 }), inst(150, 60, { skipped: true }), inst(60, 150, { skipped: true })]
  const root = buildCopies([part], extent, instances, bed)

  // MUTATION: build only the first instance (break after one) -> red.
  it('has one object per copy, and the skipped ones are marked', () => {
    expect(root.children).toHaveLength(4)
    expect(root.children.filter((c) => c.name === COPY_NAME)).toHaveLength(2)
    expect(root.children.filter((c) => c.name === SKIPPED_NAME)).toHaveLength(2)
  })
  // MUTATION: use the coloured material for a skipped copy -> red.
  it('draws a skipped copy flat grey and the others in the model colours', () => {
    const colourOf = (g: THREE.Object3D) => ((g.children[0].children[0] as THREE.Mesh).material as THREE.MeshStandardMaterial).color.getHex()
    for (const c of root.children) expect(colourOf(c)).toBe(c.name === SKIPPED_NAME ? SKIPPED_GREY : 0xff8800)
  })
  // MUTATION: forget to flip y (use +y) -> red.
  it('stands each copy where the hub says, scaled and turned about its own footprint centre', () => {
    const second = root.children[1]
    expect(second.position.toArray()).toEqual([0, 0, 0]) // (100,100) is the middle of a 200 x 200 bed
    expect(second.rotation.y).toBeCloseTo(Math.PI / 2)
    expect(second.scale.x).toBe(0.5)
    expect(root.children[0].position.toArray()).toEqual([-50, 0, 50])
    // the model's footprint centre (5, 10) sits on the wrapper's origin, so the scale and turn pivot there
    const holder = second.children[0]
    expect(holder.position.toArray().map((v) => v + 0)).toEqual([-5, 0, 10])
  })
  it('shares one geometry between every copy', () => {
    const g = (c: THREE.Object3D) => (c.children[0].children[0] as THREE.Mesh).geometry
    expect(new Set(root.children.map(g)).size).toBe(1)
  })
})
