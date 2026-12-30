// MAKERWORLD AND PRINTABLES, IN THE APP'S OWN SCREENS (Make > "Browse online models").
// The Mac mirror of the phone's screens, built against the hub contract ("Model sites, native" in
// docs/HUB-API-CONTRACT.md). The hub fetches, caches and keeps the courtesy limits; this file renders what it sends.
//
// What is native here: the grid, search, chips, sorts, the filter drawer, the model page, the designer page, comments,
// "Print this" and "Add to Library". What the site only gives a signed-in browser session (MakerWorld downloads and its
// "Mine" lists: likes, collections, downloads) is fetched the way the phone does it: the customer signs in on MakerWorld's
// OWN page in a window of this app, and the one request the hub names is made in that web session (`siteSession.ts`). A
// MakerWorld download signed out is a "Sign in to MakerWorld" button, never a dead end. Browsing needs no sign-in, and this
// app never sees a password.
//
// The model page also shows "How many fit" (the hub measures one file of the model: POST .../measure) under the
// per-printer pills. It shows nothing when the hub cannot (MakerWorld: 409; the session is opened only by Print this and Add to Library), and has no
// Prepare, because the model is not in the Library until "Print this" asks the licence question.
//
// Nothing here slices, and nothing here touches a printer. "Print this" adds the file to the Library and opens it in
// Make with its render; slicing stays the one button in Make that does it.
//
// Every string from a site is rendered as React text. Nothing here uses dangerouslySetInnerHTML.

import { useCallback, useEffect, useRef, useState } from 'react'
import { AddTo } from './AddTo'
import { OpensFullSize } from './OpensFullSize'
import { FitsLine } from './Fits'
import { api, message, type ModelChoice } from './api'
import {
  activeCount,
  bestChoice,
  collectionCountLine,
  duration,
  emptyFilters,
  interpret,
  lastSite,
  MINE_KINDS,
  minePath,
  modelsQuery,
  rememberSite,
  safeImage,
  VIA_CLIENT_SENTENCE,
  visibleChips,
  hasMineLists,
  hasDesignerPage,
  siteOnlyDownload,
  SITE_ONLY_NOTE,
  type Browse,
  type Card,
  type CardPage,
  type Collection,
  type Comment,
  type FilterDef,
  type FilterState,
  type Fits,
  type MineKind,
  type MyPrinter,
  type ModelPage,
  type SiteId,
  type SiteInfo,
  type SiteResult,
  type SitesHome,
} from './sitesLogic'
import { downloadLinkViaSession, runViaSession, type MineOutcome } from './siteSession'
import { defaultFeedPath, readPage, startingBrowse, writeBrowse, writePage, type FeedPage } from './sitesFeed'

const FALLBACK_SITES: SiteInfo[] = [
  { site: 'makerworld', title: 'MakerWorld', native: true, why_not: null, signed_in: null, web_url: 'https://makerworld.com/en' },
  { site: 'printables', title: 'Printables', native: true, why_not: null, signed_in: null, web_url: 'https://www.printables.com' },
  { site: 'thingiverse', title: 'Thingiverse', native: true, why_not: null, signed_in: null, web_url: 'https://www.thingiverse.com/' },
  { site: 'myminifactory', title: 'MyMiniFactory', native: true, why_not: null, signed_in: null, web_url: 'https://www.myminifactory.com/' },
]

/** One call to the hub, with its answer sorted into the four things a screen can do about it. Never throws. */
async function call<T>(method: 'GET' | 'POST', path: string, site: string, body: unknown = null): Promise<SiteResult<T>> {
  try {
    const r = await api.sitesCall(method, path, body)
    return interpret<T>(r.status, r.body, site)
  } catch (e) {
    return { kind: 'error', sentence: message(e) }
  }
}

const withCursor = (path: string, cursor: string) => `${path}${path.includes('?') ? '&' : '?'}cursor=${encodeURIComponent(cursor)}`

// ------------------------------------------------------------------------------------------------- paging

interface Paged<T> {
  items: T[]
  cursor: string | null
  loading: boolean
  loadingMore: boolean
  problem: Exclude<SiteResult<unknown>, { kind: 'ok' }> | null
  notes: string[]
  stale: boolean
  more: () => void
}

/** A list the hub pages with a cursor. `path` null = nothing to load yet. A new path starts again from the top. */
function usePaged<T>(path: string | null, site: string, tick: number, seed = false): Paged<T> {
  const [items, setItems] = useState<T[]>([])
  const [cursor, setCursor] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const [loadingMore, setLoadingMore] = useState(false)
  const [problem, setProblem] = useState<Paged<T>['problem']>(null)
  const [notes, setNotes] = useState<string[]>([])
  const [stale, setStale] = useState(false)
  const gen = useRef(0)
  const busy = useRef(false)

  useEffect(() => {
    const mine = ++gen.current
    busy.current = false
    // THE LAST RESULTS FIRST: for the default feed the last page the hub gave is drawn at once while it is asked again.
    const kept = seed && path ? readPage(path) : null
    setItems((kept?.items as T[] | undefined) ?? [])
    setCursor(kept?.cursor ?? null)
    setProblem(null)
    setNotes(kept?.notes ?? [])
    setStale(false)
    if (!path) {
      setLoading(false)
      return
    }
    setLoading(!kept)
    void call<{ items: T[]; cursor: string | null; notes?: string[]; stale?: boolean }>('GET', path, site).then((r) => {
      if (mine !== gen.current) return
      setLoading(false)
      if (r.kind !== 'ok') {
        // Showing the last results and the hub did not answer: say so (the saved-copy line) rather than replace them with an error.
        if (kept) return setStale(true)
        return setProblem(r)
      }
      if (seed) writePage(path, r.data as FeedPage)
      setItems(r.data.items ?? [])
      // A page with nothing in it ends the list even if the hub still names a cursor: no loop.
      setCursor((r.data.items ?? []).length ? (r.data.cursor ?? null) : null)
      setNotes(r.data.notes ?? [])
      setStale(!!r.data.stale)
    })
  }, [path, site, tick])

  const more = useCallback(() => {
    if (!path || !cursor || busy.current) return
    busy.current = true
    const mine = gen.current
    setLoadingMore(true)
    void call<{ items: T[]; cursor: string | null }>('GET', withCursor(path, cursor), site).then((r) => {
      busy.current = false
      if (mine !== gen.current) return
      setLoadingMore(false)
      if (r.kind !== 'ok') return setProblem(r)
      const got = r.data.items ?? []
      setItems((old) => [...old, ...got])
      setCursor(got.length ? (r.data.cursor ?? null) : null)
    })
  }, [path, cursor, site])

  return { items, cursor, loading, loadingMore, problem, notes, stale, more }
}

/** Calls `more` when the sentinel scrolls into view. Where the webview has no IntersectionObserver, a button takes over. */
function Sentinel({ onVisible, active }: { onVisible: () => void; active: boolean }) {
  const ref = useRef<HTMLDivElement>(null)
  const supported = typeof IntersectionObserver !== 'undefined'
  useEffect(() => {
    if (!supported || !active || !ref.current) return
    const obs = new IntersectionObserver((entries) => {
      if (entries.some((e) => e.isIntersecting)) onVisible()
    })
    obs.observe(ref.current)
    return () => obs.disconnect()
  }, [supported, active, onVisible])
  if (!active) return null
  return (
    <div ref={ref} className="sites-sentinel" data-testid="sites-sentinel">
      {!supported && (
        <button className="secondary" onClick={onVisible}>
          Show more
        </button>
      )}
    </div>
  )
}

// ------------------------------------------------------------------------------------------------- small pieces

