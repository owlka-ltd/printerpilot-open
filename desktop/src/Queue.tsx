// The Queue screen: what is next to print, in print order, and which printers are free for it.
//
// It mirrors the phone's Up next and Ready to start blocks, including the Ready card's Start and "Send anyway". "Starting a
// print is the user's alone" rules out an agent starting one unasked; a button The user presses is the user deciding.
// Nothing here calls start except that press. "Send anyway" appears only after the hub's pre-flight stop has been shown on
// the card, and replaces Start then, as on the phone. The other things it changes are the hub's LIST (move a job a place,
// take a job out), which touch nothing on a printer; the hub deletes only its own copy of the file.
//
// This file renders and nothing else. Every sentence, the numbering, the sizes, which arrows exist
// and whether a job can be removed are decided in Rust (`queue.rs`). A refusal is the hub's own
// sentence, shown as it came.

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Picture } from './Picture'
import {
  api,
  message,
  type ModelChoice,
  type PrinterCard,
  type QueueEntry,
  type QueueLinks,
  type QueueReady,
  type QueueSection,
  type QueueStartProblem,
  type QueueTransferLine,
  type QueueView,
  type TrayPlan,
  type TrayStart,
} from './api'
import { Prepare } from './Make'
import QueueAdd from './QueueAdd'
import TrayPicker from './TrayPicker'
import { RetryButton } from './Retry'
import { QueueUndoBar } from './QueueUndoBar'
import { removeWithUndo, usePendingRemovals, withoutPending } from './queueUndo'
import { saysPrepareAgain } from './deadEnds'
import { ViewButton, ViewerSheet, type GoTo } from './Viewer'

// NAMED QUEUES: "set up a queue and name the queue and link a queue to a printer (or a collection of printers, inc all
// printers)". One section per queue in HIS order (that order is the priority a free printer is offered jobs in). Every sentence,
// number, time and colour pair is decided in Rust (`queue.rs`) from what the hub sent; this file draws. NOTHING HERE STARTS A
// PRINT except the Ready card's Start button, as before: adding, moving, reordering, renaming and managing queues only change the
// hub's lists.

/** The queue moves when a printer frees up or a send progresses. */
const POLL_MS = 5000
/** While a send is going across the phone follows it every second; so does this. */
const FOLLOW_MS = 1000

function Transfer({ t }: { t: QueueTransferLine }) {
  return (
    <div className="queue-transfer">
      <div className="pp-caption-semi selectable">{t.text}</div>
      {t.progress !== null && (
        <div className="bar" aria-label={`${Math.round(t.progress * 100)}% sent`}>
          <span style={{ width: `${t.progress * 100}%` }} />
        </div>
      )}
    </div>
  )
}

