// MakerWorld and Printables as native screens (Make > Browse). The hub is replaced by a fake that answers /v1/sites routes.
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const calls: { cmd: string; args: any }[] = []
let hub: (method: string, path: string, body: any) => { status: number; body: unknown } = () => ({ status: 404, body: {} })
let library: any[] = []
// The shared AddTo's commands (queues and lists), answered per test.
let shared: Record<string, (args: any) => unknown> = {}
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args?: any) => {
    calls.push({ cmd, args })
    if (cmd === 'sites_call') return hub(args.method, args.path, args.body)
    if (cmd === 'open_in_browser') return undefined
    if (cmd === 'modelwork_library') return { countText: '', models: library, stepFiles: [], designs: [], othersNote: null, unreadableNote: null, empty: null }
    if (shared[cmd]) return shared[cmd](args)
    throw new Error(`unexpected command ${cmd}`)
  },
}))

import Sites from '../Sites'
import { forgetFits } from '../Fits'

const homeAnswer = {
  sites: [
    { site: 'makerworld', title: 'MakerWorld', native: true, why_not: null, signed_in: null, web_url: 'https://makerworld.com/en' },
    { site: 'printables', title: 'Printables', native: true, why_not: null, signed_in: null, web_url: 'https://www.printables.com' },
  ],
  my_printers: [{ id: 'sv08max', name: 'SV08 Max', nozzle_mm: 0.4, makerworld: null, printables: '790' }],
  my_filaments: [{ material: 'PLA', colour: '#FFFFFF', printer_id: 'sv08max' }],
}
const browseAnswer = (filters: any[] = []) => ({
  chips: [
    { id: 'trending', title: 'Trending', kind: 'feed' },
    { id: 'laser', title: 'Laser & Cut', kind: 'category' },
    { id: 'toys', title: 'Toys', kind: 'category' },
  ],
  sorts: [{ id: 'hotScore', title: 'Trending' }, { id: 'newUploads', title: 'Newest' }],
  filters,
})
const card = (id: string) => ({ site: 'makerworld', id, title: `Model ${id}`, url: `https://makerworld.com/en/models/${id}`, image: 'https://cdn.example/a.jpg', designer: { id: 'd1', name: 'Ann', avatar: null }, likes: 12, downloads: 3, prints: null, rating: null, multicolour: null, paid: false, badges: [] })
const modelPage = (over: any = {}) => ({
  site: 'makerworld', id: '1', title: 'Dragon Wing', url: 'https://makerworld.com/en/models/1',
  images: [{ url: 'https://cdn.example/1.jpg', thumb: 'https://cdn.example/1t.jpg' }, { url: 'https://cdn.example/2.jpg', thumb: 'https://cdn.example/2t.jpg' }],
  designer: { id: 'd1', name: 'Ann', avatar: null, url: 'https://makerworld.com/en/u/ann' },
  description: [{ type: 'p', text: 'Hello' }],
  licence: { code: 'BY', name: 'Attribution', commercial_ok: true, remix_ok: true, note: null },
  stats: { likes: 5, downloads: 9, prints: 2, makes: 1, rating: 4.5, ratings: 2, comments: 1 },
  profiles: [{ id: 'p1', title: '0.4 nozzle, PLA', printer: 'SV08 Max', nozzle_mm: 0.4, seconds: 3600, grams: 40, plates: 1, colours: [{ material: 'PLA', colour: '#fff' }], needs_ams: false, matches: { printer_id: 'sv08max', filament: true } }],
  files: [], comments_preview: [{ id: 'c1', author: { name: 'Bob', avatar: null }, text: 'Nice', rating: 5, is_make: false, images: [], created: '2026-10-01' }],
  tags: [], paid: false, stale: false, source: { site: 'makerworld', url: 'https://makerworld.com/en/models/1', id: '1' }, ...over,
})

const baseHub = (extra: Record<string, (m: string, b: any) => { status: number; body: unknown }> = {}, filters: any[] = []) =>
  (method: string, path: string, body: any) => {
    const clean = path.split('?')[0]
    if (extra[clean]) return extra[clean](method, body)
    if (clean === '/v1/sites') return { status: 200, body: homeAnswer }
    if (clean.endsWith('/browse')) return { status: 200, body: browseAnswer(filters) }
    if (clean.endsWith('/models')) return { status: 200, body: { items: [card('1'), card('2')], cursor: null, total: 2, stale: false } }
    if (clean === '/v1/sites/recent') return { status: 200, body: { items: [card('9')] } }
    if (clean.endsWith('/models/1')) return { status: 200, body: modelPage() }
    return { status: 404, body: {} }
  }

const onOpenModel = vi.fn()
const onOpenLibrary = vi.fn()
const onBack = vi.fn()
const mount = () => render(<Sites onBack={onBack} onOpenModel={onOpenModel} onOpenLibrary={onOpenLibrary} />)

beforeEach(() => {
  // The screen keeps the last first page of the default feed in localStorage and draws it at once (sitesFeed.ts readPage),
  // and a failed refresh then shows that saved page instead of an error. jsdom's localStorage lives for the whole file, so
  // without this an earlier test's page leaks into "an error is a sentence...", which then never shows its sentence. It
  // passed on the Mac only because which feed path got saved first depended on timing (failed twice on the Windows runner,
  // runs 40000788868 and 40018654046).
  globalThis.localStorage?.clear?.()
  calls.length = 0
  library = []
  shared = {}
  forgetFits()
  onOpenModel.mockReset()
  onOpenLibrary.mockReset()
  hub = baseHub()
})
afterEach(() => cleanup())

