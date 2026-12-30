// CONTROL (mac-02 right column; phone-03, 03b, 20, 21). Pause / Stop / Light pinned at the top; speed, flow and Z offset;
// temperatures and fans; skip an object on a plate map; and, while a print runs, the LOCK ROW: move, home and extrude are
// locked, and "Unlock one" lets ONE command through, ONCE (it locks again straight after, or after 15 minutes unused).
// The bed never goes 1..49° while printing or paused; Off is allowed behind a confirm that names the cost.
//
// Every write goes through the existing printer_command path (the hub's state-bound route and its own cards). Nothing
// here relaxes a hub rule: an unlocked command can still be carded by the hub.
import { useCallback, useEffect, useRef, useState } from 'react'
import type { SkipPlan } from '../plate'
import { api, type CommandCatalog, type ControlNote, type ControlRequest, type ControlsView, type PrinterCard } from '../api'
import { ESTOP_BODY, ESTOP_TITLE, ExtrudeCard, MotionCard, ObjectsPicker } from '../LiveControls'
import { useWriter } from '../PrinterPanels'
import { Icon } from './icons'
import {
  BED_FLOOR_C,
  BED_OFF_FOOT,
  BED_OFF_TITLE,
  bedOffBody,
  checkBed,
  expired,
  isActive,
  isUnlocked,
  LOCKED_COMMANDS,
  unlockOne,
  unlockSentence,
  type Unlock,
} from './locks'
import { Confirm, PressEnding, usePress, type Presser } from './Press'
import { PrintButtons } from './PrintButtons'
import { UNKNOWN_OBJECTS, skipOffered, useNamedObjects } from './Pieces'
import { skipView } from './truth'
import { Sheet } from './CardActions'

const POLL_MS = 5000
/** After a write, the controls are read again at these delays too. The read right after the hub's "sent" usually comes before
 *  the printer has reported its new target (Moonraker pushes about once a second), so without these the row kept the OLD
 *  target for up to POLL_MS: the bed said "→ 60°" and its Off question offered "Keep it at 60°" seconds after he set 65°
 *  (Mac sweep SweepMacControl, red on main 15-). */
export const AFTER_WRITE_READS_MS = [800, 2000, 3500]

function useControls(printerId: string) {
  const [view, setView] = useState<ControlsView | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  // Only the newest read may set the view: with reads in flight together, an older answer arriving last must not put an old
  // target back.
  const issued = useRef(0)
  const applied = useRef(0)
  const reload = useCallback(async () => {
    const n = ++issued.current
    try {
      const v = await api.printerControls(printerId)
      if (n < applied.current) return
      applied.current = n
      setView(v)
      setProblem(null)
    } catch (e) {
      if (n < applied.current) return
      applied.current = n
      setProblem(String(e))
    }
  }, [printerId])
  useEffect(() => {
    void reload()
    const t = setInterval(reload, POLL_MS)
    return () => clearInterval(t)
  }, [reload])
  const followUps = useRef<ReturnType<typeof setTimeout>[]>([])
  useEffect(
    () => () => {
      followUps.current.forEach(clearTimeout)
      followUps.current = []
    },
    [reload],
  )
  /** A write just landed: read now, and again while the printer catches up (AFTER_WRITE_READS_MS). */
  const reloadAfterWrite = useCallback(() => {
    void reload()
    followUps.current.forEach(clearTimeout)
    followUps.current = AFTER_WRITE_READS_MS.map((ms) => setTimeout(() => void reload(), ms))
  }, [reload])
  return { view, problem, reload, reloadAfterWrite }
}

export const RETRY_WORDS = 'Try the controls again'

/** The hub's notes for this printer, in its words (the phone's `PrinterStatusSection`). A note the hub marks `retry` carries
 *  "Try the controls again": a Bambu that refused one of the hub's own commands has some controls hidden for up to 12 hours.
 *  The button asks the hub to forget that (nothing goes to the printer), then the section reloads so the controls come back. */
