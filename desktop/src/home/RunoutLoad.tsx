// LOAD FILAMENT IN A RUN-OUT PAUSE, ON A PRINTER WITH ONE NOZZLE (real-maker check).
//
// Load filament IS allowed in the app while a print is paused for a run-out. The run-out card's "Load filament" opened the Filament
// section, and on a plain Klipper printer (the garage SV08) that section was only reel tracking: "No reel set up · Add one". There
// was no way to load except More > Macros > LOAD_FILAMENT.
//
// This is the load itself: the printer's own LOAD_FILAMENT macro, one line, through the hub's state-bound command route
// (the hub passes exactly that form unasked in a run-out pause, `executor.RUNOUT_LOAD_FORMS`, and cards anything else).
// Moonraker answers a macro only once it has finished, so "sent" means the printer has run it. Then Resume is offered.
//
// A printer with several heads (the U1) is not offered this: its macro's tool argument is not known here, and loading the wrong head is worse than no button.
//
// THREAT MODEL: accidents (a wrong macro, a load while printing). The hub still decides; this only sends the one form.
import { useState } from 'react'
import { api } from '../api'
import { PressEnding, usePress } from './Press'

/** The load line for this printer, or null when the app should not offer one. Pure. */
export function runoutLoadLine(catalog: string[] | null, heads: number, runoutPause: boolean): string | null {
  if (!runoutPause || !catalog || heads > 1) return null
  return catalog.includes('LOAD_FILAMENT') ? 'LOAD_FILAMENT' : null
}

type Step =
  | { kind: 'ready' }
  | { kind: 'loading' }
  | { kind: 'loaded' }
  | { kind: 'problem'; text: string }
  | { kind: 'hubCard'; title: string; what: string; why: string; token: string }

export default function RunoutLoad({ printerId, stateKey, line }: { printerId: string; stateKey: string; line: string }) {
  const [step, setStep] = useState<Step>({ kind: 'ready' })
  const press = usePress(printerId, stateKey)

  const load = async (token: string | null = null) => {
    setStep({ kind: 'loading' })
    try {
      const o = await api.panelCommand(printerId, stateKey, 'gcode', { line }, token)
      if (o.kind === 'sent') return setStep({ kind: 'loaded' })
      if (o.kind === 'needsConfirm') return setStep({ kind: 'hubCard', title: o.card.title, what: o.card.whatHappens, why: o.card.whyRisky, token: o.token })
      setStep({ kind: 'problem', text: `Not loaded. ${o.message}` })
    } catch (e) {
      setStep({ kind: 'problem', text: `Not loaded: the app could not reach your hub. ${String(e)}` })
    }
  }

  return (
    <div className="rd-card" style={{ padding: '18px 18px', marginBottom: 12 }} data-testid="runout-load" data-step={step.kind}>
      <div style={{ fontWeight: 700, fontSize: 16 }}>Load new filament</div>
      {step.kind === 'loaded' ? (
        <>
          <div className="rd-notice good selectable" role="status" style={{ marginTop: 10 }} data-testid="runout-load-done">
            Loaded. The printer has fed the new filament through. When it comes out of the nozzle clean, resume the print.
          </div>
          <div className="rd-acts" style={{ marginTop: 10 }}>
            <button className="rd-btn" data-testid="runout-resume" onClick={() => void press.send('resume', { kind: 'command', request: { kind: 'resume' } })}>
              Resume the print
            </button>
            <button className="rd-btn sec" onClick={() => void load()}>
              Load more
            </button>
          </div>
          <PressEnding p={press} testId="runout-resume-ending" />
        </>
      ) : (
        <>
          <div className="rd-cap" style={{ marginTop: 6 }}>
            Put the new reel on and push the end into the extruder, then press Load filament. The printer heats the nozzle and feeds it through. The print stays paused until you resume it.
          </div>
          {step.kind === 'problem' && (
            <div className="rd-notice bad selectable" role="status" style={{ marginTop: 10 }}>
              {step.text}
            </div>
          )}
          {step.kind === 'hubCard' && (
            <div className="rd-notice warn" role="alertdialog" aria-label={step.title} style={{ marginTop: 10 }}>
              <div style={{ fontWeight: 700 }}>Please check this first</div>
              <div>{step.what}</div>
              {step.why && <div>{step.why}</div>}
              <div className="rd-acts">
                <button className="rd-btn sm sec" onClick={() => setStep({ kind: 'ready' })}>
                  Don't
                </button>
                <button className="rd-btn sm" onClick={() => void load(step.token)}>
                  Do it
                </button>
              </div>
            </div>
          )}
          <div className="rd-acts" style={{ marginTop: 10 }}>
            <button className="rd-btn" data-testid="runout-load-button" disabled={step.kind === 'loading'} onClick={() => void load()}>
              {step.kind === 'loading' ? (
                <>
                  <span className="rd-spin" /> Loading…
                </>
              ) : (
                'Load filament'
              )}
            </button>
          </div>
        </>
      )}
    </div>
  )
}
