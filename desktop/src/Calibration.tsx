// ORCASLICER'S CALIBRATION PRINTS: the Calibrate card on the slice screen, and the screen it opens.
//
// It mirrors the phone's `CalibrationEntryCard` / `CalibrationScreen` / `CalibrationTestView`. Pick a test, set its range,
// and the hub slices Orca's own calibration model with the value changing up the print. The result shows what the hub says
// the print will contain (the bands, the flow squares, its own check of the file), and opens in the layer preview.
//
// NOTHING HERE PRINTS. "Slice this test" makes a G-code file on the hub's Mac. Getting it onto the printer is the
// customer's own click on "Add to the queue", the queue every slice goes to; the queue's Start is a further click of his own.
// There is no Start, Pause or Cancel on this screen.
//
// The slice begins in ONE place, the click on the Slice button, and a second click while it is starting sends nothing. Nothing
// here slices on load, on a timer, on a retry or on a change of choice.
//
// This file renders and nothing else. Which tests are offered, their ranges, what is wrong with a typed value, why Slice is
// off, the request and every sentence are decided in Rust (`calibration.rs`). A refusal is the hub's own sentence.

import { useEffect, useRef, useState } from 'react'
import {
  api,
  message,
  type CalibrationCheck,
  type CalibrationJob,
  type CalibrationParam,
  type CalibrationScreen,
  type CalibrationTest,
  type CalibrationWords,
} from './api'
import { ViewerSheet, type GoTo } from './Viewer'

/** How often a running slice is asked about. */
const POLL_MS = 1000

/** The Calibrate card on the slice screen: one click opens the screen. Sends nothing. */
export function CalibrationEntry({ onOpen }: { onOpen: () => void }) {
  const [words, setWords] = useState<CalibrationWords | null>(null)
  useEffect(() => {
    api
      .calibrationWords()
      .then(setWords)
      .catch(() => setWords(null))
  }, [])
  if (!words) return null
  return (
    <button type="button" className="card slice-calibrate-entry" onClick={onOpen} data-testid="calibration-entry">
      <span>
        <span className="pp-body-medium">{words.entryTitle}</span>
        <br />
        <span className="pp-caption muted">{words.entryText}</span>
      </span>
      <span aria-hidden="true">›</span>
    </button>
  )
}

type QueueState = { kind: 'idle' } | { kind: 'adding' } | { kind: 'added'; text: string } | { kind: 'failed'; why: string }

function Field({ p, value, onChange }: { p: CalibrationParam; value: string; onChange: (v: string) => void }) {
  return (
    <div className="calibration-field" data-testid={`calibration-field-${p.key}`}>
      {p.kind === 'bool' && (
        <label className="slice-plate-toggle">
          <input
            type="checkbox"
            checked={value === '1' || value.toLowerCase() === 'true'}
            onChange={(e) => onChange(e.target.checked ? '1' : '0')}
            data-testid={`calibration-param-${p.key}`}
          />
          <span className="pp-body-medium">{p.label}</span>
        </label>
      )}
      {p.kind === 'choice' && (
        <label className="row-between">
          <span className="pp-body-medium">{p.label}</span>
          <select value={value} aria-label={p.label} onChange={(e) => onChange(e.target.value)} data-testid={`calibration-param-${p.key}`}>
            {p.choices.map((c) => (
              <option key={c.value} value={c.value}>
                {c.label}
              </option>
            ))}
          </select>
        </label>
      )}
      {(p.kind === 'integer' || p.kind === 'number') && (
        <label className="row-between">
          <span className="pp-body-medium">{p.label}</span>
          <span className="calibration-input">
            <input
              type="text"
              inputMode={p.kind === 'integer' ? 'numeric' : 'decimal'}
              value={value}
              placeholder={p.defaultValue}
              aria-label={p.label}
              onChange={(e) => onChange(e.target.value)}
              data-testid={`calibration-param-${p.key}`}
            />
            {p.unit && <span className="pp-caption muted">{p.unit}</span>}
          </span>
        </label>
      )}
      {p.help && <div className="pp-caption muted selectable">{p.help}</div>}
    </div>
  )
}

