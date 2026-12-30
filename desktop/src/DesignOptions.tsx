// SEVERAL AI-WRITTEN DESIGNS TO CHOOSE FROM: the Mac twin of the phone's `CadDesignOptionsView` (Make > Describe it > "Show me a few
// to choose from"). Describe a part; your Mac's AI writes three to five different designs, builds each one and checks it will print;
// each comes back with its picture and its measured size. Pick one to start from, or throw them all away.
//
// This file draws and nothing else. Every sentence, the size of each card, which option numbers can be chosen and the guard against
// a second click are Rust's (`design_options.rs`). The window asks ONCE per click: the ask is one button, "Start from this one" is
// one request however often it is pressed, and a set that has arrived and was not chosen is thrown away when the customer says "none of these",
// asks again or leaves. Leaving while the ask is still running discards nothing (no set is held yet), so a set the hub finishes
// afterwards stays on the hub (nothing here discards it later). The AI is the customer's own subscription on the hub's Mac: this screen never asks for a key.
//
// Pictures are READS: each option's model is fetched one at a time and drawn with the app's own 3D stage (`shapeThumbs.ts`).
// A chosen design opens in the workbench, with the hub's account of why a program the AI wrote has no steps to change one by one.

import { useEffect, useRef, useState } from 'react'
import { api, message, type AskCapabilities, type AskOptionChosen, type AskOptions, type AskOptionsWords } from './api'
import { DesignPrinter, useDesignPrinter } from './designPrinter'
import { Picture } from './Picture'
import { drawPicture } from './shapeThumbs'
import { WorkbenchDoor } from './Workbench'

type Phase = { s: 'idle' } | { s: 'working' } | { s: 'refused'; message: string } | { s: 'failed'; message: string } | { s: 'offered'; offer: AskOptions }