function ReadyCard({
  r,
  problem,
  busy,
  checking,
  onStart,
  onPrepareAgain,
}: {
  r: QueueReady
  /** Why the last press did not go ahead, kept until the next press, as the phone keeps it. */
  problem: QueueStartProblem | undefined
  busy: boolean
  /** Start was pressed and the app is reading whether this printer needs its trays confirmed. */
  checking?: boolean
  onStart: (r: QueueReady, sendAnyway: boolean) => void
  /** C7 / C25: the sentence says "slice it again" / "prepare it again": this opens the Prepare flow for the job. */
  onPrepareAgain: (entryId: string) => void
}) {
  // The phone's order: a send in flight or just started, else the pre-flight stops, else why Start failed,
  // else the standing caption. `r.problem` and `r.caption` already carry the hub's own record.
  const sending = r.transfer !== null
  const stops = !sending && problem && problem.stops.length > 0 ? problem.stops : null
  const startProblem = !sending && !stops && problem ? problem.text : null
  const sendAnyway = !!problem?.canSendAnyway
  const asksToPrepareAgain = [startProblem, r.problem, ...(stops ?? []).flatMap((f) => [f.sentence, f.fix])].some((t) => saysPrepareAgain(t))
  return (
    <div className="card queue-ready" data-testid={`queue-ready-${r.entryId}`}>
      <div className="queue-ready-line">
        <span className="queue-tick" aria-hidden="true">
          ✓
        </span>
        <span className="pp-body-medium selectable">{r.message}</span>
      </div>
      {r.transfer && <Transfer t={r.transfer} />}
      {r.notes.length > 0 && (
        <div className="lines" style={{ marginTop: 6 }}>
          {r.notes.map((n, i) => (
            <div key={i} className={`pp-caption selectable tone-${n.tone} queue-note`}>
              {n.text}
            </div>
          ))}
        </div>
      )}
      {stops && (
        <div className="lines" data-testid={`queue-stops-${r.entryId}`}>
          {stops.map((f, i) => (
            <div key={i}>
              <div className="pp-caption-semi queue-problem selectable">{f.sentence}</div>
              {f.fix && <div className="pp-caption muted selectable">{f.fix}</div>}
            </div>
          ))}
        </div>
      )}
      {startProblem && (
        <div className="pp-caption queue-problem selectable" data-testid={`queue-start-problem-${r.entryId}`}>
          {startProblem}
        </div>
      )}
      {!sending && !stops && !startProblem && r.problem && <div className="pp-caption queue-problem selectable">{r.problem}</div>}
      {!sending && !stops && !startProblem && r.caption && <div className="pp-caption muted">{r.caption}</div>}
      {checking && (
        <div className="pp-caption muted" data-testid={`queue-checking-${r.entryId}`}>
          Checking which trays are loaded…
        </div>
      )}
      {asksToPrepareAgain && (
        <button className="primary" disabled={r.busy || busy} data-testid={`queue-prepare-again-${r.entryId}`} onClick={() => onPrepareAgain(r.entryId)}>
          Prepare again
        </button>
      )}
      {sendAnyway ? (
        <button className="secondary" disabled={r.busy || busy} data-testid={`queue-send-anyway-${r.entryId}`} onClick={() => onStart(r, true)}>
          Send anyway
        </button>
      ) : (
        <button className="primary" disabled={r.busy || busy} data-testid={`queue-start-${r.entryId}`} onClick={() => onStart(r, false)}>
          Start
        </button>
      )}
    </div>
  )
}

function Swatches({ e }: { e: QueueEntry }) {
  const cs = e.plan?.colours ?? []
  if (cs.length === 0) return null
  return (
    <span className="queue-swatches" data-testid={`queue-colours-${e.id}`}>
      {cs.map((c, i) => (
        <span key={i} className={`queue-pair${c.fits ? '' : ' poor'}`} title={`Needs ${c.needType ?? 'a colour'}${c.loadedName ? `; ${c.loadedName} is loaded` : '; nothing matched'}`}>
          {c.needHex ? <span className="mw-swatch" style={{ background: c.needHex }} aria-label="colour needed" /> : null}
          <span aria-hidden="true">→</span>
          {c.loadedHex ? <span className="mw-swatch" style={{ background: c.loadedHex }} aria-label="colour loaded" /> : <span className="pp-caption muted">none</span>}
        </span>
      ))}
    </span>
  )
}

