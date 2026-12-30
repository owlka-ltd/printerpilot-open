// LAY FLAT on the Mac: a click on the model picks a face (the 3D view's own pick, faked here because jsdom has no WebGL);
// "Lay this face flat" sends that point and normal ONCE, with the placement the view was drawn with, and the new model the
// hub saved is handed on. MUTATION: send on the click, or twice on a double press -> red.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

const calls: { cmd: string; args: any }[] = []
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: any) => {
    calls.push({ cmd, args })
    if (cmd === 'viewer_model')
      return { problem: null, parts: [], stage: { plate: null, camera: { sceneRadius: 100 }, placement: { holder: [1, 2, 3], turn: 0.5 } } }
    if (cmd === 'model_lay_flat') {
      await new Promise((r) => setTimeout(r, 20))
      return { title: '', text: '', saved: { id: 'm2', name: 'Egg (laid flat).3mf', format: '3MF', detail: '', problem: null, path: '/lib/Egg (laid flat).3mf' }, lines: [], result: {} }
    }
    return null
  },
}))
const stage = { setPlate: vi.fn(), setCamera: vi.fn(), setModel: vi.fn(), setMarks: vi.fn(), pickAt: () => ({ point: [4, 5, 6], normal: [0, -1, 0] }) }
vi.mock('../Viewer', () => ({
  useStage: () => ({ stage, failed: false }),
  Canvas: ({ hostRef }: any) => <div ref={hostRef} data-testid="canvas" />,
}))

import LayFlat from '../LayFlat'

afterEach(cleanup)

describe('lay flat', () => {
  it('picks a face on a click and lays it flat once on the button', async () => {
    const done = vi.fn()
    render(<LayFlat model={{ id: 'm1', name: 'Egg.3mf', format: '3MF', detail: '', problem: null, path: '/lib/Egg.3mf' }} onDone={done} onClose={() => {}} />)
    await waitFor(() => expect(stage.setModel).toHaveBeenCalled())
    fireEvent.mouseDown(screen.getByTestId('canvas'), { clientX: 10, clientY: 10 })
    fireEvent.click(screen.getByTestId('canvas'), { clientX: 10, clientY: 10 })
    expect(screen.getByTestId('lay-flat-note').textContent).toContain('Lay this face flat turns the model')
    expect(calls.some((c) => c.cmd === 'model_lay_flat')).toBe(false)
    const go = screen.getByTestId('lay-flat-go')
    fireEvent.click(go)
    fireEvent.click(go)
    await waitFor(() => expect(done).toHaveBeenCalled())
    const sent = calls.filter((c) => c.cmd === 'model_lay_flat')
    expect(sent).toHaveLength(1)
    expect(sent[0].args).toEqual({ modelId: 'm1', modelName: 'Egg.3mf', scenePoint: [4, 5, 6], sceneNormal: [0, -1, 0], holder: [1, 2, 3], turn: 0.5 })
    expect(done.mock.calls[0][0].path).toBe('/lib/Egg (laid flat).3mf')
  })
})