export function ControlNotes({ printerId, notes, onDone }: { printerId: string; notes: ControlNote[]; onDone: () => void }) {
  const [busy, setBusy] = useState(false)
  const [said, setSaid] = useState<string | null>(null)
  const [cleared, setCleared] = useState(false)
  // A fresh read of the notes is the truth again: a refusal the hub made after ours must show.
  useEffect(() => setCleared(false), [notes])
  const shown = cleared ? notes.filter((n) => !n.offersRetry) : notes
  if (shown.length === 0) return null
  const retry = async () => {
    setBusy(true)
    setSaid(null)
    try {
      const a = await api.controlsRetry(printerId)
      if (a.message) setSaid(a.message)
      else if (a.forgotten) setCleared(true)
      onDone()
    } catch (e) {
      setSaid(`Couldn't try the controls again: ${String(e)}`)
    } finally {
      setBusy(false)
    }
  }
  return (
    <div style={{ marginTop: 12 }} data-testid="control-notes">
      {shown.map((n) => (
        <div key={n.id} className="rd-card" style={{ marginTop: 8 }} data-testid="control-note">
          <div className="rd-s selectable">{n.text}</div>
          {n.offersRetry && (
            <div style={{ marginTop: 10 }}>
              <button className="rd-btn sm sec" disabled={busy} onClick={() => void retry()} data-testid="controls-retry">
                {busy ? 'Trying…' : RETRY_WORDS}
              </button>
              {said && <div className="rd-cap rd-bad selectable" role="status" style={{ marginTop: 6 }} data-testid="controls-retry-said">{said}</div>}
            </div>
          )}
        </div>
      ))}
    </div>
  )
}

function Slider({ label, range, value, min, max, step, onApply, testId }: { label: string; range: string; value: number | null; min: number; max: number; step: number; onApply: (v: number) => void; testId: string }) {
  const [v, setV] = useState<number | null>(null)
  const shown = v ?? value ?? min
  return (
    <div className="rd-kv" style={{ display: 'block' }}>
      <div className="rd-row">
        <span style={{ fontSize: 16 }}>{label}</span>
        <span className="rd-cap" style={{ fontSize: 13 }}>{range}</span>
        <span style={{ marginLeft: 'auto', fontWeight: 700, fontSize: 16 }}>{shown}%</span>
      </div>
      <div className="rd-slider" style={{ marginTop: 8, ['--pct' as string]: `${((shown - min) / Math.max(1, max - min)) * 100}%` }}>
        <input
          type="range"
          aria-label={label}
          min={min}
          max={max}
          step={step}
          value={shown}
          onChange={(e) => setV(Number(e.target.value))}
          onPointerUp={() => v !== null && v !== value && onApply(v)}
          onKeyUp={() => v !== null && v !== value && onApply(v)}
          data-testid={testId}
        />
      </div>
    </div>
  )
}

