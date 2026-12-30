// MakerWorld "Mine" on the Mac: the hub's 409 `fetch_via_client` is fulfilled in the customer's own MakerWorld session (Rust:
// `site_session.rs`), the raw answer goes to the hub's /normalise, and collections show as folders. The web views themselves are
// NOT exercised here (they need a real window and a real MakerWorld sign-in): the Tauri commands are replaced by fakes.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const calls: { cmd: string; args: any }[] = []
let hub: (method: string, path: string, body: any) => { status: number; body: unknown } = () => ({ status: 404, body: {} })
let session: (args: any) => unknown = () => ({ status: 0, type: '', text: '' })
let signedIn = false
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args?: any) => {
    calls.push({ cmd, args })
    if (cmd === 'sites_call') return hub(args.method, args.path, args.body)
    if (cmd === 'site_session_fetch') return session(args)
    if (cmd === 'site_sign_in') {
      signedIn = true
      return undefined
    }
    if (cmd === 'open_in_browser') return undefined
    throw new Error(`unexpected command ${cmd}`)
  },
}))

import Sites from '../Sites'
import { forgetFits } from '../Fits'
import { runViaSession, type SessionDeps } from '../siteSession'
import { answerIsJson, answerNeedsPerson, collectionCountLine, interpret, minePath } from '../sitesLogic'

const ok = (text: string, status = 200) => ({ status, type: 'application/json', text })

describe('pure parts', () => {
  it('a 401, a 403 and a page that is not data want a person; data and a plain 500 do not', () => {
    expect(answerNeedsPerson(ok('{}', 401))).toBe(true)
    expect(answerNeedsPerson(ok('{}', 403))).toBe(true)
    expect(answerNeedsPerson({ status: 200, type: 'text/html', text: '<html>Just a moment...</html>' })).toBe(true)
    expect(answerNeedsPerson(ok('{"hits":[]}'))).toBe(false)
    expect(answerNeedsPerson(ok('oops', 500))).toBe(false)
    expect(answerIsJson(ok('{"hits":[]}'))).toBe(true)
    expect(answerIsJson(ok('{"hits":[]}', 500))).toBe(false)
  })

  it('the 409 keeps the kind and context the hub wants posted back', () => {
    const r = interpret(409, { fetch_via_client: { site: 'makerworld', origin: 'https://makerworld.com', method: 'GET', path: '/api/x' }, kind: 'collections', context: { mine: 'collections' } }, 'makerworld')
    expect(r).toMatchObject({ kind: 'viaClient', normalise: 'collections', context: { mine: 'collections' } })
  })

  it('names the Mine address, and a folder id only when it is all digits', () => {
    expect(minePath('makerworld', 'collections', null, null)).toBe('/v1/sites/makerworld/mine/collections')
    expect(minePath('makerworld', 'collections', '20', '123')).toBe('/v1/sites/makerworld/mine/collections?collection=123&cursor=20')
    expect(minePath('makerworld', 'collections', null, '12/../3')).toBe('/v1/sites/makerworld/mine/collections')
  })

  it('counts a folder in words', () => {
    expect(collectionCountLine({ count: 7 })).toBe('7 models')
    expect(collectionCountLine({ count: 1 })).toBe('1 model')
    expect(collectionCountLine({ count: null })).toBeNull()
  })
})

const via = (path: string, kind: string, context: unknown = {}) =>
  interpret<any>(409, { fetch_via_client: { site: 'makerworld', origin: 'https://makerworld.com', method: 'GET', path }, kind, context }, 'makerworld')

