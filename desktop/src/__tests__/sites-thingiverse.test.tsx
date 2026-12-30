// Thingiverse as the third native site (Make > Browse). Hub fake as in sites.test.tsx. Thingiverse differs from the other two:
// designer ids are USERNAMES, models have no print profiles (every file is in `files`, ids like `file:7633413`), there are no
// "Mine" lists, and with no app key at the hub every call is a 503 with the website as `fallback_url`.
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
import { SITE_IDS, bestChoice, hasDesignerPage, hasMineLists, interpret, isSiteId, lastSite, modelsQuery, emptyFilters, type ModelPage } from '../sitesLogic'
import { STATIC_BROWSE, defaultFeedPath } from '../sitesFeed'

const site = (s: string, title: string, web: string, why: string | null = null) => ({ site: s, title, native: true, why_not: why, signed_in: null, web_url: web })
const home = (why: string | null) => ({
  sites: [
    site('makerworld', 'MakerWorld', 'https://makerworld.com/en'),
    site('printables', 'Printables', 'https://www.printables.com'),
    site('thingiverse', 'Thingiverse', 'https://www.thingiverse.com/', why),
  ],
  my_printers: [],
  my_filaments: [],
})
const tvBrowse = {
  chips: [{ id: 'popular', title: 'Popular', kind: 'feed' }, { id: 'newest', title: 'Newest', kind: 'feed' }, { id: 'featured', title: 'Featured', kind: 'feed' }, { id: 'category:63', title: 'Art', kind: 'category' }],
  sorts: [{ id: 'popular', title: 'Popular' }, { id: 'newest', title: 'Newest' }],
  filters: [{ id: 'tag', title: 'Model tag', kind: 'chips', options: [{ id: 'featured', title: 'Featured' }] }],
}
const card = (id: string) => ({ site: 'thingiverse', id, title: `Thing ${id}`, url: `https://www.thingiverse.com/thing:${id}`, image: 'https://cdn.thingiverse.com/a.jpg', designer: { id: 'ann_maker', name: 'Ann', avatar: null }, likes: 4, downloads: null, prints: null, rating: null, multicolour: null, paid: false, badges: [] })
const tvPage = (over: any = {}) => ({
  site: 'thingiverse', id: '1', title: 'Benchy', url: 'https://www.thingiverse.com/thing:1', images: [{ url: 'https://cdn.thingiverse.com/1.jpg', thumb: 'https://cdn.thingiverse.com/1t.jpg' }],
  designer: { id: 'ann_maker', name: 'Ann', avatar: null }, description: [{ type: 'p', text: 'Hi' }],
  licence: { code: 'BY', name: 'Attribution', commercial_ok: true, remix_ok: true, note: null }, stats: {},
  profiles: [], files: [{ id: 'file:11', name: 'a.zip', kind: 'other', size: 5 }, { id: 'file:7633413', name: 'benchy.stl', kind: 'stl', size: 100 }],
  comments_preview: [], tags: [], paid: false, stale: false, source: { site: 'thingiverse', url: 'https://www.thingiverse.com/thing:1', id: '1' }, ...over,
})

let keyless = false
const fake = (_method: string, path: string, _body: any) => {
  const clean = path.split('?')[0]
  if (clean === '/v1/sites') return { status: 200, body: home(keyless ? 'Thingiverse is not set up yet.' : null) }
  if (clean.startsWith('/v1/sites/thingiverse') && keyless) return { status: 503, body: { error: 'Thingiverse is not set up in this hub yet.', fallback_url: 'https://www.thingiverse.com/' } }
  if (clean === '/v1/sites/recent') return { status: 200, body: { items: [] } }
  if (clean === '/v1/sites/thingiverse/browse') return { status: 200, body: tvBrowse }
  if (clean === '/v1/sites/thingiverse/models') return { status: 200, body: { items: [card('1'), card('2')], cursor: null } }
  if (clean === '/v1/sites/thingiverse/models/1') return { status: 200, body: tvPage() }
  if (clean === '/v1/sites/thingiverse/models/1/add') return { status: 200, body: { item: { id: 'lib1' } } }
  if (clean === '/v1/sites/thingiverse/designers/ann_maker') return { status: 200, body: { items: [card('3')], cursor: null } }
  if (clean.endsWith('/fits')) return { status: 422, body: {} }
  if (clean.endsWith('/comments')) return { status: 200, body: { items: [], cursor: null } }
  return { status: 404, body: {} }
}
const mount = () => render(<Sites onBack={vi.fn()} onOpenModel={vi.fn()} onOpenLibrary={vi.fn()} />)
const sitesCalls = () => calls.filter((c) => c.cmd === 'sites_call').map((c) => `${c.args.method} ${c.args.path}`)

beforeEach(() => {
  globalThis.localStorage?.clear?.()
  calls.length = 0
  keyless = false
  forgetFits()
  hub = fake
})
afterEach(() => cleanup())

