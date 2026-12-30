// THE SHAPE PICKER'S PICTURES. The hub sends each shape as a light mesh (Rust welds it into the viewer's own buffers and frames it);
// this file draws it with the SAME WebGL stage as every other 3D view (`scene3d.ts`) and keeps only the picture.
//
// One stage draws every tile in turn. A browser allows about sixteen WebGL contexts at a time, and the library has eighty-nine
// shapes, so a stage per tile would lose the first ones as the last arrived. The stage lives off screen and is made on first use.
// With no WebGL the draw answers null and the tile keeps its placeholder: a missing picture is never an error.

import type { ShapePicture } from './api'
import type { Stage3D } from './scene3d'

const urls = new Map<string, string>()
let cachedVersion: string | null = null

/** What the window already holds, so opening the picker again does not draw eighty-nine shapes again. */
export const pictureCache = {
  version: (): string | null => cachedVersion,
  ids: (): string[] => [...urls.keys()],
  get: (id: string): string | undefined => urls.get(id),
  set: (id: string, address: string) => void urls.set(id, address),
  /** A new library throws the old pictures away: a shape that was redrawn must get a new one. */
  forVersion: (version: string) => {
    if (cachedVersion !== version) {
      urls.clear()
      cachedVersion = version
    }
  },
  clear: () => {
    urls.clear()
    cachedVersion = null
  },
}

const SIZE = 192
let stage: Promise<Stage3D | null> | null = null
let turn: Promise<unknown> = Promise.resolve()

function offscreenStage(): Promise<Stage3D | null> {
  stage ??= import('./scene3d')
    .then((engine) => {
      const host = document.createElement('div')
      host.setAttribute('aria-hidden', 'true')
      host.style.cssText = `position:fixed;left:-10000px;top:0;width:${SIZE}px;height:${SIZE}px;pointer-events:none;`
      document.body.appendChild(host)
      try {
        return new engine.Stage3D(host)
      } catch {
        host.remove()
        return null
      }
    })
    .catch(() => null)
  return stage
}

/** One shape drawn to a PNG address, or null when this computer cannot draw 3D. One at a time. */
export function drawPicture(p: ShapePicture): Promise<string | null> {
  const run = async (): Promise<string | null> => {
    const s = await offscreenStage()
    if (!s) return null
    s.setPlate(null, p.frame.camera.sceneRadius)
    s.setCamera(p.frame.camera)
    s.setModel([p.part], p.frame.placement.holder, p.frame.placement.turn)
    return s.snapshot()
  }
  const mine = turn.then(run, run)
  turn = mine.catch(() => null)
  return mine.catch(() => null)
}
