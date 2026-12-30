// MyMiniFactory as the fourth native site. Like Thingiverse (usernames, no profiles, no Mine lists, a 503 + website with no
// hub key) but a KEY CANNOT DOWNLOAD: every file is `download: "site"`, the add is a 403 sign_in, and the honest button opens
// the model's page in the browser. The Mac has no site web-view download capture, so the note says to drop the file in.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const calls: { cmd: string; args: any }[] = []
let hub: (method: string, path: string, body: any) => { status: number; body: unknown } = () => ({ status: 404, body: {} })
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args?: any) => {
    calls.push({ cmd, args })
    if (cmd === 'sites_call') return hub(args.method, args.path, args.body)
    if (cmd === 'open_in_browser') return undefined
    if (cmd === 'modelwork_library') return { countText: '', models: [], stepFiles: [], designs: [], othersNote: null, unreadableNote: null, empty: null }
    throw new Error(`unexpected command ${cmd}`)
  },
}))

import Sites from '../Sites'
import { forgetFits } from '../Fits'
import { SITE_IDS, SITE_ONLY_NOTE, bestChoice, hasMineLists, interpret, isSiteId, siteOnlyDownload, type ModelPage } from '../sitesLogic'
import { STATIC_BROWSE } from '../sitesFeed'

const MMF_PAGE_URL = 'https://www.myminifactory.com/object/3d-print-dragon-12345'
const s = (id: string, title: string, web: string, why: string | null = null) => ({ site: id, title, native: true, why_not: why, signed_in: null, web_url: web })
const home = (why: string | null) => ({
  sites: [s('makerworld', 'MakerWorld', 'https://makerworld.com/en'), s('printables', 'Printables', 'https://www.printables.com'), s('thingiverse', 'Thingiverse', 'https://www.thingiverse.com/'), s('myminifactory', 'MyMiniFactory', 'https://www.myminifactory.com/', why)],
  my_printers: [],
  my_filaments: [],
})
const card = (id: string) => ({ site: 'myminifactory', id, title: `Mini ${id}`, url: MMF_PAGE_URL, image: 'https://cdn.myminifactory.com/a.jpg', designer: { id: 'ann_minis', name: 'Ann', avatar: null }, likes: 4, downloads: null, prints: null, rating: null, multicolour: null, paid: false, badges: [] })
const page = (over: any = {}) => ({
  site: 'myminifactory', id: '12345', title: 'Dragon', url: MMF_PAGE_URL, images: [{ url: 'https://cdn.myminifactory.com/1.jpg', thumb: 'https://cdn.myminifactory.com/1t.jpg' }],
  designer: { id: 'ann_minis', name: 'Ann', avatar: null }, description: [], licence: { code: 'BY', name: 'Attribution', commercial_ok: true, remix_ok: true, note: null }, stats: {},
  profiles: [], files: [{ id: 'file:7', name: 'dragon.stl', kind: 'stl', size: 10, download: 'site' }], comments_preview: [], tags: [], paid: false, stale: false,
  source: { site: 'myminifactory', url: MMF_PAGE_URL, id: '12345' }, ...over,
})
let keyless = false
const fake = (_m: string, path: string, _b: any) => {
  const c = path.split('?')[0]
  if (c === '/v1/sites') return { status: 200, body: home(keyless ? 'MyMiniFactory is not set up yet.' : null) }
  if (c.startsWith('/v1/sites/myminifactory') && keyless) return { status: 503, body: { error: 'MyMiniFactory is not set up in this hub yet.', fallback_url: 'https://www.myminifactory.com/' } }
  if (c === '/v1/sites/recent') return { status: 200, body: { items: [] } }
  if (c === '/v1/sites/myminifactory/browse') return { status: 200, body: { chips: STATIC_BROWSE.myminifactory.chips, sorts: STATIC_BROWSE.myminifactory.sorts, filters: [] } }
  if (c === '/v1/sites/myminifactory/models') return { status: 200, body: { items: [card('12345')], cursor: null } }
  if (c === '/v1/sites/myminifactory/models/12345') return { status: 200, body: page() }
  if (c.endsWith('/fits')) return { status: 422, body: { error: 'MyMiniFactory only gives its files to a signed-in account, so PrinterPilot cannot measure this before you download it.' } }
  if (c.endsWith('/comments')) return { status: 200, body: { items: [], cursor: null } }
  return { status: 404, body: {} }
}
const mount = () => render(<Sites onBack={vi.fn()} onOpenModel={vi.fn()} onOpenLibrary={vi.fn()} />)
const pick = async () => {
  mount()
  fireEvent.click(await screen.findByRole('button', { name: 'MyMiniFactory' }))
}
beforeEach(() => {
  globalThis.localStorage?.clear?.()
  calls.length = 0
  keyless = false
  forgetFits()
  hub = fake
})
afterEach(() => cleanup())

