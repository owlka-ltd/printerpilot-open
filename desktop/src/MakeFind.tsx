// MAKE (redesign, mockup mac-06): one search across his models and every model site, each site result with "Fits ..." for his
// printers, "Search with AI" beside the search box, and "Bring your own": From a file, Shapes, Sketch, Describe it (and Meshy
// when the hub holds a key), each opening its screen. Shapes, Sketch, Describe it and AI search were greyed "Later" by the
// redesign (#499, after an outside design review advised deferring creation) and came back: the user. Every model opens THE
// ONE MODEL PAGE.
//
// What the old Files and Models tabs offered is reached from here, so nothing became unreachable when the sidebar dropped
// to four: "All your models" opens the Library screen (`Models.tsx`), "Files on your Mac" the folder (`Files.tsx`), and a
// site result opens its own page (`Sites.tsx`), whose "Print this" lands on the model page.
//
// Reads only. Nothing here slices, queues or reaches a printer: the model page's one button does that.
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import './rd-make.css'
import { api, message, type ModelChoice } from './api'
import { Arrival, MakeClassic, type MakeDoorId } from './Make'
import { CHIPS, FIND_SITES, cardLine, fitsLine, interleave, mine, saveSearch, savedSearch, shownSites, siteResults, siteTitle, usableSites, type Chip, type FindSite } from './makeFindLogic'
import ModelPage from './ModelPage'
import Models from './Models'
import Files from './Files'
import { LinkImport, looksLikeLink } from './LinkImport'
import Sites from './Sites'
import { Picture } from './Picture'
import { interpret, safeImage, type Card, type SiteId } from './sitesLogic'
import { IconFile, IconHex, IconPencil, IconSearch, IconSparkle } from './rdIcons'

export type MakeView =
  | { v: 'find' }
  | { v: 'page'; path: string; name: string; printerId?: string }
  | { v: 'door'; door: MakeDoorId; text?: string }
  | { v: 'site'; site: SiteId; id: string }
  | { v: 'sites' }
  | { v: 'library'; id?: string }
  | { v: 'files' }
  | { v: 'arrival'; file: File }

export interface MakeProps {
  /** Kept for the App's existing wiring; Make no longer sends him to other tabs for files or models. */
  onGo?: (to: never) => void
  onOpenModel?: (m: ModelChoice) => void
  onOpenLibrary?: (id?: string) => void
  /** A design chosen on the Library screen: opens in the design workbench. */
  openDesign?: string | null
  /** Open the model page straight away (Jobs' "Prepare again" and "Open the model", chat, a running print's model). */
  openPage?: { path: string; name: string; printerId?: string } | null
  /** Open the Library or the Files folder straight away (what the old Models and Files tabs were). */
  openView?: 'library' | 'files' | null
  /** Search for this (a queued job whose model could not be told). */
  search?: string | null
  /** "Open Jobs" after a print was sent. */
  onOpenJobs?: () => void
}

const SEARCH_DELAY_MS = 350

function useMine() {
  const [models, setModels] = useState<ModelChoice[] | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  useEffect(() => {
    let live = true
    api
      .modelworkLibrary()
      .then((l) => live && setModels(l.models.filter((m) => m.path)))
      .catch((e) => live && setProblem(message(e)))
    return () => {
      live = false
    }
  }, [])
  return { models, problem }
}

interface SiteState {
  cards: Card[]
  loading: boolean
  problems: string[]
}

