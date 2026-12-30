// A hub action card's buttons, carried out through the app's existing paths (cardActions.ts says which). The SAME
// component draws them on the home screen, the printer page, the failure alert and the bell, so a card offers the same
// buttons wherever it appears.
import { useEffect, useState } from 'react'
import { api, type PlanResumeWords, type PrinterCard } from '../api'
import { actionable, KILL_SWITCH_HELP, type Intent } from './cardIntents'
import type { CardButton, HubCard } from './homeApi'
import { answerCard, markDealtWith } from './homeStore'
import { Icon, type IconName } from './icons'
import { Confirm, PressEnding, isSending, usePress, type Presser } from './Press'
import { skipOffered, useNamedObjects } from './Pieces'
import { skipView } from './truth'

export type Section = 'now' | 'control' | 'filament' | 'more'

export interface HomeNav {
  openPrinter: (id: string, section?: Section, extra?: { skip?: boolean; settings?: boolean }) => void
  openCamera: (printerId: string) => void
  openSettings: () => void
}

const ICON: Partial<Record<string, IconName>> = {
  pause: 'pause',
  resume: 'resume',
  stop: 'stop',
  load_filament: 'load',
}

function styleClass(b: CardButton, solidStop: boolean): string {
  if (b.style === 'danger') return solidStop && b.action === 'stop' ? 'solidstop' : 'stop'
  if (b.style === 'primary') return ''
  return 'sec'
}

export function Sheet({ title, children, onClose }: { title: string; children: React.ReactNode; onClose: () => void }) {
  return (
    <div className="rd-scrim" onClick={onClose}>
      <div className="rd-dialog" role="dialog" aria-modal="true" aria-label={title} onClick={(e) => e.stopPropagation()} style={{ width: 520 }}>
        <div className="rd-row">
          <h2 className="rd-grow">{title}</h2>
          <button className="rd-x" aria-label="Close" onClick={onClose}>
            <Icon name="cross" size={14} />
          </button>
        </div>
        <div style={{ marginTop: 12 }}>{children}</div>
        <div className="rd-acts" style={{ justifyContent: 'flex-end' }}>
          <button className="rd-btn" onClick={onClose}>
            Done
          </button>
        </div>
      </div>
    </div>
  )
}

export function PlanResume({ name, onClose }: { name: string; onClose: () => void }) {
  const [w, setW] = useState<PlanResumeWords | null>(null)
  useEffect(() => {
    void api.planResumeWords().then(setW).catch(() => {})
  }, [])
  return (
    <Sheet title={`Resuming ${name} is done with Claude in chat`} onClose={onClose}>
      {w && (
        <div className="selectable">
          <p style={{ margin: 0 }}>{w.intro}</p>
          <ol>
            {w.steps.map((s) => (
              <li key={s} style={{ marginBottom: 6 }}>
                {s}
              </li>
            ))}
          </ol>
          <p className="rd-cap">{w.footnote}</p>
        </div>
      )}
    </Sheet>
  )
}

type Asking = { intent: Extract<Intent, { kind: 'command' } | { kind: 'restart' }>; text: string } | null

/**
 * The buttons. `press` may be shared with other buttons on the same printer (the pinned Pause / Stop / Light), so one
 * printer has one press in flight at a time and one ending on screen.
 */
