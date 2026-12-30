// JOBS (redesign, mockup mac-11): the list on the left, one group per printer (Now, then Next: its own queue, each job saying when
// it can start or why it cannot, with the fix and Remove on the row), then History; the selected print's page on the right
// (picture, outcome, pauses, errors, recording, Print again choosing a printer, and the live panel of a running job). Reorder by
// dragging, inside one printer's group only.
//
// Decision 3b: the queue never skips past a stuck job. Its row has its fix button and Remove, and there is no "Skip to the next
// job" anywhere on this screen.
//
// What the old Queue tab offered is all here: Start (through the queue's own start path, its pre-flight and "Send anyway"
// only after a stop was shown), Remove, reorder, Add a file, and "Manage queues", which opens the queue screen itself
// (`Queue.tsx`: named queues, which printers each feeds, moving a job between them, renaming).
//
// WHAT SENDS WHAT. Reading sends GETs. Remove and reorder change the hub's own list. Start starts a print, from the press
// and nowhere else. Nothing here reaches a printer's command route: a printer that needs him is opened on its own page.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import './rd-make.css'
import { api, message, type History, type HistoryRow, type NeedsYouItem, type PrinterCard, type QueueStartProblem, type QueueView } from './api'
import { Detail, JobsHistory } from './Jobs'
import Queue from './Queue'
import { QueueUndoBar } from './QueueUndoBar'
import { removeWithUndo, usePendingRemovals, withoutPending } from './queueUndo'
import type { GoTo } from './Viewer'
import QueueAdd from './QueueAdd'
import LiveControls from './LiveControls'
import { Picture } from './Picture'
import { canDrop, groupJobs, isLiveOutcome, showAllText, type JobsGroup, type NextRow } from './jobsLogic'
import { IconPlay, IconPlus } from './rdIcons'
import { CardActions, type HomeNav, type Section } from './home/CardActions'
import { homeApi, type HubCard, type Overview } from './home/homeApi'
import { openCards } from './home/layout'
import { PrinterOrderNotice, ReorderTile } from './PrinterReorder'
import { applyOrder, usePrinterOrder } from './printerOrder'

/** A printer's group is a tile that can be dragged to reorder; the "Any printer" group has no printer to move. */
function GroupTile({ id, shown, children }: { id: string | null; shown: string[]; children: React.ReactNode }) {
  return id ? <ReorderTile id={id} shown={shown} testId={`jobs-tile:${id}`}>{children}</ReorderTile> : <>{children}</>
}

const PHOTOS = import.meta.glob('./assets/printers/*.jpg', { eager: true, query: '?url', import: 'default' }) as Record<string, string>
const photo = (key: string | null) => (key ? (PHOTOS[`./assets/printers/${key}.jpg`] ?? null) : null)

const POLL_MS = 5000
const HISTORY_MS = 30000
const HISTORY_SHOWN = 3

export interface JobsBoardProps {
  /** "Prepare again" and "Print again" open THE model page on that model. */
  onOpenPage?: (path: string, name: string, printerId?: string) => void
  /** A queued job whose model could not be told: Make's search on its name. */
  onFindModel?: (text: string) => void
  /** A printer's own page, at a section when a card's button names one ("Load filament" opens Filament). */
  onOpenPrinter?: (printerId: string, section?: Section) => void
  /** "Find something to print" on an empty Jobs. */
  onOpenMake?: () => void
  /** A card's "Check notifications": Settings. */
  onOpenSettings?: () => void
  /** The queue screen's own routes (its Prepare sheet's "Look inside it" goes to the Library), handed on to it whole. */
  onGo?: GoTo
}

type Selected = { kind: 'history'; key: string } | { kind: 'entry'; id: string } | { kind: 'now'; printerId: string } | null

/** Enter or Space on a focused row does what a click does: the rows are `div role=button`, which a browser does not
 *  activate from the keyboard by itself (found by the Mac UX sweep). */