export default function DesignOptions({ request: seed = '', onBack }: { request?: string; onBack: () => void }) {
  const [words, setWords] = useState<AskOptionsWords | null>(null)
  const [caps, setCaps] = useState<AskCapabilities | null>(null)
  const [request, setRequest] = useState(seed)
  const [answers, setAnswers] = useState('')
  const fit = useDesignPrinter()
  const [askedOnce, setAskedOnce] = useState(false)
  const [phase, setPhase] = useState<Phase>({ s: 'idle' })
  const [pictures, setPictures] = useState<Record<number, string>>({})
  const [pictureProblems, setPictureProblems] = useState<Record<number, string>>({})
  const [choosing, setChoosing] = useState<number | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [chosen, setChosen] = useState<AskOptionChosen | null>(null)
  // One ask and one choose at a time, decided the moment the button is pressed (state would lag behind a fast second click).
  const busy = useRef(false)
  // Which ask is current. A picture that arrives for an earlier set must not draw over the one on screen.
  const generation = useRef(0)

  useEffect(() => {
    let live = true
    api.askOptionsWords().then((w) => live && setWords(w)).catch(() => {})
    // Read-only, no model call: whether an AI is set up on the hub, and the hub's own note when it is not.
    api.askCapabilities().then((c) => live && setCaps(c)).catch(() => {})
    return () => {
      live = false
    }
  }, [])

  // Leaving without choosing throws away the set that is on offer. Rust holds which set, and does nothing when none is held, a
  // choice is on its way, or the ask has not answered yet (a set that arrives after the screen has gone is not discarded).
  useEffect(() => {
    return () => {
      generation.current += 1
      void api.askOptionsDiscard().catch(() => {})
    }
  }, [])

  const working = phase.s === 'working'
  const canAsk = !!request.trim() && !working && choosing === null

  const loadPictures = async (offer: AskOptions, mine: number) => {
    if (!offer.optionSet) return
    for (const o of offer.options) {
      if (generation.current !== mine) return
      try {
        const p = await api.askOptionPicture(offer.optionSet, o.n)
        const url = await drawPicture(p)
        if (generation.current !== mine) return
        if (url) setPictures((m) => ({ ...m, [o.n]: url }))
        else setPictureProblems((m) => ({ ...m, [o.n]: words?.pictureFailed ?? '' }))
      } catch (e) {
        if (generation.current !== mine) return
        setPictureProblems((m) => ({ ...m, [o.n]: message(e) }))
      }
    }
  }

  const ask = async () => {
    if (!canAsk || busy.current) return
    busy.current = true
    const mine = ++generation.current
    setAskedOnce(true)
    setPhase({ s: 'working' })
    setProblem(null)
    setPictures({})
    setPictureProblems({})
    try {
      const o = await api.askOptions(request, answers.trim() ? answers : null, fit.printerId)
      if (generation.current !== mine) return
      if (!o.offered) {
        setPhase({ s: 'refused', message: o.message })
        return
      }
      setPhase({ s: 'offered', offer: o })
      busy.current = false
      void loadPictures(o, mine)
    } catch (e) {
      if (generation.current === mine) setPhase({ s: 'failed', message: message(e) })
    } finally {
      busy.current = false
    }
  }

  const choose = async (n: number, set: string) => {
    if (choosing !== null || busy.current) return
    busy.current = true
    setChoosing(n)
    setProblem(null)
    try {
      const c = await api.askOptionChoose(set, n)
      generation.current += 1
      setChosen(c)
    } catch (e) {
      setProblem(message(e))
    } finally {
      busy.current = false
      setChoosing(null)
    }
  }

  const none = () => {
    if (choosing !== null) return
    generation.current += 1
    void api.askOptionsDiscard().catch(() => {})
    setPhase({ s: 'idle' })
    setPictures({})
    setPictureProblems({})
  }

  if (chosen) {
    return (
      <div className="stack" data-testid="options-chosen">
        <div className="notice pp-body selectable" data-testid="options-chosen-message">
          {chosen.message}
        </div>
        {chosen.note && (
          <div className="pp-caption muted selectable" data-testid="options-no-steps-note">
            {chosen.note}
          </div>
        )}
        <WorkbenchDoor open={{ kind: 'open', id: chosen.design }} onBack={onBack} />
      </div>
    )
  }

  if (!words) {
    return (
      <div className="empty">
        <span className="spinner" />
      </div>
    )
  }

  return (
    <section className="ask-panel" data-testid="design-options">
      <div className="row-between">
        <button className="secondary" onClick={onBack} data-testid="options-back">
          ‹ Make
        </button>
      </div>
      <h2 className="pp-title" style={{ margin: 0 }}>
        {words.title}
      </h2>
      <p className="pp-body muted" style={{ margin: 0 }}>
        {words.intro}
      </p>
      <div className="ask-box">
        <textarea
          value={request}
          rows={3}
          placeholder={words.placeholder}
          disabled={working}
          onChange={(e) => setRequest(e.target.value)}
          data-testid="options-field"
          aria-label={words.placeholder}
        />
        <div className="ask-examples">
          {words.examples.map((e) => (
            <button key={e} type="button" className="secondary" disabled={working} onClick={() => setRequest(e)}>
              {e}
            </button>
          ))}
        </div>
      </div>
      {caps && !caps.aiReady && caps.aiNote && (
        <p className="pp-caption muted selectable" data-testid="options-ai-note" style={{ margin: 0 }}>
          {caps.aiNote}
        </p>
      )}
      {askedOnce && phase.s !== 'working' && phase.s !== 'offered' && (
        <label className="stack">
          <span className="pp-caption-semi">{words.differentLabel}</span>
          <textarea
            value={answers}
            rows={2}
            placeholder={words.differentPlaceholder}
            onChange={(e) => setAnswers(e.target.value)}
            data-testid="options-answers"
          />
        </label>
      )}
      {phase.s === 'working' && (
        <div className="muted pp-body" data-testid="options-working">
          <span className="spinner" /> {words.working}
        </div>
      )}
      {phase.s === 'refused' && (
        <div className="card ask-refused" data-testid="options-refused">
          <h3 className="pp-headline" style={{ margin: 0 }}>
            {words.refusedTitle}
          </h3>
          <p className="pp-body selectable" style={{ margin: 0 }}>
            {phase.message}
          </p>
        </div>
      )}
      {phase.s === 'failed' && (
        <div className="notice bad pp-body selectable" role="alert" data-testid="options-failed">
          {phase.message}
        </div>
      )}
      {phase.s !== 'offered' && (
        <DesignPrinter printers={fit.printers} printerId={fit.printerId} onChange={fit.setPrinterId} disabled={working} testid="options-printer" />
      )}
      {phase.s !== 'offered' && (
        <div className="ask-actions">
          <button className="primary" disabled={!canAsk} onClick={() => void ask()} data-testid="options-ask">
            {working ? words.askingLabel : words.askLabel}
          </button>
        </div>
      )}
      {phase.s === 'offered' && (
        <Offered
          offer={phase.offer}
          words={words}
          pictures={pictures}
          pictureProblems={pictureProblems}
          choosing={choosing}
          onChoose={(n) => void choose(n, phase.offer.optionSet ?? '')}
          onNone={none}
        />
      )}
      {problem && (
        <div className="notice bad pp-body selectable" role="alert" data-testid="options-problem">
          {problem}
        </div>
      )}
    </section>
  )
}

