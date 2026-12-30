// The two things a devd line can carry in Chat (slice 1c): option BUTTONS on the latest question, and a picture.
// Rust decides which line is live (`chat::live_devd_question`); this file only draws what it is told.

import { useEffect, useState } from 'react'
import { api, type ChatItem } from './api'
import { OpensFullSize } from './OpensFullSize'

/** The options to draw as buttons for this line, or null when the line is not a devd question (it then keeps today's look). */
export function devdButtons(item: Pick<ChatItem, 'source' | 'options' | 'answerable'>): { options: string[]; live: boolean } | null {
  if (item.source !== 'devd' || item.options.length === 0) return null
  return { options: item.options, live: item.answerable }
}

export function DevdButtons({ options, live, busy, onPick }: { options: string[]; live: boolean; busy: boolean; onPick: (text: string) => void }) {
  const [tapped, setTapped] = useState(false)
  // When a send finishes, `tapped` is cleared. A send that worked has made the question not live (the customer's turn follows
  // it), so the buttons stay off; a send that failed leaves it live and the buttons come back for a second try.
  useEffect(() => {
    if (!busy) setTapped(false)
  }, [busy])
  const off = !live || tapped || busy
  return (
    <div className="toolbar" data-testid="devd-buttons">
      {options.map((o, i) => (
        <button
          key={o}
          className={i === 0 ? 'primary' : undefined}
          disabled={off}
          onClick={() => {
            setTapped(true)
            onPick(o)
          }}
        >
          {o}
        </button>
      ))}
    </div>
  )
}

export const PICTURE_UNAVAILABLE = 'Picture unavailable.'
const cache = new Map<string, string>()

/** A picture the assistant sent, fetched in pieces by Rust. Click to enlarge. A failed fetch is one short line. */
export function ChatPicture({ threadId, attachmentId, name }: { threadId: string; attachmentId: string; name: string }) {
  const key = `${threadId}|${attachmentId}`
  const [src, setSrc] = useState<string | null>(cache.get(key) ?? null)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    if (cache.has(key)) return
    let alive = true
    api
      .chatImage(threadId, attachmentId)
      .then((u) => {
        cache.set(key, u)
        if (alive) setSrc(u)
      })
      .catch(() => alive && setFailed(true))
    return () => {
      alive = false
    }
  }, [key, threadId, attachmentId])
  if (failed) return <div className="pp-caption muted" data-testid="chat-picture-unavailable">{PICTURE_UNAVAILABLE}</div>
  if (!src) return <div className="pp-caption muted"><span className="spinner" /> Loading picture…</div>
  return (
    <div data-testid="chat-picture">
      <OpensFullSize src={src} alt={name} style={{ maxWidth: '100%', borderRadius: 8 }} />
    </div>
  )
}
