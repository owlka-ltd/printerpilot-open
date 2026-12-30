// "Ask for a change" on the slice screen, and "what the assistant did" with its undo.
//
// It mirrors the phone's `SliceAskSheet` / `SliceAskedCard` / `SliceHeldCard`. The customer types what he wants; the HUB's
// assistant (the AI the hub is signed in to; this app holds no key) proposes changes; the hub applies what passes its checks
// and starts ONE slice with them; and what it did stays on screen with an undo.
//
// THE ASK IS ONE CLICK AND SAYS WHAT IT DOES. The sheet's own words are that the Mac "slices again so you can see what it did".
// Nothing here asks on load, on a timer, on a retry or on a change of text; an example only fills the box.
//
// This file renders and nothing else: every sentence and label comes from Rust (`slice_ask.rs`).

import { useState } from 'react'
import type { AskState, AskWords, HeldChange, ScriptDiff } from './api'

/** A refusal as the hub worded it: the headline, then (when the hub named settings it refused) one line each, verbatim. Rust
 *  puts each on its own line (`HubError::Refused`'s text); this only breaks them apart for drawing. */
export function RefusalText({ text }: { text: string }) {
  const [headline, ...lines] = text.split('\n')
  return (
    <>
      <div>{headline}</div>
      {lines.length > 0 && (
        <ul className="refused-lines" data-testid="refused-lines" style={{ margin: '4px 0 0', paddingLeft: 18 }}>
          {lines.map((l, i) => (
            <li key={i}>{l}</li>
          ))}
        </ul>
      )}
    </>
  )
}

function Diff({ diff }: { diff: ScriptDiff }) {
  return (
    <div className="slice-diff" data-testid="slice-diff">
      {diff.removed.map((l, i) => (
        <div key={`r${i}`} className="slice-diff-removed">{`− ${l}`}</div>
      ))}
      {diff.added.map((l, i) => (
        <div key={`a${i}`}>{`+ ${l}`}</div>
      ))}
      {diff.added.length === 0 && diff.removed.length === 0 && <div className="pp-caption muted">No lines change.</div>}
    </div>
  )
}

/** A change the hub did NOT apply: the exact value, why, and the one click that applies exactly that. */
function Held({ h, busy, onApply, onLeave }: { h: HeldChange; busy: boolean; onApply: () => void; onLeave: () => void }) {
  return (
    <div className="card detail-card slice-held" data-testid={`slice-held-${h.key}`}>
      <div className="pp-caption-semi tone-warning">{h.header}</div>
      <div className="pp-headline">{h.label}</div>
      <div className="pp-body selectable">{h.gateReason}</div>
      {h.diff ? <Diff diff={h.diff} /> : <div className="pp-body selectable">{h.sentence}</div>}
      {h.whyLine && <div className="pp-caption muted selectable">{h.whyLine}</div>}
      <button className="primary" disabled={busy} onClick={onApply} data-testid={`slice-held-apply-${h.key}`}>
        {h.applyLabel}
      </button>
      <button className="secondary" disabled={busy} onClick={onLeave} data-testid={`slice-held-leave-${h.key}`}>
        {h.leaveLabel}
      </button>
    </div>
  )
}

/** What the assistant did, in the order the hub returned it, what it did NOT do and why, and the undo. */
export function AskedCard({
  asked,
  note,
  problem,
  busy,
  onUndo,
  onApply,
  onLeave,
}: {
  asked: AskState | null
  /** Said after an undo ("Put back.") when there is nothing else to show. */
  note: string | null
  problem: string | null
  busy: boolean
  onUndo: () => void
  onApply: (key: string) => void
  onLeave: (key: string) => void
}) {
  if (!asked) {
    return note ? (
      <div className="pp-caption muted selectable" data-testid="asked-note">
        {note}
      </div>
    ) : null
  }
  return (
    <div className="slice-asked" data-testid="slice-asked">
      <div className="card detail-card">
        <div className="pp-caption-semi muted">{asked.header}</div>
        <div className="pp-caption muted selectable" data-testid="asked-request">
          {asked.requestLine}
        </div>
        {asked.emptyText && (
          <div className="pp-body selectable" data-testid="asked-empty">
            {asked.emptyText}
          </div>
        )}
        {asked.applied.map((c) => (
          <div key={c.key} data-testid={`asked-change-${c.key}`} style={{ marginTop: 6 }}>
            <div className="pp-body selectable">{c.sentence}</div>
            {c.diff && <Diff diff={c.diff} />}
          </div>
        ))}
        {asked.refusedLines.length > 0 && (
          <div data-testid="asked-refused" style={{ marginTop: 6 }}>
            {asked.refusedLines.map((l, i) => (
              <div key={i} className="pp-caption muted selectable">
                {l}
              </div>
            ))}
          </div>
        )}
        {asked.undoLabel && (
          <button className="secondary" disabled={busy} onClick={onUndo} data-testid="asked-undo" style={{ marginTop: 10 }}>
            {asked.undoLabel}
          </button>
        )}
      </div>
      {asked.held.map((h) => (
        <Held key={h.key} h={h} busy={busy} onApply={() => onApply(h.key)} onLeave={() => onLeave(h.key)} />
      ))}
      {asked.leftOutLines.length > 0 && (
        <div data-testid="asked-left-out">
          {asked.leftOutLines.map((l, i) => (
            <div key={i} className="pp-caption muted selectable">
              {l}
            </div>
          ))}
        </div>
      )}
      {problem && (
        <div className="pp-caption-semi queue-problem selectable" role="alert" data-testid="asked-problem">
          <RefusalText text={problem} />
        </div>
      )}
    </div>
  )
}

/** The row on the setup screen that opens the box. Sends nothing. */
export function AskRow({ words, disabled, open, onToggle }: { words: AskWords; disabled: boolean; open: boolean; onToggle: () => void }) {
  return (
    <button
      type="button"
      className="card slice-preset slice-ask-row"
      disabled={disabled}
      aria-expanded={open}
      onClick={onToggle}
      data-testid="slice-ask-row"
    >
      <span className="pp-body-medium">{words.title}</span>
      <span className="pp-caption muted">{words.rowText}</span>
    </button>
  )
}

/** The box. "Ask" is the one click that sends it. */
export function AskBox({
  words,
  working,
  problem,
  onAsk,
}: {
  words: AskWords
  working: boolean
  problem: string | null
  onAsk: (text: string) => void
}) {
  const [text, setText] = useState('')
  return (
    <div className="card detail-card slice-ask-box" data-testid="slice-ask-box">
      <div className="pp-body muted selectable">{words.sheetText}</div>
      <div className="ask-box">
        <textarea
          value={text}
          rows={3}
          placeholder={words.placeholder}
          aria-label={words.placeholder}
          disabled={working}
          onChange={(e) => setText(e.target.value)}
          data-testid="slice-ask-text"
        />
        <div className="ask-examples">
          {words.examples.map((e) => (
            <button key={e} type="button" className="secondary" disabled={working} onClick={() => setText(e)}>
              {e}
            </button>
          ))}
        </div>
      </div>
      {working && (
        <div className="muted pp-body" data-testid="slice-ask-working">
          <span className="spinner" /> {words.working}
        </div>
      )}
      {problem && (
        <div className="notice bad pp-body selectable" role="alert" data-testid="slice-ask-problem">
          <RefusalText text={problem} />
        </div>
      )}
      <button className="primary" disabled={working || text.trim() === ''} onClick={() => onAsk(text)} data-testid="slice-ask-submit">
        {words.button}
      </button>
    </div>
  )
}
