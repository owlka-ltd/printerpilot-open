// THE DRAWING HALF OF THE 3D VIEWER. three.js in the webview, loaded only when a viewer opens (Viewer.tsx imports this
// file lazily, so the app's first screen does not carry it).
//
// It decides nothing. Rust (`viewer.rs`) has already checked every buffer, placed the model, chosen the plate and its
// size, the camera's start and limits, every colour and every sentence. This file turns those numbers into triangles,
// light and a camera the customer can turn.
//
// Scene axes are the phone's: Y up, the plate in X/Z with its top at y = 0, the printer's FRONT toward +Z.

import * as THREE from 'three'
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js'
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js'
import { toCreasedNormals } from 'three/examples/jsm/utils/BufferGeometryUtils.js'
import type { ViewerCamera, ViewerExtent, ViewerPart, ViewerPlate } from './api'
import { buildCopies } from './copies3d'
import type { Bed, PlateInstance } from './plateLayout'

/** Floats per layer segment before any number scheme's band key (see `viewer::SEGMENT_FLOATS`); the real stride is Rust's, `ViewerLayers.stride`. */
export const SEGMENT_FLOATS = 9

function bytes(b64: string): ArrayBuffer {
  const s = atob(b64)
  const out = new Uint8Array(s.length)
  for (let i = 0; i < s.length; i++) out[i] = s.charCodeAt(i)
  return out.buffer
}

export function f32(b64: string): Float32Array {
  return new Float32Array(bytes(b64))
}

/** The plate's surface: a dark textured sheet with a 10 mm grid and a stronger line every 50 mm (the phone's PlateTexture). */
function plateTexture(width: number, depth: number): THREE.CanvasTexture {
  const scale = Math.min(4, 2048 / Math.max(width, depth))
  const c = document.createElement('canvas')
  c.width = Math.max(1, Math.round(width * scale))
  c.height = Math.max(1, Math.round(depth * scale))
  const g = c.getContext('2d')!
  const grad = g.createLinearGradient(0, 0, c.width, c.height)
  grad.addColorStop(0, '#2c2f35')
  grad.addColorStop(1, '#23262b')
  g.fillStyle = grad
  g.fillRect(0, 0, c.width, c.height)
  // Speckle from a fixed seed, so the plate looks the same every time.
  let seed = 0x9e3779b9
  const rnd = () => ((seed = (seed * 1664525 + 1013904223) >>> 0) / 4294967296)
  for (let i = 0; i < (c.width * c.height) / 40; i++) {
    g.fillStyle = `rgba(${rnd() < 0.5 ? 255 : 0},${rnd() < 0.5 ? 255 : 0},${rnd() < 0.5 ? 255 : 0},${0.03 + rnd() * 0.06})`
    g.fillRect(rnd() * c.width, rnd() * c.height, 1.4, 1.4)
  }
  const lines = (every: number, alpha: number, lw: number) => {
    g.strokeStyle = `rgba(255,255,255,${alpha})`
    g.lineWidth = lw
    g.beginPath()
    for (let x = every; x < width; x += every) {
      g.moveTo(x * scale, 0)
      g.lineTo(x * scale, c.height)
    }
    for (let y = every; y < depth; y += every) {
      g.moveTo(0, y * scale)
      g.lineTo(c.width, y * scale)
    }
    g.stroke()
  }
  lines(10, 0.07, 1)
  lines(50, 0.2, 1.6)
  g.strokeStyle = 'rgba(255,255,255,0.4)'
  g.lineWidth = 3
  g.strokeRect(1.5, 1.5, c.width - 3, c.height - 3)
  const t = new THREE.CanvasTexture(c)
  t.colorSpace = THREE.SRGBColorSpace
  t.anisotropy = 8
  return t
}

const PLATE_THICKNESS = 4
/** How solid the plate is drawn: faint once the camera is under its top surface, so the model can be seen through it
 *  (the phone's `ViewerCamera.plateOpacity`). */
export const plateOpacity = (cameraHeight: number): number => (cameraHeight < 0 ? 0.12 : 1)