export function CardActions({
  card,
  stateKey,
  nav,
  press: shared,
  small = false,
  wide = true,
  solidStop = false,
  showEnding = true,
  only,
  except,
  ghost = [],
  onChanged,
  printer,
}: {
  /** The printer this card is about, when the screen has it: its capabilities decide which buttons WORK, and a cold pause
   *  puts "Check before resuming" first. Omitted = the hub's buttons as sent. */
  printer?: PrinterCard | null
  card: HubCard
  stateKey: string | null | undefined
  nav: HomeNav
  press?: Presser
  small?: boolean
  wide?: boolean
  solidStop?: boolean
  showEnding?: boolean
  /** Draw only these actions (the failure alert splits its buttons over two rows). */
  only?: string[]
  except?: string[]
  /** Drawn as a quiet text button ("It's fine" on the failure alert). */
  ghost?: string[]
  onChanged?: () => void
}) {
  const own = usePress(card.printerId ?? '', stateKey, onChanged)
  const press = shared ?? own
  const [asking, setAsking] = useState<Asking>(null)
  const [sheet, setSheet] = useState<'plan' | 'error' | 'kill' | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const pid = card.printerId ?? ''
  const name = card.printerName ?? 'this printer'

  const run = (intent: Intent) => {
    setProblem(null)
    switch (intent.kind) {
      case 'command':
      case 'restart':
        if (intent.confirm) {
          setAsking({ intent, text: intent.confirm })
          return
        }
        if (intent.kind === 'command') void press.send(intent.verb, { kind: 'command', request: intent.request })
        else void press.send('restart', { kind: 'restart' })
        return
      case 'openFilament':
        return nav.openPrinter(pid, 'filament')
      case 'openCamera':
        return nav.openCamera(pid)
      case 'openSkip':
        return nav.openPrinter(pid, 'control', { skip: true })
      case 'clearOne':
        // Sent at once; the bell keeps Undo for this session (it asks the hub to restore the alert).
        void answerCard({ printerId: pid, printerName: name, alertId: intent.alertId, title: card.title }, intent.itsFine ? 'fine' : 'dismissed').then(() => onChanged?.())
        return
      case 'clearLive':
        void api
          .needsYouClear(pid)
          .then(() => onChanged?.())
          .catch((e) => setProblem(String(e)))
        return
      case 'dealtWith':
        markDealtWith(card.id, stateKey ?? '')
        return
      case 'planResume':
        return setSheet('plan')
      case 'seeError':
        return setSheet('error')
      case 'findAgain':
        return nav.openPrinter(pid, 'more', { settings: true })
      case 'notifications':
        return nav.openSettings()
      case 'killSwitchHelp':
        return setSheet('kill')
    }
  }

  // Skip that object: only when the card offers it AND the file names its objects (else the button is hidden).
  const offersSkip = card.buttons.some((b) => b.action === 'skip_object')
  const named = useNamedObjects(pid, offersSkip)
  // ONE skip rule (job.skip) when the hub sends it; else the old one (the file names its objects).
  const skipShown = skipView(printer?.skip, { canSkipObjects: true, offered: skipOffered(named) }).show
  const items = actionable(card, printer ?? undefined).filter(
    ({ button }) =>
      (!only || only.includes(button.action)) &&
      (!except || !except.includes(button.action)) &&
      (button.action !== 'skip_object' || skipShown),
  )
  if (items.length === 0) return null
  const verbOf = (i: Intent) => (i.kind === 'command' ? i.verb : i.kind === 'restart' ? 'restart' : null)

  return (
    <>
      <div className="rd-acts" style={small ? { marginTop: 10 } : undefined} data-testid={`card-actions-${card.id}`}>
        {items.map(({ button, intent }) => {
          const verb = verbOf(intent)
          const sending = verb !== null && isSending(press, verb)
          return (
            <button
              key={button.action + button.label}
              className={`rd-btn ${small ? 'sm' : ''} ${wide && !small && !ghost.includes(button.action) ? 'wide' : ''} ${sending ? 'sending' : ghost.includes(button.action) ? 'ghost' : styleClass(button, solidStop)}`}
              disabled={press.press?.ending.kind === 'sending' && verb !== null}
              onClick={() => run(intent)}
              data-action={button.action}
            >
              {sending ? <span className="rd-spin" /> : !small && ICON[button.action] && <Icon name={ICON[button.action]!} size={17} />}
              {sending ? 'Sending…' : button.label}
            </button>
          )
        })}
      </div>
      {problem && (
        <div className="rd-notice bad selectable" role="status" style={{ marginTop: 8 }}>
          {problem}
        </div>
      )}
      {showEnding && !shared && <PressEnding p={press} onOpenCamera={() => nav.openCamera(pid)} />}
      {asking && (
        <Confirm
          title={asking.text}
          yes={asking.intent.kind === 'restart' ? 'Approve one restart' : 'Stop the print'}
          no={asking.intent.kind === 'restart' ? 'Leave it off' : 'Keep printing'}
          body={asking.intent.kind === 'restart' ? 'The hub still asks first. Covers one restart of this printer, once.' : null}
          onNo={() => setAsking(null)}
          onYes={() => {
            const i = asking.intent
            setAsking(null)
            if (i.kind === 'command') void press.send(i.verb, { kind: 'command', request: i.request }, { customerConfirmed: i.verb === 'stop' })
            else void press.send('restart', { kind: 'restart' })
          }}
        />
      )}
      {sheet === 'plan' && <PlanResume name={name} onClose={() => setSheet(null)} />}
      {sheet === 'error' && (
        <Sheet title={card.title} onClose={() => setSheet(null)}>
          <p className="selectable" style={{ margin: 0 }}>{card.body || 'The printer gave no more detail than this.'}</p>
        </Sheet>
      )}
      {sheet === 'kill' && (
        <Sheet title="Everything is paused by the kill switch" onClose={() => setSheet(null)}>
          <p className="selectable" style={{ margin: 0 }}>{KILL_SWITCH_HELP}</p>
        </Sheet>
      )}
    </>
  )
}