const onKeys = (act: () => void) => (e: React.KeyboardEvent) => {
  if (e.target !== e.currentTarget) return
  if (e.key === 'Enter' || e.key === ' ') {
    e.preventDefault()
    act()
  }
}

function Pill({ text, tone }: { text: string; tone: string }) {
  return (
    <span className={`pill ${tone}`}>
      <span className="dot" />
      {text}
    </span>
  )
}

export default function JobsBoard({ onOpenPage, onFindModel, onOpenPrinter, onOpenMake, onOpenSettings, onGo }: JobsBoardProps = {}) {
  const [hubOrder, setHubOrder] = useState<string[]>([])
  const [cards, setCards] = useState<PrinterCard[] | null>(null)
  const [needs, setNeeds] = useState<NeedsYouItem[]>([])
  const [queue, setQueue] = useState<QueueView | null>(null)
  const [history, setHistory] = useState<History | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [selected, setSelected] = useState<Selected>(null)
  const [sub, setSub] = useState<'manage' | 'history' | 'add' | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const working = useRef(false)
  const [problems, setProblems] = useState<Record<string, { problem: QueueStartProblem; printerId: string }>>({})
  const [note, setNote] = useState<string | null>(null)
  const [drag, setDrag] = useState<{ id: string; group: string } | null>(null)
  const [over, setOver] = useState<string | null>(null)
  const [readAt, setReadAt] = useState<Date | null>(null)
  // The hub's action cards (`/v1/overview`): a printer that needs him shows its card's buttons on its Now row, the same
  // buttons, through the same paths, as on the Printers home. Absent from an older hub: the row then opens the printer.
  const [overview, setOverview] = useState<Overview | null>(null)

  const read = useCallback(async () => {
    try {
      void homeApi
        .overview()
        .then(setOverview)
        .catch(() => {})
      const [p, q] = await Promise.all([api.printersScreen(), api.queue()])
      setCards(p.cards)
      setHubOrder(p.order ?? [])
      setNeeds(p.needsYou)
      setQueue(q)
      setError(null)
      setReadAt(new Date())
    } catch (e) {
      // The last list stays on screen, greyed and dated; the reason goes above it.
      setError(message(e))
    }
  }, [])
  useEffect(() => {
    void read()
    const t = setInterval(read, POLL_MS)
    return () => clearInterval(t)
  }, [read])
  // `historyNow` re-reads at once (a Now row chosen before the hub's history has its "Printing now" row).
  const [historyNow, setHistoryNow] = useState(0)
  useEffect(() => {
    let live = true
    const tick = () =>
      api
        .history()
        .then((h) => live && setHistory(h))
        .catch(() => {})
    tick()
    const t = setInterval(tick, HISTORY_MS)
    return () => {
      live = false
      clearInterval(t)
    }
  }, [historyNow])

  const { pending } = usePrinterOrder()
  const shown = pending ?? hubOrder
  // ONE group per printer, in the shared printer order (a printer needing you has two cards; the group is per printer).
  // A job removed in one tap leaves the screen at once; the hub is asked only once its Undo window has passed.
  const removing = usePendingRemovals()
  const shownQueue = useMemo(() => withoutPending(queue, removing.map((r) => r.id)), [queue, removing])
  const groups = useMemo(() => groupJobs(applyOrder(cards ?? [], shown), needs, shownQueue), [cards, needs, shownQueue, shown])
  const shownIds = useMemo(() => groups.flatMap((g) => (g.printerId ? [g.printerId] : [])), [groups])
  /** The worst open card for a printer, as the home draws it, with its printer's state for the press. */
  const cardFor = (printerId: string): { card: HubCard; stateKey: string | undefined } | null => {
    const stateKey = cards?.find((c) => c.id === printerId)?.state_key
    const open = openCards(overview?.printers.find((p) => p.id === printerId), stateKey)
    return open.length ? { card: open[0], stateKey } : null
  }
  const nav: HomeNav = {
    openPrinter: (id, section) => onOpenPrinter?.(id, section),
    openCamera: (id) => onOpenPrinter?.(id, 'now'),
    openSettings: () => onOpenSettings?.(),
  }
  const rows = history?.rows ?? []

  // A Now row chosen while the history has no "Printing now" row for that printer yet: read the history again at once
  // rather than up to 30 s later (before the early returns below, so the hooks keep their order).
  const waitingFor =
    selected?.kind === 'now' && !(history?.rows ?? []).some((r) => r.printerId === selected.printerId && isLiveOutcome(r.outcome))
      ? selected.printerId
      : null
  useEffect(() => {
    if (waitingFor) setHistoryNow((n) => n + 1)
  }, [waitingFor])

  /** One change to the hub's list at a time; whatever it answers is what is drawn. */
  const change = (id: string, call: () => Promise<QueueView>) => {
    if (working.current) return
    working.current = true
    setBusy(id)
    call()
      .then((v) => {
        setQueue(v)
        setNote(null)
      })
      .catch((e) => setNote(message(e)))
      .finally(() => {
        working.current = false
        setBusy(null)
      })
  }

  const start = (r: NextRow, printerId: string, anyway = false) => {
    if (working.current) return
    working.current = true
    setBusy(r.entry.id)
    api
      .queueStart(r.entry.id, printerId, anyway, null)
      .then((out) => {
        if (out.view) setQueue(out.view)
        setProblems((p) => {
          const next = { ...p }
          if (out.problem) next[r.entry.id] = { problem: out.problem, printerId }
          else delete next[r.entry.id]
          return next
        })
      })
      .catch((e) => setNote(message(e)))
      .finally(() => {
        working.current = false
        setBusy(null)
      })
  }

  const prepareAgain = (r: NextRow) => {
    api
      .modelPageSource(r.entry.id)
      .then((src) => {
        if (src && onOpenPage) onOpenPage(src.path, src.name.replace(/\.(3mf|stl|step|stp|obj)$/i, ''))
        else if (onFindModel) onFindModel(r.entry.name.replace(/(-[a-z0-9]{1,6})?\.(gcode|3mf|bgcode)$/i, ''))
        else setNote('Open this model in Make to prepare it again.')
      })
      .catch((e) => setNote(message(e)))
  }

  const drop = (g: JobsGroup, target: string) => {
    const d = drag
    setDrag(null)
    setOver(null)
    if (!d || d.group !== (g.printerId ?? '') || !canDrop(g, d.id, target)) return
    change(d.id, () => api.queueMoveTo(d.id, target))
  }

  if (sub === 'manage') {
    return (
      <div className="rdm">
        <button className="btn sec sm" style={{ marginBottom: 12 }} onClick={() => { setSub(null); void read() }} data-testid="jobs-back">
          ‹ Jobs
        </button>
        <Queue onGo={onGo} />
      </div>
    )
  }
  if (sub === 'history') {
    return (
      <div className="rdm">
        <button className="btn sec sm" style={{ marginBottom: 12 }} onClick={() => setSub(null)} data-testid="jobs-back">
          ‹ Jobs
        </button>
        <JobsHistory onOpenPage={onOpenPage} />
      </div>
    )
  }

  // What the right-hand side shows: the chosen item, else the running or newest print.
  const pick: Selected =
    selected ??
    (() => {
      const running = groups.find((g) => g.now && !g.now.needsYou)
      if (running?.printerId) return { kind: 'now', printerId: running.printerId }
      return rows[0] ? { kind: 'history', key: rows[0].key } : null
    })()
  // The print a printer is doing NOW is only ever its "Printing now" row. Its newest row in general is the print BEFORE whenever
  // the hub's history has not yet caught up with a print that just started (it is read every 30 s), and drawing that under "Now"
  // showed a finished print as if it were running (found by the Mac sweep). A printer that is NOT printing (shut down, in error)
  // has a Now row about the print the fault stopped: its newest row, but only when that print ended Failed or unrecorded (a
  // finished or cancelled print is never shown as Now). Without this the shut-down Ender's row had no picture at all (every job row
  // shows its model; Mac sweep).
  const historyFor = (printerId: string): HistoryRow | null => {
    const live = rows.find((r) => r.printerId === printerId && isLiveOutcome(r.outcome))
    if (live) return live
    if ((cards ?? []).find((c) => c.id === printerId)?.running) return null
    const newest = rows.find((r) => r.printerId === printerId)
    return newest && (newest.outcome === 'Failed' || newest.outcome === 'Result not recorded') ? newest : null
  }
  const rightRow: HistoryRow | null =
    pick?.kind === 'history' ? (rows.find((r) => r.key === pick.key) ?? null) : pick?.kind === 'now' ? historyFor(pick.printerId) : null
  // A Now row chosen before that row exists: the live print's own title and line, with its controls, until it arrives.
  const rightNow = pick?.kind === 'now' && !rightRow ? (groups.find((g) => g.printerId === pick.printerId) ?? null) : null
  const rightEntry = pick?.kind === 'entry' ? (shownQueue?.entries.find((e) => e.id === pick.id) ?? null) : null
  const empty = cards !== null && groups.every((g) => !g.now && g.next.length === 0)
  const stale = !!error && cards !== null

  return (
    <div className="rdm" data-testid="jobs-board">
      <div className="top">
        <h1 className="h1 grow">Jobs</h1>
        <button className="btn sec" onClick={() => setSub('manage')} data-testid="jobs-manage">
          Manage queues
        </button>
        <button className="btn sec" onClick={() => setSub(sub === 'add' ? null : 'add')} data-testid="jobs-add">
          <IconPlus /> Add a file
        </button>
      </div>
      <PrinterOrderNotice />
      <QueueUndoBar />
      {error && (
        <div className="needs bad" role="alert" style={{ marginBottom: 12 }}>
          <div className="t">{cards ? `Can't reach your Mac. Showing ${readAt?.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false }) ?? 'the last list'}.` : "Can't reach your Mac."}</div>
          <div className="s selectable">{error}</div>
          <div className="acts">
            <button className="btn" onClick={() => void read()}>
              Try again
            </button>
          </div>
        </div>
      )}
      {note && (
        <div className="cap" role="status" style={{ marginBottom: 10 }}>
          {note}
        </div>
      )}
      {sub === 'add' && (
        <div className="card" style={{ marginBottom: 12 }}>
          <QueueAdd
            onClose={() => setSub(null)}
            onAdded={(text) => {
              setSub(null)
              setNote(text)
              void read()
            }}
          />
        </div>
      )}
      {cards === null && !error && <div className="cap">Asking your hub what is printing and what is next…</div>}

      {cards !== null && (
        <div className="jobs" style={stale ? { opacity: 0.6 } : undefined}>
          <div>
            <div className="sect" style={{ marginTop: 0 }}>
              By printer · drag to reorder within a printer
            </div>
            {empty && (
              <div className="card">
                <div className="h3">Nothing queued</div>
                <div className="cap" style={{ marginTop: 4 }}>Nothing is printing and nothing is waiting.</div>
                {onOpenMake && (
                  <button className="btn" style={{ marginTop: 12 }} onClick={onOpenMake}>
                    Find something to print
                  </button>
                )}
              </div>
            )}
            {!empty &&
              groups.map((g) => (
                <GroupTile key={g.printerId ?? 'any'} id={g.printerId} shown={shownIds}>
                <div className="card" data-testid={`jobs-group-${g.printerId ?? 'any'}`}>
                  <div className="ghead">
                    {g.printerId && <div className="photo">{photo(g.photoKey) && <img src={photo(g.photoKey)!} alt="" />}</div>}
                    <div className="h3 grow">{g.name}</div>
                    <Pill text={g.pill.text} tone={g.pill.tone} />
                  </div>
                  {g.now && g.printerId && (
                    <div
                      className="li selectable-row"
                      role="button"
                      tabIndex={0}
                      aria-selected={pick?.kind === 'now' && pick.printerId === g.printerId}
                      onClick={() => setSelected({ kind: 'now', printerId: g.printerId! })}
                      onKeyDown={onKeys(() => setSelected({ kind: 'now', printerId: g.printerId! }))}
                      data-testid={`jobs-now-${g.printerId}`}
                    >
                      <div className="thumb">
                        {historyFor(g.printerId) && <Picture of={{ print: historyFor(g.printerId)!.printId }} hint={null} opensItself />}
                      </div>
                      <div className="grow">
                        <div className="ti ell">{g.now.title}</div>
                        <div className="su ell">
                          <span className={g.now.tone === 'now' ? 'now' : g.now.tone === 'bad' ? 'bad' : 'now'}>Now</span> · {g.now.line}
                        </div>
                      </div>
                      {g.now.needsYou && !cardFor(g.printerId) && onOpenPrinter && (
                        <button
                          className="btn"
                          onClick={(e) => {
                            e.stopPropagation()
                            onOpenPrinter(g.printerId!)
                          }}
                          data-testid={`jobs-fix-now-${g.printerId}`}
                        >
                          Open the printer
                        </button>
                      )}
                    </div>
                  )}
                  {g.now && g.printerId && cardFor(g.printerId) && (
                    <div className="li-acts jobs-card-acts" onClick={(e) => e.stopPropagation()} data-testid={`jobs-card-${g.printerId}`}>
                      <div className="grow">
                        <div className="su" style={{ fontSize: 12.5, fontWeight: 600 }}>{cardFor(g.printerId)!.card.title}</div>
                        <CardActions card={cardFor(g.printerId)!.card} stateKey={cardFor(g.printerId)!.stateKey} nav={nav} small wide={false} onChanged={() => void read()} />
                      </div>
                    </div>
                  )}
                  {g.next.map((r) => {
                    const p = problems[r.entry.id]
                    const printerId = g.printerId ?? queue?.ready.find((x) => x.entryId === r.entry.id)?.printerId ?? null
                    return (
                      <div key={r.entry.id}>
                        <div
                          className={`li selectable-row${drag?.id === r.entry.id ? ' dragging' : ''}${over === r.entry.id ? ' drop-before' : ''}`}
                          role="button"
                          tabIndex={0}
                          draggable={!r.stuck && r.entry.canRemove}
                          aria-selected={pick?.kind === 'entry' && pick.id === r.entry.id}
                          onClick={() => setSelected({ kind: 'entry', id: r.entry.id })}
                          onKeyDown={onKeys(() => setSelected({ kind: 'entry', id: r.entry.id }))}
                          onDragStart={(e) => {
                            e.dataTransfer.effectAllowed = 'move'
                            setDrag({ id: r.entry.id, group: g.printerId ?? '' })
                          }}
                          onDragOver={(e) => {
                            if (drag && drag.group === (g.printerId ?? '') && canDrop(g, drag.id, r.entry.id)) {
                              e.preventDefault()
                              setOver(r.entry.id)
                            }
                          }}
                          onDragLeave={() => setOver((o) => (o === r.entry.id ? null : o))}
                          onDrop={(e) => {
                            e.preventDefault()
                            drop(g, r.entry.id)
                          }}
                          onDragEnd={() => {
                            setDrag(null)
                            setOver(null)
                          }}
                          data-testid={`jobs-next-${r.entry.id}`}
                        >
                          <div className="thumb">
                            <Picture of={{ queued: r.entry.id }} hint={null} opensItself />
                          </div>
                          <div className="grow">
                            <div className="ti ell">{r.entry.name}</div>
                            <div className="su">
                              {r.lead && <b>{r.lead} · </b>}
                              <span className={r.tone === 'bad' ? 'bad' : r.tone === 'good' ? 'good' : ''} data-testid={`jobs-line-${r.entry.id}`}>
                                {r.line}
                              </span>
                            </div>
                          </div>
                          {r.startable && printerId && !p && (
                            <button
                              className="btn"
                              disabled={busy === r.entry.id}
                              onClick={(e) => {
                                e.stopPropagation()
                                start(r, printerId)
                              }}
                              data-testid={`jobs-start-${r.entry.id}`}
                            >
                              <IconPlay /> {busy === r.entry.id ? 'Starting…' : 'Start'}
                            </button>
                          )}
                        </div>
                        {(r.stuck || p) && (
                          <div className="li-acts" data-testid={`jobs-stuck-${r.entry.id}`}>
                            {p && (
                              <div className="grow">
                                <div className="su bad" style={{ fontSize: 12.5, color: 'var(--rd-dangerink)', fontWeight: 600 }}>
                                  {p.problem.text}
                                </div>
                                {p.problem.stops.map((s, i) => (
                                  <div key={i} className="cap">
                                    {s.sentence}
                                  </div>
                                ))}
                              </div>
                            )}
                            {p?.problem.canSendAnyway && (
                              <button className="btn" disabled={busy === r.entry.id} onClick={() => start(r, p.printerId, true)} data-testid={`jobs-anyway-${r.entry.id}`}>
                                Send anyway
                              </button>
                            )}
                            {p?.problem.needsTrayConfirmation && (
                              <button className="btn" onClick={() => setSub('manage')} data-testid={`jobs-trays-${r.entry.id}`}>
                                Choose trays
                              </button>
                            )}
                            {r.fix?.action === 'prepare_again' && (
                              <button className="btn" onClick={() => prepareAgain(r)} data-testid={`jobs-fix-${r.entry.id}`}>
                                {r.fix.label}
                              </button>
                            )}
                            {/* "Try again": the queue's own Start for this job, on its printer; the hub's checks run again. */}
                            {/* Drawn whether or not the last Try again was refused too: a second refusal must not leave Remove as
                                the only way out (independent review, round 2). */}
                            {r.fix?.action === 'retry' && (p?.printerId ?? printerId ?? r.entry.preparedForPrinterId) && (
                              <button className="btn" disabled={busy === r.entry.id} onClick={() => start(r, (p?.printerId ?? printerId ?? r.entry.preparedForPrinterId)!)} data-testid={`jobs-fix-${r.entry.id}`}>
                                {busy === r.entry.id ? 'Starting…' : r.fix.label}
                              </button>
                            )}
                            {r.canRemove && (
                              <button className="btn sec" disabled={busy === r.entry.id} onClick={() => removeWithUndo({ id: r.entry.id, name: r.entry.name }, () => api.queueRemove(r.entry.id), ({ view, error }) => (view ? setQueue(view) : setNote(message(error))))} data-testid={`jobs-remove-${r.entry.id}`}>
                                Remove
                              </button>
                            )}
                          </div>
                        )}
                      </div>
                    )
                  })}
                </div>
                </GroupTile>
              ))}

            <div className="sect">History</div>
            <div className="card" data-testid="jobs-history">
              {history === null && <div className="cap">Reading what the hub recorded…</div>}
              {history && rows.length === 0 && <div className="cap">No prints yet.</div>}
              {rows
                .filter((r) => !isLiveOutcome(r.outcome))
                .slice(0, HISTORY_SHOWN)
                .map((r) => (
                  <div
                    key={r.key}
                    className="li selectable-row"
                    role="button"
                    tabIndex={0}
                    aria-selected={pick?.kind === 'history' && pick.key === r.key}
                    onClick={() => setSelected({ kind: 'history', key: r.key })}
                    onKeyDown={onKeys(() => setSelected({ kind: 'history', key: r.key }))}
                    data-testid={`jobs-history-${r.key}`}
                  >
                    <div className="thumb">
                      <Picture of={{ print: r.printId }} kind={r.thumb.kind} hint={null} opensItself />
                    </div>
                    <div className="grow">
                      <div className="ti ell">{r.title}</div>
                      <div className="su ell">{[r.when, r.printerName, r.outcome.toLowerCase()].filter(Boolean).join(' · ')}</div>
                    </div>
                  </div>
                ))}
              {history && showAllText(history.countText, HISTORY_SHOWN, rows.length) && (
                <button className="link show-all" onClick={() => setSub('history')} data-testid="jobs-show-all">
                  {showAllText(history.countText, HISTORY_SHOWN, rows.length)}
                </button>
              )}
            </div>
          </div>

          <div data-testid="jobs-detail">
            {rightRow && (
              <>
                <div className="sect" style={{ marginTop: 0 }}>{rightRow.title}</div>
                <div className="card">
                  <Detail key={rightRow.key} row={rightRow} onOpenPage={onOpenPage} />
                </div>
              </>
            )}
            {rightEntry && (
              <>
                <div className="sect" style={{ marginTop: 0 }}>{rightEntry.name}</div>
                <div className="card" data-testid="jobs-entry-detail">
                  <div className="row" style={{ alignItems: 'flex-start', gap: 14 }}>
                    <div className="thumb" style={{ width: 150, height: 150 }}>
                      <Picture of={{ queued: rightEntry.id }} large hint={null} />
                    </div>
                    <div className="grow">
                      <div style={{ fontSize: 22, fontWeight: 700 }}>{rightEntry.name}</div>
                      <div className="cap" style={{ fontSize: 13 }}>{rightEntry.target}</div>
                      {rightEntry.plan?.timeText && <div className="cap" style={{ fontSize: 13 }}>{rightEntry.plan.timeText}</div>}
                      {rightEntry.plan?.gramsText && <div className="cap" style={{ fontSize: 13 }}>{rightEntry.plan.gramsText}</div>}
                      {rightEntry.plan?.doneText && <div className="cap" style={{ fontSize: 13 }}>{rightEntry.plan.doneText}</div>}
                    </div>
                  </div>
                  {rightEntry.plan?.colours.length ? (
                    <div style={{ marginTop: 12 }}>
                      {rightEntry.plan.colours.map((c, i) => (
                        <div className="kv" key={i}>
                          <span className="row" style={{ gap: 8 }}>
                            <span className="swatch sm" style={{ background: c.needHex ?? 'transparent' }} /> Colour {i + 1}
                          </span>
                          <span>{c.loadedName ?? (c.fits ? 'Loaded' : 'Not loaded')}</span>
                        </div>
                      ))}
                    </div>
                  ) : null}
                  {rightEntry.plan?.warnings.map((w) => (
                    <div key={w} className="cap" style={{ marginTop: 6 }}>
                      {w}
                    </div>
                  ))}
                </div>
              </>
            )}
            {rightNow?.now && rightNow.printerId && (
              <>
                <div className="sect" style={{ marginTop: 0 }}>{rightNow.now.title}</div>
                <div className="card" data-testid="jobs-now-detail">
                  <div style={{ fontSize: 22, fontWeight: 700 }}>{rightNow.now.title}</div>
                  <div className="cap" style={{ fontSize: 13 }}>
                    {rightNow.name} · {rightNow.now.line}
                  </div>
                  <div className="cap" style={{ marginTop: 6 }}>Reading what the hub is recording about this print…</div>
                  <LiveControls printerId={rightNow.printerId} />
                </div>
              </>
            )}
            {!rightRow && !rightEntry && !rightNow?.now && <div className="cap">Choose a print to see what happened.</div>}
          </div>
        </div>
      )}
    </div>
  )
}
