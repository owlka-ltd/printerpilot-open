// The "Needs you" rows on the Printers screen, as on the phone (`NeedsYouView.swift`): what happened in plain words, then
// one or more buttons that do the thing. WHICH buttons a problem gets, the words and the request bodies are Rust's
// (`needs_you.rs`); this file draws them, and shows the hub's card, as the hub wrote it, whenever the hub asks.
import { useEffect, useState } from 'react'
import { api, cardTitle, message, type CameraTile, type CommandOutcome, type ConfirmCard, type NeedsYouAction, type NeedsYouItem, type PlanResumeWords } from './api'
import { Picture } from './Picture'

const LABEL: Record<NeedsYouAction, string> = {
  resume: 'Resume',
  openCamera: 'Open camera',
  restartAndReheat: 'Restart and reheat the bed',
  planResume: 'Plan a resume',
  clearAlerts: 'Dismiss',
  retry: 'Try again',
  dismiss: 'Dismiss',
}
/** The colour belongs to what the button does, not to how bad the situation is: a read is never dressed as a danger. */
const CHANGES_SOMETHING: NeedsYouAction[] = ['resume', 'retry', 'restartAndReheat']

type Pending = { action: 'resume' | 'restartAndReheat'; token: string; card: ConfirmCard }

function PlanResumeSheet({ printerName, onClose }: { printerName: string; onClose: () => void }) {
  const [w, setW] = useState<PlanResumeWords | null>(null)
  useEffect(() => {
    void api.planResumeWords().then(setW).catch(() => {})
  }, [])
  return (
    <div className="sheet-back" role="dialog" aria-modal="true" aria-label="Plan a resume">
      <div className="sheet">
        <div className="pp-title">Resuming {printerName} is done with Claude in chat</div>
        {w && (
          <>
            <p className="pp-body selectable">{w.intro}</p>
            <ol className="pp-body selectable">
              {w.steps.map((s) => (
                <li key={s}>{s}</li>
              ))}
            </ol>
            <p className="pp-caption muted selectable">{w.footnote}</p>
          </>
        )}
        <div className="ctl-buttons">
          <button className="primary" onClick={onClose}>Done</button>
        </div>
      </div>
    </div>
  )
}

function Row({
  item,
  camera,
  onOpen,
  onOpenCamera,
  onChanged,
}: {
  item: NeedsYouItem
  camera: CameraTile | null
  onOpen: (id: string) => void
  onOpenCamera: (t: CameraTile) => void
  onChanged: () => void
}) {
  const [busy, setBusy] = useState(false)
  const [banner, setBanner] = useState<{ bad: boolean; text: string } | null>(null)
  const [pending, setPending] = useState<Pending | null>(null)
  const [planning, setPlanning] = useState(false)

  const act = async (action: 'resume' | 'restartAndReheat', token: string | null = null) => {
    setBusy(true)
    setBanner(null)
    try {
      const o: CommandOutcome = await api.needsYouAct(item.printerId, item.expectState, action, token)
      if (o.kind === 'needsConfirm') setPending({ action, token: o.token, card: o.card })
      else if (o.kind === 'sent') setBanner({ bad: false, text: action === 'resume' ? 'Resumed.' : 'Restarting. The hub sets the bed back once the printer is ready.' })
      else setBanner({ bad: o.kind !== 'stateChanged', text: o.message })
    } catch (e) {
      setBanner({ bad: true, text: message(e) })
    } finally {
      setBusy(false)
      onChanged()
    }
  }

  const press = async (a: NeedsYouAction) => {
    switch (a) {
      case 'resume':
      case 'restartAndReheat':
        return act(a)
      case 'openCamera':
        if (camera) onOpenCamera(camera)
        return
      case 'planResume':
        setPlanning(true)
        return
      case 'clearAlerts':
        setBusy(true)
        try {
          await api.needsYouClear(item.printerId)
        } catch (e) {
          setBanner({ bad: true, text: message(e) })
        } finally {
          setBusy(false)
          onChanged()
        }
        return
      case 'dismiss':
        await api.needsYouDismiss(item.printerId)
        onChanged()
        return
      case 'retry':
        onChanged()
        return
    }
  }

  const shown = item.actions.filter((a) => a !== 'openCamera' || camera)
  return (
    <div className={`card needs-you-row needs-you-${item.kind}`} data-testid={`needs-you-${item.printerId}`}>
      <div
        className="needs-you-head openable"
        role="button"
        tabIndex={0}
        onClick={() => onOpen(item.printerId)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault()
            onOpen(item.printerId)
          }
        }}
      >
        {(item.kind === 'paused' || item.kind === 'error') && (
          <div className="needs-you-picture">
            <Picture of={{ printerJob: item.printerId }} kind="gcode" />
          </div>
        )}
        <div>
          <div className="pp-headline">{item.printerName}</div>
          <div className="pp-body selectable">{item.message}</div>
          {item.progressNote && <div className="pp-caption muted">{item.progressNote}</div>}
        </div>
      </div>
      {shown.length > 0 && (
        <div className={`ctl-buttons${shown.length >= 3 ? ' stacked' : ''}`} style={{ marginTop: 10 }}>
          {shown.map((a, i) => (
            <button
              key={a}
              className={i === 0 && CHANGES_SOMETHING.includes(a) ? 'primary' : 'secondary'}
              disabled={busy}
              onClick={() => void press(a)}
            >
              {a === 'dismiss' && item.kind === 'error' ? 'Mark as dealt with' : LABEL[a]}
            </button>
          ))}
        </div>
      )}
      {banner && (
        <div className={`pp-caption selectable${banner.bad ? ' bad-text' : ' muted'}`} role="status" style={{ marginTop: 6 }}>
          {banner.text}
        </div>
      )}
      {planning && <PlanResumeSheet printerName={item.printerName} onClose={() => setPlanning(false)} />}
      {pending && (
        <div className="sheet-back" role="dialog" aria-modal="true" aria-label={cardTitle(pending.card)}>
          <div className="sheet">
            <div className="pp-title">{cardTitle(pending.card)}</div>
            {pending.card.whatHappens && <p className="pp-body selectable">{pending.card.whatHappens}</p>}
            {pending.card.whyRisky && (
              <p className="pp-body selectable">
                <strong>Why we are asking: </strong>
                {pending.card.whyRisky}
              </p>
            )}
            <div className="ctl-buttons">
              <button
                className="primary"
                disabled={busy}
                onClick={() => {
                  const p = pending
                  setPending(null)
                  void act(p.action, p.token)
                }}
              >
                Do it
              </button>
              <button
                className="secondary"
                onClick={() => {
                  setPending(null)
                  setBanner({ bad: false, text: 'Cancelled. Nothing was sent.' })
                }}
              >
                Cancel
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

export function NeedsYouRows(props: {
  items: NeedsYouItem[]
  cameraOf: (printerId: string) => CameraTile | null
  onOpen: (id: string) => void
  onOpenCamera: (t: CameraTile) => void
  onChanged: () => void
}) {
  return (
    <div className="stack">
      {props.items.map((it) => (
        <Row
          key={`${it.printerId}|${it.kind}`}
          item={it}
          camera={props.cameraOf(it.printerId)}
          onOpen={props.onOpen}
          onOpenCamera={props.onOpenCamera}
          onChanged={props.onChanged}
        />
      ))}
    </div>
  )
}