const openFirstModel = async () => {
  mount()
  const cards = await screen.findAllByTestId('sites-card')
  fireEvent.click(cards[0])
  await screen.findByTestId('sites-model')
}

describe('browse', () => {
  it('is titled Online models and reopens on the site he used last (MakerWorld the first time)', async () => {
    const mem = new Map<string, string>()
    vi.stubGlobal('localStorage', { getItem: (k: string) => mem.get(k) ?? null, setItem: (k: string, v: string) => void mem.set(k, v) })
    const first = mount()
    expect(await screen.findByRole('heading', { name: 'Online models' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'MakerWorld' }).getAttribute('aria-pressed')).toBe('true')
    fireEvent.click(screen.getByRole('button', { name: 'Printables' }))
    first.unmount()
    mount()
    await screen.findByRole('heading', { name: 'Online models' })
    expect(screen.getByRole('button', { name: 'Printables' }).getAttribute('aria-pressed')).toBe('true')
    vi.unstubAllGlobals()
  })

  it('shows the grid, his interests without Laser & Cut, and the sort menu', async () => {
    mount()
    expect(await screen.findAllByTestId('sites-card')).toHaveLength(2)
    expect(screen.getByRole('button', { name: 'Toys' })).toBeTruthy()
    expect(screen.queryByText('Laser & Cut')).toBeNull()
    expect(screen.getByLabelText('Sort')).toBeTruthy()
  })

  it('builds the filter drawer from the schema only: an absent filter is not rendered', async () => {
    hub = baseHub({}, [
      { id: 'licence', title: 'Licence', kind: 'chips', options: [{ id: 'BY', title: 'BY' }] },
      { id: 'time', title: 'Print time', kind: 'range', min: 0, max: 600, unit: 'min' },
    ])
    mount()
    await screen.findAllByTestId('sites-card')
    fireEvent.click(screen.getByTestId('sites-filters-open'))
    const drawer = await screen.findByTestId('sites-filters')
    expect(within(drawer).getByTestId('filter-licence')).toBeTruthy()
    expect(within(drawer).getByTestId('filter-time')).toBeTruthy()
    expect(within(drawer).queryByTestId('filter-nozzle')).toBeNull()
    expect(within(drawer).queryByTestId('filter-colour')).toBeNull()
    expect(within(drawer).queryByTestId('filter-filament')).toBeNull()
    // And no quick toggle for a filter the site cannot do.
    expect(screen.queryByText('On my printers')).toBeNull()
    expect(screen.queryByText('My filament')).toBeNull()
  })

  it('Confirm sends the chosen filters in the query; Reset clears them', async () => {
    hub = baseHub({}, [{ id: 'licence', title: 'Licence', kind: 'chips', options: [{ id: 'CC0', title: 'CC0' }, { id: 'BY', title: 'BY' }] }])
    mount()
    await screen.findAllByTestId('sites-card')
    fireEvent.click(screen.getByTestId('sites-filters-open'))
    const drawer = await screen.findByTestId('sites-filters')
    fireEvent.click(within(drawer).getByRole('button', { name: 'CC0' }))
    fireEvent.click(within(drawer).getByRole('button', { name: 'BY' }))
    fireEvent.click(within(drawer).getByRole('button', { name: 'Confirm' }))
    await waitFor(() => expect(calls.some((c) => c.cmd === 'sites_call' && c.args.path.includes('licence=CC0,BY'))).toBe(true))
    fireEvent.click(screen.getByTestId('sites-filters-open'))
    fireEvent.click(within(await screen.findByTestId('sites-filters')).getByRole('button', { name: 'Reset' }))
    fireEvent.click(within(screen.getByTestId('sites-filters')).getByRole('button', { name: 'Confirm' }))
    await waitFor(() => expect(calls.filter((c) => c.cmd === 'sites_call' && /\/models\?/.test(c.args.path)).pop()!.args.path).not.toContain('licence='))
  })

  it('"On my printers" sends his printer ids and the hub notes sentence is shown', async () => {
    hub = baseHub(
      { '/v1/sites/makerworld/models': () => ({ status: 200, body: { items: [card('1')], cursor: null, notes: ['MakerWorld has no SV08 Max profiles; showing models with a print profile PrinterPilot can adapt.'] } }) },
      [{ id: 'printers', title: 'My printers', kind: 'printers' }],
    )
    mount()
    await screen.findAllByTestId('sites-card')
    // The site lists printers but no filament filter (MakerWorld signed out): only the printers toggle exists.
    expect(screen.queryByText('My filament')).toBeNull()
    expect(screen.queryByText('Has a ready-made print file')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'On my printers' }))
    await waitFor(() => expect(calls.some((c) => c.cmd === 'sites_call' && c.args.path.includes('printers=sv08max'))).toBe(true))
    expect((await screen.findByTestId('sites-notes')).textContent).toContain('MakerWorld has no SV08 Max profiles')
  })

  it('"My filament" appears only when the site lists a filament filter, and sends the mode', async () => {
    hub = baseHub({}, [{ id: 'filament', title: 'My filament', kind: 'filament' }])
    mount()
    await screen.findAllByTestId('sites-card')
    expect(screen.queryByText('On my printers')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'My filament' }))
    await waitFor(() => expect(calls.some((c) => c.cmd === 'sites_call' && c.args.path.includes('my_filament=material'))).toBe(true))
  })

  it('loads the next page when the end of the grid scrolls into view', async () => {
    let seen: ((e: any[]) => void) | null = null
    vi.stubGlobal('IntersectionObserver', class { constructor(cb: any) { seen = cb } observe() {} disconnect() {} })
    hub = baseHub({
      '/v1/sites/makerworld/models': () => {
        const next = calls.some((c) => c.cmd === 'sites_call' && c.args.path.includes('cursor=c2'))
        return { status: 200, body: next ? { items: [card('3')], cursor: null } : { items: [card('1'), card('2')], cursor: 'c2' } }
      },
    })
    mount()
    await screen.findAllByTestId('sites-card')
    await waitFor(() => expect(seen).not.toBeNull())
    seen!([{ isIntersecting: true }])
    await waitFor(() => expect(screen.getAllByTestId('sites-card')).toHaveLength(3))
    vi.unstubAllGlobals()
  })

  it('an error is a sentence plus "Open on MakerWorld", and shows recently viewed models', async () => {
    hub = baseHub({ '/v1/sites/makerworld/models': () => ({ status: 503, body: { error: 'MakerWorld asked us to slow down.', fix: 'Try again later.', fallback_url: 'https://makerworld.com/en' } }) })
    mount()
    expect((await screen.findByTestId('sites-problem-sentence')).textContent).toBe('MakerWorld asked us to slow down. Try again later.')
    fireEvent.click(screen.getByTestId('sites-open-site'))
    await waitFor(() => expect(calls.find((c) => c.cmd === 'open_in_browser')?.args.url).toBe('https://makerworld.com/en'))
    expect(await screen.findByTestId('sites-recent')).toBeTruthy()
  })
})

