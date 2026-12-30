// The camera switcher (the hub's "Additional cameras"). Rust decides whether there is one (`choices`, more than one camera);
// this pins that the screen draws it only then, that choosing a camera changes WHICH camera is asked for and nothing else,
// and that an extra camera is live only (it is never recorded, so no timeline). MUTATIONS are listed at the bottom.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const calls: { cmd: string; args: any }[] = []
vi.mock('@tauri-apps/api/core', () => ({
  // The live camera's channel: Rust would push frames down it; here the fake invoke does, once, at once.
  Channel: class {
    onmessage: (e: unknown) => void
    constructor(f: (e: unknown) => void) {
      this.onmessage = f
    }
  },
  invoke: async (cmd: string, args?: any) => {
    calls.push({ cmd, args })
    if (cmd === 'camera_live_open') {
      setTimeout(() => args.onEvent.onmessage({ kind: 'frame', src: `data:image/jpeg;base64,${args.cameraId}`, at: Date.now(), badge: 'Live' }), 0)
      return calls.length
    }
    if (cmd === 'camera_live_close') return true
    if (cmd === 'camera_playback') return playback
    if (cmd === 'picture') return { dataUrl: null, source: null, reason: 'none' }
    throw new Error(`unexpected command ${cmd}`)
  },
}))

import { CameraScreen } from '../Cameras'
import type { CameraChoice, CameraPlayback, CameraTile } from '../api'

const own: CameraChoice = { cameraId: 'sv08-cam', name: 'Chamber', note: null, extra: false }
const front: CameraChoice = { cameraId: 'sv08-xcam-front', name: 'Front', note: null, extra: true }
const tile = (choices: CameraChoice[]): CameraTile => ({
  printerId: 'sv08', printerName: 'SV08 Max', cameraId: 'sv08-cam', name: 'Chamber', note: null, offline: false, stateWord: 'Printing',
  extra: false, choices,
})
const playback = {
  phase: 'empty', title: 'Not recording yet', sentence: 'SV08 Max is not being recorded.', canRetry: false, recordings: [], selectedJob: null,
  running: false, frames: [], selectedIndex: 0, flags: [], firstProblem: -1, layerRange: null, layerAxis: [], window: null, hasEarlier: false,
  hasLater: false, spanText: '', note: null, noFrameText: 'no frame', noLiveText: 'no live',
} as unknown as CameraPlayback

const snapshotsAsked = () => calls.filter((c) => c.cmd === 'camera_live_open').map((c) => c.args.cameraId)

beforeEach(() => {
  calls.length = 0
})
afterEach(cleanup)

describe('the camera switcher', () => {
  it('draws no switcher for one camera, and asks for that camera as before', async () => {
    render(<CameraScreen tile={tile([])} onClose={() => {}} />)
    await waitFor(() => expect(snapshotsAsked()).toContain('sv08-cam'))
    expect(screen.queryByTestId('camera-switcher')).toBeNull()
  })

  it('draws no switcher for a single choice either: a switcher needs something to switch between', async () => {
    render(<CameraScreen tile={tile([own])} onClose={() => {}} />)
    await waitFor(() => expect(snapshotsAsked()).toContain('sv08-cam'))
    expect(screen.queryByTestId('camera-switcher')).toBeNull()
  })

  it('draws one button per camera, named, when there are two, opening on the first', async () => {
    render(<CameraScreen tile={tile([own, front])} onClose={() => {}} />)
    const sw = await screen.findByTestId('camera-switcher')
    expect(sw.textContent).toBe('ChamberFront')
    expect(screen.getByTestId('camera-choice-sv08-cam').getAttribute('aria-pressed')).toBe('true')
    await waitFor(() => expect(snapshotsAsked()).toContain('sv08-cam'))
    expect(snapshotsAsked()).not.toContain('sv08-xcam-front')
  })

  it('choosing the second camera asks the hub for THAT camera, shows it live only and no timeline, and choosing back returns', async () => {
    render(<CameraScreen tile={tile([own, front])} onClose={() => {}} />)
    await screen.findByTestId('camera-switcher')
    fireEvent.click(screen.getByTestId('camera-choice-sv08-xcam-front'))
    await waitFor(() => expect(snapshotsAsked()).toContain('sv08-xcam-front'))
    expect(screen.getByTestId('camera-choice-sv08-xcam-front').getAttribute('aria-pressed')).toBe('true')
    expect(screen.getByTestId('extra-camera-note')).toBeTruthy()
    expect(screen.queryByTestId('timeline')).toBeNull()
    calls.length = 0
    fireEvent.click(screen.getByTestId('camera-choice-sv08-cam'))
    await waitFor(() => expect(snapshotsAsked()).toContain('sv08-cam'))
    expect(screen.queryByTestId('extra-camera-note')).toBeNull()
  })

  it('answers the tap at once: the old camera\'s picture is gone and a spinner stands in while the new one loads', async () => {
    render(<CameraScreen tile={tile([own, front])} onClose={() => {}} />)
    await screen.findByAltText('Live picture')
    fireEvent.click(screen.getByTestId('camera-choice-sv08-xcam-front'))
    expect(screen.getByTestId('camera-choice-sv08-xcam-front').getAttribute('aria-pressed')).toBe('true')
    // Synchronously after the click: not the Chamber's frame under the Front's name.
    expect((screen.queryByAltText('Live picture') as HTMLImageElement | null)?.src ?? '').not.toContain('sv08-cam')
  })
})

// MUTATIONS (each run, red, then restored): `tile.choices.length > 1` -> `>= 1` in Cameras.tsx (switcher for one camera);
// `Live cameraId={selectedId}` -> `tile.cameraId` (the request ignores the choice).