function Result({
  job,
  words,
  queue,
  onQueue,
  onLayers,
}: {
  job: CalibrationJob
  words: CalibrationWords
  queue: QueueState
  onQueue: () => void
  onLayers: () => void
}) {
  if (job.kind === 'running') {
    return (
      <div className="card detail-card slice-running" data-testid="calibration-slicing">
        <div className="row-between">
          <span className="pp-body">
            <span className="spinner" /> {job.text}
          </span>
          <span className="pp-caption-semi muted">{job.elapsed}</span>
        </div>
        {job.progress !== null && (
          <div className="bar" aria-label={`${Math.round(job.progress * 100)}% sliced`}>
            <span style={{ width: `${job.progress * 100}%` }} />
          </div>
        )}
      </div>
    )
  }
  if (job.kind === 'failed') {
    return (
      <div className="card detail-card" data-testid="calibration-failed">
        <div className="pp-headline queue-problem">{job.title}</div>
        <div className="pp-body selectable" style={{ marginTop: 8 }}>
          {job.message}
        </div>
        {job.said && (
          <div style={{ marginTop: 10 }}>
            <div className="pp-caption muted">Orca said</div>
            <pre className="slice-raw selectable">{job.said}</pre>
          </div>
        )}
        {job.raw && (
          <details style={{ marginTop: 10 }}>
            <summary className="pp-caption-semi">Everything Orca printed</summary>
            {job.raw.exitCode && <pre className="slice-raw selectable">{job.raw.exitCode}</pre>}
            {job.raw.blocks.map((b) => (
              <div key={b.title} style={{ marginTop: 8 }}>
                <div className="pp-caption muted">{b.title}</div>
                <pre className="slice-raw selectable">{b.text}</pre>
                {b.clipped && <div className="pp-caption muted">{b.clipped}</div>}
              </div>
            ))}
          </details>
        )}
      </div>
    )
  }
  if (job.kind === 'lost') {
    return (
      <div className="card detail-card" data-testid="calibration-lost">
        <div className="pp-headline">{job.title}</div>
        <div className="pp-body muted selectable" style={{ marginTop: 6 }}>
          {job.text}
        </div>
      </div>
    )
  }
  return (
    <>
      <div className="card detail-card calibration-ready" data-testid="calibration-result">
        <div className="pp-headline">{job.title}</div>
        {job.summary && <div className="pp-caption muted">{job.summary}</div>}
        {job.run && job.run.bands.length > 0 && (
          <div data-testid="calibration-bands">
            <div className="pp-caption-semi muted">What each height is printed with</div>
            {job.run.bands.map((b, i) => (
              <div key={i} className="pp-body selectable">
                {b}
              </div>
            ))}
          </div>
        )}
        {job.run && job.run.squares.length > 0 && (
          <div data-testid="calibration-squares">
            <div className="pp-caption-semi muted">Each square's flow</div>
            {job.run.squares.map((s, i) => (
              <div key={i} className="pp-body selectable">
                {s}
              </div>
            ))}
          </div>
        )}
        {job.run?.verified && (
          <div className={`pp-caption selectable ${job.run.verified.ok === false ? 'queue-problem' : 'muted'}`} data-testid="calibration-verified">
            {job.run.verified.message}
          </div>
        )}
        {job.run?.notes.map((n, i) => (
          <div key={i} className="pp-caption muted selectable">
            {n}
          </div>
        ))}
        {job.warnings.map((w, i) => (
          <div key={i} className="pp-caption tone-warning selectable">
            {w}
          </div>
        ))}
        {job.canQueue && (
          <button className="secondary" onClick={onLayers} data-testid="calibration-layers">
            {words.seeLayers}
          </button>
        )}
      </div>
      {job.canQueue ? (
        queue.kind === 'added' ? (
          <div className="pp-caption-semi selectable" data-testid="calibration-queued">
            {queue.text}
          </div>
        ) : (
          <>
            <button className="secondary" disabled={queue.kind === 'adding'} onClick={onQueue} data-testid="calibration-queue">
              {queue.kind === 'adding' ? 'Adding…' : job.queueLabel}
            </button>
            {queue.kind === 'failed' && (
              <div className="pp-caption queue-problem selectable" role="alert" data-testid="calibration-queue-problem">
                {queue.why}
              </div>
            )}
            <div className="pp-caption muted">{words.queueNote}</div>
          </>
        )
      ) : (
        <div className="pp-caption queue-problem selectable" data-testid="calibration-no-gcode">
          {job.noGcode}
        </div>
      )}
    </>
  )
}

