// MAKE (redesign, mockup mac-06): one search across his models and both sites, "Fits ..." on each site result, From a file, Shapes,
// Sketch, Describe it and Search with AI all live (back from "Later", the user's "1a"); the Library and Files still reachable.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const calls: { cmd: string; args: any }[] = []
let makeHome: any = null
let siteList: { site: string; needs_key: boolean }[] = []
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: any) => {
    calls.push({ cmd, args })
    switch (cmd) {
      case 'modelwork_library':
        return { countText: '', models: [m('a', 'Corkscrew tree.3mf'), m('b', 'Slinky slipper v2.3mf'), m('c', 'Dragon egg.3mf')], stepFiles: [], designs: [], othersNote: null, unreadableNote: null, empty: null }
      case 'printers':
        return [{ id: 'max', name: 'SV08 Max' }, { id: 'u1', name: 'U1' }, { id: 'h3c', name: 'H3C' }]
      case 'make_home':
        return makeHome
      case 'sites_call':
        if (args.path === '/v1/sites') return { status: 200, body: { sites: siteList } }
        if (/thingiverse|myminifactory/.test(args.path)) return { status: 200, body: { items: [site(args.path.split('/')[3], '9', 'Tree stand', ['max'])] } }
        return args.path.startsWith('/v1/sites/makerworld')
          ? { status: 200, body: { items: [site('makerworld', '1', 'Snowflake fidget spinner', ['max', 'u1', 'h3c'])] } }
          : { status: 200, body: { items: [site('printables', '2', 'Robot’s helper helmet', ['max'])] } }
      default:
        return null
    }
  },
}))

import Make from '../Make'
import { fitsLine, mine } from '../makeFindLogic'

const m = (id: string, name: string) => ({ id, name, format: '3MF', detail: '', problem: null, path: `/lib/${name}` })
const site = (s: string, id: string, title: string, fits: string[]) => ({ site: s, id, title, url: '', image: null, designer: { name: 'x' }, likes: null, downloads: null, prints: 12000, rating: 4.8, multicolour: null, paid: false, fits, badges: [] })

beforeEach(() => {
  calls.length = 0
  siteList = []
  localStorage.clear?.()
})
afterEach(cleanup)