describe('runViaSession', () => {
  const deps = (answer: any, normalised: any = { kind: 'ok', data: { items: [] } }) => {
    const seen: any[] = []
    const d: SessionDeps = {
      fetch: async (req) => {
        seen.push(['fetch', req])
        if (answer instanceof Error) throw answer
        return answer
      },
      normalise: async (...a) => {
        seen.push(['normalise', ...a])
        return normalised
      },
    }
    return { d, seen }
  }

  it('posts the site answer, with the hub context, to normalise', async () => {
    const { d, seen } = deps(ok('{"list":[{"id":1}]}'))
    const out = await runViaSession('MakerWorld', 'collections', via('/api/v1/x', 'collections', { mine: 'collections' }), d)
    expect(out).toEqual({ kind: 'ok', data: { items: [] } })
    expect(seen[0][1]).toMatchObject({ site: 'makerworld', origin: 'https://makerworld.com', path: '/api/v1/x', method: 'GET' })
    expect(seen[1]).toEqual(['normalise', 'makerworld', 'collections', { list: [{ id: 1 }] }, { mine: 'collections' }])
  })

  it('a signed-out session is a sign-in prompt and normalise is never called', async () => {
    const { d, seen } = deps(ok('{}', 401))
    const out = await runViaSession('MakerWorld', 'likes', via('/api/v1/x', 'cards'), d)
    expect(out).toEqual({ kind: 'signIn', sentence: 'Sign in to MakerWorld to see your likes.' })
    expect(seen.map((s) => s[0])).toEqual(['fetch'])
  })

  it('a page that could not load, and a site error, are sentences, not sign-in prompts', async () => {
    expect((await runViaSession('MakerWorld', 'likes', via('/x', 'cards'), deps(new Error('MakerWorld didn’t load.')).d)).kind).toBe('error')
    const five = await runViaSession('MakerWorld', 'likes', via('/x', 'cards'), deps(ok('oops', 502)).d)
    expect(five).toEqual({ kind: 'error', sentence: 'MakerWorld answered with an error (502).' })
    expect((await runViaSession('MakerWorld', 'likes', via('/x', 'cards'), deps({ status: 0, type: '', text: '', error: 'x' }).d)).kind).toBe('error')
  })

  it('an answer from the hub that needs no session passes straight through', async () => {
    const { d, seen } = deps(ok('{}'))
    const out = await runViaSession('MakerWorld', 'likes', { kind: 'ok', data: { items: [1] } }, d)
    expect(out).toEqual({ kind: 'ok', data: { items: [1] } })
    expect(seen).toEqual([])
  })
})

const homeAnswer = {
  sites: [{ site: 'makerworld', title: 'MakerWorld', native: true, why_not: null, signed_in: null, web_url: 'https://makerworld.com/en' }],
  my_printers: [],
  my_filaments: [],
}
const card = (id: string) => ({ site: 'makerworld', id, title: `Model ${id}`, url: `https://makerworld.com/en/models/${id}`, image: null, designer: { id: 'd', name: 'Ann', avatar: null }, likes: 1, downloads: 1, prints: null, rating: null, multicolour: null, paid: false, badges: [] })
const FOLDERS = { items: [], cursor: null, total: 2, stale: false, notes: [], collections: [{ id: '55', title: 'Wyverns', count: 7, image: 'https://cdn.example/c.jpg' }, { id: '56', title: 'Empty one', count: 0, image: null, private: true }] }

beforeEach(() => {
  calls.length = 0
  signedIn = false
  forgetFits()
  session = () => ok('{"list":[]}')
  hub = (_method, path, body) => {
    const clean = path.split('?')[0]
    if (clean === '/v1/sites') return { status: 200, body: homeAnswer }
    if (clean.endsWith('/browse')) return { status: 200, body: { chips: [{ id: 'trending', title: 'Trending', kind: 'feed' }], sorts: [{ id: 'hotScore', title: 'Trending' }], filters: [] } }
    if (clean.endsWith('/models')) return { status: 200, body: { items: [card('1')], cursor: null, total: 1, stale: false } }
    if (clean === '/v1/sites/makerworld/mine/collections') {
      const folder = /collection=(\d+)/.exec(path)?.[1]
      return {
        status: 409,
        body: folder
          ? { fetch_via_client: { site: 'makerworld', origin: 'https://makerworld.com', method: 'GET', path: `/api/v1/design-service/favorites/${folder}/designs?offset=0&limit=20` }, kind: 'cards', context: { offset: 0, mine: 'collection' } }
          : { fetch_via_client: { site: 'makerworld', origin: 'https://makerworld.com', method: 'GET', path: '/api/v1/design-service/my/favorites/listlite' }, kind: 'collections', context: { mine: 'collections' } },
      }
    }
    if (clean === '/v1/sites/makerworld/normalise') {
      return { status: 200, body: body.kind === 'collections' ? FOLDERS : { items: [card('7'), card('8')], cursor: null, total: 2, stale: false } }
    }
    return { status: 404, body: {} }
  }
})
afterEach(() => cleanup())
const mount = () => render(<Sites onBack={vi.fn()} onOpenModel={vi.fn()} onOpenLibrary={vi.fn()} />)

