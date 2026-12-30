// A picture opens the 3D viewer when its model can be found, and the lightbox when not (build 38).
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

let calls: string[] = []
let linked: unknown = null
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string) => {
    calls.push(cmd)
    if (cmd === 'picture') return { dataUrl: 'data:image/png;base64,AAAA', source: 'drawn', reason: null }
    if (cmd === 'print_files_read') return linked
    if (cmd === 'model_for_print') return { kind: 'unsure', sentence: 'no' }
    if (cmd === 'viewer_open')
      return { heading: 'Opened', first: 'model', model: null, layers: null, printerId: null, noWebgl: '', nothing: 'x', tools: { slicerLabel: '', cadLabel: '', slicePath: null, sliceName: '', slicerNote: '', cadModelId: null, cadLookLabel: '', cadNote: null, cadNewLabel: '' } }
    return null
  },
}))

import { Picture } from '../Picture'

beforeEach(() => {
  calls = []
})
afterEach(cleanup)
const click = async () => fireEvent.click(await screen.findByTestId('opens-full-size'))

describe('picture taps', () => {
  // MUTATION: in Picture.tsx make `resolve` always undefined -> the lightbox opens instead, red.
  it('a print whose hub linked a model opens the 3D viewer', async () => {
    linked = { source: { path: '/m/d.3mf', name: 'd' } }
    render(<Picture of={{ print: 'p1#a' }} kind="gcode" hint={{ kind: 'print', printerId: 'u1', file: 'Dragon.gcode' }} />)
    await click()
    expect(await screen.findByRole('dialog', { name: '3D view' })).toBeTruthy()
    expect(screen.queryByTestId('lightbox')).toBeNull()
    // Waited for: the 3D view asks the hub for the model in an effect that runs just after the dialog is drawn, and on a
    // loaded test run the assertion used to land in between.
    await waitFor(() => expect(calls).toContain('viewer_open'))
  })
  // MUTATION: make the `!handled &&` fallback do nothing -> red.
  it('a print with no model anywhere falls back to the flat picture', async () => {
    linked = null
    render(<Picture of={{ print: 'p2#b' }} kind="gcode" hint={{ kind: 'print', printerId: 'u1', file: 'Dragon.gcode' }} />)
    await click()
    expect(await screen.findByTestId('lightbox')).toBeTruthy()
    expect(screen.queryByRole('dialog', { name: '3D view' })).toBeNull()
  })
  // MUTATION: make isModelPath return false in modelResolver.ts -> red.
  it('a model file on this computer opens the viewer straight away, asking the hub nothing', async () => {
    render(<Picture of={{ address: '/v1/x/picture#e' }} kind="3MF" hint={{ kind: 'file', path: '/m/cube.3mf' }} />)
    await click()
    expect(await screen.findByRole('dialog', { name: '3D view' })).toBeTruthy()
    expect(calls).not.toContain('print_files_read')
  })
  it('an address with no hint opens the lightbox, as before', async () => {
    render(<Picture of={{ address: '/v1/x/picture#c' }} kind="MODEL" />)
    await click()
    expect(await screen.findByTestId('lightbox')).toBeTruthy()
    await waitFor(() => expect(calls).not.toContain('print_files_read'))
  })
  // MUTATION: Picture ignores `onOpen` when a hint exists (remove `!onOpen &&`) -> red.
  // MUTATION: put tabIndex back on the display:contents wrapper only -> the picture is never focusable in a browser.
  it('the PICTURE takes the keyboard focus (the wrapper has no box), and Enter opens it', async () => {
    render(<Picture of={{ address: '/v1/x/picture' }} hint={null} />)
    await screen.findByTestId('opens-full-size')
    const img = screen.getByTestId('opens-full-size').querySelector('img')!
    expect(img.getAttribute('tabindex')).toBe('0')
    img.focus()
    fireEvent.keyDown(img, { key: 'Enter' })
    expect(await screen.findByTestId('lightbox')).toBeTruthy()
  })

  it('a screen with its own onOpen keeps it', async () => {
    const onOpen = vi.fn()
    render(<Picture of={{ print: 'p3#d' }} kind="gcode" onOpen={onOpen} hint={{ kind: 'print', printerId: 'u1', file: 'f.gcode' }} />)
    await click()
    expect(onOpen).toHaveBeenCalledOnce()
    expect(calls).not.toContain('print_files_read')
  })
})