function Img({ src, alt = '', className }: { src: string | null | undefined; alt?: string; className?: string }) {
  const [bad, setBad] = useState(false)
  const url = safeImage(src)
  if (!url || bad) return <div className={`sites-noimg ${className ?? ''}`} aria-hidden="true" />
  return <OpensFullSize className={className} src={url} alt={alt} loading="lazy" referrerPolicy="no-referrer" onError={() => setBad(true)} />
}

function Avatar({ src, name }: { src: string | null | undefined; name: string }) {
  const url = safeImage(src)
  return url ? <img className="sites-avatar" src={url} alt="" referrerPolicy="no-referrer" /> : <span className="sites-avatar sites-avatar-blank" aria-hidden="true">{name.slice(0, 1).toUpperCase()}</span>
}

function openOnSite(url: string | null | undefined, set?: (s: string) => void) {
  if (!url) return
  api.openInBrowser(url).catch((e) => set?.(message(e)))
}

/** What a screen can be left showing instead of its answer. `signIn`: the site wants the customer signed in first (a MakerWorld
 *  download in a signed-out session). */
type ShownProblem = Exclude<SiteResult<unknown>, { kind: 'ok' }> | { kind: 'signIn'; sentence: string }

/** A refusal in words, never a dead end: the sentence, and the site's own page in the system browser. A sign-in the site wants
 *  is a "Sign in to <site>" button that opens the site's OWN sign-in page in a window of this app, then `onSignedIn` tries the
 *  same thing once more. */
function Problem({
  problem,
  site,
  fallbackUrl,
  onRetry,
  onSignedIn,
}: {
  problem: ShownProblem
  site: SiteInfo
  fallbackUrl?: string | null
  onRetry?: () => void
  onSignedIn?: () => void
}) {
  const [note, setNote] = useState<string | null>(null)
  const [signingIn, setSigningIn] = useState(false)
  const sentence = problem.kind === 'viaClient' ? VIA_CLIENT_SENTENCE.replace(/MakerWorld/g, site.title) : problem.sentence
  const url = (problem.kind === 'unavailable' ? problem.fallbackUrl : null) ?? fallbackUrl ?? site.web_url
  const wantsSignIn = problem.kind === 'signIn'
  const signIn = async () => {
    setSigningIn(true)
    setNote(null)
    try {
      await api.siteSignIn(site.site)
    } catch (e) {
      setNote(message(e))
      return
    } finally {
      setSigningIn(false)
    }
    onSignedIn?.()
  }
  return (
    <div className="card detail-card sites-problem" role="alert" data-testid="sites-problem">
      <div className="pp-body selectable" data-testid="sites-problem-sentence">{sentence}</div>
      <div className="sites-actions">
        {wantsSignIn && (
          <button className="primary" onClick={() => void signIn()} disabled={signingIn} data-testid="sites-problem-signin">
            {signingIn ? `Signing in to ${site.title}…` : `Sign in to ${site.title}`}
          </button>
        )}
        <button className={wantsSignIn ? 'secondary' : 'primary'} onClick={() => openOnSite(url, setNote)} data-testid="sites-open-site">
          Open on {site.title}
        </button>
        {onRetry && problem.kind !== 'viaClient' && (
          <button className="secondary" onClick={onRetry}>
            Try again
          </button>
        )}
      </div>
      {note && <div className="pp-caption muted">{note}</div>}
    </div>
  )
}

const count = (n: number | null | undefined) => (n === null || n === undefined ? '' : n >= 10000 ? `${(n / 1000).toFixed(n >= 100000 ? 0 : 1)}k` : String(n))

type AddResult = { kind: 'ok'; itemId: string } | ShownProblem

/** THE ONE ADD: the best match into the Library through the hub. Print this, Add to Library, Add to list and Add to queue all
 *  come through here. Never slices.
 *
 *  MakerWorld gives its files only to a signed-in account, so the hub answers a 409 `fetch_via_client` (kind `download`). As on
 *  the phone, that ONE request is made in the customer's own MakerWorld session on this Mac, and `/add` is asked exactly once
 *  more with the signed `download_url`. Signed out, the answer is a sign-in, not a failure. Nothing is retried beyond that. */
async function addToLibrary(site: SiteInfo, id: string, page: ModelPage): Promise<AddResult> {
  const choice = bestChoice(page)
  if (!choice) return { kind: 'error', sentence: 'This model has no file the hub can add.' }
  const path = `/v1/sites/${site.site}/models/${encodeURIComponent(id)}/add`
  // A MakerWorld download 409 is handled here: the one request it names is made in the person's own session.
  let r = await call<{ item: { id: string } }>('POST', path, site.title, choice)
  if (r.kind === 'viaClient' && r.normalise === 'download' && r.fetch?.site === 'makerworld') {
    const link = await downloadLinkViaSession(site.title, r)
    if (link.kind !== 'ok') return link
    r = await call<{ item: { id: string } }>('POST', path, site.title, { ...choice, download_url: link.url })
    if (r.kind === 'viaClient') return { kind: 'error', sentence: `${site.title} wants this fetched again, which this app does not do twice.` }
  }
  if (r.kind !== 'ok') return r
  return { kind: 'ok', itemId: r.data.item?.id ?? '' }
}

type Dest = 'list' | 'queue' | 'library'

/** "Add to list", "Add to queue" (and, from a card, "Add to Library") for a site model. In order: read the page if only the
 *  card is known, ask the licence question for a list or queue exactly as Print this does, add the best match to the Library
 *  (`addToLibrary`), then hand THAT Library item to the shared `AddTo` with its menu open, the same `{ libraryId }` a Library
 *  row gives it. A queued Library model is a "needs preparing" row on the hub, so nothing here slices. */
