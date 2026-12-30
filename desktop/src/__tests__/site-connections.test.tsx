// Settings > Connections: the status is MEASURED from a real request, never guessed, and a lapsed MakerWorld sign-in is a warning that
// says the assistant's downloads use this computer's sign-in.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

const calls: { cmd: string; args: any }[] = []
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: any) => {
    calls.push({ cmd, args })
    return null
  },
}))

import SiteConnections, { classifyConnection } from '../SiteConnections'

afterEach(() => {
  cleanup()
  calls.length = 0
})

const ans = (status: number, text = '', type = 'application/json') => ({ status, type, text })

describe('classifyConnection', () => {
  it('needs a successful JSON answer to say signed in', () => {
    expect(classifyConnection(ans(200, '{"list":[]}'))).toBe('signedIn')
    expect(classifyConnection(ans(401))).toBe('notSignedIn')
    expect(classifyConnection(ans(403, '<html>'))).toBe('notSignedIn')
    expect(classifyConnection(ans(200, '<html>check</html>', 'text/html'))).toBe('notSignedIn')
    expect(classifyConnection(ans(0))).toBe('couldntCheck')
    expect(classifyConnection(ans(503))).toBe('couldntCheck')
  })
})

describe('SiteConnections', () => {
  it('asks MakerWorld in the Mac session and shows the lapsed warning when refused', async () => {
    const check = vi.fn(async () => ans(401)) as any
    render(<SiteConnections check={check} />)
    await waitFor(() => expect(screen.getByTestId('connection-status-makerworld').textContent).toBe('Not signed in'))
    expect(check).toHaveBeenCalledWith('makerworld', 'https://makerworld.com', 'GET', '/api/v1/design-service/my/favorites/listlite', null)
    const warn = screen.getByTestId('connection-lapsed-makerworld').textContent ?? ''
    expect(warn).toContain('downloads will fail')
    expect(warn).toContain("use this computer's sign-in")
  })

  it('says signed in only after a successful answer, and a failed request is couldn\'t check', async () => {
    const ok = vi.fn(async () => ans(200, '{"list":[]}')) as any
    render(<SiteConnections check={ok} />)
    await waitFor(() => expect(screen.getByTestId('connection-status-makerworld').textContent).toBe('Signed in'))
    expect(screen.queryByTestId('connection-lapsed-makerworld')).toBeNull()
    cleanup()
    const boom = vi.fn(async () => {
      throw new Error('no page')
    }) as any
    render(<SiteConnections check={boom} />)
    await waitFor(() => expect(screen.getByTestId('connection-status-makerworld').textContent).toBe("Couldn't check"))
  })

  it('the button opens the same sign-in window the site page uses, then checks again', async () => {
    const check = vi.fn(async () => ans(401)) as any
    render(<SiteConnections check={check} />)
    await waitFor(() => screen.getByText('Not signed in'))
    fireEvent.click(screen.getByTestId('connection-signin-makerworld'))
    await waitFor(() => expect(calls.some((c) => c.cmd === 'site_sign_in' && c.args.site === 'makerworld')).toBe(true))
    await waitFor(() => expect(check).toHaveBeenCalledTimes(2))
  })
})
