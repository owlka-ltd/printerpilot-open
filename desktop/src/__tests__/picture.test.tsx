// A picture the hub answers 202 for (still fetching the file / drawing the model) is asked for again, not given up on.
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

let answers: unknown[] = []
let asked = 0
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string) => {
    if (cmd !== 'picture' && cmd !== 'file_picture') throw new Error(`unexpected command ${cmd}`)
    return answers[Math.min(asked++, answers.length - 1)]
  },
}))

import { Picture } from '../Picture'

afterEach(() => {
  cleanup()
  answers = []
  asked = 0
})

describe('a pending picture', () => {
  // MUTATION: in Picture.tsx remove the `setTimeout(() => attempt(n + 1)...)` re-ask -> the picture never appears, red.
  it('shows the hub reason (never "missing"), asks again, then shows the picture', async () => {
    answers = [
      { dataUrl: null, source: null, reason: 'Drawing the model.', pending: true },
      { dataUrl: 'data:image/png;base64,AAAA', source: 'drawn', reason: null, pending: false },
    ]
    const reasons: (string | null)[] = []
    render(<Picture of={{ address: '/v1/printers/u1/job/picture#pending-test' }} kind="3MF" onReason={(r) => reasons.push(r)} />)
    await waitFor(() => expect(reasons).toContain('Drawing the model.'))
    expect(screen.queryByTestId('file-picture-missing')).toBeNull()
    await waitFor(() => expect(screen.getByTestId('file-picture')).toBeTruthy(), { timeout: 8000 })
    expect(asked).toBe(2)
  }, 12000)

  // Mac sweep: a Library G-code the hub was still drawing sat on the generic tile for good, because the folder path read
  // the hub's 202 as "no picture". MUTATION: go back to `api.thumbnail` for a `path` -> it never asks again, red.
  it('a folder file the hub is still drawing waits on the loading tile, then shows the drawing', async () => {
    answers = [
      { dataUrl: null, source: null, reason: 'Drawing it.', pending: true },
      { dataUrl: 'data:image/png;base64,AAAA', source: 'drawn', reason: null, pending: false },
    ]
    render(<Picture of={{ path: '/folder/Orca_default_block.gcode#pending-test3' }} kind="GCODE" />)
    await waitFor(() => expect(asked).toBe(1))
    expect(screen.getByTestId('file-picture-loading')).toBeTruthy()
    await waitFor(() => expect(screen.getByTestId('file-picture').getAttribute('data-source')).toBe('drawn'), { timeout: 8000 })
  }, 12000)

  // MUTATION: drop the `o.pending && !o.dataUrl` test from the render guard (so a pending tile falls to the kind icon) -> red.
  it('does not show the kind icon while pending', async () => {
    answers = [{ dataUrl: null, source: null, reason: 'Getting the file.', pending: true }]
    render(<Picture of={{ address: '/v1/prints/x/picture#pending-test2' }} kind="3MF" />)
    await waitFor(() => expect(asked).toBe(1))
    expect(screen.getByTestId('file-picture-loading')).toBeTruthy()
    expect(screen.queryByTestId('file-picture-missing')).toBeNull()
  })
})