function SiteAddFlow({
  site,
  id,
  page: known,
  dest,
  onClose,
  onOpenLibrary,
  testId,
}: {
  site: SiteInfo
  id: string
  page: ModelPage | null
  dest: Dest
  onClose: () => void
  onOpenLibrary?: (id?: string) => void
  testId: string
}) {
  const [page, setPage] = useState<ModelPage | null>(known)
  const [stage, setStage] = useState<'reading' | 'ask' | 'adding' | 'done' | 'problem'>(known ? 'adding' : 'reading')
  const [problem, setProblem] = useState<ShownProblem | null>(null)
  const [itemId, setItemId] = useState<string | null>(null)
  const started = useRef(false)

  const add = async (p: ModelPage) => {
    setStage('adding')
    const r = await addToLibrary(site, id, p)
    if (r.kind !== 'ok') {
      setProblem(r)
      return setStage('problem')
    }
    setItemId(r.itemId)
    setStage('done')
  }
  const begin = (p: ModelPage) => {
    if (dest !== 'library' && p.licence && p.licence.commercial_ok === false) return setStage('ask')
    void add(p)
  }

  useEffect(() => {
    if (started.current) return
    started.current = true
    if (known) return begin(known)
    void call<ModelPage>('GET', `/v1/sites/${site.site}/models/${encodeURIComponent(id)}`, site.title).then((r) => {
      if (r.kind !== 'ok') {
        setProblem(r)
        return setStage('problem')
      }
      setPage(r.data)
      begin(r.data)
    })
    // Once: the flow is one press.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const title = page?.title ?? 'this model'
  return (
    <div className="stack" data-testid={testId}>
      {stage === 'reading' && <span className="pp-caption muted"><span className="spinner" /> Opening {title}…</span>}
      {stage === 'adding' && (
        <span className="pp-caption muted" data-testid={`${testId}-adding`}>
          <span className="spinner" /> Adding {title} to your Library…
        </span>
      )}
      {stage === 'ask' && page && (
        <div className="sites-confirm" role="dialog" aria-label="Personal prints only" data-testid={`${testId}-nc-confirm`}>
          <div className="sites-nc">Not for commercial use.</div>
          <div className="pp-body">For personal prints only. Continue?</div>
          <div className="sites-actions">
            <button className="secondary" onClick={onClose}>Cancel</button>
            <button className="primary" onClick={() => void add(page)}>Continue</button>
          </div>
        </div>
      )}
      {stage === 'problem' && problem && (
        <Problem problem={problem} site={site} fallbackUrl={page?.url} onSignedIn={page ? () => void add(page) : undefined} />
      )}
      {stage === 'done' && dest === 'library' && (
        <div className="pp-body" data-testid={`${testId}-added`}>
          Added {title} to your Library.{' '}
          {itemId && onOpenLibrary && <button className="linklike" onClick={() => onOpenLibrary(itemId)}>Open it</button>}
        </div>
      )}
      {stage === 'done' && dest !== 'library' && itemId && (
        <>
          <div className="pp-caption muted">{title} is in your Library. Now pick the {dest === 'list' ? 'list' : 'queue'}.</div>
          <AddTo testId={`${testId}-addto`} queue={{ libraryId: itemId }} list={{ libraryId: itemId }} initialOpen={dest} />
        </>
      )}
      {stage !== 'ask' && (
        <div>
          <button className="secondary" onClick={onClose} data-testid={`${testId}-close`}>Close</button>
        </div>
      )}
    </div>
  )
}

/** A card's own menu (right-click, or Control-click): the same adds as the model page, through `SiteAddFlow`. */
function CardMenu({ card, site, onClose, onOpenLibrary }: { card: Card; site: SiteInfo; onClose: () => void; onOpenLibrary?: (id?: string) => void }) {
  const [dest, setDest] = useState<Dest | null>(null)
  return (
    <div className="sites-drawer-wrap" onClick={(e) => e.target === e.currentTarget && onClose()}>
      <div className="sites-drawer" role="dialog" aria-label={card.title} data-testid="sites-card-menu">
        <div className="pp-body-medium">{card.title}</div>
        {dest === null ? (
          <div className="stack" role="menu">
            <button className="secondary" role="menuitem" onClick={() => setDest('list')} data-testid="sites-card-menu-list">Add to list</button>
            <button className="secondary" role="menuitem" onClick={() => setDest('queue')} data-testid="sites-card-menu-queue">Add to queue</button>
            <button className="secondary" role="menuitem" onClick={() => setDest('library')} data-testid="sites-card-menu-library">Add to Library</button>
            <button className="linklike" onClick={onClose}>Cancel</button>
          </div>
        ) : (
          <SiteAddFlow site={site} id={card.id} page={null} dest={dest} onClose={onClose} onOpenLibrary={onOpenLibrary} testId="sites-card-flow" />
        )}
      </div>
    </div>
  )
}

function CardTile({ card, onOpen, onMenu }: { card: Card; onOpen: (c: Card) => void; onMenu?: (c: Card) => void }) {
  return (
    <button
      className="sites-card"
      onClick={() => onOpen(card)}
      onContextMenu={(e) => {
        if (!onMenu) return
        e.preventDefault()
        onMenu(card)
      }}
      data-testid="sites-card"
      aria-label={card.title}
    >
      <Img src={card.image} className="sites-card-img" />
      {card.fits && card.fits.length > 0 && <span className="pill sites-fit-pill" data-testid="card-fits">Fits your printers</span>}
      <span className="sites-card-title pp-body-medium">{card.title}</span>
      <span className="sites-card-meta pp-caption muted">
        <Avatar src={card.designer?.avatar} name={card.designer?.name ?? '?'} />
        <span className="sites-card-designer">{card.designer?.name}</span>
        {card.likes !== null && <span className="sites-card-likes">♥ {count(card.likes)}</span>}
      </span>
    </button>
  )
}

function Skeletons({ n = 8 }: { n?: number }) {
  return (
    <div className="sites-grid" data-testid="sites-skeletons" aria-busy="true">
      {Array.from({ length: n }, (_, i) => (
        <div key={i} className="sites-card sites-skel">
          <div className="sites-card-img" />
          <div className="sites-skel-line" />
          <div className="sites-skel-line short" />
        </div>
      ))}
    </div>
  )
}

function Grid({
  list,
  site,
  onOpen,
  onRetry,
  emptyText,
  onOpenLibrary,
}: {
  list: Paged<Card>
  site: SiteInfo
  onOpen: (c: Card) => void
  onRetry: () => void
  emptyText: string
  onOpenLibrary?: (id?: string) => void
}) {
  const [menuFor, setMenuFor] = useState<Card | null>(null)
  return (
    <>
      {menuFor && <CardMenu card={menuFor} site={site} onClose={() => setMenuFor(null)} onOpenLibrary={onOpenLibrary} />}
      {list.problem && <Problem problem={list.problem} site={site} onRetry={onRetry} />}
      {list.loading && <Skeletons />}
      {!list.loading && !list.problem && list.items.length === 0 && <div className="pp-body muted" data-testid="sites-empty">{emptyText}</div>}
      {list.items.length > 0 && (
        <div className="sites-grid" data-testid="sites-grid">
          {list.items.map((c) => (
            <CardTile key={`${c.site}-${c.id}`} card={c} onOpen={onOpen} onMenu={setMenuFor} />
          ))}
        </div>
      )}
      {list.loadingMore && <Skeletons n={4} />}
      <Sentinel onVisible={list.more} active={!!list.cursor && !list.problem} />
    </>
  )
}

// ------------------------------------------------------------------------------------------------- filters

const DEFAULT_FILAMENT = [
  { id: 'material', title: 'Same material' },
  { id: 'colour', title: 'Same colour' },
  { id: 'both', title: 'Material and colour' },
]

/** The stops of a range slider: the site's own (numeric option ids) when it gave them, else every whole step from min to max. */
function stopsOf(f: FilterDef): number[] {
  const given = (f.options ?? []).map((o) => Number(o.id)).filter((n) => Number.isFinite(n))
  if (given.length >= 2) return given
  const lo = f.min ?? 0
  const hi = f.max ?? lo + 100
  const step = Math.max(1, Math.round((hi - lo) / 50))
  const out: number[] = []
  for (let v = lo; v < hi; v += step) out.push(v)
  out.push(hi)
  return out
}

function RangeControl({ f, value, onChange }: { f: FilterDef; value: { lo: number | null; hi: number | null }; onChange: (v: { lo: number | null; hi: number | null }) => void }) {
  const stops = stopsOf(f)
  const last = stops.length - 1
  const at = (v: number | null, open: number) => (v === null ? open : Math.max(0, stops.indexOf(v) === -1 ? stops.findIndex((s) => s >= v) : stops.indexOf(v)))
  const lo = at(value.lo, 0)
  const hi = at(value.hi, last)
  const unit = f.unit ? ` ${f.unit}` : ''
  // The two ends of the slider mean "no limit": they are sent as nothing, never as the number on the end.
  const set = (nextLo: number, nextHi: number) => onChange({ lo: nextLo <= 0 ? null : stops[nextLo], hi: nextHi >= last ? null : stops[nextHi] })
  return (
    <div className="sites-range">
      <div className="pp-caption muted" data-testid={`filter-${f.id}-label`}>
        {value.lo === null ? 'Any' : `${value.lo}${unit}`} to {value.hi === null ? 'any' : `${value.hi}${unit}`}
      </div>
      <input type="range" aria-label={`${f.title} minimum`} min={0} max={last} value={lo} onChange={(e) => set(Math.min(Number(e.target.value), hi), hi)} />
      <input type="range" aria-label={`${f.title} maximum`} min={0} max={last} value={hi} onChange={(e) => set(lo, Math.max(Number(e.target.value), lo))} />
    </div>
  )
}

function FilterDrawer({
  schema,
  home,
  value,
  onClose,
  onConfirm,
}: {
  schema: FilterDef[]
  home: SitesHome | null
  value: FilterState
  onClose: () => void
  onConfirm: (v: FilterState) => void
}) {
  const [draft, setDraft] = useState<FilterState>(value)
  const toggle = (id: string, opt: string) =>
    setDraft((d) => {
      const cur = d.lists[id] ?? []
      return { ...d, lists: { ...d.lists, [id]: cur.includes(opt) ? cur.filter((x) => x !== opt) : [...cur, opt] } }
    })
  return (
    <div className="sites-drawer-wrap">
      <div className="sites-drawer" role="dialog" aria-label="Filters" data-testid="sites-filters">
        <div className="row-between">
          <h3 className="pp-headline" style={{ margin: 0 }}>Filters</h3>
          <button className="linklike" onClick={onClose} aria-label="Close filters">Close</button>
        </div>
        {schema.length === 0 && <div className="pp-body muted">This site has no filters.</div>}
        {schema.map((f) => (
          <fieldset key={f.id} className="sites-filter" data-testid={`filter-${f.id}`}>
            <legend className="pp-caption-medium">{f.title}</legend>
            {(f.kind === 'chips' || f.kind === 'printers') && (
              <div className="sites-chips">
                {(f.kind === 'printers' && !(f.options?.length) ? (home?.my_printers ?? []).map((p) => ({ id: p.id, title: p.name })) : (f.options ?? [])).map((o) => (
                  <button key={o.id} className="sites-chip" aria-pressed={(draft.lists[f.id] ?? []).includes(o.id)} onClick={() => toggle(f.id, o.id)}>
                    {o.title}
                  </button>
                ))}
              </div>
            )}
            {f.kind === 'toggle' && (
              <div className="sites-chips">
                <button
                  className="sites-chip"
                  aria-pressed={(draft.lists[f.id] ?? []).length > 0}
                  onClick={() => setDraft((d) => ({ ...d, lists: { ...d.lists, [f.id]: (d.lists[f.id] ?? []).length ? [] : ['1'] } }))}
                >
                  {f.title}
                </button>
              </div>
            )}
            {f.kind === 'single' && (
              <div className="sites-chips">
                {(f.options ?? []).map((o) => (
                  <button
                    key={o.id}
                    className="sites-chip"
                    aria-pressed={draft.singles[f.id] === o.id}
                    onClick={() => setDraft((d) => ({ ...d, singles: { ...d.singles, [f.id]: d.singles[f.id] === o.id ? null : o.id } }))}
                  >
                    {o.title}
                  </button>
                ))}
              </div>
            )}
            {f.kind === 'range' && (
              <RangeControl f={f} value={draft.ranges[f.id] ?? { lo: null, hi: null }} onChange={(v) => setDraft((d) => ({ ...d, ranges: { ...d.ranges, [f.id]: v } }))} />
            )}
            {f.kind === 'filament' && (
              <div className="sites-chips">
                {(f.options?.length ? f.options : DEFAULT_FILAMENT).map((o) => (
                  <button key={o.id} className="sites-chip" aria-pressed={draft.filament === o.id} onClick={() => setDraft((d) => ({ ...d, filament: d.filament === o.id ? null : o.id }))}>
                    {o.title}
                  </button>
                ))}
              </div>
            )}
          </fieldset>
        ))}
        <div className="sites-actions">
          <button className="secondary" onClick={() => setDraft(emptyFilters())}>Reset</button>
          <button className="primary" onClick={() => onConfirm(draft)}>Confirm</button>
        </div>
      </div>
    </div>
  )
}

// ------------------------------------------------------------------------------------------------- browse

function BrowseView({
  site,
  home,
  onOpen,
  tick,
  onRefresh,
  onOpenLibrary,
}: {
  site: SiteInfo
  home: SitesHome | null
  onOpen: (c: Card) => void
  tick: number
  onRefresh: () => void
  onOpenLibrary?: (id?: string) => void
}) {
  // The options are drawn at once: the last the hub gave, else the site's own list. The hub's answer replaces them.
  const [browse, setBrowse] = useState<Browse | null>(() => startingBrowse(site.site as SiteId))
  const [browseLive, setBrowseLive] = useState(false)
  const [browseProblem, setBrowseProblem] = useState<Exclude<SiteResult<unknown>, { kind: 'ok' }> | null>(null)
  const [qText, setQText] = useState('')
  const [q, setQ] = useState('')
  const [chip, setChip] = useState<string | null>(() => visibleChips(startingBrowse(site.site as SiteId).chips)[0]?.id ?? null)
  const [sort, setSort] = useState<string | null>(() => startingBrowse(site.site as SiteId).sorts[0]?.id ?? null)
  const [filters, setFilters] = useState<FilterState>(emptyFilters())
  const [drawer, setDrawer] = useState(false)
  const [mine, setMine] = useState<MineKind | null>(null)

  // A different site starts a fresh search; a refresh keeps what he had chosen.
  useEffect(() => {
    const b = startingBrowse(site.site as SiteId)
    setQText('')
    setQ('')
    setBrowse(b)
    setChip(visibleChips(b.chips)[0]?.id ?? null)
    setSort(b.sorts[0]?.id ?? null)
    setFilters(emptyFilters())
    setMine(null)
  }, [site.site])

  useEffect(() => {
    let live = true
    setBrowseLive(false)
    setBrowseProblem(null)
    void call<Browse>('GET', `/v1/sites/${site.site}/browse`, site.title).then((r) => {
      if (!live) return
      if (r.kind !== 'ok') return setBrowseProblem(r)
      setBrowse(r.data)
      setBrowseLive(true)
      writeBrowse(site.site as SiteId, r.data)
      setChip((c) => c ?? visibleChips(r.data.chips)[0]?.id ?? null)
      setSort((c) => c ?? r.data.sorts[0]?.id ?? null)
    })
    return () => {
      live = false
    }
  }, [site.site, site.title, tick])

  const schema = browse?.filters ?? []
  // A search is ordered by the site's SEARCH orderings (Relevance, Newest, ...), browsing by its feed orderings: the hub
  // reads a sort id against the list for what is shown, so a browse id sent with a search was silently ignored.
  const sortList = q.trim() && browse?.search_sorts?.length ? browse.search_sorts : browse?.sorts ?? []
  const sortNow = sort && sortList.some((x) => x.id === sort) ? sort : sortList[0]?.id ?? null
  const path = browse ? `/v1/sites/${site.site}/models?${modelsQuery({ q, chip, sort: sortNow, cursor: null, filters }, schema)}` : null
  const isDefaultFeed = !q.trim() && activeCount(filters) === 0 && path === defaultFeedPath(site.site as SiteId, browse ?? startingBrowse(site.site as SiteId))
  const list = usePaged<Card>(path, site.title, tick, isDefaultFeed)
  const recent = usePaged<Card>(list.problem && list.problem.kind !== 'viaClient' ? '/v1/sites/recent' : null, site.title, tick)

  const printersDef = schema.find((f) => f.kind === 'printers')
  const filamentDef = schema.find((f) => f.kind === 'filament')
  // Printables: "Has a ready-made print file" (filter id ready_file, value 1), only when the site lists it.
  const readyDef = schema.find((f) => f.id === 'ready_file')
  const readyOn = !!readyDef && (readyDef.kind === 'single' ? filters.singles[readyDef.id] === '1' : (filters.lists[readyDef.id] ?? []).length > 0)
  const myIds = (home?.my_printers ?? []).map((p) => p.id)
  const onMine = !!printersDef && myIds.length > 0 && myIds.every((id) => (filters.lists[printersDef.id] ?? []).includes(id))
  const chips = visibleChips(browse?.chips ?? [])
  // The chosen chip is kept in view in the one scrolling row (it may be far to the right).
  const chipRow = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const on = chipRow.current?.querySelector<HTMLElement>('[aria-pressed="true"]')
    on?.scrollIntoView?.({ block: 'nearest', inline: 'center' })
  }, [chip, browse])

  // MakerWorld only: the person's own lists, from their own MakerWorld sign-in (optional).
  const mineRow = hasMineLists(site.site) && (
    <div className="sites-chips sites-chip-row" aria-label="Mine" data-testid="sites-mine-row">
      {MINE_KINDS.map((k) => (
        <button key={k.id} className="sites-chip" aria-pressed={mine === k.id} onClick={() => setMine(mine === k.id ? null : k.id)} data-testid={`sites-mine-${k.id}`}>
          Mine: {k.title}
        </button>
      ))}
    </div>
  )
  if (mine) {
    return (
      <div className="stack">
        {mineRow}
        <MineView key={`${site.site}-${mine}`} site={site} kind={mine} onOpen={onOpen} onOpenLibrary={onOpenLibrary} />
      </div>
    )
  }

  return (
    <div className="stack">
      <form
        className="sites-toolbar"
        onSubmit={(e) => {
          e.preventDefault()
          setQ(qText)
        }}
      >
        <input type="search" aria-label={`Search ${site.title}`} placeholder={`Search ${site.title}`} value={qText} onChange={(e) => setQText(e.target.value)} />
        {browse && sortList.length > 0 && (
          <select aria-label="Sort" value={sortNow ?? ''} onChange={(e) => setSort(e.target.value)}>
            {sortList.map((s) => (
              <option key={s.id} value={s.id}>{s.title}</option>
            ))}
          </select>
        )}
        <button type="button" className="secondary" onClick={() => setDrawer(true)} disabled={!browse || !browseLive} data-testid="sites-filters-open">
          Filters{activeCount(filters) ? ` (${activeCount(filters)})` : ''}
        </button>
        <button type="button" className="secondary" onClick={onRefresh} aria-label="Refresh">Refresh</button>
      </form>

      {chips.length > 0 && (
        <div className="sites-chips sites-chip-row" aria-label="My interests" data-testid="sites-chip-row" ref={chipRow}>
          {chips.map((c) => (
            <button key={c.id} className="sites-chip" aria-pressed={chip === c.id} onClick={() => setChip(c.id)}>
              {c.title}
            </button>
          ))}
        </div>
      )}

      {mineRow}

      {(printersDef || filamentDef || readyDef) && (
        <div className="sites-chips sites-chip-row" data-testid="sites-filter-row">
          {printersDef && (
            <button
              className="sites-chip"
              aria-pressed={onMine}
              onClick={() => setFilters((f) => ({ ...f, lists: { ...f.lists, [printersDef.id]: onMine ? [] : myIds } }))}
            >
              On my printers
            </button>
          )}
          {readyDef && (
            <button
              className="sites-chip"
              aria-pressed={readyOn}
              onClick={() =>
                setFilters((f) =>
                  readyDef.kind === 'single'
                    ? { ...f, singles: { ...f.singles, [readyDef.id]: readyOn ? null : '1' } }
                    : { ...f, lists: { ...f.lists, [readyDef.id]: readyOn ? [] : ['1'] } },
                )
              }
            >
              Has a ready-made print file
            </button>
          )}
          {filamentDef && (
            <button className="sites-chip" aria-pressed={!!filters.filament} onClick={() => setFilters((f) => ({ ...f, filament: f.filament ? null : 'material' }))}>
              My filament
            </button>
          )}
        </div>
      )}

      {list.notes.length > 0 && <div className="pp-caption muted selectable" data-testid="sites-notes">{list.notes.join(' ')}</div>}
      {list.stale && <div className="pp-caption muted" data-testid="sites-stale">This is a saved copy. The site did not answer just now.</div>}

      {browseProblem && <Problem problem={browseProblem} site={site} onRetry={onRefresh} />}
      {!browseProblem && <Grid list={list} site={site} onOpen={onOpen} onRetry={onRefresh} emptyText="Nothing matches. Try fewer filters." onOpenLibrary={onOpenLibrary} />}

      {list.problem && recent.items.length > 0 && (
        <>
          <h3 className="group-heading">Models you looked at recently</h3>
          <div className="sites-grid" data-testid="sites-recent">
            {recent.items.map((c) => (
              <CardTile key={`${c.site}-${c.id}`} card={c} onOpen={onOpen} />
            ))}
          </div>
        </>
      )}

      {drawer && (
        <FilterDrawer
          schema={schema}
          home={home}
          value={filters}
          onClose={() => setDrawer(false)}
          onConfirm={(v) => {
            setFilters(v)
            setDrawer(false)
          }}
        />
      )}
    </div>
  )
}