/** The bed row's target, with the floor while printing. The new value is typed after "Change". */
function BedTarget({ current, target, stateKey, onSet, onAskOff }: { current: number | null; target: number | null; stateKey: string; onSet: (t: number) => void; onAskOff: () => void }) {
  const [editing, setEditing] = useState(false)
  const [typed, setTyped] = useState('')
  const [note, setNote] = useState<string | null>(null)
  const active = isActive(stateKey)
  const apply = () => {
    const n = Number(typed)
    if (typed.trim() === '' || !Number.isFinite(n)) return
    const c = checkBed(n, stateKey)
    if (c.kind === 'refused') {
      setNote(c.text)
      return
    }
    setNote(null)
    setTyped('')
    setEditing(false)
    if (c.kind === 'askOff') onAskOff()
    else onSet(c.target)
  }
  return (
    <div className="rd-kv" style={{ display: 'block' }} data-testid="bed-row">
      <div className="rd-row" style={{ alignItems: 'flex-start' }}>
        <Icon name="nozzle" size={18} />
        <span className="rd-grow">
          Bed
          {active && <div className="rd-cap" style={{ fontSize: 13 }}>{BED_FLOOR_C}° or more, or Off (asks first)</div>}
        </span>
        <button className="rd-btn sm ghost" style={{ color: 'var(--text)', fontSize: 14, padding: 0, height: 'auto' }} onClick={() => setEditing(!editing)} data-testid="bed-change" aria-label="Change the bed temperature">
          {current !== null ? `${Math.round(current)}°` : '–'} → {target !== null && target > 0 ? `${Math.round(target)}°` : 'Off'}
        </button>
      </div>
      {editing && (
        <div className="rd-row" style={{ gap: 6, marginTop: 8, justifyContent: 'flex-end' }}>
          <input
            aria-label="New bed temperature"
            value={typed}
            inputMode="numeric"
            placeholder="°"
            autoFocus
            onChange={(e) => setTyped(e.target.value.replace(/[^0-9]/g, '').slice(0, 3))}
            onKeyDown={(e) => e.key === 'Enter' && apply()}
            style={{ width: 64, height: 32, borderRadius: 8, border: '1px solid var(--border)', padding: '0 8px', fontFamily: 'inherit' }}
            data-testid="bed-input"
          />
          <button className="rd-btn sm" onClick={apply} data-testid="bed-set">
            Set
          </button>
          <button className="rd-btn sm sec" onClick={() => (active ? onAskOff() : onSet(0))} data-testid="bed-off">
            Off
          </button>
        </div>
      )}
      {note && <div className="rd-cap rd-bad" role="status" style={{ textAlign: 'right', marginTop: 4 }} data-testid="bed-refused">{note}</div>}
    </div>
  )
}

function NozzleTarget({ h, onSet }: { h: ControlsView['heaters'][number]; onSet: (t: number) => void }) {
  const [editing, setEditing] = useState(false)
  const [typed, setTyped] = useState('')
  const apply = () => {
    if (!typed) return
    onSet(Math.min(h.max, Number(typed)))
    setTyped('')
    setEditing(false)
  }
  return (
    <div className="rd-kv" style={{ display: 'block' }}>
      <div className="rd-row">
        <Icon name="nozzle" size={18} />
        <span className="rd-grow">{h.label}</span>
        <button className="rd-btn sm ghost" style={{ color: 'var(--text)', fontSize: 14, padding: 0, height: 'auto' }} onClick={() => setEditing(!editing)} aria-label={`Change the ${h.label.toLowerCase()} temperature`}>
          {h.current !== null ? `${Math.round(h.current)}°` : '–'} → {h.target !== null && h.target > 0 ? `${Math.round(h.target)}°` : 'Off'}
        </button>
      </div>
      {editing && (
        <div className="rd-row" style={{ gap: 6, marginTop: 8, justifyContent: 'flex-end' }}>
          <input
            aria-label={`New ${h.label.toLowerCase()} temperature`}
            value={typed}
            inputMode="numeric"
            placeholder="°"
            autoFocus
            onChange={(e) => setTyped(e.target.value.replace(/[^0-9]/g, '').slice(0, 3))}
            onKeyDown={(e) => e.key === 'Enter' && apply()}
            style={{ width: 64, height: 32, borderRadius: 8, border: '1px solid var(--border)', padding: '0 8px', fontFamily: 'inherit' }}
          />
          <button className="rd-btn sm" onClick={apply}>
            Set
          </button>
        </div>
      )}
    </div>
  )
}