function useSiteSearch(text: string, sites: FindSite[]): SiteState {
  const [state, setState] = useState<SiteState>({ cards: [], loading: false, problems: [] })
  const gen = useRef(0)
  const key = sites.join(',')
  useEffect(() => {
    const q = text.trim()
    const mineGen = ++gen.current
    if (!q || !sites.length) {
      setState({ cards: [], loading: false, problems: [] })
      return
    }
    setState((s) => ({ ...s, loading: true }))
    const t = setTimeout(() => {
      void Promise.all(
        sites.map(async (site) => {
          const title = siteTitle(site)
          try {
            const r = await api.sitesCall('GET', `/v1/sites/${site}/models?q=${encodeURIComponent(q)}`, null)
            const got = interpret<{ items: Card[] }>(r.status, r.body, title)
            if (got.kind === 'ok') return { cards: got.data.items ?? [], problem: null }
            return { cards: [], problem: got.kind === 'unavailable' || got.kind === 'error' ? `${title} didn't answer.` : `${title} needs you to sign in.` }
          } catch (e) {
            return { cards: [], problem: message(e) }
          }
        }),
      ).then((answers) => {
        if (mineGen !== gen.current) return
        setState({ cards: interleave(...answers.map((x) => x.cards)), loading: false, problems: answers.map((x) => x.problem).filter((p): p is string => !!p) })
      })
    }, SEARCH_DELAY_MS)
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [text, key])
  return state
}

function SiteTile({ c, printers, onOpen }: { c: Card; printers: { id: string; name: string }[]; onOpen: () => void }) {
  const img = safeImage(c.image)
  const fits = fitsLine(c.fits, printers)
  return (
    <button className="tile" onClick={onOpen} data-testid={`make-site-${c.site}-${c.id}`}>
      <div className="pic">{img ? <img src={img} alt="" /> : null}</div>
      <div className="ti ell">{c.title}</div>
      <div className="cap ell">{cardLine(c)}</div>
      {fits && <div className="fits ell">{fits}</div>}
    </button>
  )
}

function MineTile({ m, onOpen }: { m: ModelChoice; onOpen: () => void }) {
  return (
    <button className="tile" onClick={onOpen} data-testid={`make-mine-${m.id}`}>
      <div className="pic">
        <Picture of={{ path: m.path }} hint={null} opensItself />
      </div>
      <div className="ti ell">{m.name.replace(/\.(3mf|stl|step|stp|obj)$/i, '')}</div>
      <div className="cap ell">Yours{m.format ? ` · ${m.format}` : ''}</div>
    </button>
  )
}

/** Bring your own: each door opens its screen (Make.tsx `doorScreen`). */
const DOORS: { id: MakeDoorId; t: string; icon: ReactNode }[] = [
  { id: 'shapes', t: 'Shapes', icon: <IconHex /> },
  { id: 'sketch', t: 'Sketch', icon: <IconPencil /> },
  { id: 'describe', t: 'Describe it', icon: <IconSparkle /> },
]

function Find({ onView, initialSearch }: { onView: (v: MakeView) => void; initialSearch: string | null }) {
  const [text, setText] = useState(initialSearch ?? savedSearch())
  const [chip, setChip] = useState<Chip>('all')
  const [printers, setPrinters] = useState<{ id: string; name: string }[]>([])
  const picker = useRef<HTMLInputElement>(null)
  // Meshy is offered only when the hub can already make a model (its key is on the hub); asked, never assumed.
  const [meshy, setMeshy] = useState(false)
  useEffect(() => {
    api
      .makeHome()
      .then((h) => setMeshy(h.doors.some((d) => d.options.some((o) => o.id === 'meshy' && !o.comingNext))))
      .catch(() => setMeshy(false))
  }, [])
  const { models, problem } = useMine()
  // Thingiverse and MyMiniFactory only when the hub holds a key for them; a hub that does not say keeps all four.
  const [usable, setUsable] = useState<FindSite[]>(() => FIND_SITES.map((s) => s.id))
  useEffect(() => {
    let live = true
    api
      .sitesCall('GET', '/v1/sites', null)
      .then((r) => live && r.status === 200 && setUsable(usableSites((r.body as { sites?: { site: string; needs_key?: boolean | null }[] } | null)?.sites)))
      .catch(() => undefined)
    return () => {
      live = false
    }
  }, [])
  // A chip chosen before the hub said it has no key for that site goes back to All with the chip.
  useEffect(() => {
    if (FIND_SITES.some((s) => s.id === chip) && !usable.includes(chip as FindSite)) setChip('all')
  }, [chip, usable])
  const sites = useMemo(() => shownSites(chip, usable), [chip, usable])
  const found = useSiteSearch(text, sites)
  useEffect(() => {
    api
      .printers()
      .then((p) => setPrinters(p.map((x) => ({ id: x.id, name: x.name }))))
      .catch(() => setPrinters([]))
  }, [])
  useEffect(() => saveSearch(text), [text])
  // A model page's address pasted into the search (review gap 16): offered as "Add this link to your Library".
  const [linkOpen, setLinkOpen] = useState(false)
  const [linkSaid, setLinkSaid] = useState<string | null>(null)
  const isLink = looksLikeLink(text)

  const yours = chip === 'all' || chip === 'mine' || chip === 'fits' ? mine(models ?? [], text) : []
  const shownMine = text.trim() ? yours : yours.slice(0, 12)
  const results = siteResults(found.cards, chip)

  return (
    <div data-testid="make-home">
      <div className="top">
        <h1 className="h1 grow">Make</h1>
        <button className="btn sec" onClick={() => picker.current?.click()} data-testid="make-open-file">
          <IconFile /> Open a file
        </button>
      </div>
      <input
        ref={picker}
        type="file"
        accept=".3mf,.stl,.step,.stp,.zip"
        style={{ display: 'none' }}
        data-testid="make-file-input"
        onChange={(e) => {
          const f = e.target.files?.[0]
          e.target.value = ''
          if (f) onView({ v: 'arrival', file: f })
        }}
      />
      <div className="row" style={{ gap: 14, flexWrap: 'wrap' }}>
        <label className="search">
          <IconSearch />
          <input
            aria-label="Search your models and the model sites"
            placeholder="Search your models and the model sites"
            value={text}
            onChange={(e) => setText(e.target.value)}
            data-testid="make-search"
          />
          {text && (
            <button className="x" aria-label="Clear the search" onClick={() => setText('')}>
              ×
            </button>
          )}
        </label>
        <div className="chips" role="group" aria-label="Show">
          {CHIPS.filter((c) => !FIND_SITES.some((s) => s.id === c.id) || usable.includes(c.id as FindSite)).map((c) => (
            <button key={c.id} className="chipx" aria-pressed={chip === c.id} onClick={() => setChip(c.id)} data-testid={`make-chip-${c.id}`}>
              {c.label}
            </button>
          ))}
        </div>
      </div>

      <button className="btn sec sm" style={{ marginTop: 10 }} onClick={() => onView({ v: 'door', door: 'findboth', text })} data-testid="make-ai-search">
        <IconSparkle /> Search with AI
      </button>

      {isLink && (
        <div className="card row" style={{ gap: 12, padding: 14, marginTop: 12 }} data-testid="make-link-row">
          <div className="grow">
            <div className="ti">That is a link to a web page</div>
            <div className="cap">Save it to your Library, and download the model from it when you are ready.</div>
          </div>
          <button className="btn" onClick={() => setLinkOpen(true)} data-testid="make-link-add">
            Add this link to your Library
          </button>
        </div>
      )}
      {linkSaid && (
        <div className="cap" role="status" style={{ marginTop: 8 }} data-testid="make-link-said">
          {linkSaid}
        </div>
      )}
      {linkOpen && (
        <LinkImport
          url={text}
          onClose={() => setLinkOpen(false)}
          onArrived={(a) => {
            setLinkOpen(false)
            setLinkSaid(a.addedLine)
            setText('')
          }}
        />
      )}

      {!FIND_SITES.some((s) => s.id === chip) && (
        <>
          <div className="row">
            <div className="sect grow">
              Your models{text.trim() ? ` · ${yours.length} match${yours.length === 1 ? '' : ''}` : ''}
            </div>
            <button className="link cap" style={{ color: 'var(--mark-strong)' }} onClick={() => onView({ v: 'library' })} data-testid="make-all-models">
              All your models
            </button>
            <button className="link cap" style={{ color: 'var(--mark-strong)', marginLeft: 12 }} onClick={() => onView({ v: 'files' })} data-testid="make-files">
              Files on your Mac
            </button>
          </div>
          {problem && <div className="cap">{problem}</div>}
          {models === null && !problem ? (
            <div className="tiles">
              {[0, 1, 2, 3].map((i) => (
                <div key={i} className="skeleton" />
              ))}
            </div>
          ) : shownMine.length ? (
            <div className="tiles">
              {shownMine.map((m) => (
                <MineTile key={m.id} m={m} onOpen={() => onView({ v: 'page', path: m.path, name: m.name.replace(/\.(3mf|stl|step|stp|obj)$/i, '') })} />
              ))}
            </div>
          ) : (
            <div className="cap" style={{ margin: '0 4px' }}>
              {text.trim() ? 'None of your models match.' : 'Nothing here yet.'}
            </div>
          )}
        </>
      )}

      {sites.length > 0 && (
        <>
          <div className="row">
            <div className="sect grow">
              {sites.length > 1 ? 'Model sites' : siteTitle(sites[0])}
              {text.trim() && !found.loading ? ` · ${results.length} result${results.length === 1 ? '' : 's'}` : ''}
            </div>
            <button className="link cap" style={{ color: 'var(--mark-strong)' }} onClick={() => onView({ v: 'sites' })} data-testid="make-browse-sites">
              Browse the sites
            </button>
          </div>
          {!text.trim() ? (
            <div className="cap" style={{ margin: '0 4px' }}>Type above to search the model sites.</div>
          ) : found.loading ? (
            <div className="tiles">
              {[0, 1, 2, 3, 4, 5].map((i) => (
                <div key={i} className="skeleton" />
              ))}
            </div>
          ) : (
            <>
              {found.problems.map((p) => (
                <div key={p} className="cap" role="status" style={{ margin: '0 4px 8px' }}>
                  {p}
                </div>
              ))}
              {results.length ? (
                <div className="tiles">
                  {results.map((c) => (
                    <SiteTile key={`${c.site}-${c.id}`} c={c} printers={printers} onOpen={() => onView({ v: 'site', site: c.site, id: c.id })} />
                  ))}
                </div>
              ) : (
                !found.problems.length && <div className="cap" style={{ margin: '0 4px' }}>Nothing found on the sites.</div>
              )}
            </>
          )}
        </>
      )}

      <div className="sect">Bring your own</div>
      <div className="bring">
        <button className="door" onClick={() => picker.current?.click()} data-testid="make-from-file">
          <div style={{ display: 'flex', justifyContent: 'center', color: 'var(--mark-strong)' }}>
            <IconFile />
          </div>
          <div className="t">From a file</div>
        </button>
        {DOORS.map((d) => (
          <button key={d.id} className="door" onClick={() => onView({ v: 'door', door: d.id })} data-testid={`make-door-${d.id}`}>
            <div style={{ display: 'flex', justifyContent: 'center', color: 'var(--mark-strong)' }}>{d.icon}</div>
            <div className="t">{d.t}</div>
          </button>
        ))}
        {meshy && (
          // Only when the hub already holds a Meshy key: the app never asks for one.
          <button className="door" onClick={() => onView({ v: 'door', door: 'meshy' })} data-testid="make-door-meshy">
            <div style={{ display: 'flex', justifyContent: 'center', color: 'var(--mark-strong)' }}>
              <IconSparkle />
            </div>
            <div className="t">Meshy</div>
          </button>
        )}
      </div>
    </div>
  )
}

/** A Back bar for the screens Make opens that have their own headings. */
function BackToMake({ onBack, label = 'Make' }: { onBack: () => void; label?: string }) {
  return (
    <button className="btn sec sm" style={{ marginBottom: 12 }} onClick={onBack} data-testid="make-back">
      ‹ {label}
    </button>
  )
}

export default function Make({ openDesign = null, openPage = null, openView = null, search = null, onOpenJobs, onOpenModel }: MakeProps) {
  // A design chosen in the Library (below) opens in the design workbench, Make's older screen, exactly as one chosen from
  // the App's own Library does. Without this the Library here listed no designs at all, so a saved design (a logo, a
  // shape) could not be reopened from Make once the sidebar dropped to four places.
  const [design, setDesign] = useState<string | null>(openDesign)
  const [view, setView] = useState<MakeView>(
    openPage ? { v: 'page', ...openPage } : openView === 'library' ? { v: 'library' } : openView === 'files' ? { v: 'files' } : { v: 'find' },
  )
  const back = () => setView({ v: 'find' })
  const openModelChoice = (m: ModelChoice) => {
    if (m.path) setView({ v: 'page', path: m.path, name: m.name.replace(/\.(3mf|stl|step|stp|obj)$/i, '') })
    else onOpenModel?.(m)
  }

  // A design opens in the design workbench, which is still the Make tab's older screen.
  if (design)
    return (
      <MakeClassic
        openDesign={design}
        // Each place the older screens send him to is the one they name: "Print it from Files" opens Files, "Look inside"
        // the Library, "Open the queue to print it" Jobs (where the queue is). Every one used to land on the Library.
        onGo={(to) => {
          setDesign(null)
          if (to === 'queue') onOpenJobs?.()
          setView(to === 'files' ? { v: 'files' } : to === 'queue' ? { v: 'find' } : { v: 'library' })
        }}
        // A model added from MakerWorld / Printables there opens on the model page here, as from the Make tab's own Sites.
        onOpenModel={(m) => {
          setDesign(null)
          openModelChoice(m)
        }}
        onOpenLibrary={(id) => {
          setDesign(null)
          setView({ v: 'library', id })
        }}
        onLeave={() => setDesign(null)}
      />
    )

  return (
    <div className="rdm" data-testid="make-screen">
      {view.v === 'find' && <Find onView={setView} initialSearch={search} />}
      {view.v === 'door' && (
        <MakeClassic
          key={`${view.door}-${view.text ?? ''}`}
          start={view.door}
          startText={view.text}
          onLeave={back}
          onGo={(to) => setView(to === 'files' ? { v: 'files' } : to === 'queue' ? { v: 'find' } : { v: 'library' })}
          onOpenModel={openModelChoice}
          onOpenLibrary={(id) => setView({ v: 'library', id })}
        />
      )}
      {view.v === 'page' && (
        <ModelPage
          key={`${view.path}-${view.printerId ?? ''}`}
          path={view.path}
          name={view.name}
          printerId={view.printerId}
          onBack={back}
          onOpenJobs={onOpenJobs}
          onChangeModel={() => setView({ v: 'library' })}
          onOpenPage={(path, name) => setView({ v: 'page', path, name })}
        />
      )}
      {view.v === 'site' && <Sites openAt={{ site: view.site, id: view.id }} onBack={back} onOpenModel={openModelChoice} onOpenLibrary={(id) => setView({ v: 'library', id })} />}
      {view.v === 'sites' && <Sites onBack={back} onOpenModel={openModelChoice} onOpenLibrary={(id) => setView({ v: 'library', id })} />}
      {view.v === 'library' && (
        <>
          <BackToMake onBack={back} />
          <Models openModel={view.id ?? null} onGo={(screen, id) => (screen === 'models' ? setView({ v: 'library', id }) : back())} onOpenDesign={setDesign} />
        </>
      )}
      {view.v === 'files' && (
        <>
          <BackToMake onBack={back} />
          <Files onGo={(screen, id) => (screen === 'models' ? setView({ v: 'library', id }) : back())} onOpenPage={(path, name) => setView({ v: 'page', path, name })} />
        </>
      )}
      {view.v === 'arrival' && (
        <>
          <BackToMake onBack={back} />
          <Arrival file={view.file} onDone={back} onGo={() => back()} onFlow={() => back()} onArrived={(path, name) => setView({ v: 'page', path, name })} />
        </>
      )}
    </div>
  )
}