// ------------------------------------------------------------------------------------------------- Mine (MakerWorld)

/** "Mine: Likes / Collections / Downloads", from the customer's own MakerWorld session. Collections are folders (cover, name,
 *  how many models) and opening one lists its models. A signed-out session is a sign-in button, never "nothing here". */
function MineView({
  site,
  kind,
  onOpen,
  onOpenLibrary,
}: {
  site: SiteInfo
  kind: MineKind
  onOpen: (c: Card) => void
  onOpenLibrary?: (id?: string) => void
}) {
  type State =
    | { phase: 'loading' }
    | { phase: 'ok'; items: Card[]; collections: Collection[]; cursor: string | null; notes: string[]; loadingMore: boolean }
    | Exclude<MineOutcome<unknown>, { kind: 'ok' }>
  const [collection, setCollection] = useState<Collection | null>(null)
  const [state, setState] = useState<State>({ phase: 'loading' })
  const [tick, setTick] = useState(0)
  const [signingIn, setSigningIn] = useState(false)
  const gen = useRef(0)
  const title = MINE_KINDS.find((k) => k.id === kind)?.title ?? kind

  const fetchPage = useCallback(
    async (cursor: string | null): Promise<MineOutcome<CardPage>> => {
      const first = await call<CardPage>('GET', minePath(site.site, kind, cursor, collection?.id ?? null), site.title)
      return runViaSession(site.title, title.toLowerCase(), first)
    },
    [site.site, site.title, kind, collection, title],
  )

  useEffect(() => {
    const mine = ++gen.current
    setState({ phase: 'loading' })
    void fetchPage(null).then((r) => {
      if (mine !== gen.current) return
      if (r.kind !== 'ok') return setState(r)
      const page = r.data
      const items = page.items ?? []
      setState({ phase: 'ok', items, collections: page.collections ?? [], cursor: items.length ? (page.cursor ?? null) : null, notes: page.notes ?? [], loadingMore: false })
    })
  }, [fetchPage, tick])

  const more = () => {
    if (!('phase' in state) || state.phase !== 'ok' || !state.cursor || state.loadingMore) return
    const mine = gen.current
    const cursor = state.cursor
    setState({ ...state, loadingMore: true })
    void fetchPage(cursor).then((r) => {
      if (mine !== gen.current) return
      if (r.kind !== 'ok') return setState(r)
      const got = r.data.items ?? []
      setState((old) =>
        'phase' in old && old.phase === 'ok'
          ? { ...old, items: [...old.items, ...got], cursor: got.length ? (r.data.cursor ?? null) : null, loadingMore: false }
          : old,
      )
    })
  }

  const signIn = async () => {
    setSigningIn(true)
    try {
      await api.siteSignIn(site.site)
    } catch (e) {
      setState({ kind: 'error', sentence: message(e) })
      return
    } finally {
      setSigningIn(false)
    }
    setTick((t) => t + 1)
  }

  const back = collection && (
    <div className="stack">
      <button className="secondary" onClick={() => setCollection(null)} data-testid="sites-collection-back">
        ‹ Collections: {collection.title}
      </button>
    </div>
  )

  if ('phase' in state && state.phase === 'loading') return <div className="stack">{back}<Skeletons /></div>
  if (!('phase' in state)) {
    if (state.kind === 'signIn') {
      return (
        <div className="card detail-card sites-problem" data-testid="sites-mine-signin">
          <div className="pp-body">{state.sentence}</div>
          <div className="pp-caption muted">You sign in on {site.title}&apos;s own page. PrinterPilot never sees your password.</div>
          <div className="sites-actions">
            <button className="primary" onClick={() => void signIn()} disabled={signingIn} data-testid="sites-mine-signin-button">
              {signingIn ? `Signing in… (close the ${site.title} window when you are done)` : `Sign in to ${site.title}`}
            </button>
          </div>
        </div>
      )
    }
    return <div className="stack">{back}<Problem problem={state} site={site} onRetry={() => setTick((t) => t + 1)} /></div>
  }

  const folders = kind === 'collections' && !collection
  if (folders) {
    return (
      <div className="stack">
        {state.collections.length === 0 ? (
          <div className="pp-body muted" data-testid="sites-mine-empty">Nothing in your collections on {site.title} yet.</div>
        ) : (
          <div className="sites-grid" data-testid="sites-collections">
            {state.collections.map((c) => (
              <button key={c.id} className="sites-card" onClick={() => setCollection(c)} data-testid="sites-collection" aria-label={`${c.title}${collectionCountLine(c) ? `, ${collectionCountLine(c)}` : ''}`}>
                <Img src={c.image} className="sites-card-img" />
                {c.private && <span className="pill sites-fit-pill">Private</span>}
                <span className="sites-card-title pp-body-medium">{c.title}</span>
                {collectionCountLine(c) && <span className="sites-card-meta pp-caption muted">{collectionCountLine(c)}</span>}
              </button>
            ))}
          </div>
        )}
      </div>
    )
  }
  const list: Paged<Card> = {
    items: state.items, cursor: state.cursor, loading: false, loadingMore: state.loadingMore, problem: null, notes: state.notes, stale: false, more,
  }
  return (
    <div className="stack">
      {back}
      <Grid list={list} site={site} onOpen={onOpen} onRetry={() => setTick((t) => t + 1)} emptyText={`Nothing in your ${title.toLowerCase()} on ${site.title} yet.`} onOpenLibrary={onOpenLibrary} />
    </div>
  )
}