/** Sets every part of the plate to `opacity`. A faint plate writes no depth, so it can never hide what is behind it. */
export function fadePlate(plate: THREE.Object3D, opacity: number) {
  plate.traverse((o) => {
    const mesh = o as THREE.Mesh
    if (!mesh.isMesh) return
    for (const m of Array.isArray(mesh.material) ? mesh.material : [mesh.material]) {
      // The shadow-only floor of an unknown bed has its own opacity and is not a plate.
      if ((m as THREE.ShadowMaterial).isShadowMaterial) continue
      if (m.transparent !== opacity < 1) m.needsUpdate = true
      m.transparent = opacity < 1
      m.depthWrite = opacity >= 1
      m.opacity = opacity
    }
  })
}
/** The most dabs the paint skin can hold: `slice_paint::MAX_DRAWN`, the number Rust cuts the picture to. */
const PAINT_MAX = 4096

export class Stage3D {
  private renderer: THREE.WebGLRenderer
  private scene = new THREE.Scene()
  private camera: THREE.PerspectiveCamera
  private controls: OrbitControls
  private key: THREE.DirectionalLight
  private plateGroup = new THREE.Group()
  /** The shape view's size box. Kept apart from `content` so a new model does not wipe it, and drawn over the model. */
  private sizeBox = new THREE.Group()
  /** The wireframe's colour while it is on (the shape view), else null. A new model is drawn the same way. */
  private wire: string | null = null
  private content = new THREE.Group()
  /** The balls on the points a customer clicked to measure (`setMarks`). Kept apart from `content` so a recolour does not wipe them. */
  private marks = new THREE.Group()
  private raycaster = new THREE.Raycaster()
  /** Paint (slice C3): the dabs as Rust gave them, the skins drawn over the model's meshes, and the texture the skins read. */
  private paintDabs: [number, number, number, number, number, number][] = []
  private paintSkins: THREE.Mesh[] = []
  private paintTex: THREE.DataTexture | null = null
  private radius = 100
  private home: ViewerCamera | null = null
  private observer: ResizeObserver
  private frame = 0
  private disposed = false