function Row({
  e,
  busy,
  queues,
  managed,
  dragging,
  onDragStart,
  onDropOn,
  onMove,
  onRemove,
  onMoveTo,
  onRename,
  onPrepare,
  onGo,
}: {
  e: QueueEntry
  busy: boolean
  /** The other queues this job could go to. Empty on a hub with no named queues. */
  queues: QueueSection[]
  managed: boolean
  dragging: string | null
  onDragStart: (id: string) => void
  onDropOn: (target: QueueEntry) => void
  onMove: (id: string, up: boolean) => void
  onRemove: (id: string) => void
  onMoveTo: (id: string, queue: string) => void
  onRename: (id: string, name: string) => void
  onPrepare: (e: QueueEntry) => void
  onGo?: GoTo
}) {
  const [renaming, setRenaming] = useState<string | null>(null)
  /** The model this queued file was made from, in 3D. Reads only; the queue keeps only the G-code. */
  const [viewing, setViewing] = useState(false)
  const plan = e.plan
  const meta = [plan?.timeText, plan?.gramsText, e.sizeText && e.startable ? e.sizeText : null].filter(Boolean)
  return (
    <div
      className={`card queue-row${dragging && dragging !== e.id ? ' drop-target-ready' : ''}`}
      data-testid={`queue-entry-${e.id}`}
      draggable={managed && !busy && e.canRemove}
      onDragStart={(ev) => {
        ev.dataTransfer?.setData('text/plain', e.id)
        onDragStart(e.id)
      }}
      onDragOver={(ev) => {
        if (dragging && dragging !== e.id) ev.preventDefault()
      }}
      onDrop={(ev) => {
        ev.preventDefault()
        onDropOn(e)
      }}
    >
      <span className="queue-pos" aria-label={`Number ${e.position}`}>
        {e.position}
      </span>
      <Picture of={{ queued: e.id }} kind={e.kind === 'link' ? 'LINK' : e.kind === 'model' ? 'MODEL' : 'gcode'} onOpen={e.startable ? () => setViewing(true) : undefined} />
      <div className="queue-main">
        {renaming === null ? (
          <div className="pp-body-medium selectable">{e.name}</div>
        ) : (
          <form
            className="queue-manage-row"
            onSubmit={(ev) => {
              ev.preventDefault()
              if (renaming.trim()) onRename(e.id, renaming.trim())
              setRenaming(null)
            }}
          >
            <input aria-label={`New name for ${e.name}`} value={renaming} onChange={(ev) => setRenaming(ev.target.value)} data-testid={`queue-rename-input-${e.id}`} autoFocus />
            <button className="secondary" type="submit" data-testid={`queue-rename-save-${e.id}`}>
              Save
            </button>
            <button className="secondary" type="button" onClick={() => setRenaming(null)}>
              Cancel
            </button>
          </form>
        )}
        <div className="pp-caption muted">{e.target}</div>
        {meta.length > 0 && (
          <div className="queue-plan pp-caption" data-testid={`queue-plan-${e.id}`}>
            <span>{meta.join(' · ')}</span>
            <Swatches e={e} />
            {plan?.timeBasis && <span className="muted">{plan.timeBasis}</span>}
          </div>
        )}
        {!e.startable && e.needs && (
          <div className="pp-caption queue-needs selectable" data-testid={`queue-needs-${e.id}`}>
            <b>Needs preparing.</b> {e.needs}
          </div>
        )}
        {plan?.warnings.map((w, i) => (
          <div key={i} className="pp-caption tone-warning selectable" data-testid={`queue-warning-${e.id}`}>
            {w}
          </div>
        ))}
        {e.transfer && <Transfer t={e.transfer} />}
        {e.problem && <div className="pp-caption queue-problem selectable">{e.problem}</div>}
        {/* C9: why a job that could start has no Start, in the hub's own words (absent on an older hub: nothing is shown). */}
        {e.startable && !e.problem && e.blockedReason && (
          <div className="pp-caption muted selectable" data-testid={`queue-blocked-${e.id}`}>
            {e.blockedReason}
          </div>
        )}
      </div>
      <div className="queue-side">
        {plan?.doneText && <span className="pp-caption muted">{plan.doneText}</span>}
        <div className="queue-actions">
          <>
              {!e.startable && (
                <button className="primary" disabled={busy} onClick={() => onPrepare(e)} data-testid={`queue-prepare-${e.id}`}>
                  {e.kind === 'link' ? 'Open page' : 'Prepare'}
                </button>
              )}
              {e.startable && e.kind !== 'link' && (saysPrepareAgain(e.problem) || saysPrepareAgain(e.blockedReason)) && (
                <button className="primary" disabled={busy} onClick={() => onPrepare(e)} data-testid={`queue-prepare-again-row-${e.id}`}>
                  Prepare again
                </button>
              )}
              <button className="secondary" aria-label={`Move ${e.name} up`} disabled={busy || !e.canMoveUp} onClick={() => onMove(e.id, true)}>
                ↑
              </button>
              <button className="secondary" aria-label={`Move ${e.name} down`} disabled={busy || !e.canMoveDown} onClick={() => onMove(e.id, false)}>
                ↓
              </button>
              {managed && queues.length > 0 && (
                <select
                  aria-label={`Move ${e.name} to another queue`}
                  value=""
                  disabled={busy || !e.canRemove}
                  data-testid={`queue-move-to-${e.id}`}
                  onChange={(ev) => ev.target.value && onMoveTo(e.id, ev.target.value)}
                >
                  <option value="">Move to…</option>
                  {queues.map((q) => (
                    <option key={q.id} value={q.id}>
                      {q.name}
                    </option>
                  ))}
                </select>
              )}
              <button className="secondary" disabled={busy || !e.canRemove} onClick={() => setRenaming(e.name)} data-testid={`queue-rename-${e.id}`}>
                Rename
              </button>
              <button className="secondary" disabled={busy || !e.canRemove} onClick={() => onRemove(e.id)} data-testid={`queue-remove-${e.id}`}>
                Remove
              </button>
              {e.startable && <ViewButton gcode onClick={() => setViewing(true)} testId={`queue-open-viewer-${e.id}`} />}
          </>
        </div>
      </div>
      {viewing && <ViewerSheet source={{ kind: 'queueEntry', entry: e.id }} onClose={() => setViewing(false)} onGo={onGo} />}
    </div>
  )
}