/** "Unlock one command" (phone-21): pick the one thing, see its risk, unlock it for one use. */
function UnlockSheet({ printerName, stateWord, onUnlock, onClose }: { printerName: string; stateWord: string; onUnlock: (id: string) => void; onClose: () => void }) {
  const [picked, setPicked] = useState<string | null>(null)
  const c = LOCKED_COMMANDS.find((x) => x.id === picked) ?? null
  return (
    <div className="rd-scrim" onClick={onClose}>
      <div className="rd-dialog" role="dialog" aria-modal="true" aria-label="Unlock one command" onClick={(e) => e.stopPropagation()} style={{ width: 480 }} data-testid="unlock-sheet">
        <h2>Unlock one command</h2>
        <div className="rd-cap" style={{ fontSize: 14, marginTop: 6 }}>
          {printerName} is {stateWord}. Pick the one thing to let through.
        </div>
        <div className="rd-card" style={{ marginTop: 14, padding: '4px 16px' }}>
          {LOCKED_COMMANDS.map((x) => (
            <div key={x.id} className="rd-choice" role="radio" aria-checked={picked === x.id} onClick={() => setPicked(x.id)} data-testid={`unlock-${x.id}`}>
              <span className={`rd-radio${picked === x.id ? ' on' : ''}`} />
              <div>
                <div style={{ fontWeight: 600, fontSize: 15.5 }}>{x.title}</div>
                <div className="rd-cap" style={{ fontSize: 13 }}>{x.risk}</div>
              </div>
            </div>
          ))}
        </div>
        {c && (
          <div className="rd-notice warn" style={{ marginTop: 12, color: 'var(--text)' }}>
            {unlockSentence(c)}
          </div>
        )}
        <div className="rd-acts" style={{ marginTop: 14 }}>
          <button className="rd-btn big sec wide" onClick={onClose}>
            Cancel
          </button>
          <button className="rd-btn big wide" disabled={!c} onClick={() => c && onUnlock(c.id)} data-testid="unlock-confirm">
            <Icon name="lock" size={17} />
            Unlock this once
          </button>
        </div>
      </div>
    </div>
  )
}