describe('MyMiniFactory, pure parts', () => {
  it('is an accepted site with no Mine lists, opening on Popular / Newest / Featured', () => {
    expect(SITE_IDS).toContain('myminifactory')
    expect(isSiteId('myminifactory')).toBe(true)
    expect(hasMineLists('myminifactory')).toBe(false)
    expect(STATIC_BROWSE.myminifactory.chips.map((c) => c.id)).toEqual(['popular', 'newest', 'featured'])
    expect(STATIC_BROWSE.myminifactory.sorts.map((x) => x.id)).toEqual(['popularity', 'date', 'visits'])
  })
  it('knows a model whose every file is site-only, and not one with a profile or a normal file', () => {
    expect(siteOnlyDownload(page() as unknown as ModelPage)).toBe(true)
    expect(siteOnlyDownload(page({ files: [] }) as unknown as ModelPage)).toBe(false)
    expect(siteOnlyDownload(page({ files: [{ id: 'file:7', name: 'a.stl', kind: 'stl', size: 1 }] }) as unknown as ModelPage)).toBe(false)
    expect(siteOnlyDownload(page({ files: [{ id: 'a', name: 'a.stl', kind: 'stl', size: 1, download: 'site' }, { id: 'b', name: 'b.stl', kind: 'stl', size: 1 }] }) as unknown as ModelPage)).toBe(false)
    expect(siteOnlyDownload(page({ profiles: [{ id: 'p' }] }) as unknown as ModelPage)).toBe(false)
    expect(bestChoice(page() as unknown as ModelPage)).toEqual({ file_id: 'file:7' })
  })
  it('the 403 sign_in refusal is a sentence plus the model page, not an error', () => {
    expect(interpret(403, { error: 'Sign in on MyMiniFactory.', kind: 'sign_in', fallback_url: MMF_PAGE_URL }, 'MyMiniFactory')).toEqual({ kind: 'unavailable', sentence: 'Sign in on MyMiniFactory.', fallbackUrl: MMF_PAGE_URL })
  })
})

describe('MyMiniFactory screens', () => {
  it('browses, with no Mine row', async () => {
    await pick()
    expect(await screen.findAllByTestId('sites-card')).toHaveLength(1)
    expect(screen.queryByTestId('sites-mine-row')).toBeNull()
  })

  it('labels the button honestly, opens the model page, and adds nothing', async () => {
    await pick()
    fireEvent.click((await screen.findAllByTestId('sites-card'))[0])
    await screen.findByTestId('sites-model')
    expect(screen.queryByTestId('sites-print-this')).toBeNull()
    expect(screen.queryByTestId('sites-add-library')).toBeNull()
    expect(screen.queryByTestId('sites-more')).toBeNull()
    expect(screen.getByTestId('sites-download-on-site-note').textContent).toBe(SITE_ONLY_NOTE)
    fireEvent.click(screen.getByRole('button', { name: 'Download on MyMiniFactory' }))
    await waitFor(() => expect(calls.some((c) => c.cmd === 'open_in_browser' && c.args.url === MMF_PAGE_URL)).toBe(true))
    expect(calls.some((c) => c.cmd === 'sites_call' && c.args.method === 'POST' && c.args.path.endsWith('/add'))).toBe(false)
  })

  it('with no app key at the hub: a sentence and the website, never a key prompt', async () => {
    keyless = true
    await pick()
    expect((await screen.findByTestId('sites-problem-sentence')).textContent).toContain('not set up')
    expect(screen.queryByText(/key|token/i)).toBeNull()
    fireEvent.click(screen.getByTestId('sites-open-site'))
    await waitFor(() => expect(calls.some((c) => c.cmd === 'open_in_browser' && c.args.url === 'https://www.myminifactory.com/')).toBe(true))
  })
})