  /** Throws when WebGL cannot start; the caller says so in words. */
  constructor(private host: HTMLElement) {
    this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: 'high-performance' })
    if (!this.renderer.getContext()) throw new Error('no WebGL')
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2))
    this.renderer.outputColorSpace = THREE.SRGBColorSpace
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping
    this.renderer.toneMappingExposure = 1.05
    this.renderer.shadowMap.enabled = true
    // The layer preview's lower handle cuts the picture below a Z with a clipping plane (see `LayerMeshes.setLowCut`).
    this.renderer.localClippingEnabled = true
    this.renderer.shadowMap.type = THREE.PCFSoftShadowMap
    this.renderer.domElement.style.display = 'block'
    this.renderer.domElement.style.width = '100%'
    this.renderer.domElement.style.height = '100%'
    host.appendChild(this.renderer.domElement)

    // Image-based light for soft, believable reflections, plus a key light that casts the model's shadow on the plate.
    const pmrem = new THREE.PMREMGenerator(this.renderer)
    this.scene.environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture
    this.scene.environmentIntensity = 0.55
    pmrem.dispose()
    this.scene.add(new THREE.HemisphereLight(0xf2f6ff, 0x2a2d33, 0.55))
    this.key = new THREE.DirectionalLight(0xffffff, 1.9)
    this.key.castShadow = true
    this.key.shadow.mapSize.set(2048, 2048)
    this.key.shadow.bias = -0.0004
    this.key.shadow.normalBias = 0.02
    this.scene.add(this.key, this.key.target)
    const fill = new THREE.DirectionalLight(0xcfe3ff, 0.45)
    fill.position.set(-1, 0.6, -1)
    this.scene.add(fill)
    // From underneath: the other lights come from above, so without this a model's underside is nearly black.
    const under = new THREE.DirectionalLight(0xffffff, 0.6)
    under.position.set(0.4, -1, 0.5)
    this.scene.add(under)
    this.scene.add(this.plateGroup, this.content, this.marks, this.sizeBox)

    this.camera = new THREE.PerspectiveCamera(40, 1, 0.1, 10000)
    this.controls = new OrbitControls(this.camera, this.renderer.domElement)
    this.controls.enableDamping = true
    this.controls.dampingFactor = 0.09
    this.controls.screenSpacePanning = true
    this.controls.zoomSpeed = 0.9
    this.controls.rotateSpeed = 0.75
    this.controls.addEventListener('change', () => this.request())

    this.observer = new ResizeObserver(() => this.resize())
    this.observer.observe(host)
    this.resize()
  }

  private resize() {
    const w = Math.max(1, this.host.clientWidth)
    const h = Math.max(1, this.host.clientHeight)
    this.renderer.setSize(w, h, false)
    this.camera.aspect = w / h
    this.camera.updateProjectionMatrix()
    this.request()
  }

  /** Draw on demand, and keep drawing only while the orbit is still easing to a stop. */
  request() {
    if (this.frame || this.disposed) return
    this.frame = requestAnimationFrame(() => {
      this.frame = 0
      const moving = this.controls.update()
      fadePlate(this.plateGroup, plateOpacity(this.camera.position.y))
      this.renderer.render(this.scene, this.camera)
      if (moving) this.request()
    })
  }

  setCamera(c: ViewerCamera) {
    this.home = c
    this.radius = c.sceneRadius
    this.camera.fov = c.fov
    this.camera.near = c.near
    this.camera.far = c.far
    this.camera.updateProjectionMatrix()
    this.camera.position.set(...c.position)
    this.controls.target.set(...c.target)
    this.controls.minDistance = c.minDistance
    this.controls.maxDistance = c.maxDistance
    this.controls.minPolarAngle = c.minPolar
    this.controls.maxPolarAngle = c.maxPolar
    this.controls.update()
    // The key light follows the scene's size so its shadow is sharp on a small part and still covers a big plate.
    const r = c.sceneRadius
    this.key.position.set(r * 0.9, r * 2.2, r * 1.3)
    this.key.target.position.set(0, 0, 0)
    const s = this.key.shadow.camera as THREE.OrthographicCamera
    s.left = -r * 1.2
    s.right = r * 1.2
    s.top = r * 1.2
    s.bottom = -r * 1.2
    s.near = 0.1
    s.far = r * 6
    s.updateProjectionMatrix()
    this.request()
  }

  /**
   * Draw once, now, and hand back the picture as a PNG address. For the shape picker: a tile cannot hold a WebGL context of its own
   * (a browser allows about sixteen), so one stage draws every tile in turn and keeps only the pictures. The drawing buffer is read in
   * the same turn it is drawn, which is the only time it is guaranteed to still be there.
   */
  snapshot(): string {
    this.controls.update()
    this.renderer.render(this.scene, this.camera)
    return this.renderer.domElement.toDataURL('image/png')
  }

  /**
   * What is under a click, in SCENE space (Y up, the plate's top at y = 0): the point on the model's surface and the direction that
   * surface faces. Null when the click is on nothing. It converts nothing: Rust (`modelpick::scene_to_plate`) turns a scene point into
   * the plate millimetres the hub speaks, from the same placement `setModel` was given, so the picture and the question cannot drift.
   */
  pickAt(clientX: number, clientY: number): { point: [number, number, number]; normal: [number, number, number] } | null {
    const r = this.renderer.domElement.getBoundingClientRect()
    if (!r.width || !r.height) return null
    this.scene.updateMatrixWorld(true)
    this.raycaster.setFromCamera(new THREE.Vector2(((clientX - r.left) / r.width) * 2 - 1, -(((clientY - r.top) / r.height) * 2 - 1)), this.camera)
    const hit = this.raycaster.intersectObjects(this.content.children, true).find((h) => (h.object as THREE.Mesh).isMesh)
    if (!hit) return null
    const n = hit.face ? hit.face.normal.clone().transformDirection(hit.object.matrixWorld) : new THREE.Vector3(0, 1, 0)
    return { point: [hit.point.x, hit.point.y, hit.point.z], normal: [n.x, n.y, n.z] }
  }

  /**
   * Paint on the model (slice C3). One-finger painting on the phone is the left mouse button here, so while painting the left button
   * no longer turns the model: the RIGHT button does (and the switch on the screen gives the left one back). A touch screen: one finger paints, two turn.
   */
  setBrushMode(painting: boolean) {
    const b = this.controls.mouseButtons as { LEFT: number; MIDDLE: number; RIGHT: number }
    b.LEFT = painting ? -1 : THREE.MOUSE.ROTATE
    b.RIGHT = painting ? THREE.MOUSE.ROTATE : THREE.MOUSE.PAN
    // The phone's gestures: one finger paints, two turn and pinch. With painting off, the ordinary one-finger turn.
    this.controls.touches.ONE = painting ? (-1 as THREE.TOUCH) : THREE.TOUCH.ROTATE
    this.controls.touches.TWO = painting ? THREE.TOUCH.DOLLY_ROTATE : THREE.TOUCH.DOLLY_PAN
  }

  /**
   * The paint, drawn as a skin over the model: every dab `[x, y, z, radius, 0xRRGGBB, on]` (scene space; Rust chose them all) colours
   * the surface within `radius` of its centre, later dabs over earlier ones, and one with `on` = 0 takes paint off. So the colour
   * follows the brush over the surface and not the mesh's triangles. An empty list takes it away.
   */
  setPaint(dabs: [number, number, number, number, number, number][]) {
    this.paintDabs = dabs
    this.applyPaint()
  }

  private applyPaint() {
    for (const o of this.paintSkins) {
      o.parent?.remove(o)
      ;(o.material as THREE.Material).dispose()
    }
    this.paintSkins = []
    this.paintTex?.dispose()
    this.paintTex = null
    const n = Math.min(this.paintDabs.length, PAINT_MAX)
    if (n === 0) {
      this.request()
      return
    }
    const data = new Float32Array(PAINT_MAX * 8)
    for (let i = 0; i < n; i++) {
      const [x, y, z, r, rgb, on] = this.paintDabs[i]
      data.set([x, y, z, r], i * 4)
      data.set([((rgb >> 16) & 255) / 255, ((rgb >> 8) & 255) / 255, (rgb & 255) / 255, on ? 1 : 0], PAINT_MAX * 4 + i * 4)
    }
    const tex = new THREE.DataTexture(data, PAINT_MAX, 2, THREE.RGBAFormat, THREE.FloatType)
    tex.minFilter = THREE.NearestFilter
    tex.magFilter = THREE.NearestFilter
    tex.needsUpdate = true
    this.paintTex = tex
    this.content.traverse((o) => {
      const m = o as THREE.Mesh
      if (!m.isMesh || m.userData.paintSkin) return
      const skin = new THREE.Mesh(
        m.geometry,
        new THREE.ShaderMaterial({
          uniforms: { uDabs: { value: tex }, uCount: { value: n } },
          vertexShader: 'varying vec3 vW; void main() { vec4 w = modelMatrix * vec4(position, 1.0); vW = w.xyz; gl_Position = projectionMatrix * viewMatrix * w; }',
          fragmentShader: `precision highp float; precision highp sampler2D; varying vec3 vW; uniform sampler2D uDabs; uniform int uCount;
            void main() {
              vec4 col = vec4(0.0);
              for (int i = 0; i < ${PAINT_MAX}; i++) {
                if (i >= uCount) break;
                vec4 a = texelFetch(uDabs, ivec2(i, 0), 0);
                vec3 d = vW - a.xyz;
                if (dot(d, d) <= a.w * a.w) col = texelFetch(uDabs, ivec2(i, 1), 0);
              }
              if (col.a < 0.5) discard;
              gl_FragColor = vec4(col.rgb, 0.9);
            }`,
          transparent: true,
          depthWrite: false,
          polygonOffset: true,
          polygonOffsetFactor: -2,
          polygonOffsetUnits: -2,
        }),
      )
      skin.userData.paintSkin = true
      skin.raycast = () => {} // a click lands on the model under the paint, not on the paint
      skin.renderOrder = 10
      m.add(skin)
      this.paintSkins.push(skin)
    })
    this.request()
  }

  /** Small balls where the customer clicked, in scene space, drawn over the model. An empty list takes them away. */
  setMarks(points: [number, number, number][]) {
    clear(this.marks)
    const radius = Math.max(1, this.radius / 30)
    for (const p of points) {
      const mat = new THREE.MeshBasicMaterial({ color: 0xff7a00, depthTest: false })
      const ball = new THREE.Mesh(new THREE.SphereGeometry(radius, 16, 12), mat)
      ball.position.set(...p)
      ball.renderOrder = 200
      this.marks.add(ball)
    }
    this.request()
  }

  /** Look from another side (the shape view's Views menu): moves the camera and its limits and leaves "home", and so Reset, alone. */
  setView(c: ViewerCamera) {
    this.camera.position.set(...c.position)
    this.controls.target.set(...c.target)
    this.controls.minPolarAngle = c.minPolar
    this.controls.maxPolarAngle = c.maxPolar
    this.controls.update()
    this.request()
  }

  /**
   * The shape view's wireframe: the model drawn as lines in `hex` (Rust chose it), or filled again with null. It sticks, so the next
   * preview is drawn the same way (the phone's `applyWireframe`).
   */
  setWireframe(hex: string | null) {
    this.wire = hex
    this.applyWire()
    this.request()
  }

  private applyWire() {
    this.content.traverse((o) => {
      const m = o as THREE.Mesh
      if (!m.isMesh || m.userData.paintSkin) return
      const mat = m.material as THREE.MeshStandardMaterial
      mat.userData.fill ??= mat.color.getHex()
      mat.wireframe = this.wire !== null
      mat.color.set(this.wire ?? (mat.userData.fill as number))
    })
  }

  /** The shape view's size box: wire edges as pairs of scene-space points (Rust measured them), or none with null. */
  setSizeBox(box: { points: [number, number, number][]; hex: string } | null) {
    clear(this.sizeBox)
    if (box && box.points.length >= 2) {
      const g = new THREE.BufferGeometry().setFromPoints(box.points.map((p) => new THREE.Vector3(...p)))
      const line = new THREE.LineSegments(g, new THREE.LineBasicMaterial({ color: new THREE.Color(box.hex), depthTest: false }))
      line.renderOrder = 6
      this.sizeBox.add(line)
    }
    this.request()
  }

  /** Back to where the viewer opened. */
  resetView() {
    if (!this.home) return
    // Damping keeps a little of the last drag or wheel to spend on the next frames. Left in, Reset would land on the home view and
    // then drift off it by a few pixels as that is spent (it did, on a slow-drawing Mac: 2% of the picture). With damping off,
    // `update()` spends all of it at once and zeroes it, so the home camera is set on a view with nothing left to move it.
    this.controls.enableDamping = false
    this.controls.update()
    this.controls.enableDamping = true
    this.setCamera(this.home)
  }

  /** The plate at true scale, or, with no known plate, a soft shadow-catching floor so the model does not float. */
  setPlate(p: ViewerPlate | null, sceneRadius: number) {
    clear(this.plateGroup)
    if (!p) {
      const floor = new THREE.Mesh(new THREE.CircleGeometry(sceneRadius * 3, 64), new THREE.ShadowMaterial({ opacity: 0.28 }))
      floor.rotation.x = -Math.PI / 2
      floor.receiveShadow = true
      this.plateGroup.add(floor)
      this.request()
      return
    }
    const side = new THREE.MeshStandardMaterial({ color: 0x17181b, roughness: 0.6, metalness: 0.2 })
    const top = new THREE.MeshStandardMaterial({ map: plateTexture(p.width, p.depth), roughness: 0.72, metalness: 0.15 })
    // BoxGeometry faces: +x, -x, +y (top), -y, +z, -z.
    const slab = new THREE.Mesh(new THREE.BoxGeometry(p.width, PLATE_THICKNESS, p.depth), [side, side, top, side, side, side])
    slab.position.y = -PLATE_THICKNESS / 2
    slab.receiveShadow = true
    this.plateGroup.add(slab)
    // The front tab: says which way is the front of the printer. Orientation only.
    const tab = new THREE.Mesh(new THREE.BoxGeometry(Math.min(p.width * 0.18, 60), PLATE_THICKNESS * 0.6, 9), side)
    tab.position.set(0, -PLATE_THICKNESS * 0.7, p.depth / 2 + 4)
    this.plateGroup.add(tab)
    if (p.tooBig) {
      // A model that does not fit: a red rim you cannot miss, drawn over the model so the part cannot hide it.
      const red = new THREE.MeshBasicMaterial({ color: 0xe53935, depthTest: false })
      const t = 2.5
      for (const [sx, sz, x, z] of [
        [p.width, t, 0, p.depth / 2],
        [p.width, t, 0, -p.depth / 2],
        [t, p.depth, p.width / 2, 0],
        [t, p.depth, -p.width / 2, 0],
      ]) {
        const m = new THREE.Mesh(new THREE.BoxGeometry(sx, 1.2, sz), red)
        m.position.set(x, 0.6, z)
        m.renderOrder = 100
        this.plateGroup.add(m)
      }
    }
    this.request()
  }

  /** A model: each part in its own colour, stood upright and placed where Rust said. */
  setModel(parts: ViewerPart[], holder: [number, number, number], turn: number) {
    clear(this.content)
    this.paintSkins = []
    const turnNode = new THREE.Group()
    turnNode.rotation.y = turn
    const h = new THREE.Group()
    h.rotation.x = -Math.PI / 2
    h.position.set(...holder)
    for (const p of parts) {
      let g = new THREE.BufferGeometry()
      g.setAttribute('position', new THREE.BufferAttribute(f32(p.vertices), 3))
      g.setIndex(new THREE.BufferAttribute(new Uint32Array(bytes(p.indices)), 1))
      // Creased normals: smooth across gentle curves, sharp at real edges, so a printed cube looks like a cube and a
      // figurine does not look faceted.
      g = toCreasedNormals(g, Math.PI / 6)
      const m = new THREE.Mesh(g, new THREE.MeshStandardMaterial({ color: new THREE.Color(p.hex), roughness: 0.5, metalness: 0.02 }))
      m.castShadow = true
      m.receiveShadow = true
      h.add(m)
    }
    turnNode.add(h)
    this.content.add(turnNode)
    if (this.wire !== null) this.applyWire()
    this.request()
  }

  /** A print with several objects: the model once per copy, each where it prints (a cancelled copy in grey). */
  setCopies(parts: ViewerPart[], extent: ViewerExtent | null, instances: PlateInstance[], bed: Bed | null) {
    clear(this.content)
    this.content.add(buildCopies(parts, extent, instances, bed))
    this.request()
  }

  /** The layer preview's beads. Replaces whatever content was there. */
  setLayers(layers: LayerMeshes) {
    clear(this.content)
    this.content.add(layers.group)
    this.request()
  }

  dispose() {
    this.disposed = true
    if (this.frame) cancelAnimationFrame(this.frame)
    this.observer.disconnect()
    this.controls.dispose()
    clear(this.plateGroup)
    clear(this.content)
    clear(this.marks)
    clear(this.sizeBox)
    this.scene.environment?.dispose()
    this.renderer.dispose()
    this.renderer.domElement.remove()
  }
}

