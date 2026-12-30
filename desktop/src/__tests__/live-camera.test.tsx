// THE LIVE CAMERA (review gap 10). Pins: the picture is the hub's live stream (camera_live_open, frames pushed down a
// channel), not a still asked for every two seconds; a drop keeps the last picture greyed with its time and never calls it
// live; a refusal shows the hub's words; it stops when off screen or hidden; and the full-size picture zooms and pans.
// MUTATIONS are listed at the bottom.
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const calls: { cmd: string; args: any }[] = []
const channels: { cameraId: string; push: (e: unknown) => void }[] = []
vi.mock('@tauri-apps/api/core', () => ({
  Channel: class {
    onmessage: (e: unknown) => void
    constructor(f: (e: unknown) => void) {
      this.onmessage = f
    }
  },
  invoke: async (cmd: string, args?: any) => {
    calls.push({ cmd, args })
    if (cmd === 'camera_live_open') {
      channels.push({ cameraId: args.cameraId, push: (e) => args.onEvent.onmessage(e) })
      return 40 + channels.length
    }
    if (cmd === 'camera_live_close') return true
    if (cmd === 'camera_playback') return playback
    if (cmd === 'picture') return { dataUrl: null, source: null, reason: 'none' }
    return null
  },
}))

import { CameraScreen } from '../Cameras'
import { CameraBox } from '../home/Pieces'
import { clampZoom, forgetLastFrames, panBy, zoomAt, ZOOM_NONE } from '../liveCamera'
import type { CameraPlayback, CameraTile } from '../api'

const tile: CameraTile = { printerId: 'sv08', printerName: 'SV08 Max', cameraId: 'sv08-cam', name: 'Camera', note: null, offline: false, stateWord: 'Printing', extra: false, choices: [] }
const playback = {
  phase: 'empty', title: '', sentence: null, canRetry: false, recordings: [], selectedJob: null, running: false, frames: [], selectedIndex: 0, flags: [],
  firstProblem: null, layerRange: null, layerAxis: [], window: null, hasEarlier: false, hasLater: false, spanText: '', note: null, noFrameText: 'no frame', noLiveText: 'no live',
} as unknown as CameraPlayback
const at = new Date(2026, 10, 15, 21, 42, 7).getTime()
const frame = (n: number, badge = 'Live') => ({ kind: 'frame', src: `data:image/jpeg;base64,F${n}`, at: at + n * 1000, badge })
const opened = () => calls.filter((c) => c.cmd === 'camera_live_open')
const closed = () => calls.filter((c) => c.cmd === 'camera_live_close').map((c) => c.args.id)
const push = (e: unknown) => act(() => channels[channels.length - 1].push(e))

beforeEach(() => {
  calls.length = 0
  channels.length = 0
  forgetLastFrames()
  Object.defineProperty(document, 'visibilityState', { value: 'visible', configurable: true })
})
afterEach(cleanup)

describe('the printer page camera box is the live stream', () => {
  it('opens the live stream for its camera and shows each frame as it arrives, with "Live" and the time', async () => {
    render(<CameraBox tile={tile} h={290} stale={false} heardMs={null} />)
    await waitFor(() => expect(opened().map((c) => c.args.cameraId)).toEqual(['sv08-cam']))
    await push(frame(1))
    expect((screen.getByAltText('Camera') as HTMLImageElement).src).toContain('F1')
    expect(screen.getByTestId('camera-tag').textContent).toBe('Live · 21:42:08')
    await push(frame(2))
    expect((screen.getByAltText('Camera') as HTMLImageElement).src).toContain('F2')
    // It never polls for stills.
    expect(calls.some((c) => c.cmd === 'printer_snapshot')).toBe(false)
  })

  it('a drop keeps the last picture, greyed, with its time, and never says Live', async () => {
    render(<CameraBox tile={tile} h={290} stale={false} heardMs={null} />)
    await waitFor(() => expect(opened().length).toBe(1))
    await push(frame(3))
    await push({ kind: 'connecting' })
    const img = screen.getByAltText('Camera') as HTMLImageElement
    expect(img.src).toContain('F3')
    expect(img.className).toContain('live-greyed')
    expect(screen.getByTestId('camera-tag').textContent).toBe('Connecting · last picture 21:42')
    expect(screen.getByTestId('camera-tag').className).toContain('grey')
  })

  it('the relay road says how often pictures come, not "Live"', async () => {
    render(<CameraBox tile={tile} h={290} stale={false} heardMs={null} />)
    await waitFor(() => expect(opened().length).toBe(1))
    await push(frame(1, 'About 2 a second'))
    expect(screen.getByTestId('camera-tag').textContent).toBe('About 2 a second · 21:42:08')
  })

  it('a refusal shows the hub\'s own reason and fix instead of a picture', async () => {
    render(<CameraBox tile={tile} h={290} stale={false} heardMs={null} />)
    await waitFor(() => expect(opened().length).toBe(1))
    await push({ kind: 'unavailable', reason: 'The camera is switched off.', fix: 'Turn it on in the printer’s settings.' })
    expect(screen.getByTestId('rd-camera').textContent).toContain('The camera is switched off. Turn it on in the printer’s settings.')
    expect(screen.queryByAltText('Camera')).toBeNull()
  })

  it('stale news does not open the stream: the last frame stays, greyed, with its time', async () => {
    render(<CameraBox tile={tile} h={290} stale heardMs={at} />)
    await new Promise((r) => setTimeout(r, 20))
    expect(opened().length).toBe(0)
  })

  it('hiding the window closes the stream; showing it again reopens it', async () => {
    render(<CameraBox tile={tile} h={290} stale={false} heardMs={null} />)
    await waitFor(() => expect(opened().length).toBe(1))
    await push(frame(1))
    Object.defineProperty(document, 'visibilityState', { value: 'hidden', configurable: true })
    await act(async () => void document.dispatchEvent(new Event('visibilitychange')))
    await waitFor(() => expect(closed()).toEqual([41]))
    expect(screen.getByTestId('camera-tag').textContent).toBe('Paused · 21:42')
    Object.defineProperty(document, 'visibilityState', { value: 'visible', configurable: true })
    await act(async () => void document.dispatchEvent(new Event('visibilitychange')))
    await waitFor(() => expect(opened().length).toBe(2))
  })
})

