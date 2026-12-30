// The ASSISTANT on the Mac: the same four asks the phone has, through the same hub routes (see `assistant.rs`).
//
//   * "Ask why" on a print's detail      -> `askWhy`           (a card; the phone puts it under "What happened")
//   * "Describe it"                       -> `askDesign`        (the phone's Make tab)
//   * "AI search", two stages             -> `askSearch`, `askSearchSimilar` (the phone's Make tab)
//
// There is no chat here because there is none on the phone.
//
// Every ask is one model call on the HUB's Mac, and "Describe it" also STORES a design there. So each begins in ONE
// place, a click, and nothing in this file asks on load, on a timer, on a retry or on a change of text. The only call
// made without a click is `askCapabilities`, which makes no model call.
//
// This file renders and nothing else. Every sentence, figure and label is decided in Rust. The hub's own words are shown
// whole, and the chosen-by-AI label is drawn only for the `spread` answer, which is the only one the AI chose.

import { DesignPrinter, useDesignPrinter } from './designPrinter'
import { AddTo } from './AddTo'
import { useEffect, useRef, useState } from 'react'
import {
  api,
  message,
  type AskCapabilities,
  type AskDesign,
  type AskEntry,
  type AskMadeDesign,
  type AskSearch,
  type AskSearchItem,
  type AskSimilar,
  type AskWhy,
} from './api'