export default function Calibration({
  printerId,
  printerName,
  onClose,
  onGo,
}: {
  printerId: string
  printerName: string
  onClose: () => void
  onGo?: GoTo
}) {
  const [words, setWords] = useState<CalibrationWords | null>(null)
  const [screen, setScreen] = useState<CalibrationScreen | null>(null)
  const [loading, setLoading] = useState(true)
  const [testId, setTestId] = useState<string | null>(null)
  /** What he typed for each test's parameters, by test id then key. A key not here is the hub's default. */
  const [values, setValues] = useState<Record<string, Record<string, string>>>({})
  const [job, setJob] = useState<{ id: string; testId: string; testName: string; view: CalibrationJob } | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [pollNote, setPollNote] = useState<string | null>(null)
  const [queue, setQueue] = useState<QueueState>({ kind: 'idle' })
  const [layers, setLayers] = useState(false)
  const [check, setCheck] = useState<CalibrationCheck | null>(null)
  // A second click while the first is still on its way sends nothing; a ref, because state lags a fast double click.
  const starting = useRef(false)
  const [startingShown, setStartingShown] = useState(false)
  const asking = useRef(0)
  const checking = useRef(0)

  useEffect(() => {
    api
      .calibrationWords()
      .then(setWords)
      .catch(() => setWords(null))
  }, [])

  const apply = (call: Promise<CalibrationScreen>) => {
    const n = ++asking.current
    setLoading(true)
    call
      .then((s) => n === asking.current && setScreen(s))
      .catch((e) => n === asking.current && setScreen({ title: `Calibrate ${printerName}`, filaments: [], filament: null, list: null, failure: message(e) }))
      .finally(() => n === asking.current && setLoading(false))
  }
  useEffect(() => {
    apply(api.calibrationOpen(printerId, printerName))
  }, [printerId, printerName]) // eslint-disable-line react-hooks/exhaustive-deps

  const test: CalibrationTest | null = screen?.list?.tests.find((t) => t.id === testId) ?? null
  const slicing = job?.view.kind === 'running' || startingShown
  const typed = testId ? values[testId] : undefined
  const valueOf = (p: CalibrationParam) => typed?.[p.key] ?? p.defaultValue

  // Rust checks what he typed and says why Slice is off; this only asks.
  useEffect(() => {
    if (!test) {
      setCheck(null)
      return
    }
    const n = ++checking.current
    api
      .calibrationCheck(test, typed ?? {}, screen?.filament ?? null, printerName, slicing)
      .then((c) => n === checking.current && setCheck(c))
      .catch(() => n === checking.current && setCheck(null))
  }, [test, typed, screen?.filament, printerName, slicing])

  const running = job?.view.kind === 'running'
  useEffect(() => {
    if (!job || !running) return
    let live = true
    const t = setInterval(() => {
      api
        .calibrationJob(job.id, printerName)
        .then((v) => {
          if (!live) return
          setPollNote(null)
          setJob((j) => (j && j.id === job.id ? { ...j, view: v } : j))
        })
        // One bad poll keeps the last good view on screen; Rust ends the wait after six in a row.
        .catch((e) => live && setPollNote(message(e)))
    }, POLL_MS)
    return () => {
      live = false
      clearInterval(t)
    }
  }, [job?.id, running, printerName]) // eslint-disable-line react-hooks/exhaustive-deps

  const choose = (name: string) => {
    if (!screen) return
    setValues({})
    apply(api.calibrationTests(printerId, printerName, screen.filaments, name))
  }

  const slice = (t: CalibrationTest) => {
    if (starting.current || !screen) return
    starting.current = true
    setStartingShown(true)
    setProblem(null)
    setQueue({ kind: 'idle' })
    setJob(null)
    api
      .calibrationStart(printerId, printerName, t, screen.filament, values[t.id] ?? {})
      .then((s) => {
        setJob({ id: s.jobId, testId: t.id, testName: t.name, view: s.view })
        setPollNote(null)
      })
      .catch((e) => setProblem(message(e)))
      .finally(() => {
        starting.current = false
        setStartingShown(false)
      })
  }

  const addToQueue = () => {
    if (!job || queue.kind === 'adding') return
    setQueue({ kind: 'adding' })
    api
      .calibrationAddToQueue(job.id, printerId, printerName, job.testName)
      .then((q) => setQueue({ kind: 'added', text: q.text }))
      .catch((e) => setQueue({ kind: 'failed', why: message(e) }))
  }

  if (!words) return null
  const filamentRow = screen && screen.filaments.length > 0 && (
    <label className="card slice-preset">
      <span className="pp-caption muted">{words.filamentLabel}</span>
      <select
        value={screen.filament ?? ''}
        aria-label={words.filamentLabel}
        data-testid="calibration-filament"
        disabled={loading || slicing}
        onChange={(e) => choose(e.target.value)}
      >
        {screen.filament === null && <option value="">{words.filamentChoose}</option>}
        {screen.filaments.map((f) => (
          <option key={f.name} value={f.name}>
            {f.name}
          </option>
        ))}
      </select>
    </label>
  )

  return (
    <div className="slice-setup calibration" data-testid="calibration">
      <div className="row-between">
        <h3 className="group-heading">{screen?.title ?? `Calibrate ${printerName}`}</h3>
        <button className="secondary" onClick={onClose} data-testid="calibration-close">
          {words.close}
        </button>
      </div>

      {test ? (
        <div className="slice-setup" data-testid="calibration-test">
          <button className="secondary" onClick={() => setTestId(null)} data-testid="calibration-back">
            ‹ {words.back}
          </button>
          <h3 className="group-heading">{test.name}</h3>
          <div className="card detail-card">
            <div className="pp-caption-semi muted">{words.whatItTellsYou}</div>
            <div className="pp-body selectable">{test.whatItTellsYou}</div>
            <div className="pp-caption-semi muted" style={{ marginTop: 8 }}>
              {words.howToRead}
            </div>
            <div className="pp-body selectable" data-testid="calibration-how-to-read">
              {test.howToRead}
            </div>
          </div>
          {filamentRow}
          {test.params.length > 0 && (
            <>
              <h3 className="group-heading">{words.settingsTitle}</h3>
              <div className="card slice-plate-card">
                {test.params.map((p) => (
                  <Field
                    key={p.key}
                    p={p}
                    value={valueOf(p)}
                    onChange={(v) => setValues((all) => ({ ...all, [test.id]: { ...all[test.id], [p.key]: v } }))}
                  />
                ))}
              </div>
            </>
          )}
          {check?.problems.map((p) => (
            <div key={p} className="pp-caption queue-problem selectable" data-testid="calibration-param-problem">
              {p}
            </div>
          ))}
          <button className="primary" disabled={!check || check.cannotSlice !== null} onClick={() => slice(test)} data-testid="calibration-slice">
            {slicing && (startingShown || job?.testId === test.id) ? words.slicingButton : words.sliceButton}
          </button>
          {check?.cannotSlice && !slicing && (
            <div className="pp-caption muted selectable" data-testid="calibration-cannot-slice">
              {check.cannotSlice}
            </div>
          )}
          {problem && (
            <div className="notice bad pp-body selectable" role="alert" data-testid="calibration-problem">
              {problem}
            </div>
          )}
          {pollNote && running && (
            <div className="pp-caption muted selectable" data-testid="calibration-poll-note">
              {pollNote}
            </div>
          )}
          {job && job.testId === test.id && (
            <Result job={job.view} words={words} queue={queue} onQueue={addToQueue} onLayers={() => setLayers(true)} />
          )}
          {layers && job && (
            <ViewerSheet source={{ kind: 'sliceJob', job: job.id, name: job.testName }} printerId={printerId} onClose={() => setLayers(false)} onGo={onGo} />
          )}
        </div>
      ) : (
        <div className="slice-setup">
          {filamentRow}
          {loading && (
            <div className="muted pp-body" data-testid="calibration-asking">
              <span className="spinner" /> {words.asking}
            </div>
          )}
          {!loading && screen?.failure && (
            <div className="card detail-card" data-testid="calibration-retry-card">
              <div className="pp-headline">{words.cantTitle}</div>
              <div className="pp-body muted selectable" style={{ marginTop: 6 }}>
                {screen.failure}
              </div>
              <button
                className="secondary"
                style={{ marginTop: 10 }}
                onClick={() => apply(api.calibrationOpen(printerId, printerName))}
                data-testid="calibration-retry"
              >
                {words.retry}
              </button>
            </div>
          )}
          {!loading &&
            screen?.list?.tests.map((t) => (
              <button
                key={t.id}
                className="card slice-calibrate-entry"
                style={{ opacity: t.available ? 1 : 0.6 }}
                onClick={() => setTestId(t.id)}
                data-testid={`calibration-test-${t.id}`}
              >
                <span>
                  <span className={t.available ? 'pp-body-medium' : 'pp-body-medium muted'}>{t.name}</span>
                  <br />
                  <span className="pp-caption muted">{t.rowText}</span>
                </span>
                <span aria-hidden="true">›</span>
              </button>
            ))}
          {!loading && screen?.list && screen.list.notOffered.length > 0 && (
            <>
              <h3 className="group-heading">{words.notOfferedTitle}</h3>
              {screen.list.notOffered.map((n) => (
                <div key={n.id} className="card" data-testid={`calibration-not-offered-${n.id}`}>
                  <div className="pp-body-medium muted">{n.name}</div>
                  <div className="pp-caption muted selectable">{n.whyNot}</div>
                </div>
              ))}
            </>
          )}
          <div className="pp-caption muted">{words.footer}</div>
        </div>
      )}
    </div>
  )
}