// ------------------------------------------------------------------------------------------------- model page

function Description({ blocks }: { blocks: ModelPage['description'] }) {
  const out: React.ReactNode[] = []
  let bullets: string[] = []
  const flush = (k: number) => {
    if (bullets.length) {
      out.push(
        <ul key={`ul${k}`}>
          {bullets.map((t, i) => (
            <li key={i}>{t}</li>
          ))}
        </ul>,
      )
      bullets = []
    }
  }
  blocks.forEach((b, i) => {
    if (b.type === 'li') return void bullets.push(b.text ?? '')
    flush(i)
    if (b.type === 'h') out.push(<h4 key={i} className="pp-headline">{b.text}</h4>)
    else if (b.type === 'img') out.push(<Img key={i} src={b.url} className="sites-desc-img" />)
    else out.push(<p key={i} className="pp-body">{b.text}</p>)
  })
  flush(blocks.length)
  return <div className="sites-desc selectable" data-testid="sites-description">{out}</div>
}

function CommentRow({ c }: { c: Comment }) {
  return (
    <div className="sites-comment" data-testid="sites-comment">
      <Avatar src={c.author.avatar} name={c.author.name} />
      <div>
        <div className="pp-caption-medium">
          {c.author.name} {c.is_make && <span className="pill">Make</span>} {c.rating !== null && <span className="muted">{'★'.repeat(Math.round(c.rating))}</span>}
        </div>
        <div className="pp-body selectable">{c.text}</div>
        {c.images.length > 0 && (
          <div className="sites-comment-imgs">
            {c.images.slice(0, 4).map((u) => (
              <Img key={u} src={u} className="sites-comment-img" />
            ))}
          </div>
        )}
      </div>
    </div>
  )
}

