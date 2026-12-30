// "USE YOUR MESHY ACCOUNT", the phone's `MeshyViews.swift` Make sheet on the desktop (every decision is in `meshy.rs`).
//
// THE DESKTOP NEVER ASKS FOR A KEY. There is no key box, no Account pane, no connect and no disconnect here. This screen is reached
// only through the Make door, which Rust shows only when the hub already holds a key; if the key goes away later, the hub's sentence is
// shown and nothing offers to add one.
//
// This file renders and holds the text being typed. Which words, which request bodies, what a job is doing and when to stop
// asking are Rust's: `api.meshyPoll` says whether and when to ask again, and the loop below only follows it.
import { useEffect, useRef, useState } from 'react'
import { api, message, type MeshyDone, type MeshyForm, type MeshyJob } from './api'
import { Picture } from './Picture'
import { ViewButton, ViewerSheet } from './Viewer'

/** "45 seconds" / "3 min 10 s", the phone's `MeshySheet.clock`. */
export function clock(s: number): string {
  return s < 60 ? `${s} seconds` : `${Math.floor(s / 60)} min ${s % 60} s`
}

type Phase =
  | { s: 'form' }
  | { s: 'starting' }
  | { s: 'running'; job: MeshyJob; trouble: string | null }
  | { s: 'done'; job: MeshyJob }
  | { s: 'failed'; job: MeshyJob }
  | { s: 'lost'; job: MeshyJob | null; title: string; message: string }

export default function Meshy({ onBack, onOpenLibrary }: { onBack: () => void; onOpenLibrary?: (id?: string) => void }) {
  const [form, setForm] = useState<MeshyForm | null>(null)
  useEffect(() => {
    api.meshyForm().then(setForm).catch(() => setForm(null))
  }, [])
  return (
    <div className="stack ask-screen" data-testid="meshy-screen">
      <div className="row-between">
        <button className="secondary" onClick={onBack} data-testid="meshy-back">
          ‹ Make
        </button>
      </div>
      {form ? <MakePane form={form} onOpenLibrary={onOpenLibrary} /> : <div className="pp-body muted">Loading…</div>}
    </div>
  )
}

// ------------------------------------------------------------------------------------- the Make pane