function clear(g: THREE.Object3D) {
  for (const c of [...g.children]) {
    g.remove(c)
    c.traverse((o) => {
      const m = o as THREE.Mesh
      m.geometry?.dispose()
      const mats = Array.isArray(m.material) ? m.material : m.material ? [m.material] : []
      for (const mat of mats) {
        ;(mat as THREE.MeshStandardMaterial).map?.dispose()
        mat.dispose()
      }
    })
  }
}

/** The plane's offset for "no cut": every y is above it. */
const NO_LOW_CUT = 1e9

/**
 * The sliced print as extruded beads, one instanced box per segment, one mesh per legend row so a row can be shown
 * alone. Segments arrive in layer order, so "up to layer N" is a prefix of every mesh: the slider sets `count`.
 */
export class LayerMeshes {
  group = new THREE.Group()
  private windows: { f: Float32Array; starts: [number, number][] }[] = []
  private meshes = new Map<number, { mesh: THREE.InstancedMesh; upTo: Int32Array }>()
  private box = new THREE.BoxGeometry(1, 1, 1)
  private shown = 0
  private only: number | null = null
  /** Keeps everything at or above the lower handle's Z. Shared by every material, so moving the handle moves one number. */
  private lowPlane = new THREE.Plane(new THREE.Vector3(0, 1, 0), NO_LOW_CUT)