function Offered({
  offer,
  words,
  pictures,
  pictureProblems,
  choosing,
  onChoose,
  onNone,
}: {
  offer: AskOptions
  words: AskOptionsWords
  pictures: Record<number, string>
  pictureProblems: Record<number, string>
  choosing: number | null
  onChoose: (n: number) => void
  onNone: () => void
}) {
  return (
    <div className="stack" data-testid="options-offered">
      {offer.message && (
        <div className="pp-body-medium selectable" data-testid="options-message">
          {offer.message}
        </div>
      )}
      {offer.notes.map((n, i) => (
        <div key={i} className="pp-caption muted selectable">
          {n}
        </div>
      ))}
      {offer.options.map((o) => (
        <div key={o.n} className="card ask-result" data-testid={`option-${o.n}`}>
          {pictures[o.n] ? (
            <Picture of={{ drawn: pictures[o.n] }} kind="Design" />
          ) : pictureProblems[o.n] ? (
            <div className="pp-caption muted selectable" data-testid={`option-picture-problem-${o.n}`}>
              {pictureProblems[o.n]}
            </div>
          ) : (
            <span className="thumb loading" aria-hidden="true" data-testid={`option-picture-loading-${o.n}`} />
          )}
          <div className="pp-headline">{o.title}</div>
          {o.size && (
            <div className="pp-body-medium" data-testid={`option-size-${o.n}`}>
              {o.size}
            </div>
          )}
          {o.approach && <p className="pp-body selectable" style={{ margin: 0 }}>{o.approach}</p>}
          {o.summary && <p className="pp-caption muted selectable" style={{ margin: 0 }}>{o.summary}</p>}
          <div className="ask-actions">
            <button className="primary" disabled={choosing !== null} onClick={() => onChoose(o.n)} data-testid={`option-choose-${o.n}`}>
              {choosing === o.n ? words.choosingLabel : words.chooseLabel}
            </button>
          </div>
        </div>
      ))}
      {offer.question && (
        <p className="pp-body selectable" style={{ margin: 0 }} data-testid="options-question">
          {offer.question}
        </p>
      )}
      {offer.questions.map((q, i) => (
        <div key={i} className="pp-caption muted selectable">
          {'•'} {q}
        </div>
      ))}
      <div className="ask-actions">
        <button className="secondary" disabled={choosing !== null} onClick={onNone} data-testid="options-none">
          {words.noneLabel}
        </button>
      </div>
      {offer.otherwise && <div className="pp-caption muted selectable">{offer.otherwise}</div>}
    </div>
  )
}
