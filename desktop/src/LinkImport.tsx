// IMPORT FROM A LINK (review gap 16: `outside.rs` used to say "that opens on the phone"). A model page's address, pasted
// into the window or arriving as a `printerpilot://import` link, gets the phone's review sheet: what is known, what is
// not, Add to Library / Not now. Only Add saves it, as a bookmark through the hub's own Library door (the route the
// phone's share sheet and paste use). Nothing is downloaded and nothing is printed.
import { useEffect, useRef, useState } from 'react'
import { api, message, type Arrived, type LinkReview } from './api'

/** A pasted string worth asking about: one https address and nothing else. Rust decides whether it is one it will take. */
export function looksLikeLink(text: string): boolean {
  const t = text.trim()
  return /^https:\/\/\S+$/i.test(t) && t.length <= 2048
}

export function LinkImport({ url, onArrived, onClose }: { url: string; onArrived: (a: Arrived) => void; onClose: () => void }) {
  const [review, setReview] = useState<LinkReview | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [adding, setAdding] = useState(false)
  // One id for this sheet: pressing Add twice, or after a dropped answer, gives the same one Library entry.
  const clientId = useRef(`desk-link-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`)
  useEffect(() => {
    let live = true
    setReview(null)
    setProblem(null)
    api
      .linkReview(url)
      .then((r) => live && setReview(r))
      .catch((e) => live && setProblem(message(e)))
    return () => {
      live = false
    }
  }, [url])
  useEffect(() => {
    const esc = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      e.preventDefault() // escape.ts stands aside
      onClose()
    }
    window.addEventListener('keydown', esc)
    return () => window.removeEventListener('keydown', esc)
  }, [onClose])

  const add = () => {
    if (!review || adding) return
    setAdding(true)
    setProblem(null)
    api
      .importLink(review.url, clientId.current)
      .then(onArrived)
      .catch((e) => setProblem(message(e)))
      .finally(() => setAdding(false))
  }

  return (
    <div className="sheet-back" role="dialog" aria-modal="true" aria-label="Add this link to your Library" data-testid="link-import">
      <div className="sheet" style={{ maxWidth: 560 }}>
        <h2 className="pp-title" style={{ margin: 0 }}>
          {review ? `A model page on ${review.site}` : 'A link'}
        </h2>
        <div className="pp-caption muted selectable" style={{ marginTop: 6, overflowWrap: 'anywhere' }} data-testid="link-import-url">
          {review?.url ?? url.trim()}
        </div>
        {review && (
          <>
            <div className="pp-micro muted" style={{ marginTop: 16 }}>WHAT I KNOW</div>
            {review.known.map((k) => (
              <div key={k} className="pp-body selectable" style={{ marginTop: 4 }}>
                {k}
              </div>
            ))}
            <div className="pp-micro muted" style={{ marginTop: 14 }}>WHAT I DON’T KNOW YET</div>
            {review.unknown.map((k) => (
              <div key={k} className="pp-body selectable" style={{ marginTop: 4 }}>
                {k}
              </div>
            ))}
          </>
        )}
        {problem && (
          <div className="notice bad pp-body selectable" role="alert" style={{ marginTop: 14 }} data-testid="link-import-problem">
            {problem}
          </div>
        )}
        {!review && !problem && <div className="pp-body muted" style={{ marginTop: 12 }}><span className="spinner" /> Reading the link…</div>}
        <div className="ctl-buttons" style={{ marginTop: 18 }}>
          {review && (
            <button className="primary" disabled={adding} onClick={add} data-testid="link-import-add">
              {adding ? 'Adding…' : review.addButton}
            </button>
          )}
          <button className="secondary" onClick={onClose} data-testid="link-import-close">
            {review?.notNowButton ?? 'Close'}
          </button>
        </div>
      </div>
    </div>
  )
}

/**
 * ⌘V / Ctrl+V of a model page's address anywhere in the window that is not a text box: the link sheet opens on it. A
 * paste into a text box is that box's (the Make search box offers its own "Add this link" for a link typed or pasted there).
 */
export function useLinkPaste(onLink: (url: string) => void, enabled: boolean) {
  const latest = useRef(onLink)
  latest.current = onLink
  useEffect(() => {
    if (!enabled) return
    const paste = (e: ClipboardEvent) => {
      const t = e.target as HTMLElement | null
      if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable)) return
      const text = e.clipboardData?.getData('text/plain') ?? ''
      if (!looksLikeLink(text)) return
      e.preventDefault()
      latest.current(text.trim())
    }
    window.addEventListener('paste', paste)
    return () => window.removeEventListener('paste', paste)
  }, [enabled])
}
