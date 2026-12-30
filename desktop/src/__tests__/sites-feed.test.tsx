// Opening Online models is instant and its chips are ONE scrolling row. Each test names its MUTATION.
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const calls: { cmd: string; args: any }[] = []
let hub: (method: string, path: string) => Promise<{ status: number; body: unknown }> = async () => ({ status: 404, body: {} })
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args?: any) => {
    calls.push({ cmd, args })
    if (cmd === 'sites_call') return hub(args.method, args.path)
    throw new Error(`unexpected command ${cmd}`)
  },
}))

import Sites from '../Sites'
import { prefetchSites, readPage, resetPrefetch, STATIC_BROWSE, writePage, defaultFeedPath, writeBrowse } from '../sitesFeed'

const card = (id: string) => ({ site: 'makerworld', id, title: `Model ${id}`, url: `https://makerworld.com/en/models/${id}`, image: null, designer: { id: 'd', name: 'Ann', avatar: null }, likes: 1, downloads: 1, prints: null, rating: null, multicolour: null, paid: false, badges: [] })
const never = () => new Promise<never>(() => {})
const mount = () => render(<Sites onBack={() => {}} onOpenModel={() => {}} onOpenLibrary={() => {}} />)

const mem = new Map<string, string>()
beforeEach(() => {
  mem.clear()
  vi.stubGlobal('localStorage', { getItem: (k: string) => mem.get(k) ?? null, setItem: (k: string, v: string) => void mem.set(k, v), removeItem: (k: string) => void mem.delete(k) })
  calls.length = 0
  resetPrefetch()
  hub = never as any
})
afterEach(() => cleanup())

describe('the first paint does not wait for the hub', () => {
  it('draws every chip at once, in one non-wrapping row, with the hub silent', async () => {
    // MUTATION: start `browse` as null again (chips only after the hub answers) -> red.
    mount()
    const row = await screen.findByTestId('sites-chip-row')
    expect(row.className).toContain('sites-chip-row')
    expect(row.querySelectorAll('button').length).toBe(STATIC_BROWSE.makerworld.chips.length)
    expect(screen.getByText('Household')).toBeTruthy()
    // and the first page is already being asked for, not queued behind the options
    await waitFor(() => expect(calls.some((c) => c.args.path.includes('/models?'))).toBe(true))
  })

  it('the search box says what it searches', async () => {
    // MUTATION: a fixed placeholder such as "print in place" -> red.
    mount()
    expect(await screen.findByPlaceholderText('Search MakerWorld')).toBeTruthy()
  })

  it('the chip row CSS is a single scrolling row, not a wrapped grid', () => {
    // MUTATION: put `flex-wrap: wrap` back on `.sites-chip-row` -> red.
    const css = readFileSync(join(process.cwd(), 'src/theme.css'), 'utf8')
    const rule = css.match(/\.sites-chip-row\s*\{([^}]*)\}/)?.[1] ?? ''
    expect(rule).toContain('flex-wrap: nowrap')
    expect(rule).toContain('overflow-x: auto')
  })

  it('keeps the chosen chip in view', async () => {
    // MUTATION: drop the scrollIntoView effect -> red.
    const spy = vi.fn()
    ;(Element.prototype as any).scrollIntoView = spy
    mount()
    await screen.findByTestId('sites-chip-row')
    await waitFor(() => expect(spy).toHaveBeenCalled())
    delete (Element.prototype as any).scrollIntoView
  })

  it('draws the last results at once, and says so when the hub does not answer', async () => {
    // MUTATION: ignore `readPage` in usePaged -> the cards are not there -> red.
    writeBrowse('makerworld', STATIC_BROWSE.makerworld)
    writePage(defaultFeedPath('makerworld', STATIC_BROWSE.makerworld), { items: [card('7')], cursor: null })
    mount()
    expect(await screen.findByText('Model 7')).toBeTruthy()
  })

  it('shows the saved-copy line, not an error, when the refresh fails behind kept results', async () => {
    // MUTATION: set the problem instead of `stale` when kept results are showing -> red.
    writePage(defaultFeedPath('makerworld', STATIC_BROWSE.makerworld), { items: [card('7')], cursor: null })
    hub = async (_m, path) => (path.includes('/models?') ? { status: 503, body: { message: 'busy' } } : never())
    mount()
    expect(await screen.findByText('Model 7')).toBeTruthy()
    expect(await screen.findByTestId('sites-stale')).toBeTruthy()
    expect(screen.getByText('Model 7')).toBeTruthy()
  })
})

describe('prefetch when Make opens', () => {
  const answer = async (_m: string, path: string) =>
    path.endsWith('/browse') ? { status: 200, body: STATIC_BROWSE.thingiverse } : { status: 200, body: { items: [card('1')], cursor: null } }

  it('fetches each API site once (never MakerWorld or Printables), keeps the first page, and not again within five minutes', async () => {
    // MUTATION: drop the throttle, skip `writePage`, or prefetch every site -> red.
    hub = answer
    let t = 1_000_000
    await prefetchSites(() => t)
    const first = calls.length
    expect(first).toBe(4) // browse + first page, two sites
    expect(calls.some((c) => /makerworld|printables/.test(JSON.stringify(c)))).toBe(false)
    expect(readPage(defaultFeedPath('thingiverse', STATIC_BROWSE.thingiverse))?.items.length).toBe(1)
    t += 60_000
    await prefetchSites(() => t)
    expect(calls.length).toBe(first)
    t += 5 * 60_000
    await prefetchSites(() => t)
    expect(calls.length).toBe(first * 2)
  })

  it('says nothing when the hub is unreachable', async () => {
    hub = async () => {
      throw new Error('offline')
    }
    await expect(prefetchSites()).resolves.toBeUndefined()
  })
})