  /** `stride` is floats per segment: 9, plus one band key for each number scheme the hub offers (Rust says). */
  constructor(private layerCount: number, private stride: number = SEGMENT_FLOATS) {}

  add(segments: string, starts: [number, number][]) {
    if (!segments) return
    this.windows.push({ f: f32(segments), starts })
  }

  /** Rebuild every mesh for a colour scheme. `field` is the float of each segment that holds the scheme's key: Rust says which
   *  (`ViewerScheme.field`: 7 line type, 8 filament, 9 and on the number schemes). */
  build(field: number, colours: Map<number, string>) {
    for (const { mesh } of this.meshes.values()) {
      this.group.remove(mesh)
      ;(mesh.material as THREE.Material).dispose()
      mesh.dispose()
    }
    this.meshes.clear()
    const n = this.layerCount
    // Pass 1: how many segments each row has on each layer.
    const perLayer = new Map<number, Int32Array>()
    for (const w of this.windows) {
      const total = w.f.length / this.stride
      for (let s = 0; s < w.starts.length; s++) {
        const layer = w.starts[s][0]
        const end = s + 1 < w.starts.length ? w.starts[s + 1][1] : total
        for (let i = w.starts[s][1]; i < end; i++) {
          const key = w.f[i * this.stride + field]
          let a = perLayer.get(key)
          if (!a) perLayer.set(key, (a = new Int32Array(n + 1)))
          a[layer] += 1
        }
      }
    }
    for (const [key, a] of perLayer) {
      for (let l = 1; l <= n; l++) a[l] += a[l - 1]
      const mat = new THREE.MeshStandardMaterial({ color: new THREE.Color(colours.get(key) ?? '#7A8794'), roughness: 0.62, metalness: 0.0, clippingPlanes: [this.lowPlane] })
      const mesh = new THREE.InstancedMesh(this.box, mat, Math.max(1, a[n]))
      mesh.frustumCulled = false
      this.meshes.set(key, { mesh, upTo: a })
    }
    // Pass 2: place every bead.
    const at = new Map<number, number>()
    const m = new THREE.Matrix4()
    const q = new THREE.Quaternion()
    const up = new THREE.Vector3(0, 1, 0)
    const pos = new THREE.Vector3()
    const scl = new THREE.Vector3()
    for (const w of this.windows) {
      const f = w.f
      for (let i = 0; i < f.length; i += this.stride) {
        const key = f[i + field]
        const entry = this.meshes.get(key)!
        const x0 = f[i], z0 = f[i + 1], x1 = f[i + 2], z1 = f[i + 3], y = f[i + 4], width = f[i + 5], thick = f[i + 6]
        const dx = x1 - x0, dz = z1 - z0
        const len = Math.hypot(dx, dz)
        const h = Math.max(thick, 0.04)
        q.setFromAxisAngle(up, Math.atan2(-dz, dx))
        // Each end pushed out by most of half a width so a corner between two beads has no notch.
        pos.set((x0 + x1) / 2, y - h / 2, (z0 + z1) / 2)
        scl.set(len + width * 0.9, h, width)
        m.compose(pos, q, scl)
        const k = at.get(key) ?? 0
        entry.mesh.setMatrixAt(k, m)
        at.set(key, k + 1)
      }
    }
    for (const { mesh } of this.meshes.values()) {
      mesh.instanceMatrix.needsUpdate = true
      mesh.computeBoundingSphere()
      this.group.add(mesh)
    }
    this.apply()
  }

  /** Show layers 1 to `layer`. */
  showUpTo(layer: number) {
    this.shown = layer
    this.apply()
  }

  /** Cut away everything below this Z (the rail's lower handle), or nothing (null). */
  setLowCut(z: number | null) {
    this.lowPlane.constant = z === null ? NO_LOW_CUT : -z
  }

  /** The legend keys that have something drawn: a number scheme lists only the steps that do. */
  keys(): number[] {
    return [...this.meshes.keys()]
  }

  /** Show one legend row alone, or every row (null). */
  isolate(key: number | null) {
    this.only = key
    this.apply()
  }

  private apply() {
    for (const [key, { mesh, upTo }] of this.meshes) {
      mesh.count = upTo[Math.min(Math.max(this.shown, 0), this.layerCount)]
      mesh.visible = this.only === null || this.only === key
    }
  }

  dispose() {
    for (const { mesh } of this.meshes.values()) {
      ;(mesh.material as THREE.Material).dispose()
      mesh.dispose()
    }
    this.box.dispose()
  }
}
