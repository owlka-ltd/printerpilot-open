// EVERY TAP ANSWERED AT ONCE, whatever the hub is doing: the frame of each new heavy screen is
// drawn at once and Back / Close work while EVERY hub call hangs. MUTATION: make a screen wait for its first answer before
// drawing (return null until loaded) -> red.
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

vi.mock('@tauri-apps/api/core', () => ({
  // The hub never answers.
  invoke: () => new Promise(() => {}),
}))

import ModelPage from '../ModelPage'
import JobsBoard from '../JobsBoard'
import Make from '../Make'

afterEach(cleanup)

describe('with a hub that never answers', () => {
  it('the model page draws its frame and Back works', () => {
    const back = vi.fn()
    render(<ModelPage path="/lib/a.3mf" name="Dragon egg" onBack={back} />)
    expect(screen.getByTestId('model-page').textContent).toContain('Dragon egg')
    expect(screen.getByTestId('mp-caption').textContent).toBe('Opening…')
    fireEvent.click(screen.getByTestId('mp-back'))
    expect(back).toHaveBeenCalledTimes(1)
  })

  it('Make draws its search and doors, and Jobs its heading and buttons', () => {
    render(<Make />)
    expect(screen.getByTestId('make-search')).toBeTruthy()
    expect(screen.getByTestId('make-from-file')).toBeTruthy()
    cleanup()
    render(<JobsBoard />)
    expect(screen.getByTestId('jobs-manage')).toBeTruthy()
    fireEvent.click(screen.getByTestId('jobs-manage'))
    fireEvent.click(screen.getByTestId('jobs-back'))
    expect(screen.getByTestId('jobs-add')).toBeTruthy()
  })
})