describe('Thingiverse, pure parts', () => {
  it('is an accepted site, remembered as the last site, and has no Mine lists', () => {
    expect(SITE_IDS).toContain('thingiverse')
    expect(isSiteId('thingiverse')).toBe(true)
    expect(isSiteId('cults3d')).toBe(false)
    expect(lastSite({ getItem: () => 'thingiverse' })).toBe('thingiverse')
    expect(lastSite({ getItem: () => 'nonsense' })).toBe('makerworld')
    expect(hasMineLists('thingiverse')).toBe(false)
    expect(hasMineLists('printables')).toBe(false)
    expect(hasMineLists('makerworld')).toBe(true)
  })
  it('opens on popular, newest and featured before the hub answers', () => {
    expect(STATIC_BROWSE.thingiverse.chips.map((c) => c.id)).toEqual(['popular', 'newest', 'featured'])
    expect(defaultFeedPath('thingiverse', STATIC_BROWSE.thingiverse)).toBe('/v1/sites/thingiverse/models?chip=popular&sort=popular')
  })
  it('sends the Featured tag as tag=featured', () => {
    const f = emptyFilters()
    f.lists = { tag: ['featured'] }
    expect(modelsQuery({ q: '', chip: 'newest', sort: 'newest', cursor: null, filters: f }, tvBrowse.filters as any)).toBe('chip=newest&sort=newest&tag=featured')
  })
  it('with no profiles, adds the .stl file (file_id, never profile_id)', () => {
    expect(bestChoice(tvPage() as unknown as ModelPage)).toEqual({ file_id: 'file:7633413' })
    expect(bestChoice(tvPage({ files: [{ id: 'file:9', name: 'x.zip', kind: 'other', size: 1 }] }) as unknown as ModelPage)).toEqual({ file_id: 'file:9' })
  })
  it('a username is a designer id; a missing one is not a page', () => {
    expect(hasDesignerPage({ id: 'ann_maker' })).toBe(true)
    expect(hasDesignerPage({ id: null })).toBe(false)
    expect(hasDesignerPage({ id: '' })).toBe(false)
  })
  it('a 503 with fallback_url is an unavailable answer carrying the site page', () => {
    expect(interpret(503, { error: 'Not set up.', fallback_url: 'https://www.thingiverse.com/' }, 'Thingiverse')).toEqual({ kind: 'unavailable', sentence: 'Not set up.', fallbackUrl: 'https://www.thingiverse.com/' })
  })
})

describe('Thingiverse screens', () => {
  const pick = async () => {
    mount()
    fireEvent.click(await screen.findByRole('button', { name: 'Thingiverse' }))
  }

  it('lists three sites, browses Thingiverse, and shows no Mine row', async () => {
    await pick()
    expect(await screen.findAllByTestId('sites-card')).toHaveLength(2)
    expect(screen.getByRole('button', { name: 'Featured' })).toBeTruthy()
    expect(screen.queryByTestId('sites-mine-row')).toBeNull()
    expect(sitesCalls().some((c) => c.startsWith('GET /v1/sites/thingiverse/models?') && c.includes('chip=popular'))).toBe(true)
  })

  it('opens a model by number, offers its file, and adds with file_id', async () => {
    await pick()
    fireEvent.click((await screen.findAllByTestId('sites-card'))[0])
    await screen.findByTestId('sites-model')
    expect(screen.getByTestId('sites-attribution').textContent).toBe('by Ann on Thingiverse')
    fireEvent.click(screen.getByRole('button', { name: /Add to Library/ }))
    await waitFor(() => expect(calls.some((c) => c.cmd === 'sites_call' && c.args.method === 'POST' && c.args.path === '/v1/sites/thingiverse/models/1/add')).toBe(true))
    const add = calls.find((c) => c.cmd === 'sites_call' && c.args.path.endsWith('/add'))!
    expect(add.args.body).toEqual({ file_id: 'file:7633413' })
  })

  it('opens the designer page by username', async () => {
    await pick()
    fireEvent.click((await screen.findAllByTestId('sites-card'))[0])
    fireEvent.click(await screen.findByTestId('sites-designer'))
    await screen.findByTestId('sites-designer-page')
    expect(sitesCalls()).toContain('GET /v1/sites/thingiverse/designers/ann_maker')
  })

  it('an account the site did not name is plain text, not a button to a page that cannot open', async () => {
    const base = fake
    hub = (m, path, b) => (path.split('?')[0] === '/v1/sites/thingiverse/models/1' ? { status: 200, body: tvPage({ designer: { id: null, name: 'Someone', avatar: null } }) } : base(m, path, b))
    await pick()
    fireEvent.click((await screen.findAllByTestId('sites-card'))[0])
    await screen.findByTestId('sites-model')
    expect(screen.queryByTestId('sites-designer')).toBeNull()
    expect(screen.getByTestId('sites-designer-plain').textContent).toContain('Someone')
  })

  it('with no app key at the hub: a sentence and the Thingiverse website, never a key prompt', async () => {
    keyless = true
    await pick()
    const sentence = await screen.findByTestId('sites-problem-sentence')
    expect(sentence.textContent).toContain('not set up')
    expect(screen.queryByText(/key|token|sign in/i)).toBeNull()
    fireEvent.click(screen.getByTestId('sites-open-site'))
    await waitFor(() => expect(calls.some((c) => c.cmd === 'open_in_browser' && c.args.url === 'https://www.thingiverse.com/')).toBe(true))
  })
})

import { ONLINE_MODELS_BLURB } from '../sitesLogic'
describe('the Make screen row', () => {
  // MUTATION: drop a site from the blurb.
  it('names every site the online browser opens', () => {
    for (const name of ['MakerWorld', 'Printables', 'Thingiverse', 'MyMiniFactory']) expect(ONLINE_MODELS_BLURB).toContain(name)
  })
})