describe('fits your printers', () => {
  const fitsAnswer = {
    printers: [
      { printer_id: 'sv08max', name: 'SV08 Max', verdict: 'fits', copies: 2, basis: 'Fits the bed twice.' },
      { printer_id: 'a1', name: 'A1', verdict: 'too_big', copies: null, basis: 'It is 300 mm wide; the A1 bed is 256 mm.' },
      { printer_id: 'u1', name: 'U1', verdict: 'unknown', copies: null, basis: 'No size in the file.' },
    ],
    headline: 'Fits your SV08 Max',
  }

  it('asks after the page is up, shows a spinner, then a badge per printer', async () => {
    hub = baseHub({ '/v1/sites/makerworld/models/1/fits': () => ({ status: 200, body: fitsAnswer }) })
    await openFirstModel()
    await waitFor(() => expect(screen.getByTestId('fit-fits').textContent).toBe('Fits SV08 Max (2 at once)'))
    expect(screen.getByTestId('fit-too_big').textContent).toContain('It is 300 mm wide; the A1 bed is 256 mm.')
    expect(screen.getByTestId('fit-unknown').textContent).toBe('U1: not sure')
    expect(screen.queryByTestId('sites-fits-loading')).toBeNull()
    // The fits call came after the model page call.
    const paths = calls.filter((c) => c.cmd === 'sites_call').map((c) => c.args.path)
    expect(paths.indexOf('/v1/sites/makerworld/models/1/fits')).toBeGreaterThan(paths.indexOf('/v1/sites/makerworld/models/1'))
  })

  it('shows a spinner while the answer is pending', async () => {
    let release: (v: any) => void = () => {}
    const pending = new Promise((r) => (release = r))
    hub = baseHub({ '/v1/sites/makerworld/models/1/fits': () => pending as any })
    await openFirstModel()
    expect(await screen.findByTestId('sites-fits-loading')).toBeTruthy()
    release({ status: 200, body: fitsAnswer })
    await screen.findByTestId('fit-fits')
    expect(screen.queryByTestId('sites-fits-loading')).toBeNull()
  })

  it('the page stands when the fits call fails', async () => {
    hub = baseHub({ '/v1/sites/makerworld/models/1/fits': () => ({ status: 500, body: {} }) })
    await openFirstModel()
    await waitFor(() => expect(screen.queryByTestId('sites-fits-loading')).toBeNull())
    expect(screen.queryByTestId('fit-fits')).toBeNull()
    expect(screen.getByTestId('sites-print-this')).toBeTruthy()
  })

  it('a MakerWorld profile lists every printer it fits; a card says Fits your printers only when the hub says so', async () => {
    const page = modelPage()
    page.profiles[0].matches = { printer_id: 'sv08max', filament: true, fits: ['sv08max', 'u1'] } as any
    hub = baseHub({
      '/v1/sites/makerworld/models/1': () => ({ status: 200, body: page }),
      '/v1/sites/makerworld/models': () => ({ status: 200, body: { items: [{ ...card('1'), fits: ['sv08max'] }, { ...card('2'), fits: null }], cursor: null } }),
    })
    mount()
    const tiles = await screen.findAllByTestId('sites-card')
    expect(screen.getAllByTestId('card-fits')).toHaveLength(1)
    expect(within(tiles[0]).getByTestId('card-fits').textContent).toBe('Fits your printers')
    fireEvent.click(tiles[0])
    await screen.findByTestId('sites-model')
    expect(screen.getAllByTestId('match-printer').map((e) => e.textContent)).toEqual(['Fits your SV08 Max', 'Fits your printer'])
  })
})