describe('Make', () => {
  it('says which printers a result fits, in words, and never guesses', () => {
    const p = [{ id: 'max', name: 'SV08 Max' }, { id: 'u1', name: 'U1' }, { id: 'h3c', name: 'H3C' }]
    expect(fitsLine(['max', 'u1', 'h3c'], p)).toBe('Fits all 3 printers')
    expect(fitsLine(['max'], p)).toBe('SV08 Max only')
    expect(fitsLine([], p)).toBe('Fits none of your printers')
    expect(fitsLine(null, p)).toBeNull()
    expect(mine([m('a', 'Corkscrew tree.3mf'), m('b', 'Fidget tray.stl')], 'tree').map((x) => x.id)).toEqual(['a'])
  })

  // MUTATION: grey any door out again ("Later", not a button), or drop From a file -> red.
  it('offers From a file, Shapes, Sketch and Describe it as buttons, with no Later anywhere', async () => {
    render(<Make />)
    await screen.findByTestId('make-home')
    expect(screen.getByTestId('make-from-file').tagName).toBe('BUTTON')
    for (const id of ['shapes', 'sketch', 'describe']) expect(screen.getByTestId(`make-door-${id}`).tagName).toBe('BUTTON')
    expect(screen.queryByText('Later')).toBeNull()
    expect(screen.getByTestId('make-all-models')).toBeTruthy()
    expect(screen.getByTestId('make-files')).toBeTruthy()
  })

  // MUTATION: Describe it opening nothing, or Back not returning to the Make tab -> red.
  it('Describe it opens the describe screen, and Back returns to Make', async () => {
    render(<Make />)
    fireEvent.click(await screen.findByTestId('make-door-describe'))
    expect(await screen.findByTestId('describe-it')).toBeTruthy()
    fireEvent.click(screen.getByText('‹ Make'))
    expect(await screen.findByTestId('make-home')).toBeTruthy()
  })

  // MUTATION: Search with AI not handing over the typed words, or running the search by itself -> red.
  it('Search with AI opens AI search with the typed words in its field, and does not run it', async () => {
    render(<Make />)
    fireEvent.change(await screen.findByTestId('make-search'), { target: { value: 'bendy dragon' } })
    fireEvent.click(screen.getByTestId('make-ai-search'))
    expect(await screen.findByTestId('ai-search')).toBeTruthy()
    expect((screen.getByTestId('search-field') as HTMLTextAreaElement).value).toBe('bendy dragon')
    expect(calls.some((c) => c.cmd === 'ask_search')).toBe(false)
  })

  // MUTATION: the Sketch door opening nothing -> red. (Only the pencil shapes: shapes.test.tsx; end to end: SweepMacMake.)
  it('Sketch opens the shapes screen', async () => {
    render(<Make />)
    fireEvent.click(await screen.findByTestId('make-door-sketch'))
    await waitFor(() => expect(calls.some((c) => c.cmd === 'shapes_words')).toBe(true))
    expect(screen.queryByTestId('make-home')).toBeNull()
  })

  // MUTATION: offering Meshy without a key on the hub, or hiding it with one -> red.
  it('offers Meshy only when the hub can already make a model', async () => {
    render(<Make />)
    await screen.findByTestId('make-home')
    await waitFor(() => expect(calls.some((c) => c.cmd === 'make_home')).toBe(true))
    expect(screen.queryByTestId('make-door-meshy')).toBeNull()
    cleanup()
    makeHome = { title: 'Make something', doors: [{ id: 'new', title: '', blurb: '', options: [{ id: 'meshy', title: '', blurb: '', comingNext: null }] }] }
    render(<Make />)
    expect(await screen.findByTestId('make-door-meshy')).toBeTruthy()
    makeHome = null
  })

  it('searches his models and every site at once, with Fits on each result', async () => {
    render(<Make />)
    fireEvent.change(await screen.findByTestId('make-search'), { target: { value: 'tree' } })
    expect(await screen.findByTestId('make-site-makerworld-1')).toBeTruthy()
    expect(screen.getByTestId('make-site-makerworld-1').textContent).toContain('Fits all 3 printers')
    expect(screen.getByTestId('make-site-printables-2').textContent).toContain('SV08 Max only')
    expect(screen.getByTestId('make-mine-a')).toBeTruthy()
    expect(screen.queryByTestId('make-mine-b')).toBeNull()
    expect(screen.getByTestId('make-site-thingiverse-9').textContent).toContain('Thingiverse')
    const paths = calls.filter((c) => c.cmd === 'sites_call' && c.args.path.includes('/models')).map((c) => c.args.path)
    expect(paths).toEqual(['makerworld', 'printables', 'thingiverse', 'myminifactory'].map((s) => `/v1/sites/${s}/models?q=tree`))
    expect(calls.every((c) => c.args?.method !== 'POST')).toBe(true)
  })

  // MUTATION: show a site the hub has no key for or does not list (switched off there), or drop a site chip -> red.
  it('has a chip for every site, except one the hub has no key for or does not list', async () => {
    siteList = [{ site: 'makerworld', needs_key: false }, { site: 'thingiverse', needs_key: true }, { site: 'myminifactory', needs_key: false }]
    render(<Make />)
    fireEvent.click(screen.getByTestId('make-chip-thingiverse'))    // chosen before the hub answered: back to All, not a blank screen
    await waitFor(() => expect(screen.queryByTestId('make-chip-thingiverse')).toBeNull())
    expect(screen.getByTestId('make-chip-makerworld')).toBeTruthy()
    expect(screen.queryByTestId('make-chip-printables')).toBeNull()
    await waitFor(() => expect(screen.getByTestId('make-chip-all').getAttribute('aria-pressed')).toBe('true'))
  })

  it('opens his model on the one model page', async () => {
    render(<Make />)
    fireEvent.click(await screen.findByTestId('make-mine-b'))
    await waitFor(() => expect(screen.getByTestId('model-page')).toBeTruthy())
    expect(screen.getByTestId('model-page').textContent).toContain('Slinky slipper v2')
  })
})
