import { useEffect, useState } from 'react'
import { api, message, type Arrived, type AskSubject, type Connection, type KeptPrint, type ModelChoice, type OutsideAction } from './api'
import Make from './Make'
import Dropped from './Dropped'
import { CHAT_FILES_EVENT, useOutsideActions } from './outside'
import { installEscape } from './escape'
import Chat from './Chat'
import Files from './Files'
import { LinkImport, useLinkPaste } from './LinkImport'
import Jobs from './Jobs'
import Models from './Models'
import KeptPrintView from './KeptPrint'
import { ViewerGo } from './Viewer'
import { AskAbout } from './askAbout'
import PrintersHome from './home/PrintersHome'
import Bell, { BellButton } from './home/Bell'
import { Icon, type IconName } from './home/icons'
import './home/home.css'
import type { Section } from './home/CardActions'
import Settings from './Settings'

type Tab = 'printers' | 'queue' | 'jobs' | 'files' | 'models' | 'make' | 'chat' | 'settings'

/** * THE FOUR PLACES (the redesign, mac-01): Printers, Make, Jobs, Chat, the same names and order as the
 * phone; Settings at the foot of the sidebar; the alerts bell top right of every screen. The old nine tabs are folded
 * in, and nothing that was reachable is lost:
 *   Alerts -> the bell.   Queue -> Jobs (one group per printer; "Manage queues" opens the queue screen itself).
 *   Files and Models -> inside Make ("All your models" and "Files on your Mac" under its search; one way in to each).
 * `Tab` keeps the old screens as places INSIDE the four; `placeOf` says which sidebar item is lit for each.
 */
export type Place = 'printers' | 'make' | 'jobs' | 'chat' | 'settings'
export const PLACES: { id: Exclude<Place, 'settings'>; label: string; icon: IconName }[] = [
  { id: 'printers', label: 'Printers', icon: 'printers' },
  { id: 'make', label: 'Make', icon: 'make' },
  { id: 'jobs', label: 'Jobs', icon: 'jobs' },
  { id: 'chat', label: 'Chat', icon: 'chat' },
]
export function placeOf(tab: Tab): Place {
  if (tab === 'models' || tab === 'files' || tab === 'make') return 'make'
  if (tab === 'queue' || tab === 'jobs') return 'jobs'
  return tab
}

/** * PAIRING, AS THE CUSTOMER EXPERIENCES IT.
 *
 * On the machine the hub is installed on: nothing. The app pairs itself on launch and this screen
 * is never seen.
 *
 * On any other machine: ONE twelve-character code, typed once, from PrinterPilot on a phone that
 * is already connected. After that the app remembers and this screen is never seen again. There
 * is no sign-in, no account and no password, and that is the user's rule rather than a missing feature.
 */
function CodeEntry({ onPaired }: { onPaired: (c: Connection) => void }) {
  const [code, setCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // Letters and numbers only, shown as three groups of four (ABCD-EFGH-JKMN) so it is easy to check against the phone.
  const shown = (raw: string) =>
    raw
      .replace(/[^a-zA-Z0-9]/g, '')
      .toUpperCase()
      .slice(0, 12)
      .replace(/(.{4})(?=.)/g, '$1-')
  const ready = code.replace(/-/g, '').length === 12

  const submit = () => {
    if (!ready || busy) return
    setBusy(true)
    setError(null)
    api
      .pairWithCode(code)
      .then(onPaired)
      .catch((e) => setError(message(e)))
      .finally(() => setBusy(false))
  }

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault()
        submit()
      }}
      style={{ marginTop: 18 }}
    >
      <input
        aria-label="Pairing code"
        value={code}
        onChange={(e) => setCode(shown(e.target.value))}
        placeholder="ABCD-EFGH-JKMN"
        autoFocus
        spellCheck={false}
        autoComplete="off"
        style={{ fontSize: 22, letterSpacing: 2, textAlign: 'center', width: 280 }}
      />
      <div style={{ marginTop: 14 }}>
        <button className="primary" type="submit" disabled={!ready || busy}>
          {busy ? 'Connecting…' : 'Connect'}
        </button>
      </div>
      {error && (
        <p className="pp-body selectable" role="alert" style={{ maxWidth: 460, margin: '14px auto 0' }}>
          {error}
        </p>
      )}
    </form>
  )
}

