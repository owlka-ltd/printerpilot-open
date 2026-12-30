// A browser harness for LOOKING at the real Mac layer preview's 3D picture, never for testing it.
// The segments are what the real Rust (`cargo test dump_the_layers_for_the_render_check -- --ignored`) made from the hub's own
// windows; the page feeds them to the real `LayerMeshes` and `Stage3D` exactly as Viewer.tsx does, in the order Rust says.
// NOTHING HERE TALKS TO A HUB OR A PRINTER. ?zoom=x,y,d points the camera at a bed spot (mm) from d mm up (looking down).
import { Stage3D, LayerMeshes } from '../../src/scene3d'

const q = new URLSearchParams(location.search)
const data: any = await (await fetch('./layers.json')).json()
const view = data.view
const stage = new Stage3D(document.getElementById('host')!)
const m = new LayerMeshes(view.layerCount, view.stride)
stage.setPlate(view.plate, view.camera.sceneRadius)
stage.setLayers(m)
const cam = { ...view.camera }
const zoom = q.get('zoom')?.split(',').map(Number)
if (zoom && zoom.length === 3) {
  // Scene x is bed x less the bed's middle (cx, cy); scene z is minus (bed y less its middle). Straight down from d mm.
  const target: [number, number, number] = [zoom[0] - Number(q.get('cx') ?? 135.5), cam.target[1], -(zoom[1] - Number(q.get('cy') ?? 136))]
  cam.target = target
  cam.position = [target[0], target[1] + zoom[2], target[2] + 0.001]
  cam.minDistance = 5
  cam.minPolar = 0
}
stage.setCamera(cam)
const colours = new Map<number, string>([...view.lineType, view.travel, view.wipe].map((r: any) => [r.key, r.hex]))
for (const w of data.windows) {
  m.add(w.segments, w.layerStarts)
  m.build(7, colours)
}
m.showUpTo(view.layerCount)
stage.request()
document.title = `drawn ${data.windows.length} windows`
