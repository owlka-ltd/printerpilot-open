// THE MODEL, ONCE PER COPY. Builds the three.js group for a print with several objects on its plate: one wrapper per copy, each
// holding the SAME model geometry (shared, so sixteen wyverns cost the memory of one), placed where the hub says it prints. A
// copy cancelled mid-print is drawn flat grey. No WebGL is needed to build it, so a test can count the copies and check where
// they stand (`__tests__/copies3d.test.ts`); `scene3d.ts` only adds it to the scene.
//
// Per copy: the model stands upright (file Z up -> scene Y up, as `viewer.rs` `placement`), its footprint centre and lowest
// point on the wrapper's origin, then the wrapper is scaled about that point, turned about the vertical and moved to the
// copy's place on the plate.
import * as THREE from 'three'
import { toCreasedNormals } from 'three/examples/jsm/utils/BufferGeometryUtils.js'
import type { ViewerExtent, ViewerPart } from './api'
import { middle, sceneRotation, scenePosition, type Bed, type PlateInstance } from './plateLayout'

export const SKIPPED_GREY = 0x8a8f98
export const COPY_NAME = 'copy'
export const SKIPPED_NAME = 'copy-skipped'

function bytes(b64: string): ArrayBuffer {
  const s = atob(b64)
  const out = new Uint8Array(s.length)
  for (let i = 0; i < s.length; i++) out[i] = s.charCodeAt(i)
  return out.buffer
}

export function buildCopies(parts: ViewerPart[], extent: ViewerExtent | null, instances: PlateInstance[], bed: Bed | null): THREE.Group {
  const root = new THREE.Group()
  root.name = 'copies'
  // The model's geometry, made once and shared by every copy.
  const shared = parts.map((p) => {
    let g = new THREE.BufferGeometry()
    g.setAttribute('position', new THREE.BufferAttribute(new Float32Array(bytes(p.vertices)), 3))
    g.setIndex(new THREE.BufferAttribute(new Uint32Array(bytes(p.indices)), 1))
    g = toCreasedNormals(g, Math.PI / 6)
    return { g, hex: p.hex }
  })
  const colour = shared.map((s) => new THREE.MeshStandardMaterial({ color: new THREE.Color(s.hex), roughness: 0.5, metalness: 0.02 }))
  const grey = new THREE.MeshStandardMaterial({ color: SKIPPED_GREY, roughness: 0.85, metalness: 0 })
  const mid = middle(instances)
  const holderAt: [number, number, number] = extent ? [-(extent.minX + extent.width / 2), -extent.minZ, extent.minY + extent.depth / 2] : [0, 0, 0]
  for (const inst of instances) {
    const wrap = new THREE.Group()
    wrap.name = inst.skipped ? SKIPPED_NAME : COPY_NAME
    wrap.position.set(...scenePosition(inst, bed, mid))
    wrap.rotation.y = sceneRotation(inst)
    wrap.scale.setScalar(inst.scale > 0 ? inst.scale : 1)
    const holder = new THREE.Group()
    holder.rotation.x = -Math.PI / 2
    holder.position.set(...holderAt)
    shared.forEach((s, i) => {
      const m = new THREE.Mesh(s.g, inst.skipped ? grey : colour[i])
      m.castShadow = true
      m.receiveShadow = true
      holder.add(m)
    })
    wrap.add(holder)
    root.add(wrap)
  }
  return root
}
