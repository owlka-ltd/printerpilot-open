// ISSUES JUMP TO THAT MOMENT ON CAMERA (review gap 8; the phone's IssuesSheet, `PrinterRows.swift` 423-436 and 495-534).
// Pins: the issues list leads with "Open the camera at the first problem", every issue opens the camera at its own moment,
// and the camera screen really lands there (the recorded picture of that moment, with Back to live), never on live.
// MUTATIONS at the bottom.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const calls: { cmd: string; args: any }[] = []
const T0 = Date.UTC(2026, 10, 15, 18, 0)
const frames = Array.from({ length: 10 }, (_, i) => ({ at: `f${i}`, atMs: T0 + i * 60_000, timeText: `18:0${i}`, layer: i * 10, stateWord: 'Printing' }))
const flags = [
  { kind: 'state', kindLabel: 'NOTE', layerText: null, timeText: '18:01', text: 'Started', atMs: T0 + 60_000, index: 1, tick: 0.1, isProblem: false },
  { kind: 'pause', kindLabel: 'PAUSED', layerText: 'Layer 30', timeText: '18:03', text: 'Paused: filament ran out', atMs: T0 + 180_000, index: 3, tick: 0.3, isProblem: true },
  { kind: 'ai', kindLabel: 'CAMERA', layerText: 'Layer 70', timeText: '18:07', text: 'May be failing', atMs: T0 + 420_000, index: 7, tick: 0.7, isProblem: true },
]
const playback = {
  phase: 'ready', title: null, sentence: null, canRetry: false, recordings: [{ jobId: 'job-1', title: 'Corkscrew', outcomeWord: 'Printing', running: true }],
  selectedJob: 'job-1', running: true, frames, selectedIndex: 9, flags, firstProblem: 1, layerRange: [0, 90], layerAxis: [], window: { fromMs: T0, toMs: null },
  hasEarlier: false, hasLater: false, spanText: '', note: null, noFrameText: 'no frame', noLiveText: 'no live',
}
vi.mock('@tauri-apps/api/core', () => ({
  Channel: class {
    constructor(public onmessage: (e: unknown) => void) {}
  },
  invoke: async (cmd: string, args?: any) => {
    calls.push({ cmd, args })
    if (cmd === 'camera_playback') return playback
    if (cmd === 'job_picture') return `data:image/jpeg;base64,${args.at}`
    if (cmd === 'camera_live_open') return 1
    if (cmd === 'picture') return { dataUrl: null, source: null, reason: 'none' }
    return null
  },
}))

import { CameraScreen } from '../Cameras'
import { IssuesSheet } from '../Hero'
import type { CameraFlag, CameraTile } from '../api'

const tile: CameraTile = { printerId: 'sv08', printerName: 'SV08 Max', cameraId: 'sv08-cam', name: 'Camera', note: null, offline: false, stateWord: 'Printing', extra: false, choices: [] }

beforeEach(() => void (calls.length = 0))
afterEach(cleanup)

describe('the issues list opens the camera at the moment', () => {
  it('leads with "Open the camera at the first problem" and each issue opens at its own time', () => {
    const opened: unknown[] = []
    render(<IssuesSheet flags={flags as CameraFlag[]} name="SV08 Max: issues" onClose={() => {}} onOpenAt={(at) => opened.push(at)} />)
    fireEvent.click(screen.getByTestId('issues-first-problem'))
    fireEvent.click(screen.getByLabelText('Open the camera at 18:07: May be failing'))
    expect(opened).toEqual(['first', T0 + 420_000])
  })

  it('without a problem among the flags there is no first-problem button', () => {
    render(<IssuesSheet flags={[flags[0]] as CameraFlag[]} name="x" onClose={() => {}} onOpenAt={() => {}} />)
    expect(screen.queryByTestId('issues-first-problem')).toBeNull()
  })
})

describe('the camera screen lands on the moment it was opened for', () => {
  it('"first" lands on the first problem’s recorded picture, not live', async () => {
    render(<CameraScreen tile={tile} openAt="first" onClose={() => {}} />)
    await waitFor(() => expect(calls.some((c) => c.cmd === 'job_picture' && c.args.at === 'f3')).toBe(true))
    expect(screen.getByTestId('back-to-live')).toBeTruthy()
    expect((screen.getByTestId('timeline') as HTMLInputElement).value).toBe('3')
  })

  it('an issue’s time lands on that issue', async () => {
    render(<CameraScreen tile={tile} openAt={T0 + 420_000} onClose={() => {}} />)
    await waitFor(() => expect((screen.getByTestId('timeline') as HTMLInputElement).value).toBe('7'))
    expect(screen.getByTestId('back-to-live')).toBeTruthy()
  })

  it('opened plainly, it is live', async () => {
    render(<CameraScreen tile={tile} onClose={() => {}} />)
    await screen.findByTestId('timeline')
    expect(screen.queryByTestId('back-to-live')).toBeNull()
  })
})

// MUTATIONS (each run red, then restored):
//  * CameraScreen ignoring `openAt` (no pendingAt effect): both "lands on" tests fail.
//  * IssuesSheet rows not calling onOpenAt: the first test fails.
