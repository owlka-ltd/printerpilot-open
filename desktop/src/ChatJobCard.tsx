// A request the chat handed to Owlka, as a card that updates in place (redesign §7, mockup mac-12): the request in his
// words, five stages each with its time, one line about where it is, and ONE button: Open in Owlka. The card is status
// only; the approval happens in Owlka. "Send again" appears only when the hub says the request stalled or failed
// (`resend`), and asks the hub to send the SAME request again, never a second one. Rust decides every word
// (`chat::job_cards`).
import { useState } from 'react'
import { api, message, type OwlkaJobCard } from './api'
import { IconExternal } from './rdIcons'

export default function ChatJobCard({ card, onResent }: { card: OwlkaJobCard; onResent?: (words: string) => void }) {
  const [busy, setBusy] = useState(false)
  const [said, setSaid] = useState<string | null>(null)
  // A card with nothing more to happen (done, failed, never picked up) is ONE line until opened, so an old hand-off cannot
  // fill the conversation. Nothing is removed: a click shows the whole card.
  const settled = card.tone === 'done' || card.tone === 'failed' || card.tone === 'stalled'
  const [expanded, setExpanded] = useState(false)
  const endWord = card.tone === 'done' ? 'Done' : card.tone === 'failed' ? 'Did not go through' : 'Not picked up'
  const open = () => {
    setSaid(null)
    api.openOwlka().catch((e) => setSaid(message(e)))
  }
  const resend = () => {
    if (busy) return
    setBusy(true)
    api
      .chatOwlkaResend(card.id)
      .then((w) => {
        setSaid(w)
        onResent?.(w)
      })
      .catch((e) => setSaid(message(e)))
      .finally(() => setBusy(false))
  }
  if (settled && !expanded) {
    return (
      <div className="job" data-testid={`chat-job-${card.id}`} id={`chat-job-${card.id}`}>
        <button
          className="row"
          style={{ width: '100%', alignItems: 'center', gap: 10, background: 'none', border: 0, padding: 0, textAlign: 'left', cursor: 'pointer', color: 'inherit' }}
          onClick={() => setExpanded(true)}
          aria-expanded={false}
          data-testid={`chat-job-collapsed-${card.id}`}
        >
          <span className="owl" aria-hidden="true">
            O
          </span>
          <span className="grow" style={{ minWidth: 0 }}>
            <span style={{ display: 'block', fontWeight: 700, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>“{card.title}”</span>
            <span className="cap">Handed to Owlka. {endWord}</span>
          </span>
          <span aria-hidden="true">▾</span>
        </button>
      </div>
    )
  }
  return (
    <div className="job" data-testid={`chat-job-${card.id}`} id={`chat-job-${card.id}`}>
      <div className="row" style={{ alignItems: 'flex-start' }}>
        <span className="owl" aria-hidden="true">
          O
        </span>
        <div className="grow">
          <div className="kicker">HANDED TO OWLKA</div>
          <div style={{ fontWeight: 700, fontSize: 15.5 }} className="selectable">
            “{card.title}”
          </div>
        </div>
        {settled && (
          <button className="btn sec" onClick={() => setExpanded(false)} aria-label="Close this card" data-testid="chat-job-collapse">
            ▴
          </button>
        )}
      </div>
      <div className="stages" role="list" aria-label="Where it is">
        {card.stages.map((s) => (
          <div key={s.key} role="listitem" className={`st ${s.state}`} data-testid={`chat-job-stage-${s.key}`} aria-label={`${s.label}: ${s.state === 'todo' ? 'not yet' : s.state}`}>
            <div className="o">{s.state === 'done' ? '✓' : s.state === 'failed' ? '!' : ''}</div>
            <div>{s.label}</div>
            {s.note && <div style={{ fontWeight: 500 }}>{s.note}</div>}
          </div>
        ))}
      </div>
      {(card.lead || card.line) && (
        <div className={`line ${card.tone}`} data-testid="chat-job-line">
          {card.lead && <b>{card.lead} </b>}
          {card.line}
        </div>
      )}
      <div className="row" style={{ marginTop: 10, gap: 8 }}>
        <button className="btn big" style={{ flex: 1 }} onClick={open} data-testid="chat-job-open">
          <IconExternal /> Open in Owlka
        </button>
        {card.canResend && (
          <button className="btn big sec" style={{ minWidth: 0 }} onClick={resend} disabled={busy} data-testid="chat-job-resend">
            {busy ? 'Sending…' : 'Send again'}
          </button>
        )}
      </div>
      {said && (
        <div className="cap selectable" role="status" style={{ marginTop: 8 }}>
          {said}
        </div>
      )}
    </div>
  )
}