describe('Mine: Collections on the Mac', () => {
  it('lists his folders (cover, name, count) and opening one lists its models', async () => {
    session = (a) => (a.path.includes('listlite') ? ok('{"list":[{"id":55,"title":"Wyverns"}]}') : ok('{"total":2,"hits":[]}'))
    mount()
    fireEvent.click(await screen.findByTestId('sites-mine-collections'))
    const folders = await screen.findAllByTestId('sites-collection')
    expect(folders).toHaveLength(2)
    expect(folders[0].textContent).toContain('Wyverns')
    expect(folders[0].textContent).toContain('7 models')
    expect(folders[1].textContent).toContain('0 models')
    expect(folders[1].textContent).toContain('Private')
    // The folder list went to the hub's normalise with the site's raw answer and the hub's own context.
    const norm = calls.find((c) => c.cmd === 'sites_call' && c.args.path.endsWith('/normalise'))!
    expect(norm.args.body).toEqual({ kind: 'collections', payload: { list: [{ id: 55, title: 'Wyverns' }] }, context: { mine: 'collections' } })
    fireEvent.click(folders[0])
    expect(await screen.findAllByTestId('sites-card')).toHaveLength(2)
    expect(calls.some((c) => c.cmd === 'site_session_fetch' && c.args.path.includes('/favorites/55/designs'))).toBe(true)
    // An open folder keeps its way back.
    fireEvent.click(screen.getByTestId('sites-collection-back'))
    expect(await screen.findAllByTestId('sites-collection')).toHaveLength(2)
  })

  it('signed out is a sign-in button, never "nothing here"; signing in then shows the folders', async () => {
    session = () => (signedIn ? ok('{"list":[]}') : ok('{"code":401}', 401))
    mount()
    fireEvent.click(await screen.findByTestId('sites-mine-collections'))
    const button = await screen.findByTestId('sites-mine-signin-button')
    expect(screen.getByTestId('sites-mine-signin').textContent).toContain('Sign in to MakerWorld to see your collections.')
    expect(screen.queryByTestId('sites-mine-empty')).toBeNull()
    fireEvent.click(button)
    expect(await screen.findAllByTestId('sites-collection')).toHaveLength(2)
    expect(calls.filter((c) => c.cmd === 'site_sign_in')).toHaveLength(1)
    expect(calls.find((c) => c.cmd === 'site_sign_in')!.args).toEqual({ site: 'makerworld' })
  })

  it('browsing needs no sign-in: nothing opens a session until Mine is chosen', async () => {
    mount()
    await screen.findAllByTestId('sites-card')
    expect(calls.some((c) => c.cmd === 'site_session_fetch' || c.cmd === 'site_sign_in')).toBe(false)
  })

  it('a signed-in account with no folders says so plainly', async () => {
    const was = hub
    hub = (m, p, b) => (p.endsWith('/normalise') ? { status: 200, body: { items: [], cursor: null, total: 0, stale: false, notes: [], collections: [] } } : was(m, p, b))
    mount()
    fireEvent.click(await screen.findByTestId('sites-mine-collections'))
    await waitFor(() => expect(screen.getByTestId('sites-mine-empty').textContent).toContain('Nothing in your collections'))
  })
})