/** The box and its examples. An example only fills the box; it never sends anything. */
function AskBox({
  value,
  onChange,
  placeholder,
  examples,
  disabled,
  testid,
}: {
  value: string
  onChange: (v: string) => void
  placeholder: string
  examples: string[]
  disabled: boolean
  testid: string
}) {
  return (
    <div className="ask-box">
      <textarea
        value={value}
        rows={3}
        placeholder={placeholder}
        disabled={disabled}
        onChange={(e) => onChange(e.target.value)}
        data-testid={testid}
        aria-label={placeholder}
      />
      {examples.length > 0 && (
        <div className="ask-examples">
          {examples.map((e) => (
            <button key={e} type="button" className="secondary" disabled={disabled} onClick={() => onChange(e)}>
              {e}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

// ------------------------------------------------------------------------------------- Ask why

type WhyPhase = { s: 'idle' } | { s: 'working' } | { s: 'answered'; a: AskWhy } | { s: 'failed'; why: string }

/** "Why?": answered from what the hub recorded, with the facts shown under the answer so it can be checked. */
export function AskWhyCard({ entry }: { entry: AskEntry }) {
  return <WhyAsk title={entry.title} suggestions={entry.suggestions} ask={(q) => api.askWhy(entry.attemptId, q)} />
}

/** The question box, answer and "What this is based on", for any "why" the hub can answer. `ask` is the one command it calls;
 *  the hub's refusal or error is shown in its own words. Used for a print (above) and for a printer's macros. */
export function WhyAsk({ title, suggestions, ask: send }: { title: string; suggestions: string[]; ask: (question: string) => Promise<AskWhy> }) {
  const [question, setQuestion] = useState('')
  const [phase, setPhase] = useState<WhyPhase>({ s: 'idle' })
  const working = phase.s === 'working'

  const ask = () => {
    if (working || !question.trim()) return
    setPhase({ s: 'working' })
    send(question)
      .then((a) => setPhase({ s: 'answered', a }))
      .catch((e) => setPhase({ s: 'failed', why: message(e) }))
  }

  return (
    <section className="card detail-card ask-card" data-testid="ask-why-card">
      <h3 className="pp-headline" style={{ margin: '0 0 10px' }}>
        {title}
      </h3>
      <AskBox
        value={question}
        onChange={setQuestion}
        placeholder={suggestions[0] ?? 'Why?'}
        examples={suggestions}
        disabled={working}
        testid="ask-why-field"
      />
      <div className="ask-actions">
        <button className="secondary" disabled={working || !question.trim()} onClick={ask} data-testid="ask-why-submit">
          Ask
        </button>
      </div>
      {phase.s === 'working' && (
        <div className="muted pp-caption">
          <span className="spinner" /> Looking at what was recorded…
        </div>
      )}
      {phase.s === 'failed' && (
        <div className="notice bad pp-body selectable" role="alert" data-testid="ask-why-failed">
          {phase.why}
        </div>
      )}
      {phase.s === 'answered' && (
        <div className="ask-answer">
          <p className="pp-body selectable" data-testid="ask-why-answer" style={{ margin: 0 }}>
            {phase.a.answer}
          </p>
          {phase.a.facts.length > 0 && (
            <details>
              <summary className="pp-caption-semi">What this is based on</summary>
              <ul className="pp-caption muted selectable ask-facts">
                {phase.a.facts.map((f, i) => (
                  <li key={i}>{f}</li>
                ))}
              </ul>
            </details>
          )}
          <p className="pp-caption muted" style={{ margin: 0 }}>
            {phase.a.footer}
          </p>
        </div>
      )}
    </section>
  )
}

// ------------------------------------------------------------------------------------- Describe it

type DesignPhase =
  | { s: 'idle' }
  | { s: 'working' }
  | { s: 'refused'; message: string }
  | { s: 'failed'; why: string }
  | { s: 'made'; message: string; d: AskMadeDesign }
  | { s: 'discarded' }

function MadeCard({
  message: said,
  d,
  busy,
  problem,
  onUndo,
}: {
  message: string
  d: AskMadeDesign
  busy: boolean
  problem: string | null
  onUndo: () => void
}) {
  return (
    <div className="card ask-made" data-testid="ask-made">
      <div className="pp-micro muted">MADE BY THE AI</div>
      <h3 className="pp-headline selectable" style={{ margin: 0 }}>
        {d.name}
      </h3>
      {said && <p className="pp-body selectable" style={{ margin: 0 }}>{said}</p>}
      {d.intent && <p className="pp-body selectable" style={{ margin: 0 }}>You asked: “{d.intent}”</p>}
      {d.shapeName && <p className="pp-body-medium" style={{ margin: 0 }}>It chose: {d.shapeName}</p>}
      {d.changes.length > 0 && (
        <ul className="pp-body selectable ask-facts">
          {d.changes.map((c, i) => (
            <li key={i}>{c}</li>
          ))}
        </ul>
      )}
      {d.rationale && <p className="pp-caption muted selectable" style={{ margin: 0 }}>{d.rationale}</p>}
      {d.summary && <p className="pp-body selectable" style={{ margin: 0 }}>{d.summary}</p>}
      {d.size && <p className="pp-caption muted" style={{ margin: 0 }}>Size {d.size}</p>}
      {d.checks.length > 0 && (
        <ul className="pp-caption selectable ask-facts" data-testid="ask-made-checks">
          {d.checks.map((c, i) => (
            <li key={i} className={c.status === 'fail' ? 'ask-bad' : c.status === 'unknown' ? 'ask-warn' : ''}>
              {c.status === 'pass' ? 'Passed: ' : c.status === 'fail' ? 'Failed: ' : 'Could not tell: '}
              {c.sentence}
            </li>
          ))}
        </ul>
      )}
      <p className="pp-caption muted" style={{ margin: 0 }}>
        It is saved on your hub. Open it from PrinterPilot on your phone to see it and send it on; this app does not draw designs.
      </p>
      {d.undoLabel && (
        <div className="ask-actions">
          <button className="secondary" disabled={busy} onClick={onUndo} data-testid="ask-undo">
            {d.undoLabel}
          </button>
        </div>
      )}
      {problem && (
        <div className="notice bad pp-body selectable" role="alert">
          {problem}
        </div>
      )}
    </div>
  )
}

export function DescribeIt({ onSeveral }: { onSeveral?: (request: string) => void } = {}) {
  const [doorLabel, setDoorLabel] = useState<string | null>(null)
  const [request, setRequest] = useState('')
  const [phase, setPhase] = useState<DesignPhase>({ s: 'idle' })
  const [caps, setCaps] = useState<AskCapabilities | null>(null)
  const [undoing, setUndoing] = useState(false)
  const [undoProblem, setUndoProblem] = useState<string | null>(null)
  const working = phase.s === 'working'
  const fit = useDesignPrinter()

  // Read-only and makes no model call: whether an AI is set up, and what the refusal card can say it cannot do.
  useEffect(() => {
    let live = true
    api
      .askCapabilities()
      .then((c) => live && setCaps(c))
      .catch(() => {})
    // The second button's words are Rust's (`design_options.rs`); a failed read only leaves the button away.
    api
      .askOptionsWords()
      .then((w) => live && setDoorLabel(w.doorLabel))
      .catch(() => {})
    return () => {
      live = false
    }
  }, [])

  const submit = () => {
    if (working || !request.trim()) return
    setPhase({ s: 'working' })
    setUndoProblem(null)
    api
      .askDesign(request, fit.printerId)
      .then((a: AskDesign) =>
        setPhase(a.made && a.design ? { s: 'made', message: a.message, d: a.design } : { s: 'refused', message: a.message }),
      )
      .catch((e) => setPhase({ s: 'failed', why: message(e) }))
  }

  const undo = (id: string) => {
    if (undoing) return
    setUndoing(true)
    setUndoProblem(null)
    api
      .askDesignDiscard(id)
      .then(() => setPhase({ s: 'discarded' }))
      .catch((e) => setUndoProblem(message(e)))
      .finally(() => setUndoing(false))
  }

  return (
    <section className="ask-panel" data-testid="describe-it">
      <h2 className="pp-title" style={{ margin: 0 }}>
        Describe it
      </h2>
      <p className="pp-body muted" style={{ margin: 0 }}>
        Say what you want in a sentence. Your Mac designs what you describe, builds it and checks it will print. You will see what it made, and you can undo it.
      </p>
      <AskBox
        value={request}
        onChange={setRequest}
        placeholder="A 40 mm hook that holds a broom handle"
        examples={[
          'A desk tidy: a pen pot, a sticky-note tray and a paper slot in one piece',
          'A tray for pens, 120 mm long',
          'A round coaster, 90 mm',
          'A star keyring',
        ]}
        disabled={working}
        testid="describe-field"
      />
      <DesignPrinter printers={fit.printers} printerId={fit.printerId} onChange={fit.setPrinterId} disabled={working} testid="describe-printer" />
      {caps && !caps.aiReady && caps.aiNote && (
        <p className="pp-caption muted selectable" data-testid="describe-note" style={{ margin: 0 }}>
          {caps.aiNote}
        </p>
      )}
      <div className="ask-actions">
        <button className="primary" disabled={working || !request.trim()} onClick={submit} data-testid="describe-submit">
          Make it
        </button>
        {/* SEVERAL TO CHOOSE FROM, as on the phone: the second button, under "Make it". It opens the next screen and sends nothing. */}
        {onSeveral && doorLabel && (
          <button className="secondary" disabled={working} onClick={() => onSeveral(request)} data-testid="describe-several">
            {doorLabel}
          </button>
        )}
      </div>
      {phase.s === 'working' && (
        <div className="muted pp-body" data-testid="describe-working">
          <span className="spinner" /> Designing it, building it and checking it will print. This can take a minute.
        </div>
      )}
      {phase.s === 'refused' && (
        <div className="card ask-refused" data-testid="describe-refused">
          <h3 className="pp-headline" style={{ margin: 0 }}>
            I did not make anything
          </h3>
          <p className="pp-body selectable" style={{ margin: 0 }}>{phase.message}</p>
          {caps?.designCan && <p className="pp-caption muted selectable" style={{ margin: 0 }}>{caps.designCan}</p>}
          {caps && caps.designCannot.length > 0 && (
            <ul className="pp-caption muted selectable ask-facts">
              {caps.designCannot.map((c, i) => (
                <li key={i}>{c}</li>
              ))}
            </ul>
          )}
          <p className="pp-caption muted" style={{ margin: 0 }}>You can always start from a shape yourself.</p>
        </div>
      )}
      {phase.s === 'failed' && (
        <div className="notice bad pp-body selectable" role="alert" data-testid="describe-failed">
          {phase.why}
        </div>
      )}
      {phase.s === 'discarded' && (
        <div className="notice pp-body" data-testid="describe-discarded">
          Discarded. The design is gone from your hub.
        </div>
      )}
      {phase.s === 'made' && (
        <MadeCard message={phase.message} d={phase.d} busy={undoing} problem={undoProblem} onUndo={() => undo(phase.d.design)} />
      )}
    </section>
  )
}

// ------------------------------------------------------------------------------------- AI search

function Result({
  item,
  onMore,
  disabled,
  openProblem,
  onOpen,
}: {
  item: AskSearchItem
  onMore: (() => void) | null
  disabled: boolean
  openProblem: string | null
  onOpen: (url: string) => void
}) {
  return (
    <div className="card ask-result" data-testid="search-result">
      <div className="pp-body-medium selectable">{item.title}</div>
      <div className="pp-caption muted">
        {[item.designer, item.site, item.figures].filter(Boolean).join(' · ')}
      </div>
      {item.reason && <p className="pp-body selectable" style={{ margin: 0 }}>{item.reason}</p>}
      {item.direction && <p className="pp-caption muted selectable" style={{ margin: 0 }}>{item.direction}</p>}
      {item.summary && <p className="pp-caption muted selectable" style={{ margin: 0 }}>{item.summary}</p>}
      {item.timeNote && <p className="pp-caption muted selectable" style={{ margin: 0 }}>{item.timeNote}</p>}
      <div className="ask-actions">
        {item.url && (
          <button className="secondary" onClick={() => onOpen(item.url)}>
            Open
          </button>
        )}
        {onMore && (
          <button className="secondary" disabled={disabled} onClick={onMore} data-testid="search-more">
            More like this
          </button>
        )}
      </div>
      {/* A MakerWorld / Printables page, saved as a link: a queue row ("needs preparing") or an item on a list. The
          search result carries no thumbnail, so the hub fetches the site's own cover. Starts nothing. */}
      {item.url && <AddTo testId="search-addto" queue={{ url: item.url, title: item.title }} list={{ url: item.url, title: item.title }} />}
      {openProblem && <div className="pp-caption ask-bad">{openProblem}</div>}
    </div>
  )
}

type SearchPhase =
  | { s: 'idle' }
  | { s: 'working' }
  | { s: 'result'; v: AskSearch }
  | { s: 'close'; first: Extract<AskSearch, { kind: 'spread' }>; chosen: string; v: Extract<AskSimilar, { kind: 'close' }> }
  | { s: 'failed'; why: string }

export function AiSearch({ initial }: { initial?: string } = {}) {
  // Opened from Make's "Search with AI": what he had typed in the search box, ready to send (never sent by itself).
  const [draft, setDraft] = useState(initial ?? '')
  const [phase, setPhase] = useState<SearchPhase>({ s: 'idle' })
  const [closing, setClosing] = useState<string | null>(null)
  const [closeProblem, setCloseProblem] = useState<string | null>(null)
  const [openProblem, setOpenProblem] = useState<string | null>(null)
  // Which search is current. A search that was cancelled or replaced must not draw over the one that is.
  const token = useRef(0)

  const open = (url: string) => {
    setOpenProblem(null)
    api.askOpenLink(url).catch((e) => setOpenProblem(message(e)))
  }

  const reset = () => {
    token.current += 1
    setClosing(null)
    setCloseProblem(null)
    setPhase({ s: 'idle' })
  }

  const find = () => {
    const d = draft.trim()
    if (!d || phase.s === 'working') return
    const mine = ++token.current
    setPhase({ s: 'working' })
    api
      .askSearch(d)
      .then((v) => token.current === mine && setPhase({ s: 'result', v }))
      .catch((e) => token.current === mine && setPhase({ s: 'failed', why: message(e) }))
  }

  const more = (first: Extract<AskSearch, { kind: 'spread' }>, item: AskSearchItem) => {
    if (closing) return
    const mine = ++token.current
    setCloseProblem(null)
    setClosing(item.title)
    api
      .askSearchSimilar(first.description, item.id)
      .then((v) => {
        if (token.current !== mine) return
        if (v.kind === 'close') setPhase({ s: 'close', first, chosen: item.title, v })
        else setCloseProblem(v.reason)
      })
      .catch((e) => token.current === mine && setCloseProblem(message(e)))
      .finally(() => token.current === mine && setClosing(null))
  }

  return (
    <section className="ask-panel" data-testid="ai-search">
      <h2 className="pp-title" style={{ margin: 0 }}>
        AI search
      </h2>
      <p className="pp-body muted" style={{ margin: 0 }}>
        Describe what you want and let AI curate a shortlist for you to review.
      </p>
      {(phase.s === 'idle' || phase.s === 'failed') && (
        <>
          <textarea
            value={draft}
            rows={3}
            placeholder="For example: a bendy dragon for my desk"
            aria-label="For example: a bendy dragon for my desk"
            onChange={(e) => setDraft(e.target.value)}
            data-testid="search-field"
          />
          <div className="ask-actions">
            <button className="primary" disabled={!draft.trim()} onClick={find} data-testid="search-go">
              Find
            </button>
          </div>
        </>
      )}
      {phase.s === 'failed' && (
        <div className="notice bad pp-body selectable" role="alert" data-testid="search-failed">
          {phase.why}
        </div>
      )}
      {phase.s === 'working' && (
        <div data-testid="search-working">
          <div className="muted pp-body">
            <span className="spinner" /> Choosing a varied set from the search index…
          </div>
          <div className="ask-actions">
            <button className="secondary" onClick={reset}>
              Cancel
            </button>
          </div>
        </div>
      )}
      {phase.s === 'result' && phase.v.kind === 'spread' && (
        <div className="ask-results" data-testid="search-spread">
          <div className="pp-body-medium" data-testid="search-picked-label">
            AI picked these
          </div>
          {phase.v.overview && <p className="pp-body selectable" style={{ margin: 0 }}>{phase.v.overview}</p>}
          {phase.v.question && (
            <>
              <p className="pp-body-medium selectable" style={{ margin: 0, color: 'var(--mark)' }} data-testid="search-question">
                {phase.v.question}
              </p>
              <div className="ask-actions">
                <button
                  className="secondary"
                  onClick={() => {
                    if (phase.v.kind === 'spread') setDraft(phase.v.description)
                    reset()
                  }}
                >
                  Describe it again
                </button>
              </div>
            </>
          )}
          <p className="pp-caption muted" style={{ margin: 0 }}>
            They differ on purpose, so you can see which direction you like. Open one, or ask for more like it.
          </p>
          {phase.v.indexNote && <p className="pp-caption muted" style={{ margin: 0 }}>{phase.v.indexNote}</p>}
          {closing && (
            <div className="muted pp-caption" data-testid="search-closing">
              <span className="spinner" /> Finding ones close to “{closing}”…
            </div>
          )}
          {closeProblem && (
            <div className="pp-caption muted selectable" data-testid="search-close-problem">
              {closeProblem}
            </div>
          )}
          {(() => {
            const first = phase.v
            return first.items.map((it) => (
              <Result key={it.id} item={it} onMore={() => more(first, it)} disabled={!!closing} openProblem={openProblem} onOpen={open} />
            ))
          })()}
          <div className="ask-actions">
            <button className="secondary" onClick={reset}>
              Search again
            </button>
          </div>
        </div>
      )}
      {phase.s === 'close' && (
        <div className="ask-results" data-testid="search-close">
          <div className="pp-body-medium">Close to “{phase.chosen}”</div>
          {phase.v.overview && <p className="pp-body selectable" style={{ margin: 0 }}>{phase.v.overview}</p>}
          {phase.v.items.map((it) => (
            <Result key={it.id} item={it} onMore={null} disabled={false} openProblem={openProblem} onOpen={open} />
          ))}
          <div className="ask-actions">
            <button className="secondary" onClick={() => setPhase({ s: 'result', v: phase.first })}>
              Back to the first list
            </button>
            <button className="secondary" onClick={reset}>
              Search again
            </button>
          </div>
        </div>
      )}
      {phase.s === 'result' && phase.v.kind === 'keyword' && (
        <div className="ask-results" data-testid="search-keyword">
          <p className="pp-caption muted selectable" data-testid="search-keyword-notice" style={{ margin: 0 }}>
            {phase.v.notice}
          </p>
          {phase.v.items.map((it) => (
            <Result key={it.id} item={it} onMore={null} disabled={false} openProblem={openProblem} onOpen={open} />
          ))}
          <div className="ask-actions">
            <button className="secondary" onClick={reset}>
              Search again
            </button>
          </div>
        </div>
      )}
      {phase.s === 'result' && phase.v.kind === 'nothing' && (
        <div className="ask-results" data-testid="search-nothing">
          <p className="pp-body selectable" style={{ margin: 0 }}>
            AI search could not choose a shortlist. {phase.v.reason}
          </p>
          <p className="pp-caption muted" style={{ margin: 0 }}>{phase.v.note}</p>
          <div className="ask-actions">
            <button className="secondary" onClick={reset}>
              Search again
            </button>
          </div>
        </div>
      )}
    </section>
  )
}

// ------------------------------------------------------------------------------------- the screen

/** The phone's Make tab, as far as the assistant goes: "Describe it" and "AI search". */
export default function Make() {
  return (
    <>
      <div className="page-head">
        <h1 className="pp-large-title" style={{ margin: 0 }}>
          Make
        </h1>
      </div>
      <div className="ask-screen">
        <DescribeIt />
        <AiSearch />
      </div>
    </>
  )
}
