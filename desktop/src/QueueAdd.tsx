// The Queue's "Add a file": the phone's `QueueAddSheet`. Three ways in, as on the phone:
//   1. Ready to print: a file the hub already prepared. Pick it, say which queue (or printer), add it.
//   2. Choose a file from the hub's Mac (the reusable `MacBrowser`). A G-code file is already sliced, so the question is which
//      printer it was made for, and the hub's whole pre-flight check runs against that printer BEFORE it is queued.
//   3. A 3MF or STL is prepared first: the Make tab's Prepare flow takes it from here.
//
// NOTHING HERE STARTS A PRINT AND NOTHING SENDS A FILE TO A PRINTER. Adding puts a job in the hub's own queue; the Queue screen's
// Start button is the only start. The check is a read. This file renders and nothing else: every sentence, which choices are
// offered and which buttons exist are decided in Rust (`queue_add.rs`).
import { useEffect, useRef, useState } from 'react'
import { Picture } from './Picture'
import { api, message, type CandidateOptions, type CandidateRow, type CandidatesView, type GcodeChoose, type GcodeReview, type GcodeRow } from './api'
import { MacBrowser, type ChosenFile } from './MacBrowser'
import { Prepare } from './Make'
import type { GoTo } from './Viewer'
import { saysPrepareAgain } from './deadEnds'

/** What this screen can take from the browser: G-code, which is added, and 3MF or STL, which are prepared first. */
const ACCEPTS = ['gcode', '3mf', 'stl']

function CandidateAdd({ row, onDone, onBack, onPrepareAgain }: { row: CandidateRow; onDone: (text: string) => void; onBack: () => void; onPrepareAgain: () => void }) {
  const [options, setOptions] = useState<CandidateOptions | null>(null)
  const [choice, setChoice] = useState<string | null>(null)
  const [working, setWorking] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  useEffect(() => {
    let live = true
    api
      .queueCandidateOptions(row.printerId, row.printerName)
      .then((o) => {
        if (!live) return
        setOptions(o)
        setChoice(o.selected)
      })
      .catch((e) => live && setProblem(message(e)))
    return () => {
      live = false
    }
  }, [row.printerId, row.printerName])

  const add = () => {
    if (!options || !choice) return
    setWorking(true)
    setProblem(null)
    api
      .queueCandidateAdd(row.adaptJob, options.mode, choice)
      .then((a) => onDone(a.text))
      .catch((e) => {
        setProblem(message(e))
        setWorking(false)
      })
  }

  return (
    <div className="card detail-card" data-testid="queue-candidate-add">
      <div className="queue-ready-line">
        <Picture of={{ address: row.picture }} kind="gcode" hint={null} />
        <div>
          <div className="pp-headline selectable">{row.name}</div>
          <div className="pp-caption muted selectable">{row.detail}</div>
        </div>
      </div>
      {options && (
        <>
          <div className="pp-caption-semi muted">{options.heading}</div>
          <div className="stack">
            {options.options.map((o) => (
              <button key={o.id} className="card macbrowser-option" aria-pressed={choice === o.id} data-testid={`queue-target-${o.id}`} onClick={() => setChoice(o.id)}>
                <span className="pp-body-medium">
                  {o.label} {choice === o.id && <span aria-label="chosen">✓</span>}
                </span>
                {o.detail && <span className="pp-caption muted">{o.detail}</span>}
              </button>
            ))}
          </div>
          {options.none && (
            <div className="pp-caption muted selectable" data-testid="queue-candidate-none">
              {options.none}
            </div>
          )}
        </>
      )}
      {problem && (
        <div className="notice bad pp-body selectable" role="alert" data-testid="queue-candidate-problem">
          {problem}
          {saysPrepareAgain(problem) && (
            <div style={{ marginTop: 8 }}>
              <button className="primary" data-testid="queue-candidate-prepare-again" onClick={onPrepareAgain}>
                Prepare again
              </button>
            </div>
          )}
        </div>
      )}
      <div style={{ display: 'flex', gap: 8 }}>
        <button className="primary" disabled={working || !options || !choice} data-testid="queue-candidate-confirm" onClick={add}>
          {options ? (working ? options.working : options.confirm) : 'Add to the queue'}
        </button>
        <button className="secondary" disabled={working} onClick={onBack}>
          Back
        </button>
      </div>
      {options && <div className="pp-caption muted">{options.footer}</div>}
    </div>
  )
}

type Phase =
  | { k: 'reading' }
  | { k: 'choose' }
  | { k: 'checking'; row: GcodeRow }
  | { k: 'review'; review: GcodeReview }
  | { k: 'adding' }
  | { k: 'failed'; why: string }

