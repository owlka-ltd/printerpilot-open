// Looking from underneath, the plate must not hide the model.
import * as THREE from 'three'
import { describe, expect, it } from 'vitest'
import { fadePlate, plateOpacity } from '../scene3d'

describe('the plate seen from underneath', () => {
  it('is faint below its top surface and solid above it', () => {
    expect(plateOpacity(-1)).toBeLessThan(0.5)
    expect(plateOpacity(0)).toBe(1)
    expect(plateOpacity(120)).toBe(1)
  })

  it('writes no depth while faint, comes back solid, and leaves the shadow floor alone', () => {
    const top = new THREE.MeshStandardMaterial()
    const side = new THREE.MeshStandardMaterial()
    const floor = new THREE.ShadowMaterial({ opacity: 0.28 })
    const plate = new THREE.Group()
    plate.add(new THREE.Mesh(new THREE.BoxGeometry(), [side, top]), new THREE.Mesh(new THREE.BoxGeometry(), floor))
    fadePlate(plate, plateOpacity(-10))
    for (const m of [top, side]) expect([m.transparent, m.depthWrite, m.opacity]).toEqual([true, false, 0.12])
    expect(floor.opacity).toBe(0.28)
    fadePlate(plate, plateOpacity(10))
    for (const m of [top, side]) expect([m.transparent, m.depthWrite, m.opacity]).toEqual([false, true, 1])
  })
})
