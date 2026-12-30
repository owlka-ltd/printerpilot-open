// Pause / Stop / Light for a printing printer: on its home card and pinned at the top of its Control section. Pause acts
// at once and never asks; Stop ALWAYS asks first, naming what is lost; Light switches the light. Every press goes
// through the existing printer_command path and ends as Done / Refused / Can't tell / Not sent.
import { useState } from 'react'
import { api } from '../api'
import { Icon } from './icons'
import { PlanResume } from './CardActions'
import { Confirm, isSending, type Presser } from './Press'

/** The Stop question when the printer card carries none: the hub's own fallback wording (`overview._stop_confirm`). */
export function stopQuestion(printerName: string, stopConfirm: string | null | undefined): string {
  return stopConfirm?.trim() || `Stop the print on ${printerName || 'this printer'}? It cannot be resumed.`
}

export function PrintButtons({
  press,
  stateKey,
  printerId,
  printerName,
  stopConfirm,
  big = false,
  cold = false,
  capabilities,
}: {
  press: Presser
  stateKey: string | null | undefined
  printerId: string
  printerName: string
  /** The card's `stop_confirm`: names what is lost from the printer's own elapsed time, in the hub's words. */
  stopConfirm: string | null | undefined
  big?: boolean
  /** Paused with both heaters off (the hub says so): "Check before resuming" leads and Resume steps back. */
  cold?: boolean
  /** What the printer can do (`capabilities`). Empty or missing = not loaded: nothing is hidden. A button the printer cannot carry out is not drawn. */
  capabilities?: string[]
}) {
  const can = (c: string) => !capabilities?.length || capabilities.includes(c)
  const [asking, setAsking] = useState(false)
  const [planning, setPlanning] = useState(false)
  const [lightNote, setLightNote] = useState<string | null>(null)
  const paused = stateKey === 'paused'
  const busy = press.press?.ending.kind === 'sending'
  const cls = big ? 'rd-btn big wide' : 'rd-btn wide'

  const light = async () => {
    setLightNote(null)
    try {
      const v = await api.printerControls(printerId)
      if (!v.light) {
        setLightNote('This printer has no light the app can switch.')
        return
      }
      void press.send('light', { kind: 'command', request: { kind: 'light', on: !v.light.on } })
    } catch (e) {
      setLightNote(String(e))
    }
  }

  return (
    <>
      <div className="rd-acts" data-testid="print-buttons">
        {paused && cold && (
          <button className={cls} onClick={() => setPlanning(true)} data-testid="check-before-resuming" data-action="plan_resume">
            Check before resuming
          </button>
        )}
        {paused && !can('resume') ? null : paused ? (
          <button className={`${cls} ${isSending(press, 'resume') ? 'sending' : cold ? 'sec' : ''}`} disabled={busy} onClick={() => void press.send('resume', { kind: 'command', request: { kind: 'resume' } })} data-action="resume">
            {isSending(press, 'resume') ? <span className="rd-spin" /> : <Icon name="resume" size={17} />}
            {isSending(press, 'resume') ? 'Sending…' : 'Resume'}
          </button>
        ) : !can('pause') ? null : (
          <button className={`${cls} ${isSending(press, 'pause') ? 'sending' : ''}`} disabled={busy} onClick={() => void press.send('pause', { kind: 'command', request: { kind: 'pause' } })} data-action="pause">
            {isSending(press, 'pause') ? <span className="rd-spin" /> : <Icon name="pause" size={17} />}
            {isSending(press, 'pause') ? 'Sending…' : 'Pause'}
          </button>
        )}
        {can('stop') && <button className={`${cls} ${isSending(press, 'stop') ? 'sending' : 'stop'}`} disabled={busy} onClick={() => setAsking(true)} data-action="stop">
          {isSending(press, 'stop') ? <span className="rd-spin" /> : <Icon name="stop" size={17} />}
          {isSending(press, 'stop') ? 'Sending…' : 'Stop'}
        </button>}
        <button className={`${cls} ${isSending(press, 'light') ? 'sending' : 'sec'}`} disabled={busy} onClick={() => void light()}>
          {isSending(press, 'light') ? <span className="rd-spin" /> : <Icon name="light" size={17} />}
          {isSending(press, 'light') ? 'Sending…' : 'Light'}
        </button>
      </div>
      {planning && <PlanResume name={printerName} onClose={() => setPlanning(false)} />}
      {lightNote && (
        <div className="rd-cap selectable" role="status" style={{ marginTop: 6 }}>
          {lightNote}
        </div>
      )}
      {asking && (
        <Confirm
          title={stopQuestion(printerName, stopConfirm)}
          yes="Stop the print"
          no="Keep printing"
          onNo={() => setAsking(false)}
          onYes={() => {
            setAsking(false)
            void press.send('stop', { kind: 'command', request: { kind: 'stop' } }, { customerConfirmed: true })
          }}
        />
      )}
    </>
  )
}