/** Add a queue, and for each queue: rename, relink, move up/down, delete (asking where its jobs go). */
function Manage({
  view,
  printers,
  busy,
  run,
}: {
  view: QueueView
  printers: PrinterCard[]
  busy: boolean
  run: (p: () => Promise<QueueView>) => void
}) {
  const [name, setName] = useState('')
  const [links, setLinks] = useState<QueueLinks>({ all: false, printers: [] })
  const [editing, setEditing] = useState<string | null>(null)
  const [renameTo, setRenameTo] = useState('')
  const [relink, setRelink] = useState<QueueLinks>({ all: false, printers: [] })
  const [deleting, setDeleting] = useState<string | null>(null)
  const [moveJobsTo, setMoveJobsTo] = useState('')

  const pick = (l: QueueLinks, id: string): QueueLinks => ({ all: false, printers: l.printers.includes(id) ? l.printers.filter((p) => p !== id) : [...l.printers, id] })
  // A plain function returning JSX, NOT a component: a component defined here would be a new type on every render and
  // React would throw its checkboxes away and rebuild them on each tick.
  const printerPicker = (v: QueueLinks, set: (l: QueueLinks) => void, label: string) => (
    <fieldset className="queue-manage-row" aria-label={label}>
      <label>
        <input type="checkbox" checked={v.all} onChange={(e) => set({ all: e.target.checked, printers: [] })} /> All printers
      </label>
      {printers.map((p) => (
        <label key={p.id}>
          <input type="checkbox" checked={v.all || v.printers.includes(p.id)} disabled={v.all} onChange={() => set(pick(v, p.id))} /> {p.name}
        </label>
      ))}
    </fieldset>
  )

  return (
    <div className="card queue-manage" data-testid="queue-manage">
      <div className="pp-headline">Your queues</div>
      <div className="pp-caption muted">
        Your queue order is a priority: a free printer is offered the next job from the first queue linked to it that has one. Nothing here starts a print.
      </div>
      {view.queues
        .filter((q) => q.id !== '')
        .map((q, i, all) => (
          <div key={q.id} className="queue-manage-row" data-testid={`manage-${q.id}`}>
            <b>{q.name}</b>
            {q.feedsText && <span className="pp-caption muted">{q.feedsText}</span>}
            <button className="secondary" aria-label={`Move queue ${q.name} up`} disabled={busy || i === 0} onClick={() => run(() => api.queuesMove(q.id, true))}>
              ↑
            </button>
            <button className="secondary" aria-label={`Move queue ${q.name} down`} disabled={busy || i === all.length - 1} onClick={() => run(() => api.queuesMove(q.id, false))}>
              ↓
            </button>
            <button
              className="secondary"
              data-testid={`manage-edit-${q.id}`}
              onClick={() => {
                setEditing(editing === q.id ? null : q.id)
                setRenameTo(q.name)
                setRelink({ all: q.allPrinters, printers: q.printerIds })
              }}
            >
              Rename or relink
            </button>
            <button className="secondary" data-testid={`manage-delete-${q.id}`} onClick={() => { setDeleting(deleting === q.id ? null : q.id); setMoveJobsTo('') }}>
              Delete
            </button>
            {editing === q.id && (
              <div className="queue-manage" style={{ flexBasis: '100%' }}>
                <input aria-label="Queue name" value={renameTo} onChange={(e) => setRenameTo(e.target.value)} data-testid={`manage-name-${q.id}`} />
                {printerPicker(relink, setRelink, "Printers this queue feeds")}
                <div>
                  <button
                    className="primary"
                    disabled={busy || !renameTo.trim()}
                    data-testid={`manage-save-${q.id}`}
                    onClick={() => {
                      run(() => api.queuesEdit(q.id, renameTo.trim() === q.name ? null : renameTo.trim(), relink))
                      setEditing(null)
                    }}
                  >
                    Save
                  </button>
                </div>
              </div>
            )}
            {deleting === q.id && (
              <div className="queue-manage" style={{ flexBasis: '100%' }} data-testid={`manage-delete-panel-${q.id}`}>
                {q.entryIds.length > 0 ? (
                  <>
                    <div className="pp-body">
                      {q.name} has {q.entryIds.length === 1 ? '1 job' : `${q.entryIds.length} jobs`}. Where should {q.entryIds.length === 1 ? 'it' : 'they'} go? No file is deleted.
                    </div>
                    <select aria-label="Move its jobs to" value={moveJobsTo} onChange={(e) => setMoveJobsTo(e.target.value)} data-testid={`manage-move-jobs-${q.id}`}>
                      <option value="">Choose a queue…</option>
                      {view.queues.filter((o) => o.id !== q.id && o.id !== '').map((o) => (
                        <option key={o.id} value={o.id}>
                          {o.name}
                        </option>
                      ))}
                    </select>
                  </>
                ) : (
                  <div className="pp-body">Delete {q.name}? It has no jobs in it.</div>
                )}
                <div>
                  <button
                    className="secondary"
                    disabled={busy || (q.entryIds.length > 0 && !moveJobsTo)}
                    data-testid={`manage-confirm-delete-${q.id}`}
                    onClick={() => {
                      run(() => api.queuesDelete(q.id, q.entryIds.length > 0 ? moveJobsTo : null))
                      setDeleting(null)
                    }}
                  >
                    Delete {q.name}
                  </button>
                </div>
              </div>
            )}
          </div>
        ))}
      <form
        className="queue-manage"
        onSubmit={(e) => {
          e.preventDefault()
          if (!name.trim()) return
          run(() => api.queuesCreate(name.trim(), links))
          setName('')
          setLinks({ all: false, printers: [] })
        }}
      >
        <div className="pp-body-medium">Add a queue</div>
        <input aria-label="New queue name" placeholder="Name, like Christmas gifts" value={name} onChange={(e) => setName(e.target.value)} data-testid="manage-new-name" />
        {printerPicker(links, setLinks, "Printers the new queue feeds")}
        <div>
          <button className="primary" type="submit" disabled={busy || !name.trim()} data-testid="manage-new-add">
            Add queue
          </button>
        </div>
      </form>
    </div>
  )
}