function NotPaired({
  conn,
  onRetry,
  onPaired,
}: {
  conn: Connection
  onRetry: () => void
  onPaired: (c: Connection) => void
}) {
  return (
    <div className="empty">
      <h1 className="pp-title" style={{ marginTop: 0 }}>
        {conn.needsACode ? 'Connect to your hub' : 'Cannot reach your hub'}
      </h1>
      <p className="pp-body muted" style={{ maxWidth: 460, margin: '12px auto 0' }}>
        {conn.problem}
      </p>
      {conn.needsACode ? (
        <>
          <p className="pp-caption muted" style={{ maxWidth: 460, margin: '14px auto 0' }}>
            On your phone, open PrinterPilot, go to Settings and choose “Show a code for another
            phone”. Type the twelve characters here. The code works once and expires in fifteen
            minutes. There is no sign-in.
          </p>
          <CodeEntry onPaired={onPaired} />
        </>
      ) : (
        <div style={{ marginTop: 22 }}>
          <button className="primary" onClick={onRetry}>
            Try again
          </button>
        </div>
      )}
    </div>
  )
}

export default function App() {
  const [tab, setTab] = useState<Tab>('printers')
  const [conn, setConn] = useState<Connection | null>(null)
  const [fatal, setFatal] = useState<string | null>(null)
  // The bell's count: rows that need him and that he has not seen. Rust decides it; this only shows it.
  const [unread, setUnread] = useState(0)
  // The bell's list is open (it replaces the old Alerts tab), and how many printers need him (the number on Printers).
  const [bellOpen, setBellOpen] = useState(false)
  const [needCount, setNeedCount] = useState(0)
  // An alert row opens its printer. Dropped as soon as he leaves the Printers tab, so the tab itself opens the list.
  const [jump, setJump] = useState<string | null>(null)
  // Printers in the sidebar ALWAYS returns to the printer list. A printer page opened from a card lives inside
  // PrintersHome's own state, so clicking Printers while already there remounts the list (it re-reads at once).
  const [printersVisit, setPrintersVisit] = useState(0)
  const [jumpSection, setJumpSection] = useState<Section | undefined>(undefined)
  // The bell's "Look again" / "Open camera": the Printers place opens on that printer's camera, once.
  // `n` remounts the Printers place, so asking twice for the same camera opens it twice.
  const [jumpCamera, setJumpCamera] = useState<{ id: string; n: number } | null>(null)
  // What Make opens on when another place sends him there: the one model page, the Library or Files, or a search.
  // `n` remounts Make so the same request twice still opens it.
  const [makeReq, setMakeReq] = useState<{ openPage?: { path: string; name: string; printerId?: string }; openView?: 'library' | 'files'; search?: string; n: number }>({ n: 0 })
  const openMake = (r: Omit<typeof makeReq, 'n'>) => {
    setMakeReq((m) => ({ ...r, n: m.n + 1 }))
    setTab('make')
  }
  const openPrinterAt = (id: string, section?: Section) => {
    setJumpCamera(null)
    setJump(id)
    setJumpSection(section)
    setTab('printers')
  }
  // "CAD options" on a file view: the Models screen opened on that model, or Make for a new shape.
  const [openModel, setOpenModel] = useState<string | null>(null)
  // A design chosen on the Models screen: Make opens it in the step workbench. Dropped as soon as he leaves Make.
  const [openDesign, setOpenDesign] = useState<string | null>(null)
  // "Ask about ..." from any screen: Chat opens on a new conversation with the subject on its chip. Rust refuses only a
  // subject it cannot state (a printer with no name); Chat then opens as it was, with no chip.
  const askAbout = (subject: AskSubject) => {
    void api
      .chatAskAbout(subject)
      .catch(() => {})
      .finally(() => setTab('chat'))
  }
  const go = (screen: 'models' | 'make', modelId?: string) => {
    setOpenModel(modelId ?? null)
    setTab(screen)
  }
  // A running print's model render opens that model in Make (the Models screen). Dropped when he leaves it.
  const [pickedModel, setPickedModel] = useState<ModelChoice | null>(null)
  // The render click's "open it" intent: set only by that click, consumed once by the Models screen.
  const [openRequested, setOpenRequested] = useState<ModelChoice | null>(null)
  // What that print was made at (0.6 = 60%), when the hub knows: Models says "Printed at 60%" next to the name.
  const [printedScale, setPrintedScale] = useState<number | null>(null)
  // A print with no linked model: its kept G-code opens in Make instead, with "Find the original".
  const [kept, setKept] = useState<KeptPrint | null>(null)
  useEffect(() => {
    if (tab !== 'models') setKept(null)
  }, [tab])
  const openPrintedModel = (m: ModelChoice, scale?: number | null) => {
    setKept(null)
    setPickedModel(m)
    setPrintedScale(scale ?? null)
    setOpenRequested(m)
    setTab('models')
  }

  // Outside the window (tray click, a model dropped on it, a printerpilot:// link): Rust decided what each one means.
  const [dropped, setDropped] = useState<Arrived | null>(null)
  const [notice, setNotice] = useState<{ text: string; bad: boolean } | null>(null)
  // A model page's link to bring in (a `printerpilot://import` link, or one pasted into the window): the review sheet.
  const [linkUrl, setLinkUrl] = useState<string | null>(null)
  const applyOutside = (a: OutsideAction) => {
    switch (a.kind) {
      case 'openPrinter':
        setNotice(null)
        setJumpCamera(null)
        setJump(a.id)
        setTab('printers')
        break
      case 'openLibrary':
        setNotice(null)
        go('models', a.id)
        break
      case 'dropped':
        setNotice(null)
        setDropped(a.arrived)
        setTab('make')
        break
      case 'notice':
        setNotice({ text: a.text, bad: a.bad })
        break
      case 'importLink':
        setNotice(null)
        setLinkUrl(a.url)
        break
      case 'chatFiles':
        // Rust sends this only while Chat says it is open, and the Chat screen stages them. Should Chat not be on screen
        // after all (the page reloaded while it was open), the drop is never lost in silence: it says what to do.
        if (tab === 'chat') window.dispatchEvent(new CustomEvent(CHAT_FILES_EVENT, { detail: a.staged }))
        else {
          void api.chatTakesDrops(false).catch(() => {})
          setNotice({ text: 'Those files were not added. Drop them again, or open Chat and drop them there to send them.', bad: true })
        }
        break
    }
  }

  const pair = () => {
    setFatal(null)
    api
      .pair()
      .then(setConn)
      .catch((e) => setFatal(message(e)))
  }

  useEffect(pair, [])
  // Escape closes the topmost dialog or overlay, app-wide (escape.ts; real-maker check).
  useEffect(() => installEscape(), [])

  // Over the relay the connection can stop being trustworthy mid-session (the hub removed this
  // computer). Rust decides when, from the run of silent answers; the screen just asks again, and
  // the code screen comes back by itself. Cheap: it reads two small files.
  useEffect(() => {
    if (!conn?.viaRelay) return
    const t = setInterval(() => api.pair().then(setConn).catch(() => {}), 5000)
    return () => clearInterval(t)
  }, [conn?.viaRelay])

  useEffect(() => {
    if (tab !== 'make') {
      setDropped(null)
      setOpenDesign(null)
    }
    if (tab !== 'printers') {
      setJump(null)
      setJumpSection(undefined)
      setJumpCamera(null)
    }
    if (tab !== 'make') setMakeReq((m) => ({ n: m.n }))
    setBellOpen(false)
    if (tab !== 'models') {
      setPickedModel(null)
      setOpenModel(null)
    }
  }, [tab])

  // Keep the count current wherever he is. The Alerts screen reports its own count the moment it changes.
  const paired = !!conn?.paired
  useEffect(() => {
    if (!paired) return
    let live = true
    // The same read also raises this computer's banners for anything new (Rust decides which, and shows them).
    const tick = () =>
      api
        .alertsTick()
        .then((t) => live && setUnread(t.unread))
        .catch(() => {})
    tick()
    const t = setInterval(tick, 10000)
    return () => {
      live = false
      clearInterval(t)
    }
  }, [paired])

  useOutsideActions(paired, applyOutside)
  useLinkPaste(setLinkUrl, paired)

  if (fatal) {
    return (
      <div className="empty">
        <h1 className="pp-title">PrinterPilot could not start</h1>
        <p className="pp-body muted selectable">{fatal}</p>
      </div>
    )
  }

  if (!conn) {
    return (
      <div className="empty muted pp-body">
        <span className="spinner" />
        <div style={{ marginTop: 10 }}>Finding your hub…</div>
      </div>
    )
  }

  if (!conn.paired) return <NotPaired conn={conn} onRetry={pair} onPaired={setConn} />

  const bell = <BellButton count={unread} open={bellOpen} onClick={() => setBellOpen((o) => !o)} />
  const place = placeOf(tab)
  const bellNav = {
    openPrinter: (id: string) => {
      setBellOpen(false)
      setJumpCamera(null)
      setJump(id)
      setTab('printers')
    },
    openCamera: (id: string) => {
      setBellOpen(false)
      setJump(id)
      setJumpCamera((c) => ({ id, n: (c?.n ?? 0) + 1 }))
      setTab('printers')
    },
    openSettings: () => {
      setBellOpen(false)
      setTab('settings')
    },
  }

  return (
    <div className="rd rd-shell">
      <nav className="rd-side" aria-label="PrinterPilot">
        <div className="rd-brand">
          <span className="rd-brand-mark">
            <Icon name="printers" size={17} />
          </span>
          PrinterPilot
        </div>
        {PLACES.map((p) => (
          <button
            key={p.id}
            className="rd-nav"
            aria-current={place === p.id}
            onClick={() => {
              if (p.id === 'printers') {
                setJump(null)
                setJumpCamera(null)
                if (tab === 'printers') setPrintersVisit((n) => n + 1)
              }
              setTab(p.id)
            }}
            data-testid={`nav-${p.id}`}
            aria-label={p.id === 'printers' && needCount > 0 ? `Printers, ${needCount} need you` : p.label}
          >
            <Icon name={p.icon} size={20} />
            {p.label}
            {p.id === 'printers' && needCount > 0 && <span className="rd-n">{Math.min(needCount, 99)}</span>}
          </button>
        ))}
        <div className="rd-side-foot">
          <button className="rd-nav" aria-current={place === 'settings'} onClick={() => setTab('settings')} data-testid="nav-settings">
            <Icon name="settings" size={20} />
            Settings
          </button>
          <div className="rd-side-note pp-micro muted">
            {conn.viaRelay ? 'Connected to your hub through PrinterPilot.' : 'Paired with the hub on this computer.'}
          </div>
        </div>
      </nav>
      <div className="rd-main">
        {tab !== 'printers' && (
          <div className="rd-top" style={{ minHeight: 56 }} data-testid="top-bar">
            <div style={{ flex: 1 }} />
            {bell}
          </div>
        )}
        {bellOpen && <Bell nav={bellNav} onClose={() => setBellOpen(false)} onUnread={setUnread} />}
      <main className={tab === 'printers' ? 'rd-home-main' : 'main'}>
        {notice && (
          <div className={`notice ${notice.bad ? 'bad' : 'good'} pp-body`} role={notice.bad ? 'alert' : 'status'} data-testid="outside-notice" style={{ marginBottom: 16 }}>
            {notice.text}{' '}
            <button className="secondary" onClick={() => setNotice(null)}>
              OK
            </button>
          </div>
        )}
        <ViewerGo.Provider value={go}>
        <AskAbout.Provider value={askAbout}>
        {tab === 'printers' ? (
          <PrintersHome
            key={`${jump ?? 'list'}-${jumpSection ?? ''}${jumpCamera ? `-camera${jumpCamera.n}` : ''}-${printersVisit}`}
            initialCamera={jumpCamera?.id ?? null}
            initialOpen={jump}
            initialSection={jumpSection}
            bell={bell}
            onOpenModel={openPrintedModel}
            onOpenKept={(k) => {
              setKept(k)
              setTab('models')
            }}
            onOpenMake={() => openMake({})}
            onOpenJobs={() => setTab('jobs')}
            onOpenSettings={() => setTab('settings')}
            onOpenLibrary={() => setTab('models')}
            onCount={setNeedCount}
          />
        ) : tab === 'queue' || tab === 'jobs' ? (
          // JOBS: one group per printer (what it is doing now, what is next), then History. Everything the old Queue
          // screen did is reached from here ("Manage queues" opens it whole).
          <Jobs
            onOpenPage={(path, name, printerId) => openMake({ openPage: { path, name, printerId } })}
            onFindModel={(search) => openMake({ search })}
            onOpenPrinter={openPrinterAt}
            onOpenMake={() => openMake({})}
            onOpenSettings={() => setTab('settings')}
            onGo={go}
          />
        ) : tab === 'models' && kept ? (
          <KeptPrintView kept={kept} onBack={() => setKept(null)} onOpenModel={openPrintedModel} onPrintFromFiles={() => setTab('files')} />
        ) : tab === 'models' ? (
          <Models key={pickedModel?.id ?? 'library'} initialModel={pickedModel} printedScale={printedScale} openRequested={openRequested} onOpenConsumed={() => setOpenRequested(null)} openModel={openModel} onGo={go} onOpenDesign={(id) => { setOpenDesign(id); setTab('make') }} />
        ) : tab === 'make' && dropped ? (
          <Dropped arrived={dropped} onDone={() => setDropped(null)} onGo={setTab} />
        ) : tab === 'make' ? (
          <Make
            key={`${openDesign ?? 'make'}-${makeReq.n}`}
            onOpenModel={openPrintedModel}
            onOpenLibrary={(id) => go('models', id)}
            openDesign={openDesign}
            openPage={makeReq.openPage ?? null}
            openView={makeReq.openView ?? null}
            search={makeReq.search ?? null}
            onOpenJobs={() => setTab('jobs')}
          />
        ) : tab === 'chat' ? (
          <Chat onGo={(screen) => (screen === 'models' || screen === 'printers') && setTab(screen)} />
        ) : tab === 'settings' ? (
          <Settings onForgotten={setConn} />
        ) : (
          <Files onGo={go} onOpenPage={(path, name) => openMake({ openPage: { path, name } })} />
        )}
        </AskAbout.Provider>
        </ViewerGo.Provider>
        {linkUrl && (
          <LinkImport
            url={linkUrl}
            onClose={() => setLinkUrl(null)}
            onArrived={(arrived) => {
              setLinkUrl(null)
              setDropped(arrived)
              setTab('make')
            }}
          />
        )}
      </main>
      </div>
    </div>
  )
}