/** A G-code file: which printer was it made for, and does the hub's whole check like that printer. */
function GcodeFlow({ file, onDone, onBack, onPrepareAgain }: { file: ChosenFile; onDone: (text: string) => void; onBack: () => void; onPrepareAgain: () => void }) {
  const [choose, setChoose] = useState<GcodeChoose | null>(null)
  const [phase, setPhase] = useState<Phase>({ k: 'reading' })
  // Which pick the screen is waiting on. "Add without checking" moves it on, so a check that comes back late is ignored and
  // cannot add the file a second time.
  const pick = useRef(0)

  useEffect(() => {
    let live = true
    api
      .queueGcodeOpen(file.path, file.name)
      .then((s) => {
        if (!live) return
        if (s.kind === 'added') onDone(s.text)
        else {
          setChoose(s.choose)
          setPhase({ k: 'choose' })
        }
      })
      .catch((e) => live && setPhase({ k: 'failed', why: message(e) }))
    return () => {
      live = false
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [file.path, file.name])

  const add = (printerId: string) => {
    pick.current += 1
    setPhase({ k: 'adding' })
    api
      .queueGcodeAdd(file.path, file.name, printerId)
      .then((a) => onDone(a.text))
      .catch((e) => setPhase({ k: 'failed', why: message(e) }))
  }

  const check = (row: GcodeRow) => {
    const mine = ++pick.current
    setPhase({ k: 'checking', row })
    api
      .queueGcodeCheck(file.path, row.printerId)
      .then((o) => {
        if (mine !== pick.current) return
        if (o.kind === 'clean') add(row.printerId)
        else setPhase({ k: 'review', review: o.review })
      })
      .catch((e) => mine === pick.current && setPhase({ k: 'failed', why: message(e) }))
  }

  return (
    <div className="card detail-card" data-testid="queue-gcode-flow">
      <div className="pp-headline selectable">{file.name}</div>
      {phase.k === 'reading' && (
        <div className="pp-caption muted">
          <span className="spinner" /> Reading the file.
        </div>
      )}
      {phase.k === 'adding' && (
        <div className="pp-caption muted">
          <span className="spinner" /> Adding…
        </div>
      )}
      {choose && (phase.k === 'choose' || phase.k === 'failed') && (
        <>
          <div className="pp-caption muted selectable" data-testid="gcode-headline">
            {choose.headline}
          </div>
          {choose.empty && <div className="pp-caption muted">{choose.empty}</div>}
          {phase.k === 'choose' && (
            <div className="stack">
              {choose.rows.map((r) => (
                <button key={r.printerId} className="card macbrowser-option" data-testid={`gcode-made-for-${r.printerId}`} onClick={() => check(r)}>
                  <span className="pp-body-medium">{r.printerName}</span>
                  {r.madeForThis && <span className="pp-caption tone-good selectable">{r.madeForThis}</span>}
                  {r.warning && <span className="pp-caption tone-warning selectable">{r.warning}</span>}
                </button>
              ))}
            </div>
          )}
        </>
      )}
      {phase.k === 'checking' && (
        <div className="stack" data-testid="gcode-checking">
          <div className="pp-body">
            <span className="spinner" /> {phase.row.checking.text}
          </div>
          <div className="pp-caption muted">{phase.row.checking.hint}</div>
          <div>
            <button className="secondary" data-testid="gcode-skip-check" onClick={() => add(phase.row.printerId)}>
              {phase.row.checking.skip}
            </button>
          </div>
        </div>
      )}
      {phase.k === 'review' && (
        <div className="stack" data-testid="gcode-review">
          <div className={`pp-body-medium selectable ${phase.review.wouldBeStopped ? 'queue-problem' : 'tone-warning'}`} data-testid="gcode-review-headline">
            {phase.review.headline}
          </div>
          {phase.review.findings.map((f, i) => (
            <div key={i}>
              <div className="pp-body selectable">{f.sentence}</div>
              {f.fix && <div className="pp-caption muted selectable">{f.fix}</div>}
            </div>
          ))}
          <div className="pp-caption muted">{phase.review.note}</div>
          <div style={{ display: 'flex', gap: 8 }}>
            <button className="primary" data-testid="gcode-choose-another" onClick={() => setPhase({ k: 'choose' })}>
              {phase.review.chooseAnother}
            </button>
            <button className="secondary" data-testid="gcode-add-anyway" onClick={() => add(phase.review.printerId)}>
              {phase.review.addAnyway}
            </button>
          </div>
        </div>
      )}
      {phase.k === 'failed' && (
        <div className="stack">
          <div className="notice bad pp-body selectable" role="alert" data-testid="gcode-problem">
            {phase.why}
          </div>
          {saysPrepareAgain(phase.why) && (
            <div>
              <button className="primary" data-testid="gcode-prepare-again" onClick={onPrepareAgain}>
                Prepare again
              </button>
            </div>
          )}
          {choose && (
            <div>
              <button className="secondary" data-testid="gcode-failed-action" onClick={() => setPhase({ k: 'choose' })}>
                {choose.failedAction}
              </button>
            </div>
          )}
        </div>
      )}
      {(phase.k === 'choose' || phase.k === 'failed' || phase.k === 'reading') && (
        <div>
          <button className="secondary" onClick={onBack}>
            Back
          </button>
        </div>
      )}
    </div>
  )
}

type Stage =
  | { k: 'home' }
  | { k: 'browse' }
  | { k: 'gcode'; file: ChosenFile }
  | { k: 'prepare'; file: ChosenFile }
  | { k: 'candidate'; row: CandidateRow }

export default function QueueAdd({ onClose, onAdded, onGo }: { onClose: () => void; onAdded: (text: string) => void; onGo?: GoTo }) {
  const [stage, setStage] = useState<Stage>({ k: 'home' })
  const [view, setView] = useState<CandidatesView | null>(null)
  const [error, setError] = useState<string | null>(null)

  const refresh = () =>
    api
      .queueCandidates()
      .then((v) => {
        setView(v)
        setError(null)
      })
      .catch((e) => setError(message(e)))
  useEffect(() => {
    void refresh()
  }, [])
  const home = () => {
    setStage({ k: 'home' })
    void refresh()
  }

  const chosen = (file: ChosenFile) => {
    // A G-code file is already sliced: it only needs to know which printer. Anything else is prepared for one first.
    setStage(file.kind === 'gcode' ? { k: 'gcode', file } : { k: 'prepare', file })
  }

  if (stage.k === 'browse') {
    return <MacBrowser title="Choose a file" accepts={ACCEPTS} onChoose={chosen} onClose={home} closeLabel="‹ Add a file" />
  }
  if (stage.k === 'gcode') return <GcodeFlow file={stage.file} onDone={onAdded} onBack={() => setStage({ k: 'browse' })} onPrepareAgain={() => setStage({ k: 'browse' })} />
  if (stage.k === 'prepare') {
    return (
      <div className="card detail-card" data-testid="queue-prepare-chosen">
        <Prepare
          path={stage.file.path}
          title={stage.file.name}
          start={null}
          backLabel="‹ Add a file"
          onClose={home}
          onGo={(to) => (to === 'models' ? onGo?.('models') : undefined)}
        />
      </div>
    )
  }
  if (stage.k === 'candidate') return <CandidateAdd row={stage.row} onDone={onAdded} onBack={home} onPrepareAgain={() => setStage({ k: 'browse' })} />

  return (
    <div className="card detail-card" data-testid="queue-add-file">
      <div className="row-between">
        <h2 className="group-heading" style={{ margin: 0 }}>
          Add to the queue
        </h2>
        <button className="secondary" data-testid="queue-add-close" onClick={onClose}>
          Close
        </button>
      </div>
      <button className="card macbrowser-option" data-testid="queue-choose-file" onClick={() => setStage({ k: 'browse' })}>
        <span className="pp-body-medium">{view?.chooseTitle ?? 'Choose a file'}</span>
        {view && <span className="pp-caption muted">{view.chooseDetail}</span>}
      </button>
      {error && (
        <div className="notice bad pp-body selectable" role="alert" data-testid="queue-add-problem">
          {error}
        </div>
      )}
      {!view && !error && (
        <div className="empty muted pp-body">
          <span className="spinner" />
        </div>
      )}
      {view?.empty && (
        <div className="pp-caption muted" data-testid="queue-add-empty">
          {view.empty}
        </div>
      )}
      {view && view.rows.length > 0 && (
        <section>
          <div className="pp-caption-semi muted">{view.heading}</div>
          <div className="stack">
            {view.rows.map((r) => (
              <button key={r.adaptJob} className="file-row" data-testid={`queue-candidate-${r.adaptJob}`} onClick={() => setStage({ k: 'candidate', row: r })}>
                <Picture of={{ address: r.picture }} kind="gcode" hint={null} />
                <span style={{ minWidth: 0 }}>
                  <span className="pp-body-medium file-name">{r.name}</span>
                  <br />
                  <span className="pp-caption muted">{r.detail}</span>
                </span>
                <span className="pp-caption muted" aria-hidden="true">
                  ›
                </span>
              </button>
            ))}
          </div>
        </section>
      )}
    </div>
  )
}