/** Prepare a model that is sitting in a queue as "not prepared yet". The prepared file takes the row's place (`replaces`). */
function PrepareSheet({ e, onClose, onGo }: { e: QueueEntry; onClose: () => void; onGo?: GoTo }) {
  const [model, setModel] = useState<ModelChoice | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    let live = true
    api
      .modelworkLibrary()
      .then((lib) => {
        const m = lib.models.find((x) => x.id === e.libraryId)
        if (!live) return
        if (m && m.path) setModel(m)
        else setError('This model is no longer in your Library, so it cannot be prepared. Remove it from the queue, or add it to your Library again.')
      })
      .catch((x) => live && setError(message(x)))
    return () => {
      live = false
    }
  }, [e.libraryId])
  return (
    <div className="card detail-card" data-testid={`queue-prepare-sheet-${e.id}`}>
      {error && (
        <div className="notice bad pp-body selectable" role="alert">
          {error}
        </div>
      )}
      {!model && !error && <span className="muted pp-body">Opening {e.name}…</span>}
      {model && (
        <Prepare
          path={model.path}
          title={e.name}
          start={null}
          replaces={e.id}
          askFits={false}
          backLabel="‹ Queue"
          onClose={onClose}
          onGo={(to) => (to === 'models' ? onGo?.('models') : undefined)}
        />
      )}
      {error && (
        <button className="secondary" onClick={onClose}>
          Close
        </button>
      )}
    </div>
  )
}