describe('the full-size camera zooms and pans', () => {
  const box = () => screen.getByTestId('live-camera')
  const sized = () => {
    box().getBoundingClientRect = () => ({ left: 0, top: 0, width: 800, height: 450, right: 800, bottom: 450, x: 0, y: 0, toJSON: () => ({}) })
  }

  it('shows the stream, and the wheel zooms in where the pointer is; double-click fits again', async () => {
    render(<CameraScreen tile={tile} onClose={() => {}} />)
    await waitFor(() => expect(opened().length).toBe(1))
    await push(frame(1))
    expect((screen.getByAltText('Live picture') as HTMLImageElement).src).toContain('F1')
    sized()
    fireEvent.wheel(box(), { deltaY: -300, clientX: 600, clientY: 225 })
    const z = Number(box().getAttribute('data-zoom'))
    expect(z).toBeGreaterThan(1.5)
    expect((screen.getByAltText('Live picture') as HTMLImageElement).style.transform).toMatch(/translate\(-?\d/)
    fireEvent.doubleClick(box())
    expect(box().getAttribute('data-zoom')).toBe('1.00')
  })

  it('the + and Fit buttons zoom and fit, and a drag moves round the zoomed picture', async () => {
    render(<CameraScreen tile={tile} onClose={() => {}} />)
    await waitFor(() => expect(opened().length).toBe(1))
    await push(frame(1))
    sized()
    fireEvent.click(screen.getByLabelText('Zoom in'))
    fireEvent.click(screen.getByLabelText('Zoom in'))
    expect(screen.getByTestId('zoom-text').textContent).toBe('2.3×')
    const img = screen.getByAltText('Live picture') as HTMLImageElement
    const before = img.style.transform
    fireEvent.pointerDown(box(), { clientX: 400, clientY: 200, pointerId: 1 })
    fireEvent.pointerMove(box(), { clientX: 300, clientY: 150, pointerId: 1 })
    fireEvent.pointerUp(box(), { pointerId: 1 })
    expect(img.style.transform).not.toBe(before)
    fireEvent.click(screen.getByText('Fit'))
    expect(screen.getByTestId('zoom-text').textContent).toBe('1×')
  })

  it('zoomed in, a press on a zoom button is the button’s, never the start of a drag that takes its click', async () => {
    render(<CameraScreen tile={tile} onClose={() => {}} />)
    await waitFor(() => expect(opened().length).toBe(1))
    await push(frame(1))
    sized()
    fireEvent.click(screen.getByLabelText('Zoom in'))
    const captured: number[] = []
    box().setPointerCapture = (id: number) => void captured.push(id)
    const plus = screen.getByLabelText('Zoom in')
    fireEvent.pointerDown(plus, { clientX: 700, clientY: 400, pointerId: 7 })
    expect(captured).toEqual([])
    fireEvent.pointerDown(box(), { clientX: 400, clientY: 200, pointerId: 8 })
    expect(captured).toEqual([8])
  })

  it('closing the camera stops the stream', async () => {
    const { unmount } = render(<CameraScreen tile={tile} onClose={() => {}} />)
    await waitFor(() => expect(opened().length).toBe(1))
    unmount()
    await waitFor(() => expect(closed()).toEqual([41]))
  })
})

describe('zoom arithmetic', () => {
  it('never shows an empty edge and never goes below fit or past the most', () => {
    expect(clampZoom({ scale: 0.5, x: 30, y: 30 }, 800, 400)).toEqual(ZOOM_NONE)
    expect(clampZoom({ scale: 2, x: 1000, y: -1000 }, 800, 400)).toEqual({ scale: 2, x: 400, y: -200 })
    expect(zoomAt(ZOOM_NONE, 100, 0, 0, 800, 400).scale).toBe(6)
  })
  it('keeps the point under the pointer where it is', () => {
    const z = zoomAt(ZOOM_NONE, 2, 200, 100, 800, 400)
    // The picture point at +200,+100 from the centre is still under the pointer: 2 * 200 + x = 200.
    expect(2 * 200 + z.x).toBe(200)
    expect(2 * 100 + z.y).toBe(100)
    expect(panBy(z, -1000, 0, 800, 400).x).toBe(-400)
  })
})

// MUTATIONS (each run red, then restored):
//  * CameraBox back on `useStill` (a still every few seconds): "opens the live stream" fails.
//  * liveCamera `connecting` clearing `src`: "a drop keeps the last picture" fails.
//  * `enabled` ignoring usePageVisible: "hiding the window closes the stream" fails.
//  * Live without the wheel listener / zoomAt returning `z`: both zoom tests fail.
//  * the cleanup not calling liveApi.close: "closing the camera stops the stream" fails.