export default function ControlSection({
  printerId,
  card,
  press,
  openSkip,
  onChanged,
  onOpenCamera,
  watchOnly = false,
  onSettled,
}: {
  printerId: string
  card: PrinterCard | null
  press: Presser
  openSkip?: boolean
  onChanged: () => void
  onOpenCamera: () => void
  /** Paired for status and camera only (review gap 20): the section SAYS so, in the phone's words, instead of being empty. */
  watchOnly?: boolean
  /** Called once, when every read that decides this section's SHAPE has answered (the controls, the plate's objects when the
   *  printer can skip, the printer's command catalog for Keep offset). The page holds the rows below until then, so nothing he can
   *  click moves under his pointer while this section fills in (Mac sweep: 66 -> 403 px, More rows pushed 87 px). */
  onSettled?: () => void
}) {
  const { view, problem, reload, reloadAfterWrite } = useControls(printerId)
  const stateKey = card?.state_key ?? view?.expectState ?? ''
  const active = isActive(stateKey)
  const own = usePress(printerId, view?.expectState ?? stateKey, () => {
    reloadAfterWrite()
    onChanged()
  })
  const [asking, setAsking] = useState<null | { kind: 'bedOff'; keep: number | null } | { kind: 'estop' } | { kind: 'skip'; plan: SkipPlan } | { kind: 'calibrate'; kindId: string; title: string; body: string }>(null)
  const [skipping, setSkipping] = useState(!!openSkip)
  const [unlockOpen, setUnlockOpen] = useState(false)
  const [unlock, setUnlock] = useState<Unlock | null>(null)
  const [now, setNow] = useState(Date.now())
  const [objectsKey, setObjectsKey] = useState(0)
  // Re-lock after 15 minutes unused, and as soon as the print is over.
  useEffect(() => {
    if (!unlock) return
    const t = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(t)
  }, [unlock])
  useEffect(() => {
    if (unlock && (expired(unlock, now) || !active)) setUnlock(null)
  }, [unlock, now, active])

  const named = useNamedObjects(printerId, !!view?.canSkipObjects)
  // ONE skip rule: the hub's `job.skip` when it sends it (and its reason when skipping is not possible on this print), else the old
  // one (the printer can skip AND the file names its objects).
  const skip = skipView(card?.skip, { canSkipObjects: !!view?.canSkipObjects, offered: skipOffered(named) })
  // The command that keeps a nudged Z offset for good (the catalog's `z_offset_save`), when the printer has one.
  const [keepLine, setKeepLine] = useState<string | null>(null)
  const [catalogAnswered, setCatalogAnswered] = useState(false)
  useEffect(() => {
    let live = true
    setKeepLine(null)
    setCatalogAnswered(false)
    api
      .panelGet<CommandCatalog>(printerId, 'catalog')
      .then((r) => live && setKeepLine(r.ok && r.body ? r.body.z_offset_save : null))
      .catch(() => {})
      .finally(() => live && setCatalogAnswered(true))
    return () => {
      live = false
    }
  }, [printerId])
  // Every read that decides this section's shape has answered. A failed read counts as an answer (its words are the shape).
  const settled = watchOnly || ((!!view || !!problem) && (!view?.canSkipObjects || named !== null) && (!view?.zOffset || catalogAnswered))
  const settledFor = useRef<string | null>(null)
  useEffect(() => {
    if (!settled || settledFor.current === printerId) return
    settledFor.current = printerId
    onSettled?.()
  }, [settled, printerId, onSettled])
  const keep = useWriter(printerId, view?.expectState ?? stateKey, reloadAfterWrite)
  const send = (request: ControlRequest, customerConfirmed = false) => own.send('other', { kind: 'command', request }, { customerConfirmed })
  const bed = view?.heaters.find((h) => h.heater === 'bed') ?? null
  const nozzles = view?.heaters.filter((h) => h.heater === 'nozzle') ?? []
  const unlocked = unlock ? LOCKED_COMMANDS.find((c) => c.id === unlock.commandId) ?? null : null

  const sendUnlocked = () => {
    if (!unlocked || !isUnlocked(unlock, unlocked.id, Date.now())) return
    // ONCE: locked again the moment it is used, whatever comes back.
    setUnlock(null)
    if (unlocked.send.kind === 'restart') void own.send('restart', { kind: 'restart' })
    else void send(unlocked.send.request)
  }

  if (watchOnly) {
    // The phone's Control section for a watch-tier printer (`Detail/PrinterPage.swift`), word for word.
    return (
      <div data-testid="control-section">
        <div className="rd-card rd-row" style={{ gap: 12, padding: 16, alignItems: 'flex-start' }} data-testid="watch-only">
          <span style={{ color: 'var(--rd-info, #2f7cf6)', display: 'flex', marginTop: 2 }}>
            <Icon name="eye" size={22} />
          </span>
          <div>
            <div className="rd-h3">Watch only</div>
            <div className="rd-s" style={{ marginTop: 4 }}>This printer is paired for status and camera only, so there are no controls.</div>
          </div>
        </div>
      </div>
    )
  }

  return (
    <div data-testid="control-section">
      {active && card && (
        <div style={{ marginTop: -12 }}>
          <PrintButtons press={press} stateKey={stateKey} printerId={printerId} printerName={card.name} stopConfirm={card.stop_confirm} big cold={!!card.paused_cold} capabilities={card.capabilities} />
          <PressEnding p={press} onOpenCamera={onOpenCamera} />
        </div>
      )}
      {view?.notes && view.notes.length > 0 && <ControlNotes key={view.printerId} printerId={printerId} notes={view.notes} onDone={() => { void reload(); onChanged() }} />}
      {!view && problem && <div className="rd-notice bad selectable" style={{ marginTop: 12 }}>{problem}</div>}
      {view && !view.offered && <div className="rd-card rd-cap" style={{ marginTop: 12 }}>{view.note ?? 'This printer cannot be controlled from here.'}</div>}
      {view && view.offered && (
        <>
          {(view.speed || view.flow || view.zOffset) && (
            <div className="rd-card" style={{ marginTop: 14 }}>
              {view.speed && view.speed.kind === 'slider' && (
                <Slider label="Speed" range={`${view.speed.min}% to ${view.speed.max}%`} value={view.speed.currentPct} min={view.speed.min} max={view.speed.max} step={view.speed.step} onApply={(v) => void send({ kind: 'speed', pct: v })} testId="speed" />
              )}
              {view.speed && view.speed.kind === 'levels' && (
                <div className="rd-kv">
                  <span style={{ fontSize: 16 }}>Speed</span>
                  <span className="rd-row" style={{ gap: 6 }}>
                    {view.speed.levels.map((l) => (
                      <button key={l.label} className={`rd-btn sm ${l.current ? '' : 'sec'}`} onClick={() => void send({ kind: 'speed', pct: l.pct })}>
                        {l.label}
                      </button>
                    ))}
                  </span>
                </div>
              )}
              {view.flow && <Slider label="Flow" range={`${view.flow.min}% to ${view.flow.max}%`} value={view.flow.currentPct} min={view.flow.min} max={view.flow.max} step={1} onApply={(v) => void send({ kind: 'flow', pct: v })} testId="flow" />}
              {view.zOffset && (
                <div className="rd-kv">
                  <span style={{ fontSize: 16 }}>Z offset</span>
                  <span className="rd-row" style={{ gap: 8 }}>
                    {[...view.zOffset.steps].reverse().map((st) => (
                      <button key={`c${st}`} className="rd-btn sm sec" onClick={() => void send({ kind: 'zOffset', mm: -st })} aria-label={`Lower ${st} mm`}>
                        − {st}
                      </button>
                    ))}
                    <span style={{ fontWeight: 700, minWidth: 56, textAlign: 'center' }} className="selectable">{view.zOffset.line}</span>
                    {view.zOffset.steps.map((st) => (
                      <button key={`f${st}`} className="rd-btn sm sec" onClick={() => void send({ kind: 'zOffset', mm: st })} aria-label={`Raise ${st} mm`}>
                        + {st}
                      </button>
                    ))}
                  </span>
                </div>
              )}
              {view.zOffset && keepLine && (
                // The phone's ZOffsetCard "Keep offset": the printer's own save command, through the hub's gcode door (it may card it).
                <div className="rd-kv" data-testid="keep-offset-row">
                  <span className="rd-cap" style={{ fontSize: 13 }}>Becomes permanent the next time the printer saves its settings, which restarts it.</span>
                  <button className="rd-btn sm sec" disabled={keep.busy} onClick={() => void keep.run('gcode', { line: keepLine }, 'Kept.')} data-testid="keep-offset">
                    Keep offset
                  </button>
                </div>
              )}
              {keep.ui}
            </div>
          )}

          {(view.heaters.length > 0 || view.fans.length > 0) && (
            <div className="rd-card" style={{ marginTop: 14 }}>
              {nozzles.map((h) => (
                <NozzleTarget key={h.label} h={h} onSet={(t) => void send({ kind: 'nozzle', tool: h.tool, target: t })} />
              ))}
              {bed && (
                <BedTarget
                  current={bed.current}
                  target={bed.target}
                  stateKey={stateKey}
                  onSet={(t) => void send({ kind: 'bed', target: t })}
                  onAskOff={() => setAsking({ kind: 'bedOff', keep: bed.target })}
                />
              )}
              {view.fans.length > 0 && (
                <div className="rd-kv">
                  <span className="rd-row">
                    <Icon name="fan" size={18} />
                    Fans
                  </span>
                  <span className="rd-row" style={{ gap: 6, flexWrap: 'wrap', justifyContent: 'flex-end' }}>
                    {view.fans.map((f) =>
                      f.controllable ? (
                        <label key={f.name} className="rd-row" style={{ gap: 4, fontWeight: 600 }}>
                          {f.label}
                          <select
                            aria-label={`${f.label} fan`}
                            value={f.pct === null ? '' : String(Math.round(f.pct / 10) * 10)}
                            onChange={(e) => void send({ kind: 'fan', name: f.name, pct: Number(e.target.value) })}
                            style={{ fontFamily: 'inherit', border: 0, background: 'transparent', fontWeight: 600 }}
                          >
                            {f.pct === null && <option value="">–</option>}
                            {[0, 20, 40, 60, 80, 100].map((p) => (
                              <option key={p} value={p}>
                                {p}%
                              </option>
                            ))}
                          </select>
                        </label>
                      ) : (
                        <span key={f.name} style={{ fontWeight: 600 }}>
                          {f.label} {f.pct === null ? '–' : `${Math.round(f.pct)}%`}
                        </span>
                      ),
                    )}
                  </span>
                </div>
              )}
            </div>
          )}

          {!active && view.light && (
            <div className="rd-card" style={{ marginTop: 14 }}>
              <div className="rd-kv">
                <span className="rd-row">
                  <Icon name="light" size={18} />
                  Light
                </span>
                {/* Through the section's own press, so its ending (Done, Refused, Can't tell) shows under the controls: the
                    page's press draws its ending only beside the pinned print buttons, which an idle printer does not have. */}
                <button className="rd-btn sm sec" onClick={() => void own.send('light', { kind: 'command', request: { kind: 'light', on: !view.light!.on } })} data-testid="light-switch">
                  {view.light.on ? 'Turn off' : 'Turn on'}
                </button>
              </div>
            </div>
          )}

          {skip.note && (
            <div className="rd-card" style={{ marginTop: 14 }} data-testid="skip-unavailable">
              <div style={{ fontWeight: 600, fontSize: 17 }}>Skip an object</div>
              <div className="rd-cap selectable" style={{ fontSize: 13 }}>{skip.note}</div>
            </div>
          )}
          {skip.show && (
            <div className="rd-card" style={{ marginTop: 14 }} data-testid="skip-row">
              <div className="rd-row">
                <div className="rd-grow">
                  <div style={{ fontWeight: 600, fontSize: 17 }}>Skip an object</div>
                  <div className="rd-cap" style={{ fontSize: 13 }}>{named === null || named === UNKNOWN_OBJECTS || named === 0 ? 'Pick it on a plate map' : `${named} on the plate · pick it on a plate map`}</div>
                </div>
                <button className="rd-btn sec" onClick={() => setSkipping(true)} data-testid="skip-choose">
                  Choose
                </button>
              </div>
            </div>
          )}

          {active ? (
            <div className="rd-lock" style={{ marginTop: 14 }} data-testid="lock-row">
              <Icon name="lock" size={20} />
              {unlocked ? (
                <>
                  <div className="rd-grow">
                    <div style={{ fontWeight: 600 }}>Unlocked: {unlocked.title}, once.</div>
                    <div>Locks again after it is sent, or in {Math.max(1, Math.ceil((unlock!.untilMs - now) / 60000))} min.</div>
                  </div>
                  <button className="rd-btn sm stop" onClick={sendUnlocked} data-testid="send-unlocked">
                    {unlocked.title}
                  </button>
                  <button className="rd-btn sm sec" onClick={() => setUnlock(null)} data-testid="lock-again">
                    Lock again
                  </button>
                </>
              ) : (
                <>
                  <div className="rd-grow">
                    <div style={{ fontWeight: 600 }}>Move, home, extrude: locked.</div>
                    <div>Unlock lets one command through, once.</div>
                  </div>
                  <button className="rd-btn sm ghost" style={{ color: 'var(--text)' }} onClick={() => setUnlockOpen(true)} data-testid="unlock-one">
                    Unlock one
                  </button>
                </>
              )}
            </div>
          ) : (
            <>
              {view.motion && (
                <div className="rd-card" style={{ marginTop: 14 }}>
                  <MotionCard m={view.motion} busy={own.press?.ending.kind === 'sending'} send={(r) => void send(r)} />
                </div>
              )}
              {view.extrude && (
                <div className="rd-card" style={{ marginTop: 14 }}>
                  <ExtrudeCard e={view.extrude} busy={own.press?.ending.kind === 'sending'} send={(r) => void send(r)} />
                </div>
              )}
              {view.calibrations.length > 0 && (
                <div className="rd-card" style={{ marginTop: 14 }} data-testid="calibrations">
                  <div className="rd-cap">Calibration</div>
                  <div className="rd-acts" style={{ marginTop: 8 }}>
                    {view.calibrations.map((c) => (
                      <button key={c.kind} className="rd-btn sm sec" onClick={() => setAsking({ kind: 'calibrate', kindId: c.kind, title: c.question, body: c.detail })}>
                        {c.title}
                      </button>
                    ))}
                  </div>
                </div>
              )}
              {view.idleOnlyNote && <div className="rd-cap" style={{ marginTop: 10 }}>{view.idleOnlyNote}</div>}
            </>
          )}
          {view.canEmergencyStop && (
            <div className="rd-row" style={{ marginTop: 12, justifyContent: 'flex-end' }}>
              <button className="rd-btn sm stop" onClick={() => setAsking({ kind: 'estop' })} data-testid="estop">
                Emergency stop
              </button>
            </div>
          )}
          <PressEnding p={own} onOpenCamera={onOpenCamera} testId="control-ending" />
        </>
      )}

      {skipping && (
        <Sheet title="Skip an object" onClose={() => setSkipping(false)}>
          <ObjectsPicker
            printerId={printerId}
            busy={own.press?.ending.kind === 'sending'}
            reloadKey={objectsKey}
            onSkip={(plan) => {
              setSkipping(false)
              setAsking({ kind: 'skip', plan })
            }}
          />
        </Sheet>
      )}
      {unlockOpen && card && (
        <UnlockSheet
          printerName={card.name}
          stateWord={stateKey}
          onClose={() => setUnlockOpen(false)}
          onUnlock={(id) => {
            setUnlock(unlockOne(id, Date.now()))
            setUnlockOpen(false)
          }}
        />
      )}
      {asking?.kind === 'bedOff' && (
        <Confirm
          title={BED_OFF_TITLE}
          body={bedOffBody()}
          yes="Turn the bed off"
          no={asking.keep ? `Keep it at ${Math.round(asking.keep)}°` : 'Keep it on'}
          foot={BED_OFF_FOOT}
          onNo={() => setAsking(null)}
          onYes={() => {
            setAsking(null)
            void send({ kind: 'bed', target: 0 })
          }}
        />
      )}
      {asking?.kind === 'skip' && (
        <Confirm
          title={asking.plan.title}
          body={asking.plan.body}
          yes={asking.plan.targets.length === 1 ? 'Skip it' : 'Skip them'}
          no="Not now"
          onNo={() => setAsking(null)}
          onYes={() => {
            const names = asking.plan.targets.map((o) => o.name)
            setAsking(null)
            setObjectsKey((k) => k + 1)
            void send({ kind: 'skipObjects', names }, true)
          }}
        />
      )}
      {asking?.kind === 'calibrate' && (
        <Confirm
          title={asking.title}
          body={asking.body}
          yes="Run"
          no="Cancel"
          onNo={() => setAsking(null)}
          onYes={() => {
            const id = asking.kindId
            setAsking(null)
            void send({ kind: 'calibrate', calibration: id }, true)
          }}
        />
      )}
      {asking?.kind === 'estop' && (
        <Confirm
          title={ESTOP_TITLE}
          body={ESTOP_BODY}
          yes="Emergency stop"
          no="Cancel"
          onNo={() => setAsking(null)}
          onYes={() => {
            setAsking(null)
            // Confirmed here: Rust marks the request `confirmed_in_app: "emergency_stop"` and the hub sends M112 at once.
            void send({ kind: 'emergencyStop' }, true)
          }}
        />
      )}
    </div>
  )
}

export function useControlsView(printerId: string) {
  return useControls(printerId)
}

export type { ControlsView }