describe('Printables toggles', () => {
  it('has "Has a ready-made print file" (not On my printers) and sends ready_file=1', async () => {
    hub = baseHub({}, [{ id: 'ready_file', title: 'Has a ready-made print file', kind: 'toggle', options: [] }])
    mount()
    await screen.findAllByTestId('sites-card')
    expect(screen.queryByText('On my printers')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Has a ready-made print file' }))
    await waitFor(() => expect(calls.some((c) => c.cmd === 'sites_call' && /[?&]ready_file=1(&|$)/.test(c.args.path))).toBe(true))
    fireEvent.click(screen.getByRole('button', { name: 'Has a ready-made print file' }))
    await waitFor(() => expect(calls.filter((c) => c.cmd === 'sites_call' && /\/models\?|\/models$/.test(c.args.path)).pop()!.args.path).not.toContain('ready_file'))
  })

  it('the drawer shows the toggle as a pressable control (not an empty box) and Confirm sends ready_file=1', async () => {
    hub = baseHub({}, [{ id: 'ready_file', title: 'Has a ready-made print file', kind: 'toggle', options: [] }])
    mount()
    await screen.findAllByTestId('sites-card')
    fireEvent.click(screen.getByTestId('sites-filters-open'))
    const drawer = await screen.findByTestId('sites-filters')
    const btn = within(drawer).getByRole('button', { name: 'Has a ready-made print file' })
    expect(btn.getAttribute('aria-pressed')).toBe('false')
    fireEvent.click(btn)
    expect(btn.getAttribute('aria-pressed')).toBe('true')
    fireEvent.click(within(drawer).getByRole('button', { name: 'Confirm' }))
    await waitFor(() => expect(calls.some((c) => c.cmd === 'sites_call' && /[?&]ready_file=1(&|$)/.test(c.args.path))).toBe(true))
  })

  it('does not show the toggle when the site does not list it', async () => {
    mount()
    await screen.findAllByTestId('sites-card')
    expect(screen.queryByText('Has a ready-made print file')).toBeNull()
  })
})

describe('model page', () => {
  it('shows attribution, the licence and no banner when commercial use is fine', async () => {
    await openFirstModel()
    expect(screen.getByTestId('sites-attribution').textContent).toBe('by Ann on MakerWorld')
    expect(screen.getByTestId('sites-licence-badge').textContent).toBe('BY')
    expect(screen.queryByTestId('sites-nc-banner')).toBeNull()
    expect(screen.getByTestId('match-printer').textContent).toBe('Fits your SV08 Max')
    expect(screen.getByTestId('match-filament').textContent).toBe('Uses your PLA')
  })

  it('shows the amber banner when the licence is not for commercial use', async () => {
    hub = baseHub({ '/v1/sites/makerworld/models/1': () => ({ status: 200, body: modelPage({ licence: { code: 'BY-NC', name: 'Attribution NonCommercial', commercial_ok: false, remix_ok: true, note: 'Not for commercial use.' } }) }) })
    await openFirstModel()
    expect(screen.getByTestId('sites-nc-banner').textContent).toContain('Not for commercial use')
    expect(screen.getByTestId('sites-attribution').textContent).toBe('by Ann on MakerWorld')
  })

  it('renders a description containing script text as text, never as markup', async () => {
    hub = baseHub({ '/v1/sites/makerworld/models/1': () => ({ status: 200, body: modelPage({ description: [{ type: 'p', text: '<script>window.__pwned = 1</script><b>bold</b>' }] }) }) })
    await openFirstModel()
    const d = screen.getByTestId('sites-description')
    expect(d.textContent).toContain('<script>window.__pwned = 1</script>')
    expect(d.querySelector('script')).toBeNull()
    expect(d.querySelector('b')).toBeNull()
    expect((window as any).__pwned).toBeUndefined()
  })

  it('Print this adds the best profile, then opens the new Library model in Make', async () => {
    let posted: any = null
    library = [{ id: 'lib7', name: 'Dragon Wing.3mf', format: '3MF', detail: '', problem: null, path: '/lib/Dragon Wing.3mf' }]
    hub = baseHub({
      '/v1/sites/makerworld/models/1/add': (_m, b) => {
        posted = b
        return { status: 201, body: { item: { id: 'lib7' } } }
      },
    })
    await openFirstModel()
    fireEvent.click(screen.getByTestId('sites-print-this'))
    await waitFor(() => expect(onOpenModel).toHaveBeenCalledTimes(1))
    expect(posted).toEqual({ profile_id: 'p1' })
    expect(onOpenModel.mock.calls[0][0].id).toBe('lib7')
    expect(calls.some((c) => c.cmd === 'sites_call' && c.args.method === 'POST' && !c.args.path.endsWith('/measure'))).toBe(true)
  })

  it('Print this on a non-commercial model asks first, and adds nothing until Continue', async () => {
    library = [{ id: 'lib7', name: 'x', format: '3MF', detail: '', problem: null, path: '' }]
    hub = baseHub({
      '/v1/sites/makerworld/models/1': () => ({ status: 200, body: modelPage({ licence: { code: 'BY-NC', name: 'NC', commercial_ok: false, remix_ok: true, note: null } }) }),
      '/v1/sites/makerworld/models/1/add': () => ({ status: 201, body: { item: { id: 'lib7' } } }),
    })
    await openFirstModel()
    fireEvent.click(screen.getByTestId('sites-print-this'))
    const ask = await screen.findByTestId('sites-nc-confirm')
    expect(ask.textContent).toContain('For personal prints only. Continue?')
    expect(calls.some((c) => c.cmd === 'sites_call' && c.args.method === 'POST' && !c.args.path.endsWith('/measure'))).toBe(false)
    fireEvent.click(within(ask).getByRole('button', { name: 'Continue' }))
    await waitFor(() => expect(onOpenModel).toHaveBeenCalled())
  })

  it('Add to Library adds without opening Make', async () => {
    hub = baseHub({ '/v1/sites/makerworld/models/1/add': () => ({ status: 201, body: { item: { id: 'lib7' } } }) })
    await openFirstModel()
    fireEvent.click(screen.getByTestId('sites-add-library'))
    expect((await screen.findByTestId('sites-added')).textContent).toContain('Added to your Library')
    expect(onOpenModel).not.toHaveBeenCalled()
  })

  it('a 409 fetch_via_client from a site this Mac has no session for is a plain sentence with Open on the site, not a dead end', async () => {
    hub = baseHub({ '/v1/sites/makerworld/models/1/add': () => ({ status: 409, body: { fetch_via_client: { site: 'thingiverse', origin: 'https://www.thingiverse.com', method: 'GET', path: '/api/x' }, kind: 'download' } }) })
    await openFirstModel()
    fireEvent.click(screen.getByTestId('sites-print-this'))
    const sentence = await screen.findByTestId('sites-problem-sentence')
    expect(sentence.textContent).toBe('MakerWorld only gives this to a signed-in account. Open it on MakerWorld.')
    expect(calls.some((c) => c.cmd === 'site_session_fetch')).toBe(false)
    expect(onOpenModel).not.toHaveBeenCalled()
    fireEvent.click(within(screen.getByTestId('sites-problem')).getByRole('button', { name: 'Open on MakerWorld' }))
    await waitFor(() => expect(calls.find((c) => c.cmd === 'open_in_browser')?.args.url).toBe('https://makerworld.com/en/models/1'))
  })
})

// MAKERWORLD DOWNLOADS ON THE MAC. The hub's 409 `fetch_via_client` (kind download) is answered in the customer's own MakerWorld session
// on this Mac, exactly as the phone's `SiteSession.makerWorldDownloadURL` does, and /add is asked once more with `download_url`. Signed
// out: a Sign in button. The web views are not exercised (they need a window and a real sign-in); the Tauri commands are fakes.
describe('MakerWorld downloads in the Mac session', () => {
  const F3MF = '/api/v1/design-service/instance/p1/f3mf?type=download'
  const SIGNED = 'https://makerworld.bblmw.com/makerworld/model/x/p1.3mf?exp=1&key=sig'
  const viaBody = { fetch_via_client: { site: 'makerworld', origin: 'https://makerworld.com', method: 'GET', path: F3MF }, kind: 'download', context: { model_id: '1', profile_id: 'p1' } }
  const adds = () => calls.filter((c) => c.cmd === 'sites_call' && c.args.method === 'POST' && c.args.path.endsWith('/add'))
  const sessionFetches = () => calls.filter((c) => c.cmd === 'site_session_fetch')
  let signedIn = false
  // The hub as it is: 409 without a link, the item once the link comes back (it checks the host itself).
  const addHub = (extra: Record<string, (m: string, b: any) => { status: number; body: unknown }> = {}) =>
    baseHub({
      '/v1/sites/makerworld/models/1/add': (_m, b) => (b?.download_url ? { status: 201, body: { item: { id: 'lib7' } } } : { status: 409, body: viaBody }),
      ...extra,
    })
  const sessionAnswers = (answer: () => unknown) => {
    shared.site_session_fetch = () => answer()
    shared.site_sign_in = () => {
      signedIn = true
      return undefined
    }
  }
  beforeEach(() => {
    signedIn = false
  })

  // MUTATION: revert addToLibrary to return the 409 as-is, and this shows the old sentence and never opens Make.
  it('Print this, signed in: the link is fetched in the Mac session and /add is asked once more with it', async () => {
    library = [{ id: 'lib7', name: 'Dragon Wing', format: '3MF', detail: '', problem: null, path: '' }]
    sessionAnswers(() => ({ status: 200, type: 'application/json', text: JSON.stringify({ name: 'p1.3mf', url: SIGNED }) }))
    hub = addHub()
    await openFirstModel()
    fireEvent.click(screen.getByTestId('sites-print-this'))
    await waitFor(() => expect(onOpenModel).toHaveBeenCalledTimes(1))
    expect(onOpenModel.mock.calls[0][0].id).toBe('lib7')
    expect(sessionFetches()).toHaveLength(1)
    expect(sessionFetches()[0].args).toEqual({ site: 'makerworld', origin: 'https://makerworld.com', method: 'GET', path: F3MF, body: null })
    expect(adds().map((c) => c.args.body)).toEqual([{ profile_id: 'p1' }, { profile_id: 'p1', download_url: SIGNED }])
    expect(calls.some((c) => c.cmd === 'site_sign_in')).toBe(false)
  })

  // MUTATION: drop the normalise fallback and a wrapped answer becomes "didn't give a file".
  it('a wrapped answer goes to the hub normalise (kind download, the hub context) for the link', async () => {
    sessionAnswers(() => ({ status: 200, type: 'application/json', text: JSON.stringify({ data: { url: SIGNED } }) }))
    hub = addHub({ '/v1/sites/makerworld/normalise': () => ({ status: 200, body: { download_url: SIGNED, name: null } }) })
    await openFirstModel()
    fireEvent.click(screen.getByTestId('sites-add-library'))
    expect((await screen.findByTestId('sites-added')).textContent).toContain('Added to your Library')
    const norm = calls.find((c) => c.cmd === 'sites_call' && c.args.path === '/v1/sites/makerworld/normalise')!
    expect(norm.args.body).toEqual({ kind: 'download', payload: { data: { url: SIGNED } }, context: { model_id: '1', profile_id: 'p1' } })
    expect(adds()[1].args.body).toEqual({ profile_id: 'p1', download_url: SIGNED })
  })

  // MUTATION: render a signIn result without the button (or keep the old "use your iPhone" sentence).
  it('signed out: never "use your iPhone"; a Sign in to MakerWorld button opens the sign-in, then the add goes through', async () => {
    sessionAnswers(() => (signedIn ? { status: 200, type: 'application/json', text: JSON.stringify({ url: SIGNED }) } : { status: 401, type: 'application/json', text: '{"code":1}' }))
    hub = addHub()
    await openFirstModel()
    fireEvent.click(screen.getByTestId('sites-add-library'))
    const sentence = await screen.findByTestId('sites-problem-sentence')
    expect(sentence.textContent).toBe('MakerWorld only lets a signed-in account download. Sign in to MakerWorld once here and PrinterPilot adds the file.')
    expect(screen.getByTestId('sites-problem').textContent).not.toContain('iPhone')
    // Signed out, the hub is asked only the once: no download_url was sent.
    expect(adds()).toHaveLength(1)
    const button = within(screen.getByTestId('sites-problem')).getByRole('button', { name: 'Sign in to MakerWorld' })
    expect(within(screen.getByTestId('sites-problem')).getByRole('button', { name: 'Open on MakerWorld' })).toBeTruthy()
    fireEvent.click(button)
    expect((await screen.findByTestId('sites-added')).textContent).toContain('Added to your Library')
    expect(calls.filter((c) => c.cmd === 'site_sign_in').map((c) => c.args)).toEqual([{ site: 'makerworld' }])
    expect(adds().map((c) => c.args.body)).toEqual([{ profile_id: 'p1' }, { profile_id: 'p1' }, { profile_id: 'p1', download_url: SIGNED }])
  })

  it('a bot-check page (not data) is a sign-in too, never a failed add', async () => {
    sessionAnswers(() => ({ status: 200, type: 'text/html', text: '<html>Just a moment...</html>' }))
    hub = addHub()
    await openFirstModel()
    fireEvent.click(screen.getByTestId('sites-print-this'))
    expect(await within(await screen.findByTestId('sites-problem')).findByRole('button', { name: 'Sign in to MakerWorld' })).toBeTruthy()
    expect(onOpenModel).not.toHaveBeenCalled()
  })

  // MUTATION: loop on viaClient and this asks the hub (and MakerWorld) again and again.
  it('a hub that asks again after the link is a sentence, never a second round', async () => {
    sessionAnswers(() => ({ status: 200, type: 'application/json', text: JSON.stringify({ url: SIGNED }) }))
    hub = baseHub({ '/v1/sites/makerworld/models/1/add': () => ({ status: 409, body: viaBody }) })
    await openFirstModel()
    fireEvent.click(screen.getByTestId('sites-print-this'))
    expect((await screen.findByTestId('sites-problem-sentence')).textContent).toBe('MakerWorld wants this fetched again, which this app does not do twice.')
    expect(sessionFetches()).toHaveLength(1)
    expect(adds()).toHaveLength(2)
  })

  it('MakerWorld down or offline is a sentence, not a sign-in', async () => {
    sessionAnswers(() => ({ status: 0, type: '', text: '', error: 'TypeError: Load failed' }))
    hub = addHub()
    await openFirstModel()
    fireEvent.click(screen.getByTestId('sites-print-this'))
    expect((await screen.findByTestId('sites-problem-sentence')).textContent).toBe("MakerWorld didn't load. Check this computer's connection.")
    expect(within(screen.getByTestId('sites-problem')).queryByRole('button', { name: 'Sign in to MakerWorld' })).toBeNull()
    expect(adds()).toHaveLength(1)
  })

  // The card's right-click flow goes through the same add, and its sign-in retries the same add.
  it("a card's Add to Library signed out offers Sign in, and adds after it", async () => {
    sessionAnswers(() => (signedIn ? { status: 200, type: 'application/json', text: JSON.stringify({ url: SIGNED }) } : { status: 403, type: 'application/json', text: '{}' }))
    hub = addHub()
    mount()
    fireEvent.contextMenu((await screen.findAllByTestId('sites-card'))[0])
    fireEvent.click(within(await screen.findByTestId('sites-card-menu')).getByTestId('sites-card-menu-library'))
    fireEvent.click(await within(await screen.findByTestId('sites-problem')).findByRole('button', { name: 'Sign in to MakerWorld' }))
    expect((await screen.findByTestId('sites-card-flow-added')).textContent).toContain('Added Dragon Wing to your Library.')
  })
})

// Add to list / Add to queue: into the Library through the same /add, then the shared AddTo with that Library item.
describe('add to list and queue', () => {
  const lists = { notice: null, created: null, lists: [{ id: 'l-def', name: 'To print', isDefault: true, countText: 'Empty', items: [] }] }
  // The measure POST is a read-like question about the file, not an add: it is not counted here.
  const posts = () => calls.filter((c) => c.cmd === 'sites_call' && c.args.method === 'POST' && !c.args.path.endsWith('/measure'))
  const sharedHandlers = () => {
    shared = {
      lists_view: () => lists,
      lists_add_item: () => ({ ...lists, notice: 'Added to To print.' }),
      queue_choices: () => [{ id: 'q-all', name: 'All printers', feedsText: 'Feeds all printers' }],
      queue_add_item: () => ({ text: 'Added Dragon Wing to All printers.' }),
    }
  }
  const withAdd = (over: any = {}) =>
    baseHub({
      '/v1/sites/makerworld/models/1': () => ({ status: 200, body: modelPage(over) }),
      '/v1/sites/makerworld/models/1/add': () => ({ status: 201, body: { item: { id: 'lib7' } } }),
    })

  // MUTATION: hand AddTo the page's link instead of the Library item, or skip addToLibrary for a list.
  it('Add to list on the model page adds the best match to the Library, then puts THAT Library item on the list', async () => {
    sharedHandlers()
    hub = withAdd()
    await openFirstModel()
    fireEvent.click(screen.getByTestId('sites-more'))
    fireEvent.click(screen.getByTestId('sites-more-list'))
    fireEvent.click(await screen.findByTestId('sites-model-flow-addto-list-l-def'))
    await waitFor(() => expect(calls.some((c) => c.cmd === 'lists_add_item')).toBe(true))
    expect(posts()).toHaveLength(1)
    expect(posts()[0].args.body).toEqual({ profile_id: 'p1' })
    expect(calls.find((c) => c.cmd === 'lists_add_item')?.args).toEqual({ listId: 'l-def', source: { libraryId: 'lib7' } })
    expect((await screen.findByTestId('sites-model-flow-addto-said')).textContent).toBe('Added to To print.')
    expect(onOpenModel).not.toHaveBeenCalled()
  })

  // MUTATION: route the queue into Make (onOpenModel), or send the page's url instead of the Library id.
  it('Add to queue queues the Library item and never opens Make or slices', async () => {
    sharedHandlers()
    hub = withAdd()
    await openFirstModel()
    fireEvent.click(screen.getByTestId('sites-more'))
    fireEvent.click(screen.getByTestId('sites-more-queue'))
    fireEvent.click(await screen.findByTestId('sites-model-flow-addto-queue-q-all'))
    await waitFor(() => expect(calls.some((c) => c.cmd === 'queue_add_item')).toBe(true))
    expect(calls.find((c) => c.cmd === 'queue_add_item')?.args).toEqual({ source: { libraryId: 'lib7', queue: 'q-all' } })
    expect(onOpenModel).not.toHaveBeenCalled()
    expect(calls.some((c) => /slic/.test(c.cmd))).toBe(false)
  })

  // MUTATION: drop the licence check in SiteAddFlow's begin().
  it('a non-commercial model asks first, and adds nothing to the Library until Continue', async () => {
    sharedHandlers()
    hub = withAdd({ licence: { code: 'BY-NC', name: 'NC', commercial_ok: false, remix_ok: true, note: null } })
    await openFirstModel()
    fireEvent.click(screen.getByTestId('sites-more'))
    fireEvent.click(screen.getByTestId('sites-more-queue'))
    const ask = await screen.findByTestId('sites-model-flow-nc-confirm')
    expect(ask.textContent).toContain('For personal prints only. Continue?')
    expect(posts()).toHaveLength(0)
    expect(screen.queryByTestId('sites-model-flow-addto')).toBeNull()
    fireEvent.click(within(ask).getByRole('button', { name: 'Continue' }))
    expect(await screen.findByTestId('sites-model-flow-addto-queue-menu')).toBeTruthy()
    expect(posts()).toHaveLength(1)
  })

  // MUTATION: show AddTo even when the add failed.
  it('a failed add is a sentence with Open on MakerWorld, and no list is offered', async () => {
    sharedHandlers()
    // Signed out of MakerWorld on this Mac: the download hand-over is a sign-in, so nothing is added and no list is offered.
    shared.site_session_fetch = () => ({ status: 401, type: 'application/json', text: '{}' })
    hub = baseHub({ '/v1/sites/makerworld/models/1/add': () => ({ status: 409, body: { fetch_via_client: { site: 'makerworld', origin: 'https://makerworld.com', method: 'GET', path: '/api/f3mf' }, kind: 'download' } }) })
    await openFirstModel()
    fireEvent.click(screen.getByTestId('sites-more'))
    fireEvent.click(screen.getByTestId('sites-more-list'))
    expect((await screen.findByTestId('sites-problem-sentence')).textContent).toContain('MakerWorld only lets a signed-in account download.')
    expect(within(screen.getByTestId('sites-problem')).getByRole('button', { name: 'Sign in to MakerWorld' })).toBeTruthy()
    expect(within(screen.getByTestId('sites-problem')).getByRole('button', { name: 'Open on MakerWorld' })).toBeTruthy()
    expect(screen.queryByTestId('sites-model-flow-addto')).toBeNull()
  })

  // MUTATION: drop the card's onContextMenu, or skip reading the page (the card alone has no profile to add).
  it("a card's right-click menu reads the page, adds the best match, then offers the list", async () => {
    sharedHandlers()
    hub = withAdd()
    mount()
    const cards = await screen.findAllByTestId('sites-card')
    fireEvent.contextMenu(cards[0])
    const menu = await screen.findByTestId('sites-card-menu')
    fireEvent.click(within(menu).getByTestId('sites-card-menu-list'))
    fireEvent.click(await screen.findByTestId('sites-card-flow-addto-list-l-def'))
    await waitFor(() => expect(calls.find((c) => c.cmd === 'lists_add_item')?.args).toEqual({ listId: 'l-def', source: { libraryId: 'lib7' } }))
    expect(posts()[0].args.body).toEqual({ profile_id: 'p1' })
    expect(screen.queryByTestId('sites-model')).toBeNull()
  })

  it("a card's Add to Library adds and says so, without opening Make", async () => {
    sharedHandlers()
    hub = withAdd()
    mount()
    fireEvent.contextMenu((await screen.findAllByTestId('sites-card'))[0])
    fireEvent.click(within(await screen.findByTestId('sites-card-menu')).getByTestId('sites-card-menu-library'))
    expect((await screen.findByTestId('sites-card-flow-added')).textContent).toContain('Added Dragon Wing to your Library.')
    expect(onOpenModel).not.toHaveBeenCalled()
  })
})

describe('how many fit, from the model file (measure)', () => {
  const fitsOne: any = {
    headline: 'Fits 4 on the SV08 Max',
    objectsPerCopy: 1,
    estimateNote: null,
    problem: null,
    printers: [{ printerId: 'max', name: 'SV08 Max', fits: 4, reason: null, bed: null, copies: [], keptClear: [], estimateLine: null, long: null, canPrepare: true }],
  }
  const withMeasure = (extra: Record<string, any> = {}) => {
    shared = { make_fits: () => fitsOne, ...extra }
  }
  const measures = () => calls.filter((c) => c.cmd === 'sites_call' && c.args.method === 'POST' && c.args.path.endsWith('/measure'))

  // MUTATION: delete the measure effect in Sites.tsx (or render FitsLine without the path) -> no line, red.
  it('POSTs measure after the page is up and draws the how-many-fit line for the returned path, with no Prepare', async () => {
    withMeasure()
    hub = baseHub({ '/v1/sites/makerworld/models/1/measure': () => ({ status: 200, body: { path: '/cache/Dragon.3mf', name: 'Dragon.3mf', file_id: 'f1' } }) })
    await openFirstModel()
    const line = await screen.findByTestId('fits-line')
    expect(line.textContent).toBe('Fits 4 on the SV08 Max')
    expect(calls.filter((c) => c.cmd === 'make_fits').map((c) => c.args.path)).toEqual(['/cache/Dragon.3mf'])
    const paths = calls.filter((c) => c.cmd === 'sites_call').map((c) => c.args.path)
    expect(paths.indexOf('/v1/sites/makerworld/models/1/measure')).toBeGreaterThan(paths.indexOf('/v1/sites/makerworld/models/1'))
    fireEvent.click(line)
    await screen.findByTestId('fits-panel')
    expect(screen.queryByTestId('fits-prepare-max')).toBeNull()
  })

  // MUTATION: draw the line for any status (drop the `r.kind === 'ok'` test) -> the 409 sentence/error path shows something, red.
  it.each([409, 422, 500])('shows nothing at all for a %i, and the page stands', async (status) => {
    withMeasure()
    hub = baseHub({ '/v1/sites/makerworld/models/1/measure': () => ({ status, body: { error: 'fetch_via_client', message: 'Needs the phone.' } }) })
    await openFirstModel()
    await waitFor(() => expect(measures().length).toBe(1))
    await waitFor(() => expect(screen.queryByTestId('sites-fits-loading')).toBeNull())
    expect(screen.queryByTestId('fits-line')).toBeNull()
    expect(screen.queryByTestId('sites-fits-line')).toBeNull()
    expect(screen.getByTestId('sites-print-this')).toBeTruthy()
    expect(calls.some((c) => c.cmd === 'make_fits')).toBe(false)
  })

  // MUTATION: put `tick`/`flow`/`fits` in the measure effect's dependency list -> it asks again on redraw, red.
  it('asks once per model, however the page redraws', async () => {
    withMeasure()
    hub = baseHub({ '/v1/sites/makerworld/models/1/measure': () => ({ status: 200, body: { path: '/cache/Dragon.3mf', name: 'Dragon.3mf', file_id: 'f1' } }) })
    await openFirstModel()
    await screen.findByTestId('fits-line')
    fireEvent.click(screen.getByTestId('fits-line'))
    await screen.findByTestId('fits-panel')
    expect(measures().length).toBe(1)
  })
})