function MakePane({ form, onOpenLibrary }: { form: MeshyForm; onOpenLibrary?: (id?: string) => void }) {
  const [phase, setPhase] = useState<Phase>({ s: 'form' })
  const [prompt, setPrompt] = useState('')
  const [printerId, setPrinterId] = useState<string | null>(form.defaultPrinter)
  const chars = Array.from(prompt).length
  const blank = prompt.trim().length === 0
  const canSubmit = (phase.s === 'form' || phase.s === 'failed') && !blank && chars <= form.maxChars

  // A job already running on the hub is found on opening, not a blank form.
  useEffect(() => {
    let live = true
    api
      .meshyResume()
      .then((job) => {
        if (live && job) {
          setPrompt(job.prompt)
          setPhase((p) => (p.s === 'form' ? { s: 'running', job, trouble: null } : p))
        }
      })
      .catch(() => {})
    return () => {
      live = false
    }
  }, [])

  const submit = async () => {
    if (!canSubmit) return
    setPhase({ s: 'starting' })
    try {
      const job = await api.meshyStart(prompt, printerId)
      setPhase(next(job))
    } catch (e) {
      setPhase({ s: 'lost', job: null, title: 'It was not made', message: message(e) })
    }
  }

  // Asking about a running job. Rust says whether, and after how long, to ask again; this only follows it.
  const runningId = phase.s === 'running' ? phase.job.id : null
  const runningPrompt = phase.s === 'running' ? phase.job.prompt : ''
  const latest = useRef<MeshyJob | null>(null)
  if (phase.s === 'running') latest.current = phase.job
  useEffect(() => {
    if (!runningId) return
    let live = true
    let timer: ReturnType<typeof setTimeout> | undefined
    let misses = 0
    let asks = 0
    const ask = async () => {
      let p
      try {
        p = await api.meshyPoll(runningId, runningPrompt, misses, asks)
      } catch (e) {
        if (live) setPhase({ s: 'lost', job: latest.current, title: 'Lost touch with your Mac', message: message(e) })
        return
      }
      if (!live) return
      misses = p.misses
      asks = p.asks
      if (p.lost) {
        setPhase({ s: 'lost', job: p.job ?? latest.current, title: p.lost.title, message: p.lost.message })
        return
      }
      if (p.job) setPhase({ ...next(p.job), ...(p.job.phase === 'running' ? { trouble: p.trouble } : {}) } as Phase)
      else setPhase((cur) => (cur.s === 'running' ? { ...cur, trouble: p.trouble } : cur))
      if (p.againInMs != null) timer = setTimeout(ask, p.againInMs)
    }
    void ask()
    return () => {
      live = false
      if (timer) clearTimeout(timer)
    }
  }, [runningId, runningPrompt])

  if (phase.s === 'running') return <Running job={phase.job} trouble={phase.trouble} />
  if (phase.s === 'done' && phase.job.done) return <Done done={phase.job.done} onOpenLibrary={onOpenLibrary} />
  if (phase.s === 'lost') {
    return (
      <div className="card detail-card stack" data-testid="meshy-lost">
        <div className="pp-headline">{phase.title}</div>
        <div className="pp-body selectable">{phase.message}</div>
      </div>
    )
  }
  return (
    <div className="stack" data-testid="meshy-form">
      <h2 className="pp-title" style={{ margin: 0 }}>
        {form.title}
      </h2>
      <div className="pp-body muted">{form.intro}</div>
      <div className="ask-box">
        <textarea
          value={prompt}
          rows={3}
          placeholder={form.placeholder}
          aria-label={form.placeholder}
          disabled={phase.s === 'starting'}
          onChange={(e) => setPrompt(e.target.value)}
          data-testid="meshy-prompt"
        />
        <div className="ask-examples">
          {form.examples.map((x) => (
            <button key={x} type="button" className="secondary" disabled={phase.s === 'starting'} onClick={() => setPrompt(x)}>
              {x}
            </button>
          ))}
        </div>
      </div>
      <div className={`pp-caption ${chars > form.maxChars ? 'ask-bad' : 'muted'}`} data-testid="meshy-count">
        {chars} of {form.maxChars} characters
      </div>
      {form.showPrinterPicker && (
        <label className="row-between">
          <span className="pp-body">{form.checkAgainstLabel}</span>
          <select value={printerId ?? ''} onChange={(e) => setPrinterId(e.target.value)} data-testid="meshy-printer">
            {form.printers.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        </label>
      )}
      {phase.s === 'starting' && (
        <div className="pp-body muted" data-testid="meshy-starting">
          {form.startingText}
        </div>
      )}
      {phase.s === 'failed' && phase.job.failed && (
        <div className="card detail-card stack" data-testid="meshy-failed">
          <div className="pp-headline">{phase.job.failed.title}</div>
          <div className="pp-body ask-bad selectable" data-testid="meshy-fail-reason">
            {phase.job.failed.reason}
          </div>
          {phase.job.failed.fix && <div className="pp-body selectable">{phase.job.failed.fix}</div>}
          {phase.job.failed.meshySaid && (
            <div className="pp-caption muted selectable" data-testid="meshy-said">
              {phase.job.failed.meshySaid}
            </div>
          )}
          <div>
            <button className="secondary" onClick={() => setPhase({ s: 'form' })} data-testid="meshy-again">
              {phase.job.failed.againLabel}
            </button>
          </div>
        </div>
      )}
      <div>
        <button className="primary" disabled={!canSubmit} onClick={() => void submit()} data-testid="meshy-submit">
          {form.submitLabel}
        </button>
      </div>
    </div>
  )
}

function next(job: MeshyJob): Phase {
  if (job.phase === 'running') return { s: 'running', job, trouble: null }
  return job.phase === 'done' ? { s: 'done', job } : { s: 'failed', job }
}

function Running({ job, trouble }: { job: MeshyJob; trouble: string | null }) {
  // MOVING, EVEN WHEN MESHY SAYS NOTHING NEW: the clock ticks between answers, so a still screen is not read as a frozen one.
  const received = useRef(Date.now())
  const [now, setNow] = useState(Date.now())
  useEffect(() => {
    received.current = Date.now()
    setNow(Date.now())
  }, [job])
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(t)
  }, [])
  const secs = job.elapsedS + Math.max(0, Math.floor((now - received.current) / 1000))
  return (
    <div className="stack" data-testid="meshy-running">
      <h2 className="pp-title selectable" style={{ margin: 0 }}>
        {job.title}
      </h2>
      <div className="card detail-card stack">
        <div className="pp-body selectable" data-testid="meshy-message">
          {job.message}
        </div>
        {job.progress != null && <progress value={job.progress} max={100} data-testid="meshy-progress" aria-label={`${job.progress}%`} />}
        <div className="pp-caption muted" data-testid="meshy-elapsed">
          Running for {clock(secs)}
        </div>
        {trouble && (
          <div className="pp-caption tone-warning" style={{ color: 'var(--tone)' }} data-testid="meshy-trouble">
            {trouble}
          </div>
        )}
      </div>
      <div className="pp-caption muted">{job.keepGoingNote}</div>
    </div>
  )
}

