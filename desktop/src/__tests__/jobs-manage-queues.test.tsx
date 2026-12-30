// "Manage queues" inside Jobs hands the queue screen its routes, so its Prepare sheet's "go to Models" still goes somewhere
// (review). The queue screen itself is stood in for here: what is checked is what Jobs gives it.
// MUTATION: render <Queue /> without onGo -> red.
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

vi.mock('@tauri-apps/api/core', () => ({ invoke: () => new Promise(() => {}) }))
const got: any[] = []
vi.mock('../Queue', () => ({
  default: (p: any) => {
    got.push(p)
    return <div data-testid="queue-screen" />
  },
}))

import JobsBoard from '../JobsBoard'

afterEach(cleanup)

describe('Manage queues', () => {
  it('opens the queue screen with the app’s own routes', () => {
    const go = vi.fn()
    render(<JobsBoard onGo={go} />)
    fireEvent.click(screen.getByTestId('jobs-manage'))
    expect(screen.getByTestId('queue-screen')).toBeTruthy()
    got[got.length - 1].onGo('models', 'm1')
    expect(go).toHaveBeenCalledWith('models', 'm1')
  })
})