export default function Queue({ onGo }: { onGo?: GoTo } = {}) {
  const [hubView, setView] = useState<QueueView | null>(null)
  // A job removed in one tap leaves the list at once (queueUndo.ts); the hub is asked once its Undo window has passed.
  const removing = usePendingRemovals()
  const view = useMemo(() => withoutPending(hubView, removing.map((r) => r.id)), [hubView, removing])
  const [error, setError] = useState<string | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  // Why the last Start on a card did not go ahead, by entry id, kept until the next press (the phone's
  // `startProblems` and `blockedBy`). Cleared by the next press, as on the phone.
  const [problems, setProblems] = useState<Record<string, QueueStartProblem>>({})
  // The Ready card a refused Start came from. A refusal makes the job STUCK, and the hub then stops offering it as ready,
  // so without this the card holding the hub's stops and "Send anyway" vanished the moment the refusal arrived and the
  // queue screen offered no way to see why or to send anyway (found by the Mac UX sweep). Kept while the job is in the
  // queue and its refusal is on screen; the next press decides again.
  const [refusedFrom, setRefusedFrom] = useState<Record<string, QueueReady>>({})
  // THE TRAY PICKER (a printer whose start needs a tray mapping, the H3C): which card's Start is being read, and the
  // picker that read opened. The picker's own refusal stays inside it, in the hub's words.
  const [checking, setChecking] = useState<string | null>(null)
  const [picker, setPicker] = useState<{ r: QueueReady; sendAnyway: boolean; plan: TrayPlan; problem: QueueStartProblem | null } | null>(null)
  // A poll that was already in flight when a change was made would put the OLD list back on screen.
  const generation = useRef(0)
  const [dragging, setDragging] = useState<string | null>(null)
  const [managing, setManaging] = useState(false)
  const [printers, setPrinters] = useState<PrinterCard[]>([])
  const [preparing, setPreparing] = useState<QueueEntry | null>(null)
  // "Add a file" (QueueAdd.tsx) is open, and what it last added. Adding only puts a job in the hub's list.
  const [adding, setAdding] = useState(false)
  const [added, setAdded] = useState<string | null>(null)
  // "Try again" under a failed read: bumping it runs the effect below again at once.
  const [retry, setRetry] = useState(0)

  const sending = !!view && (view.ready.some((r) => r.busy) || view.entries.some((e) => !e.canRemove))

  useEffect(() => {
    let live = true
    const tick = () => {
      const g = generation.current
      return api
        .queue()
        .then((v) => {
          if (!live || g !== generation.current) return
          setView(v)
          setError(null)
        })
        // KEEP THE LAST GOOD ANSWER ON SCREEN, as the other screens do.
        .catch((e) => live && g === generation.current && setError(message(e)))
    }
    void tick()
    const t = setInterval(tick, sending ? FOLLOW_MS : POLL_MS)
    return () => {
      live = false
      clearInterval(t)
    }
  }, [sending, retry])

  const change = useCallback((run: () => Promise<QueueView>) => {
    generation.current += 1
    setBusy(true)
    setActionError(null)
    run()
      .then((v) => {
        setView(v)
        setError(null)
      })
      .catch((e) => setActionError(message(e)))
      .finally(() => setBusy(false))
  }, [])

  // The printers are read only when queue management is opened (their names are needed to link a queue to them).
  useEffect(() => {
    if (!managing) return
    api.printers().then(setPrinters).catch(() => setPrinters([]))
  }, [managing])

  // The start itself. `trays` only from the tray picker; null sends the plain body exactly as before. A plain start the
  // hub answers with `needs_tray_confirmation` opens the picker instead of leaving a dead end on the card.
  const send = useCallback((r: QueueReady, sendAnyway: boolean, trays: TrayStart | null, plan: TrayPlan | null) => {
    generation.current += 1
    setBusy(true)
    setActionError(null)
    setProblems((p) => {
      const { [r.entryId]: _gone, ...rest } = p
      return rest
    })
    api
      .queueStart(r.entryId, r.printerId, sendAnyway, trays)
      .then(async (o) => {
        if (o.view) {
          setView(o.view)
          setError(null)
        }
        const why = o.problem
        if (trays && plan) {
          // From the picker: a refusal stays in the picker, which stays open; a start closes it.
          setPicker(why ? { r, sendAnyway, plan, problem: why } : null)
          return
        }
        if (why?.needsTrayConfirmation) {
          const p = await api.queueTrayPlan(r.entryId, r.printerId).catch(() => null)
          if (p) {
            setPicker({ r, sendAnyway, plan: p, problem: null })
            return
          }
        }
        if (why) {
          setProblems((p) => ({ ...p, [r.entryId]: why }))
          setRefusedFrom((m) => ({ ...m, [r.entryId]: r }))
        } else {
          setRefusedFrom((m) => {
            const { [r.entryId]: _gone, ...rest } = m
            return rest
          })
        }
      })
      .catch((e) => setActionError(message(e)))
      .finally(() => setBusy(false))
  }, [])

  // Start / Send anyway on a Ready card. FIRST a read: does this printer need its trays confirmed (`queue_tray_plan`)?
  // Then the tray picker, or the start exactly as it always was. The card says "Checking…" at once.
  const start = useCallback(
    (r: QueueReady, sendAnyway: boolean) => {
      setBusy(true)
      setChecking(r.entryId)
      setActionError(null)
      api
        .queueTrayPlan(r.entryId, r.printerId)
        .catch(() => null)
        .then((plan) => {
          setChecking(null)
          if (plan) {
            setBusy(false)
            setProblems((p) => {
              const { [r.entryId]: _gone, ...rest } = p
              return rest
            })
            setPicker({ r, sendAnyway, plan, problem: null })
          } else {
            send(r, sendAnyway, null, null)
          }
        })
    },
    [send],
  )

  const byId = new Map((view?.entries ?? []).map((e) => [e.id, e]))
  // The hub's ready cards, then any card whose Start was just refused and that the hub no longer offers (see refusedFrom).
  const readyCards: QueueReady[] = [
    ...(view?.ready ?? []),
    ...Object.values(refusedFrom).filter((r) => problems[r.entryId] && byId.has(r.entryId) && !(view?.ready ?? []).some((x) => x.entryId === r.entryId)),
  ]
  const managed = !!view && view.oldHub === null
  const jobs = view?.entries.length ?? 0

  const prepare = (e: QueueEntry) => {
    if (e.kind === 'link') {
      if (e.url) void api.openInBrowser(e.url).catch((x) => setActionError(message(x)))
      return
    }
    setPreparing(e)
  }

  return (
    <>
      <div className="page-head">
        <h1 className="pp-large-title" style={{ margin: 0 }}>
          Queue
        </h1>
        {view && jobs > 0 && <span className="pp-caption muted">{jobs === 1 ? '1 job' : `${jobs} jobs`}</span>}
        {view && (
          <button className="primary" aria-expanded={adding} onClick={() => { setAdded(null); setAdding((a) => !a) }} data-testid="queue-add-file-open">
            Add a file
          </button>
        )}
        {managed && (
          <button className="secondary" aria-expanded={managing} onClick={() => setManaging((m) => !m)} data-testid="queue-manage-toggle">
            {managing ? 'Done managing' : 'Manage queues'}
          </button>
        )}
      </div>
      <QueueUndoBar />

      {error && !view && (
        <div className="notice bad" role="alert">
          <div className="pp-headline">The queue isn't available</div>
          <div className="pp-body selectable" style={{ marginTop: 6 }}>
            {error}
          </div>
          <RetryButton onRetry={() => setRetry((n) => n + 1)} testId="queue-retry" />
        </div>
      )}
      {error && view && (
        <div className="notice bad pp-body selectable" role="alert" style={{ marginBottom: 14 }}>
          {error}
          <div className="pp-caption muted">What is below is the last answer your hub sent.</div>
          <RetryButton onRetry={() => setRetry((n) => n + 1)} testId="queue-retry-stale" />
        </div>
      )}
      {actionError && (
        <div className="notice bad pp-body selectable" role="alert" style={{ marginBottom: 14 }}>
          {actionError}
        </div>
      )}
      {!view && !error && (
        <div className="empty muted pp-body">
          <span className="spinner" /> <div style={{ marginTop: 10 }}>Asking your hub for the queue…</div>
        </div>
      )}

      {view && (
        <div className="detail">
          {view.oldHub && (
            <div className="notice pp-body selectable" role="status" data-testid="queue-old-hub">
              {view.oldHub}
            </div>
          )}
          {view.printersNote && <div className="pp-caption muted selectable">{view.printersNote}</div>}

          {added && (
            <div className="notice good pp-body selectable" role="status" data-testid="queue-added">
              {added}
            </div>
          )}
          {adding && (
            <QueueAdd
              onClose={() => setAdding(false)}
              onAdded={(text) => {
                setAdding(false)
                setAdded(text)
                generation.current += 1
                void api.queue().then(setView).catch(() => {})
              }}
              onGo={onGo}
            />
          )}

          {managing && managed && <Manage view={view} printers={printers} busy={busy} run={change} />}

          {readyCards.length > 0 && (
            <section>
              <h2 className="group-heading">Ready to start</h2>
              <div className="stack">
                {readyCards.map((r) => (
                  <ReadyCard key={r.entryId} r={r} problem={problems[r.entryId]} busy={busy} checking={checking === r.entryId} onStart={start} onPrepareAgain={(id) => { const en = byId.get(id); if (en) prepare(en) }} />
                ))}
              </div>
            </section>
          )}

          {view.empty && (
            <div className="card detail-card" data-testid="queue-empty">
              <div className="pp-headline">{view.empty.title}</div>
              <div className="pp-body muted selectable" style={{ marginTop: 6 }}>
                {view.empty.message}
              </div>
            </div>
          )}

          {view.forecastBasis && jobs > 0 && (
            <div className="pp-caption muted selectable" data-testid="queue-basis">
              {view.forecastBasis}
            </div>
          )}

          {preparing && <PrepareSheet e={preparing} onClose={() => { setPreparing(null); generation.current += 1; void api.queue().then(setView).catch(() => {}) }} onGo={onGo} />}

          {view.queues.map((q) => {
            const rows = q.entryIds.map((id) => byId.get(id)).filter((e): e is QueueEntry => !!e)
            if (view.oldHub && rows.length === 0) return null
            return (
              <section key={q.id || 'loose'} data-testid={`queue-section-${q.id || 'loose'}`}>
                <div className="queue-section-head">
                  <div className="row-between">
                    <h2 className="group-heading" style={{ margin: 0 }}>
                      {q.name}
                    </h2>
                    {q.doneText && (
                      <span className="pp-caption-semi selectable" data-testid={`queue-done-${q.id}`}>
                        {q.doneText}
                      </span>
                    )}
                  </div>
                  {q.feedsText && <span className="pp-caption muted">{q.feedsText}</span>}
                </div>
                {rows.length === 0 ? (
                  <div className="pp-caption muted" data-testid={`queue-section-empty-${q.id}`}>
                    Nothing in this queue yet. Use Add to queue on a model, a file on a printer, or a link.
                  </div>
                ) : (
                  <div className="stack">
                    {rows.map((e) => (
                      <Row
                        key={e.id}
                        e={e}
                        busy={busy}
                        managed={managed}
                        queues={view.queues.filter((o) => o.id !== '' && o.id !== e.queueId)}
                        dragging={dragging}
                        onDragStart={setDragging}
                        onDropOn={(target) => {
                          const from = dragging
                          setDragging(null)
                          // Scoped: a job can only take the place of a job in its OWN queue.
                          if (from && from !== target.id && byId.get(from)?.queueId === target.queueId) change(() => api.queueMoveTo(from, target.id))
                        }}
                        onMove={(id, up) => change(() => api.queueMove(id, up))}
                        onRemove={(id) =>
                          removeWithUndo({ id, name: byId.get(id)?.name ?? 'the job' }, () => api.queueRemove(id), ({ view: v, error: err }) => {
                            if (v) setView(v)
                            else setActionError(message(err))
                          })
                        }
                        onMoveTo={(id, queue) => change(() => api.queueEdit(id, queue, null))}
                        onRename={(id, name) => change(() => api.queueEdit(id, null, name))}
                        onPrepare={prepare}
                        onGo={onGo}
                      />
                    ))}
                  </div>
                )}
              </section>
            )
          })}
        </div>
      )}
      {picker && (
        <TrayPicker
          key={picker.r.entryId}
          entryId={picker.r.entryId}
          plan={picker.plan}
          busy={busy}
          problem={picker.problem}
          onStart={(t) => send(picker.r, picker.sendAnyway, t, picker.plan)}
          onClose={() => setPicker(null)}
        />
      )}
    </>
  )
}
