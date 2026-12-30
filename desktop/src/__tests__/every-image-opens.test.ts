// Every picture opens when clicked, and a camera frame is never a row picture. The pure rules are tested directly; the source
// scan makes a NEW bare <img> fail, so "a new image cannot be added without it".
import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import {
  MIN_ZOOM,
  MAX_ZOOM,
  NO_RENDER_SENTENCE,
  clampZoom,
  panAtZoom,
  rowPicture,
  whatOpens,
  zoomAfterDoubleClick,
  zoomAfterPinch,
  zoomAfterWheel,
} from '../openFullSize'

describe('a camera frame is never a row picture', () => {
  // MUTATION: make rowPicture return `out` unchanged -> red.
  it('drops a source-camera answer to the placeholder, keeping the hub sentence', () => {
    const o = rowPicture({ dataUrl: 'data:image/jpeg;base64,AAAA', source: 'camera', reason: 'Last frame.' })
    expect(o.dataUrl).toBeNull()
    expect(o.source).toBeNull()
    expect(o.reason).toBe('Last frame.')
    expect(rowPicture({ dataUrl: 'x', source: 'camera', reason: null }).reason).toBe(NO_RENDER_SENTENCE)
  })
  it('leaves a model render alone', () => {
    const r = { dataUrl: 'data:image/png;base64,BBBB', source: 'drawn', reason: null }
    expect(rowPicture(r)).toBe(r)
  })
})

describe('what a click opens', () => {
  // MUTATION: swap the two return branches in whatOpens -> red.
  it('3D viewer where the screen has one, lightbox otherwise, nothing without a picture', () => {
    expect(whatOpens({ hasPicture: true, viewerAvailable: true })).toBe('viewer')
    expect(whatOpens({ hasPicture: true, viewerAvailable: false })).toBe('lightbox')
    expect(whatOpens({ hasPicture: false, viewerAvailable: true })).toBe('none')
  })
})

describe('lightbox zoom', () => {
  it('clamps, toggles on double-click, pinches, and pans only when zoomed', () => {
    expect(clampZoom(100)).toBe(MAX_ZOOM)
    expect(clampZoom(0.1)).toBe(MIN_ZOOM)
    expect(zoomAfterWheel(1, -200)).toBeGreaterThan(1)
    expect(zoomAfterWheel(1, 200)).toBe(MIN_ZOOM)
    expect(zoomAfterDoubleClick(1)).toBeGreaterThan(1)
    expect(zoomAfterDoubleClick(2.5)).toBe(1)
    expect(zoomAfterPinch(1, 100, 200)).toBe(2)
    expect(panAtZoom(1, { x: 5, y: 5 })).toEqual({ x: 0, y: 0 })
    expect(panAtZoom(2, { x: 5, y: 5 })).toEqual({ x: 5, y: 5 })
  })
})

// Bare <img> tags allowed, with the reason. Anything else must go through OpensFullSize (or Picture, which does).
const ALLOWED: Record<string, { count: number; why: string }> = {
  'OpensFullSize.tsx': { count: 2, why: 'the wrapper own image and the lightbox image' },
  'ChatFiles.tsx': { count: 1, why: 'a picture the assistant showed in Chat: inside a button that opens it in Preview (as the iPhone opens it in QuickLook)' },
  'Picture.tsx': { count: 1, why: 'opensItself: inside Hero render button, which opens the model in Make' },
  'Hero.tsx': { count: 1, why: 'camera still inside the hero-camera button, which opens the camera view' },
  'Sites.tsx': { count: 1, why: 'tiny decorative designer avatar, alt empty' },
  'Shapes.tsx': { count: 1, why: 'a shape tile: the picture sits inside the tile button, which opens that shape on its settings screen with the model live in 3D (start-from-a-shape, 2026-10-24)' },
  'MakeFind.tsx': { count: 1, why: 'a site result tile: the picture sits inside the tile button, which opens that model on its own page' },
  'ModelPage.tsx': { count: 1, why: 'the printer photo on the Printer card: decorative, alt empty, beside the printer name' },
  'JobsBoard.tsx': { count: 1, why: 'the printer photo on a printer group heading: decorative, alt empty, beside the name' },
  'PrintSheet.tsx': { count: 1, why: 'the live camera still for the plate check: it is the thing he is asked to look at, beside the tick' },
  'Cameras.tsx': { count: 99, why: 'the camera feature views: live, timelapse, playback ARE the camera' },
}

describe('every <img> goes through the shared wrapper', () => {
  const dir = join(__dirname, '..')
  const files = readdirSync(dir).filter((f) => f.endsWith('.tsx'))
  it('finds the source files', () => expect(files.length).toBeGreaterThan(10))
  // MUTATION: add a bare <img src="x" /> to Files.tsx -> red.
  it('has no bare <img> outside the explicit exceptions', () => {
    const bad: string[] = []
    for (const f of files) {
      const n = (readFileSync(join(dir, f), 'utf8').match(/<img[\s>]/g) ?? []).length
      const allowed = ALLOWED[f]?.count ?? 0
      if (n > allowed) bad.push(`${f}: ${n} <img>, allowed ${allowed}`)
    }
    expect(bad).toEqual([])
  })
  it('does not draw a camera badge on tiles', () => {
    expect(readFileSync(join(dir, 'Picture.tsx'), 'utf8')).not.toContain('camera-mark')
  })
})