function AllComments({ site, id, siteInfo }: { site: SiteId; id: string; siteInfo: SiteInfo }) {
  const list = usePaged<Comment>(`/v1/sites/${site}/models/${encodeURIComponent(id)}/comments`, siteInfo.title, 0)
  return (
    <div className="stack" data-testid="sites-all-comments">
      {list.problem && <Problem problem={list.problem} site={siteInfo} />}
      {list.loading && <Skeletons n={2} />}
      {list.items.map((c) => (
        <CommentRow key={c.id} c={c} />
      ))}
      <Sentinel onVisible={list.more} active={!!list.cursor && !list.problem} />
    </div>
  )
}

function ModelView({
  site,
  id,
  onDesigner,
  onOpenModel,
  onOpenLibrary,
  printers,
}: {
  site: SiteInfo
  id: string
  printers: MyPrinter[]
  onDesigner: (d: { id: string; name: string }) => void
  onOpenModel: (m: ModelChoice) => void
  onOpenLibrary: (id?: string) => void
}) {
  const [page, setPage] = useState<ModelPage | null>(null)
  const [problem, setProblem] = useState<Exclude<SiteResult<unknown>, { kind: 'ok' }> | null>(null)
  const [shot, setShot] = useState(0)
  const [busy, setBusy] = useState<null | 'print' | 'add'>(null)
  const [askPersonal, setAskPersonal] = useState(false)
  const [addProblem, setAddProblem] = useState<ShownProblem | null>(null)
  // Which add the sign-in button tries again: Print this (then open in Make) or Add to Library.
  const lastAddOpens = useRef(false)
  const [added, setAdded] = useState<string | null>(null)
  const [allComments, setAllComments] = useState(false)
  const [tick, setTick] = useState(0)
  const [fits, setFits] = useState<Fits | null | 'loading'>('loading')
  // The hub path of one measurable file of this model (POST .../measure), for the "How many fit" line. null = nothing.
  const [measured, setMeasured] = useState<{ path: string; name: string } | null>(null)
  const [moreOpen, setMoreOpen] = useState(false)
  const [flow, setFlow] = useState<{ dest: Dest; n: number } | null>(null)

  useEffect(() => {
    let live = true
    setPage(null)
    setProblem(null)
    void call<ModelPage>('GET', `/v1/sites/${site.site}/models/${encodeURIComponent(id)}`, site.title).then((r) => {
      if (!live) return
      if (r.kind === 'ok') setPage(r.data)
      else setProblem(r)
    })
    return () => {
      live = false
    }
  }, [site.site, site.title, id, tick])

  // Whether it fits his printers can take seconds, so it is asked for after the page is up and shown when it arrives.
  // A failure here is only "no badges": the page stands without it.
  const loaded = !!page
  useEffect(() => {
    if (!loaded) return
    let live = true
    setFits('loading')
    void call<Fits>('GET', `/v1/sites/${site.site}/models/${encodeURIComponent(id)}/fits`, site.title).then((r) => {
      if (live) setFits(r.kind === 'ok' ? r.data : null)
    })
    return () => {
      live = false
    }
  }, [loaded, site.site, site.title, id])

  // HOW MANY FIT, from the model's own file: asked once per model after the page is up (the hub caches the file). Any
  // answer but 200 (409 fetch_via_client on MakerWorld, 422 nothing measurable, errors) shows nothing at all: the
  // per-printer pills above stand alone. The model is not in the Library, so the line has no Prepare.
  useEffect(() => {
    if (!loaded) return
    let live = true
    setMeasured(null)
    void call<{ path: string; name: string }>('POST', `/v1/sites/${site.site}/models/${encodeURIComponent(id)}/measure`, site.title, {}).then((r) => {
      if (live && r.kind === 'ok' && r.data?.path) setMeasured({ path: r.data.path, name: r.data.name || r.data.path })
    })
    return () => {
      live = false
    }
  }, [loaded, site.site, site.title, id])

  if (problem) return <Problem problem={problem} site={site} onRetry={() => setTick((t) => t + 1)} />
  if (!page) return <div className="muted pp-body" data-testid="sites-model-loading"><span className="spinner" /> Opening…</div>

  const nc = page.licence && page.licence.commercial_ok === false
  const choice = bestChoice(page)
  // MyMiniFactory: a key cannot download, so the honest button opens the model's page, where he signs in and downloads.
  const siteOnly = siteOnlyDownload(page)

  // Adds the best match to the Library through the hub (the same Library the share sheet adds to). Never slices.
  const add = async (thenOpen: boolean) => {
    lastAddOpens.current = thenOpen
    setBusy(thenOpen ? 'print' : 'add')
    setAddProblem(null)
    setAdded(null)
    setFlow(null)
    const r = await addToLibrary(site, id, page)
    setBusy(null)
    if (r.kind !== 'ok') return setAddProblem(r)
    const itemId = r.itemId
    if (!thenOpen || !itemId) return setAdded(itemId ?? '')
    // Open it the way a running print's render opens its Library model: find the model the Library now lists.
    try {
      const lib = await api.modelworkLibrary()
      const m = lib.models.find((x) => x.id === itemId)
      if (m) return onOpenModel(m)
    } catch {
      /* fall through to the Library, which lists it */
    }
    onOpenLibrary(itemId)
  }

  const printThis = () => (nc ? setAskPersonal(true) : void add(true))

  return (
    <div className="stack sites-model" data-testid="sites-model">
      {page.stale && <div className="pp-caption muted" data-testid="sites-stale">This is a saved copy. The site did not answer just now.</div>}
      <div className="sites-model-top">
        <div className="sites-gallery">
          <Img src={page.images[shot]?.url} className="sites-hero-img" alt={page.title} />
          {page.images.length > 1 && (
            <div className="sites-thumbs">
              {page.images.map((im, i) => (
                <button key={im.url} className="sites-thumb" aria-pressed={i === shot} aria-label={`Picture ${i + 1}`} onClick={() => setShot(i)}>
                  <Img src={im.thumb || im.url} />
                </button>
              ))}
            </div>
          )}
        </div>
        <div className="stack sites-model-info">
          <h2 className="pp-title" style={{ margin: 0 }}>{page.title}</h2>
          <div className="pp-body">
            {/* A designer id is a number on MakerWorld/Printables and a USERNAME on Thingiverse; the hub sends none for an
                account it could not name, and then there is no page to open. */}
            {hasDesignerPage(page.designer) ? (
              <button className="linklike" onClick={() => onDesigner({ id: String(page.designer.id), name: page.designer.name })} data-testid="sites-designer">
                <Avatar src={page.designer.avatar} name={page.designer.name} /> {page.designer.name}
              </button>
            ) : (
              <span data-testid="sites-designer-plain"><Avatar src={page.designer?.avatar} name={page.designer?.name ?? '?'} /> {page.designer?.name}</span>
            )}
          </div>
          <div className="pp-caption muted" data-testid="sites-attribution">by {page.designer.name} on {site.title}</div>
          <div className="sites-licence">
            <span className="pill" data-testid="sites-licence-badge">{page.licence.code}</span>
            <span className="pp-caption">{page.licence.name}</span>
          </div>
          <div className="sites-fits" data-testid="sites-fits">
            {fits === 'loading' && (
              <span className="pp-caption muted" data-testid="sites-fits-loading"><span className="spinner" /> Checking your printers…</span>
            )}
            {fits && fits !== 'loading' &&
              fits.printers.map((p) => (
                <span
                  key={p.printer_id}
                  className={`pill sites-fit sites-fit-${p.verdict}`}
                  title={p.basis}
                  data-testid={`fit-${p.verdict}`}
                >
                  {p.verdict === 'fits'
                    ? `Fits ${p.name}${p.copies && p.copies > 1 ? ` (${p.copies} at once)` : ''}`
                    : p.verdict === 'too_big'
                      ? `Too big for ${p.name}. ${p.basis}`
                      : `${p.name}: not sure`}
                </span>
              ))}
            {measured && (
              <div data-testid="sites-fits-line">
                <FitsLine path={measured.path} name={measured.name} />
              </div>
            )}
          </div>
          {nc && (
            <div className="sites-nc" role="note" data-testid="sites-nc-banner">
              Not for commercial use{page.licence.note && page.licence.note !== 'Not for commercial use.' ? `. ${page.licence.note}` : '.'}
            </div>
          )}
          <div className="pp-caption muted">
            {(['likes', 'downloads', 'prints', 'makes', 'comments'] as const)
              .filter((k) => page.stats?.[k] !== null && page.stats?.[k] !== undefined)
              .map((k) => `${count(page.stats[k])} ${k}`)
              .join(' · ')}
            {page.stats?.rating ? ` · ★ ${page.stats.rating}` : ''}
          </div>
          <div className="sites-actions">
            {siteOnly ? (
              <>
                <button className="primary" onClick={() => openOnSite(page.url)} data-testid="sites-download-on-site">Download on {site.title}</button>
                <div className="pp-caption muted" data-testid="sites-download-on-site-note">{SITE_ONLY_NOTE}</div>
              </>
            ) : (
              <>
                <button className="primary" disabled={!choice || busy !== null} onClick={printThis} data-testid="sites-print-this">
                  {busy === 'print' ? 'Adding…' : 'Print this'}
                </button>
                <button className="secondary" disabled={!choice || busy !== null} onClick={() => void add(false)} data-testid="sites-add-library">
                  {busy === 'add' ? 'Adding…' : 'Add to Library'}
                </button>
                <button className="secondary" onClick={() => openOnSite(page.url)}>Open on {site.title}</button>
              </>
            )}
            {/* THE SECONDARY ADDS: Add to list and Add to queue, each into the Library first (the same road as Add to
                Library), then the shared AddTo with its menu open. */}
            {!siteOnly && <span className="sites-more">
              <button
                className="secondary"
                aria-label="More: add to a list or a queue"
                aria-expanded={moreOpen}
                disabled={!choice || busy !== null}
                onClick={() => setMoreOpen((o) => !o)}
                data-testid="sites-more"
              >
                ⋯
              </button>
              {moreOpen && (
                <span className="addto-pop card" role="menu" data-testid="sites-more-menu">
                  {(['list', 'queue'] as const).map((d) => (
                    <button
                      key={d}
                      className="choice"
                      role="menuitem"
                      onClick={() => {
                        setMoreOpen(false)
                        setAdded(null)
                        setAddProblem(null)
                        setFlow((f) => ({ dest: d, n: (f?.n ?? 0) + 1 }))
                      }}
                      data-testid={`sites-more-${d}`}
                    >
                      {d === 'list' ? 'Add to list' : 'Add to queue'}
                    </button>
                  ))}
                </span>
              )}
            </span>}
          </div>
          {flow && (
            <SiteAddFlow
              key={flow.n}
              site={site}
              id={id}
              page={page}
              dest={flow.dest}
              onClose={() => setFlow(null)}
              onOpenLibrary={onOpenLibrary}
              testId="sites-model-flow"
            />
          )}
          {added !== null && (
            <div className="pp-body" data-testid="sites-added">
              Added to your Library.{' '}
              {added && <button className="linklike" onClick={() => onOpenLibrary(added)}>Open it</button>}
            </div>
          )}
          {addProblem && <Problem problem={addProblem} site={site} fallbackUrl={page.url} onSignedIn={() => void add(lastAddOpens.current)} />}
        </div>
      </div>

      {page.profiles.length > 0 && (
        <>
          <h3 className="group-heading">Print profiles</h3>
          <div className="stack" data-testid="sites-profiles">
            {page.profiles.map((p) => (
              <div key={p.id} className="card detail-card">
                <div className="row-between">
                  <span className="pp-body-medium">{p.title}</span>
                  <span className="pp-caption muted">{[p.printer, p.nozzle_mm ? `${p.nozzle_mm} mm` : '', duration(p.seconds), p.grams ? `${p.grams} g` : ''].filter(Boolean).join(' · ')}</span>
                </div>
                <div className="sites-chips">
                  {(p.matches?.fits?.length ? p.matches.fits : p.matches?.printer_id ? [p.matches.printer_id] : []).map((pid) => (
                    <span key={pid} className="pill" data-testid="match-printer">Fits your {printers.find((x) => x.id === pid)?.name ?? 'printer'}</span>
                  ))}
                  {p.matches?.filament === true && <span className="pill" data-testid="match-filament">Uses your {p.colours[0]?.material ?? 'filament'}</span>}
                </div>
              </div>
            ))}
          </div>
        </>
      )}

      {page.files.length > 0 && (
        <>
          <h3 className="group-heading">Files</h3>
          <div className="stack" data-testid="sites-files">
            {page.files.map((f) => (
              <div key={f.id} className="card detail-card row-between">
                <span className="pp-body-medium">{f.name}</span>
                <span className="pp-caption muted">{f.kind.toUpperCase()}{f.size ? ` · ${Math.max(1, Math.round(f.size / 1024))} KB` : ''}</span>
              </div>
            ))}
          </div>
        </>
      )}

      {page.description.length > 0 && (
        <>
          <h3 className="group-heading">About this model</h3>
          <Description blocks={page.description} />
        </>
      )}

      <h3 className="group-heading">Comments</h3>
      {allComments ? (
        <AllComments site={site.site} id={id} siteInfo={site} />
      ) : (
        <div className="stack">
          {page.comments_preview.length === 0 && <div className="pp-body muted">No comments yet.</div>}
          {page.comments_preview.map((c) => (
            <CommentRow key={c.id} c={c} />
          ))}
          {(page.stats?.comments ?? page.comments_preview.length) > 0 && (
            <button className="secondary" onClick={() => setAllComments(true)} data-testid="sites-all-comments-btn">All comments</button>
          )}
        </div>
      )}

      {askPersonal && (
        <div className="sites-drawer-wrap">
          <div className="sites-drawer sites-confirm" role="dialog" aria-label="Personal prints only" data-testid="sites-nc-confirm">
            <div className="sites-nc">Not for commercial use.</div>
            <div className="pp-body">For personal prints only. Continue?</div>
            <div className="sites-actions">
              <button className="secondary" onClick={() => setAskPersonal(false)}>Cancel</button>
              <button
                className="primary"
                onClick={() => {
                  setAskPersonal(false)
                  void add(true)
                }}
              >
                Continue
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

// ------------------------------------------------------------------------------------------------- designer page

function DesignerView({
  site,
  designer,
  onOpen,
  onOpenLibrary,
}: {
  site: SiteInfo
  designer: { id: string; name: string }
  onOpen: (c: Card) => void
  onOpenLibrary?: (id?: string) => void
}) {
  const [tick, setTick] = useState(0)
  const list = usePaged<Card>(`/v1/sites/${site.site}/designers/${encodeURIComponent(designer.id)}`, site.title, tick)
  return (
    <div className="stack" data-testid="sites-designer-page">
      <h2 className="pp-title" style={{ margin: 0 }}>{designer.name}</h2>
      <div className="pp-caption muted">Models by {designer.name} on {site.title}</div>
      <Grid list={list} site={site} onOpen={onOpen} onRetry={() => setTick((t) => t + 1)} emptyText="No models to show." onOpenLibrary={onOpenLibrary} />
    </div>
  )
}

// ------------------------------------------------------------------------------------------------- the screen

type View = { v: 'browse' } | { v: 'model'; id: string } | { v: 'designer'; id: string; name: string }

export default function Sites({
  onBack,
  onOpenModel,
  onOpenLibrary,
  openAt = null,
}: {
  /** A result chosen in Make's one search: open straight on its page (Back returns to Make). */
  openAt?: { site: SiteId; id: string } | null
  onBack: () => void
  /** A model that was just added: opens it in Make with its render, the way a running print's model render does. */
  onOpenModel: (m: ModelChoice) => void
  /** Fallback: the Library, marked on the new item. */
  onOpenLibrary: (id?: string) => void
}) {
  const [home, setHome] = useState<SitesHome | null>(null)
  const [homeProblem, setHomeProblem] = useState<Exclude<SiteResult<unknown>, { kind: 'ok' }> | null>(null)
  const [siteId, setSiteId] = useState<SiteId>(openAt?.site ?? lastSite)
  const [stack, setStack] = useState<View[]>(openAt ? [{ v: 'model', id: openAt.id }] : [{ v: 'browse' }])
  const [tick, setTick] = useState(0)

  useEffect(() => {
    let live = true
    void call<SitesHome>('GET', '/v1/sites', 'The hub').then((r) => {
      if (!live) return
      if (r.kind !== 'ok') return setHomeProblem(r)
      setHome(r.data)
    })
    return () => {
      live = false
    }
  }, [tick])

  const sites = home?.sites?.length ? home.sites : FALLBACK_SITES
  const site = sites.find((s) => s.site === siteId) ?? sites[0]
  const view = stack[stack.length - 1]
  const push = (v: View) => setStack((s) => [...s, v])
  const pop = () => setStack((s) => (s.length > 1 ? s.slice(0, -1) : s))
  const openCard = (c: Card) => push({ v: 'model', id: c.id })

  return (
    <>
      <div className="page-head">
        <h1 className="pp-large-title" style={{ margin: 0 }}>Online models</h1>
      </div>
      <div className="stack" data-testid="sites-screen">
        <div className="sites-toolbar">
          <button className="secondary" onClick={() => (stack.length > 1 ? pop() : onBack())} data-testid="sites-back">‹ {stack.length > 1 ? 'Back' : 'Make'}</button>
          <div className="sites-switch" role="group" aria-label="Site">
            {sites.map((s) => (
              <button
                key={s.site}
                className="sites-chip"
                aria-pressed={s.site === site.site}
                onClick={() => {
                  setSiteId(s.site)
                  rememberSite(s.site)
                  setStack([{ v: 'browse' }])
                }}
              >
                {s.title}
              </button>
            ))}
          </div>
        </div>

        {homeProblem && (
          <div className="pp-caption muted" data-testid="sites-home-problem">
            {homeProblem.kind === 'error' || homeProblem.kind === 'unavailable' ? homeProblem.sentence : VIA_CLIENT_SENTENCE} You can still open {site.title} in your browser.{' '}
            <button className="linklike" onClick={() => openOnSite(site.web_url)}>Open on {site.title}</button>
          </div>
        )}

        {!site.native ? (
          <div className="card detail-card">
            <div className="pp-body selectable">{site.why_not ?? `${site.title} cannot be browsed here yet.`}</div>
            <div className="sites-actions">
              <button className="primary" onClick={() => openOnSite(site.web_url)} data-testid="sites-open-site">Open on {site.title}</button>
            </div>
          </div>
        ) : (
          <>
            {/* The browse view stays mounted under a model or designer page, so Back returns to the same search, filters,
                chips and pages he had, not a fresh feed. */}
            <div style={{ display: view.v === 'browse' ? undefined : 'none' }}>
              <BrowseView site={site} home={home} onOpen={openCard} tick={tick} onRefresh={() => setTick((t) => t + 1)} onOpenLibrary={onOpenLibrary} />
            </div>
            {view.v === 'browse' ? null : view.v === 'model' ? (
          <ModelView
            key={`${site.site}-${view.id}`}
            site={site}
            id={view.id}
            onDesigner={(d) => push({ v: 'designer', ...d })}
            onOpenModel={onOpenModel}
            onOpenLibrary={onOpenLibrary}
            printers={home?.my_printers ?? []}
          />
            ) : (
              <DesignerView site={site} designer={view} onOpen={openCard} onOpenLibrary={onOpenLibrary} />
            )}
          </>
        )}
      </div>
    </>
  )
}
