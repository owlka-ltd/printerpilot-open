// THE PRINT SHEET (redesign, mockup mac-10): one pattern. Two choices for THIS printer (print now, or add to its queue),
// "Print on a different printer instead" as a separate link back to Settings, and the plate check: a tick he gives while
// looking at the live camera. Start stays grey until it is ticked.
//
// WHAT SENDS WHAT. Opening reads the camera (a still every few seconds) and the queue (how many wait). The one button:
// "Add to the queue" adds the sliced file to THIS printer's queue (`model_page_queue`) and starts nothing; "Start printing"
// adds it the same way and then starts it through the queue's own start (`queue_start_entry`), the path the Jobs screen's
// Start uses, so the hub's checks run exactly as there (the 50 degree floor, the pre-flight, the tray match). A refusal is
// the hub's own sentence, with the button to go and deal with it.
import { useEffect, useRef, useState } from 'react'
import './rd-make.css'
import { finishWhen } from './finishWords'
import { api, message, type LoadedReport, type SlicePreview } from './api'
import { useStill } from './Cameras'
import type { ColourRow } from './modelPageLogic'

const STILL_MS = 3000

export default function PrintSheet({
  name,
  copies,
  preview,
  loaded,
  colours,
  onClose,
  onDifferentPrinter,
  onOpenJobs,
  onSent,
}: {
  name: string
  /** null: fill the plate. */
  copies: number | null
  preview: SlicePreview
  loaded: LoadedReport
  colours: ColourRow[]
  onClose: () => void
  onDifferentPrinter: () => void
  onOpenJobs?: () => void
  onSent: (words: string) => void
}) {
  const short = loaded.shortName
  const [choice, setChoice] = useState<'now' | 'queue'>(loaded.canStartNow ? 'now' : 'queue')
  const [ticked, setTicked] = useState(false)
  // The printer's answer can change while the sheet is open (it started printing, it went offline). Print now must never
  // stay chosen once it cannot happen: that left Start greyed with no reason on screen (found by the Mac UX sweep).
  useEffect(() => {
    if (!loaded.canStartNow) setChoice('queue')
  }, [loaded.canStartNow])
  const [waiting, setWaiting] = useState<number | null>(null)
  const [busy, setBusy] = useState(false)
  const busyRef = useRef(false)
  // What stopped it: the words, the fixes the hub named, and whether the file is already in the queue (it stays there).
  const [problem, setProblem] = useState<{ text: string; fixes: string[]; queued: boolean } | null>(null)
  const [queuedAlready, setQueuedAlready] = useState<string | null>(null)
  const still = useStill(loaded.cameraId ?? '', STILL_MS, choice === 'now' && !!loaded.cameraId, 'The camera sent no picture.')
  const [shotAt, setShotAt] = useState<string | null>(null)
  useEffect(() => {
    if (still.src) setShotAt(new Date().toLocaleTimeString([], { hour12: false }))
  }, [still.src])

  useEffect(() => {
    api
      .queue()
      .then((v: { entries: { targetPrinterId?: string | null }[] }) => setWaiting(v.entries.filter((e) => e.targetPrinterId === loaded.printerId).length))
      .catch(() => setWaiting(null))
  }, [loaded.printerId])

  // Close with Escape; a confirm is never restored, so closing is always safe.
  useEffect(() => {
    const k = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      e.preventDefault() // escape.ts stands aside, also while busy (closing then would lose the send)
      if (!busyRef.current) onClose()
    }
    window.addEventListener('keydown', k)
    return () => window.removeEventListener('keydown', k)
  }, [onClose])

  const finish = preview.timeText ? finishText(preview.timeText) : null
  const heads = colours.filter((c) => c.head).map((c) => `${c.name} on ${c.head!.label.toLowerCase()}`).join(', ')
  const canStart = choice === 'queue' || (ticked && loaded.canStartNow)

  const go = async () => {
    if (!canStart || busyRef.current) return
    busyRef.current = true
    setBusy(true)
    setProblem(null)
    try {
      // The file is added once; a second try after a refusal starts the entry already added, never a second copy.
      let entry = queuedAlready
      if (!entry) {
        const q = await api.modelPageQueue(preview.slicedJob, loaded.printerId, loaded.printerName)
        entry = q.entryId
        setQueuedAlready(entry)
        if (choice === 'queue') {
          onSent(q.note)
          return
        }
      }
      const out = await api.queueStart(entry, loaded.printerId, false, null)
      if (out.problem) {
        const fixes = out.problem.stops.map((s) => [s.sentence, s.fix].filter(Boolean).join(' ')).filter(Boolean)
        setProblem({ text: out.problem.text, fixes, queued: true })
        return
      }
      onSent(`Sent to the ${short}. It starts once the file is on the printer. Follow it in Jobs.`)
    } catch (e) {
      setProblem({ text: message(e), fixes: [], queued: false })
    } finally {
      busyRef.current = false
      setBusy(false)
    }
  }

  return (
    <div className="rdm-scrim" onClick={() => !busyRef.current && onClose()}>
      <div className="rdm">
        <div className="dialog" role="dialog" aria-label={`Print ${name}`} onClick={(e) => e.stopPropagation()} data-testid="print-sheet">
          <div className="row" style={{ alignItems: 'flex-start' }}>
            <div className="grow">
              <div style={{ fontSize: 22, fontWeight: 700 }}>Print {name}</div>
              <div className="cap" style={{ fontSize: 13 }}>
                {[copies === null ? 'Fill the plate' : `${copies} ${copies === 1 ? 'copy' : 'copies'}`, preview.timeText?.replace(' min', ' m'), finish ? `finishes about ${finish}` : null]
                  .filter(Boolean)
                  .join(' · ')}
              </div>
            </div>
            <button className="btn sec" style={{ width: 40, padding: 0, borderRadius: 20 }} aria-label="Close" onClick={onClose} disabled={busy} data-testid="print-sheet-close">
              ×
            </button>
          </div>

          <div className="sect">When, on the {loaded.printerName}</div>
          <div className="card" style={{ padding: '4px 16px' }}>
            <label className="radio-row" data-testid="print-now">
              <input type="radio" name="when" checked={choice === 'now'} disabled={!loaded.canStartNow} onChange={() => setChoice('now')} />
              <div className="grow">
                <div className="t">Print now</div>
                <div className="s">{loaded.canStartNow ? [loaded.stateWord, heads].filter(Boolean).join(' · ') : loaded.whyNotNow}</div>
              </div>
              {loaded.canStartNow ? <span className="pill ok">Ready</span> : <span className="pill grey">{loaded.stateWord}</span>}
            </label>
            <label className="radio-row" data-testid="print-queue">
              <input type="radio" name="when" checked={choice === 'queue'} onChange={() => setChoice('queue')} />
              <div className="grow">
                <div className="t">Add to the {short}’s queue</div>
                <div className="s">Starts when you say{waiting !== null ? ` · ${waiting} waiting` : ''}</div>
              </div>
            </label>
          </div>

          <button className="link" style={{ marginTop: 14, display: 'flex', width: '100%', textAlign: 'left' }} onClick={onDifferentPrinter} data-testid="print-other">
            <span className="grow">Print on a different printer instead</span>
            <span aria-hidden="true">›</span>
          </button>
          <div className="cap" style={{ fontSize: 13, marginTop: 4 }}>
            It goes back to Settings to be sliced for that printer and its colours.
          </div>

          {choice === 'now' && (
            <>
              <div className="sect">Before it starts</div>
              <div className="card">
                <div className="row" style={{ alignItems: 'flex-start', gap: 16 }}>
                  <div className={`camshot${loaded.cameraKeepTop ? ' keep-top' : ''}`} data-testid="print-camera">
                    {still.src ? <img src={still.src} alt={`The ${short}'s plate, live`} /> : loaded.cameraId ? (still.problem ?? 'Asking the camera…') : `The ${short} has no camera.`}
                    {still.src && (
                      <span className="camtag">
                        <i /> Live · {shotAt}
                      </span>
                    )}
                  </div>
                  <div className="grow">
                    <div style={{ fontWeight: 600, fontSize: 16 }}>Is the {short}’s plate clear?</div>
                    <div className="cap" style={{ fontSize: 13, marginTop: 4 }}>
                      {loaded.cameraId ? 'Look at the live picture. You decide.' : 'Look at the printer. You decide.'}
                    </div>
                  </div>
                </div>
                <label className="rdm-tick" data-testid="print-tick">
                  <input type="checkbox" checked={ticked} onChange={(e) => setTicked(e.target.checked)} />I can see the plate is clear
                </label>
              </div>
            </>
          )}

          {problem && (
            <div className="needs bad" style={{ marginTop: 14 }} role="alert" data-testid="print-problem">
              {/* Added to the queue and THEN refused: it is not lost, it is waiting there. Said so, with the hub's fix. */}
              <div className="t" data-testid="print-problem-title">
                {problem.queued ? `Not started. It is in the ${short}’s queue: ${problem.text}` : 'Not started. Nothing was printed.'}
              </div>
              {!problem.queued && <div className="s selectable">{problem.text}</div>}
              {problem.fixes.map((f) => (
                <div key={f} className="s selectable">
                  {f}
                </div>
              ))}
              {onOpenJobs && (
                <div className="acts">
                  <button className="btn sec" onClick={onOpenJobs}>
                    Open Jobs
                  </button>
                </div>
              )}
            </div>
          )}

          <button className="btn big" style={{ width: '100%', marginTop: 14 }} disabled={!canStart || busy} onClick={go} data-testid="print-start">
            {busy ? 'Sending…' : choice === 'now' ? `Start printing on ${loaded.printerName}` : `Add to the ${short}’s queue`}
          </button>
          {choice === 'now' && (
            <div className="cap" style={{ textAlign: 'center', marginTop: 6 }}>
              Start stays grey until the plate box is ticked
            </div>
          )}
        </div>
      </div>
    </div>
  )
}

/** "about 00:55" (or "00:55 +1", "Thursday 31st at 00:55"): now plus the slicer's time ("3 h 12 min", "45 min"). null when the time cannot be read. */
export function finishText(time: string, now = new Date()): string | null {
  const h = /(\d+)\s*h/.exec(time)
  const m = /(\d+)\s*m/.exec(time)
  if (!h && !m) return null
  const mins = (h ? Number(h[1]) * 60 : 0) + (m ? Number(m[1]) : 0)
  return finishWhen(now.getTime() + mins * 60000, now.getTime())
}