function Done({ done, onOpenLibrary }: { done: MeshyDone; onOpenLibrary?: (id?: string) => void }) {
  const [viewing, setViewing] = useState(false)
  const v = done.verdict
  return (
    <div className="stack" data-testid="meshy-done">
      <h2 className="pp-title" style={{ margin: 0 }}>
        {done.title}
      </h2>
      {done.picturePath && (
        <div className="row-between" style={{ alignItems: 'flex-start', justifyContent: 'flex-start', gap: 14 }}>
          <Picture of={{ path: done.picturePath }} kind={done.picturePath.split('.').pop()?.toUpperCase() ?? null} large onOpen={() => setViewing(true)} />
          <div className="stack">
            <div className="pp-headline selectable">{done.modelName}</div>
            <ViewButton gcode={false} onClick={() => setViewing(true)} testId="meshy-view" />
          </div>
        </div>
      )}
      {viewing && done.picturePath && <ViewerSheet source={{ kind: 'path', path: done.picturePath, name: done.modelName }} onClose={() => setViewing(false)} />}
      <div className="pp-body muted selectable">{done.body}</div>
      {onOpenLibrary && done.libraryId && (
        <div>
          <button className="secondary" onClick={() => onOpenLibrary(done.libraryId ?? undefined)} data-testid="meshy-open-library">
            {done.openLabel}
          </button>
        </div>
      )}
      {v && (
        <div className="stack">
          <div className="card detail-card stack">
            <div className={`pp-headline tone-${v.tone}`} style={{ color: 'var(--tone)' }} data-testid="meshy-verdict">
              {v.headline}
            </div>
            <div className="pp-body selectable" data-testid="meshy-summary">
              {v.summary}
            </div>
            {v.measured && <div className="pp-caption muted">{v.measured}</div>}
            {v.bedNote && <div className="pp-caption muted">{v.bedNote}</div>}
          </div>
          {v.checks.map((c) => (
            <div key={c.check} className="row-between meshy-check" style={{ alignItems: 'flex-start', justifyContent: 'flex-start', gap: 10 }} data-testid={`meshy-check-${c.check}`}>
              <span className={`pp-caption-semi tone-${c.tone}`} style={{ color: 'var(--tone)', width: 96, flex: 'none' }}>
                {c.label}
              </span>
              <span className="pp-caption selectable">{c.sentence}</span>
            </div>
          ))}
        </div>
      )}
      {done.credits && (
        <div className="pp-caption muted" data-testid="meshy-credits">
          {done.credits}
        </div>
      )}
    </div>
  )
}
