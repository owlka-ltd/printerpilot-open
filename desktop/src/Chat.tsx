// Chat: the phone's Chat tab on the desktop. A full Claude conversation on the hub.
//
// This file renders and nothing else. The rules are Rust's (`chat.rs`): the words typed are kept unless the hub took the
// message (`keepText`); the conversation id is saved the moment the hub makes it; a file over the limit is refused by Rust
// BEFORE it is read. A start or prepare proposal sends nothing from its card: accepting a start opens the app's own start
// screen for that proposal (`StartScreen.tsx`), where nothing is sent until "Start printing" is pressed. A COMMAND
// proposal's "Do it" is sent by Rust as the phone sends it (`chat_command_in`): guarded, bound to the state the assistant
// saw, and a hub card that says something different is shown here for a second tap.

import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import StartScreen from './StartScreen'
import { ChatPicture, DevdButtons, devdButtons } from './ChatDevd'
import { api, message, type ChatAttachmentOut, type ChatItem, type ChatScreen, type PickedFile, type StagedFiles, type StartFrom } from './api'
import ChatJobCard from './ChatJobCard'
import ShownFiles from './ChatFiles'
import { CHAT_FILES_EVENT } from './outside'
import { IconClip, IconClock, IconImage, IconSend } from './rdIcons'
import './rd-make.css'

// A file staged for the next message, by its PATH on this computer (picked with the system Open panel or dropped on the
// window). Rust reads it from disk a piece at a time, so any kind and any size up to 4 GB goes; the webview never holds it.
type Picked = PickedFile
/** The hub's `MAX_CHAT_FILES`. */
const MAX_FILES = 10

const outgoing = (p: Picked): ChatAttachmentOut => ({ name: p.name, path: p.path })

function Line({
  item,
  onAnswer,
  onPick,
  busy,
  sending,
}: {
  item: ChatItem
  onAnswer: (id: string, accept: boolean) => void
  onPick: (text: string) => void
  busy: boolean
  sending: boolean
}) {
  if (item.kind === 'work') {
    return (
      <details className="chat-work pp-caption muted" data-testid="chat-work">
        <summary>{item.text}</summary>
        {item.steps.map((s, i) => (
          <div key={i} className="selectable">
            {s.line}
          </div>
        ))}
      </details>
    )
  }
  if (item.kind === 'proposal' && item.proposal) {
    const p = item.proposal
    return (
      <div className="card chat-proposal" data-testid={`chat-proposal-${p.id}`}>
        <div className="pp-headline selectable">{p.title}</div>
        {p.file && <p className="pp-caption muted selectable">File: {p.file}</p>}
        {p.whatHappens && <p className="pp-body selectable">{p.whatHappens}</p>}
        {p.whyRisky && <p className="pp-caption muted selectable">{p.whyRisky}</p>}
        <p className="pp-body selectable" data-testid="chat-proposal-note">
          {p.statusWords ?? p.note}
        </p>
        {p.actionable && (
          <div className="toolbar">
            {p.button && (
              <button className="primary" onClick={() => onAnswer(p.id, true)} disabled={busy}>
                {p.button}
              </button>
            )}
            <button onClick={() => onAnswer(p.id, false)} disabled={busy}>
              Not now
            </button>
          </div>
        )}
      </div>
    )
  }
  const mine = item.kind === 'customer'
  // The reference app's shared look (mockup mac-12): a YOU or CLAUDE label over each block; his words in a tinted box, the
  // reply plain.
  return (
    <div className={`msg ${mine ? 'you' : 'claude'} ${item.tone ?? ''}`} data-testid={`chat-${item.kind}`}>
      <div className="who">{mine ? 'YOU' : 'CLAUDE'}</div>
      <div className={mine ? 'bub' : 'said'}>
        {item.attached && <div className="cap">Attached: {item.attached}</div>}
        <div className="selectable" style={{ whiteSpace: 'pre-wrap' }}>
          {mine ? item.text : inlineMarkdown(item.text)}
        </div>
        {item.image && <ChatPicture threadId={item.image.threadId} attachmentId={item.image.attachmentId} name={item.image.name} />}
        <ShownFiles files={item.shown ?? []} />
        {(() => {
          const b = devdButtons(item)
          return b && <DevdButtons options={b.options} live={b.live} busy={sending} onPick={onPick} />
        })()}
        {item.retryText && (
          <div className="toolbar">
            <button className="btn sm" onClick={() => onPick(item.retryText as string)} disabled={sending} data-testid="chat-owlka-retry">
              Retry
            </button>
          </div>
        )}
      </div>
    </div>
  )
}

/** The assistant writes light markdown (**bold**, `code`, *italic*); shown raw, the asterisks and backticks reached the user's
 *  screen ("chat is getting leakage"). Inline only, built as React elements (never HTML), and anything that does not match is shown
 *  exactly as written. */
export function inlineMarkdown(text: string): ReactNode[] {
  const out: ReactNode[] = []
  const re = /\*\*([^*\n]+)\*\*|`([^`\n]+)`|(?<![*\w])\*([^*\n]+)\*(?![*\w])/g
  let last = 0
  let m: RegExpExecArray | null
  while ((m = re.exec(text)) !== null) {
    if (m.index > last) out.push(text.slice(last, m.index))
    const k = `md${m.index}`
    if (m[1] !== undefined) out.push(<strong key={k}>{m[1]}</strong>)
    else if (m[2] !== undefined) out.push(<code key={k}>{m[2]}</code>)
    else out.push(<em key={k}>{m[3]}</em>)
    last = m.index + m[0].length
  }
  if (last < text.length) out.push(text.slice(last))
  return out
}

// `sendingOn` markers for a send begun in a new conversation the hub has not named yet (never a real thread id).
const FRESH = '\u0000fresh'
const MADE_ELSEWHERE = '\u0000made-elsewhere'

export default function Chat({ onGo }: { onGo: (screen: string) => void }) {
  const [screen, setScreen] = useState<ChatScreen | null>(null)
  const [failure, setFailure] = useState<string | null>(null)
  const [text, setText] = useState('')
  // The files staged for the next message (several, as the reference app's composer stages them). Sent together, as
  // one message.
  const [picked, setPicked] = useState<Picked[]>([])
  const [sending, setSending] = useState<string | null>(null)
  // Which conversation that send is in (null: a new one). Each conversation is its own session, so a send waiting in one tab
  // changes nothing in another: `here` is true only for the open conversation.
  //
  // A send begun in a NEW conversation has no id yet (`selected` is null), and null is also what every LATER "New
  // conversation" tab is. So it is held as FRESH (still the open new tab) until the hub's conversation appears on the screen,
  // and then takes that conversation's id. Pressing New before that moves it to MADE_ELSEWHERE: it then belongs to no open
  // tab until its id turns up. Without this, the empty tab New opens while the last answer was still arriving counted as the
  // busy one: its paperclip and photo buttons were dead and it showed a Stop for a message it never had (Mac sweep,
  // `chat-picked` never appeared because the Attach click landed on a disabled button).
  const [sendingOn, setSendingOn] = useState<string | null>(null)
  const knownThreads = useRef<Set<string>>(new Set())
  const selectedNow = screen?.selected ?? null
  // The conversation a FRESH send made: the selected one Rust wrote down when it made it, else a tab that was not there
  // when the send began. Read from the screen being drawn, so no frame shows the made conversation as idle.
  const madeBySend = (s: ChatScreen | null): string | null => {
    if (!s || (sendingOn !== FRESH && sendingOn !== MADE_ELSEWHERE)) return null
    const isNew = (id: string | null | undefined): id is string => !!id && !knownThreads.current.has(id)
    return isNew(s.selected) ? s.selected : s.tabs.map((t) => t.threadId).find(isNew) ?? null
  }
  const owner = madeBySend(screen) ?? sendingOn
  const here = sending !== null && (owner === FRESH ? selectedNow === null : owner === selectedNow)
  const sendingStarts = () => {
    const sel = screen?.selected ?? null
    if (sel === null) {
      knownThreads.current = new Set((screen?.tabs ?? []).map((t) => t.threadId).filter((id) => id !== ''))
      setSendingOn(FRESH)
    } else {
      setSendingOn(sel)
    }
  }
  // Once seen, the made conversation is kept as the send's own (a later screen may no longer list it first).
  useEffect(() => {
    if (sending === null) return
    const made = madeBySend(screen)
    if (made) setSendingOn(made)
  })
  const [confirming, setConfirming] = useState<string | null>(null)
  const [proposalWords, setProposalWords] = useState<string | null>(null)
  const [starting, setStarting] = useState<StartFrom | null>(null)
  // The proposal whose answer is in flight: its buttons are disabled until Rust replies (Rust also refuses a second tap).
  const [answering, setAnswering] = useState<string | null>(null)
  const onStart = (from: StartFrom) => setStarting(from)
  const loaded = useRef(false)
  // A tab being renamed: its id and the words typed. Saved on Enter or leaving the box; Escape keeps the old name.
  const [renaming, setRenaming] = useState<{ id: string; text: string } | null>(null)

  const take = useCallback((s: ChatScreen) => {
    setScreen(s)
    if (!loaded.current) {
      loaded.current = true
      // The unsent words from the last launch come back into the field.
      if (s.draft) setText(s.draft)
    }
  }, [])

  useEffect(() => {
    api
      .chatOpen()
      .then(take)
      .catch((e) => setFailure(message(e)))
  }, [take])

  // An answer that arrives while this screen is open appears without a click. While the assistant is working (a send in
  // flight, or a conversation the hub says is running, e.g. after the app was closed) it is read every 3 s so the steps,
  // interim text and the reply being written appear; otherwise every 6 s. Rust does the re-attaching to the job.
  const working = sending !== null || screen?.running === true
  useEffect(() => {
    const t = setInterval(() => {
      api
        .chatReload()
        .then(setScreen)
        .catch(() => {})
    }, working ? 3000 : 6000)
    return () => clearInterval(t)
  }, [working])

  // Coming back to the window re-attaches at once rather than after the next tick.
  useEffect(() => {
    const again = () => {
      if (document.visibilityState === 'hidden') return
      api
        .chatReload()
        .then(setScreen)
        .catch(() => {})
    }
    window.addEventListener('focus', again)
    document.addEventListener('visibilitychange', again)
    return () => {
      window.removeEventListener('focus', again)
      document.removeEventListener('visibilitychange', again)
    }
  }, [])

  const stop = () => {
    api.chatStop().then(setScreen).catch((e) => setFailure(message(e)))
  }

  const typed = (v: string) => {
    setText(v)
    api.chatDraftSave(v).catch(() => {})
  }

  // Files staged from paths (the Open panel or a drop): added to what is already staged, at most MAX_FILES, and any refusal
  // (a folder, an empty file, one over 4 GB) said in words.
  const stage = useCallback((staged: StagedFiles) => {
    setFailure(staged.refused ?? null)
    setPicked((now) => {
      const room = MAX_FILES - now.length
      const fresh = staged.files.filter((f) => !now.some((n) => n.path === f.path))
      if (fresh.length > room) setFailure(`Attach at most ${MAX_FILES} files to one message.`)
      return [...now, ...fresh.slice(0, Math.max(0, room))]
    })
  }, [])

  const pick = (pictures: boolean) => {
    api
      .chatPickFiles(pictures)
      .then(stage)
      .catch((e) => setFailure(message(e)))
  }

  // While this screen is open a file dropped on the window is for this message, not "add to the Library" (Rust routes it).
  useEffect(() => {
    api.chatTakesDrops(true).catch(() => {})
    const dropped = (e: Event) => {
      const staged = (e as CustomEvent<StagedFiles>).detail
      if (staged) stage(staged)
    }
    window.addEventListener(CHAT_FILES_EVENT, dropped)
    return () => {
      window.removeEventListener(CHAT_FILES_EVENT, dropped)
      api.chatTakesDrops(false).catch(() => {})
    }
  }, [stage])

  const textNow = useRef('')
  textNow.current = text

  const send = () => {
    const words = text
    if (!words.trim()) return
    setFailure(null)
    // While the assistant is still working this is a FOLLOW-UP: it returns at once (the hub feeds it into the running turn)
    // and the first send keeps waiting for the answer, so it must not take over the "sending" state.
    const followUp = here
    if (!followUp) { setSending(words); sendingStarts() }
    // The message leaves the field as it goes (as on the phone), so anything typed while it is answered is new words.
    // Nothing typed meanwhile is ever cleared: on success the field is left alone; if it was not sent, the message comes
    // back in front of whatever was typed since.
    setText('')
    const giveBack = () => setText((cur) => (cur ? `${words}\n${cur}` : words))
    api
      .chatSend(words, picked[0] ? outgoing(picked[0]) : null, picked.slice(1).map(outgoing))
      .then((o) => {
        setScreen(o.screen)
        if (o.keepText) {
          giveBack()
          setFailure(o.failure)
        } else {
          setPicked([])
        }
      })
      .catch((e) => {
        giveBack()
        setFailure(`Not sent. ${message(e)} Your message is still here.`)
      })
      .finally(() => {
        if (!followUp) setSending(null)
      })
  }

  // A devd option button: the option's text goes as an ordinary turn through the same send path. It is NOT the composer's
  // words, so the field and the attached file are left exactly as they were (and the saved draft is put back after).
  const pickOption = (words: string) => {
    if (here) return
    setFailure(null)
    { setSending(words); sendingStarts() }
    const resync = () => api.chatDraftSave(textNow.current).catch(() => {})
    api
      .chatSend(words, null)
      .then((o) => {
        setScreen(o.screen)
        if (o.keepText) setFailure(o.failure)
      })
      .catch((e) => setFailure(`Not sent. ${message(e)}`))
      .finally(() => {
        resync()
        setSending(null)
      })
  }

  const answer = (id: string, accept: boolean) => {
    if (answering) return
    setAnswering(id)
    api
      .chatProposal(id, accept)
      .then((o) => {
        setProposalWords(o.words)
        // A start opens the start screen FOR THIS PROPOSAL: Rust takes its printer, file and state from the proposal.
        if (o.goTo === 'start') onStart({ from: 'proposal', proposalId: id })
        else if (o.goTo) onGo(o.goTo)
        return api.chatReload().then(setScreen)
      })
      .catch((e) => setFailure(message(e)))
      .finally(() => setAnswering(null))
  }

  const open = (id: string | null) => {
    setFailure(null)
    // A send still FRESH belongs to the new tab being left, not to the next new one.
    if (owner === FRESH) setSendingOn(MADE_ELSEWHERE)
    setProposalWords(null)
    api.chatSelect(id).then(setScreen).catch((e) => setFailure(message(e)))
  }

  const rename = () => {
    const r = renaming
    setRenaming(null)
    if (!r) return
    const was = screen?.tabs.find((t) => t.threadId === r.id)?.label
    if (r.text.trim() === (was ?? '').trim()) return
    api.chatRename(r.id, r.text).then(setScreen).catch((e) => setFailure(message(e)))
  }

  const remove = (id: string) => {
    setConfirming(null)
    api.chatDelete(id).then(setScreen).catch((e) => setFailure(message(e)))
  }

  if (!screen) {
    return failure ? (
      <div className="notice bad pp-body selectable" role="alert">
        {failure}
      </div>
    ) : (
      <div className="muted pp-body">
        <span className="spinner" /> Opening your conversations…
      </div>
    )
  }
  const w = screen.words
  if (screen.unavailable) {
    return (
      <div>
        <h1 className="pp-large-title">{w.title}</h1>
        <div className="notice pp-body selectable" data-testid="chat-unavailable">
          {screen.unavailable}
        </div>
      </div>
    )
  }

  const jobs = screen.owlkaJobs ?? []
  const jumpToWaiting = () => {
    const c = jobs.find((j) => j.tone === 'waiting')
    if (c) document.getElementById(`chat-job-${c.id}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' })
  }

  return (
    <div className="rdm chat" data-testid="chat">
      {starting && (
        <StartScreen
          from={starting}
          onClose={() => {
            setStarting(null)
            api.chatReload().then(setScreen).catch(() => {})
          }}
          onDone={() => api.chatReload().then(setScreen).catch(() => {})}
        />
      )}
      <div className="top">
        <h1 className="h1 grow">{w.title}</h1>
      </div>
      <div className="chat-col">
        <div className="tabs" role="tablist" aria-label="Conversations" data-testid="chat-list">
          {screen.tabs.map((t) =>
            renaming?.id === t.threadId ? (
              <input
                key={t.threadId}
                className="rename"
                aria-label="Name this conversation"
                autoFocus
                value={renaming.text}
                maxLength={60}
                onChange={(e) => setRenaming({ id: t.threadId, text: e.target.value })}
                onBlur={() => rename()}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') rename()
                  if (e.key === 'Escape') {
                    e.preventDefault()
                    setRenaming(null)
                  }
                }}
                data-testid="chat-rename"
              />
            ) : (
              <span key={t.threadId} className="row" style={{ gap: 2 }}>
                <button
                  className="tab-btn"
                  role="tab"
                  aria-current={t.selected}
                  aria-selected={t.selected}
                  title="Double-click to rename"
                  onClick={() => open(t.threadId)}
                  onDoubleClick={() => t.threadId && setRenaming({ id: t.threadId, text: t.label })}
                >
                  {t.selected && (screen.running || here) && <i aria-hidden="true" />}
                  {t.label}
                </button>
                {/* The open NEW conversation has a tab too (always one tab, `chat::strip`), but nothing on the hub yet to name
                    or delete: it gets neither button until he has said something in it. */}
                {t.selected && t.threadId && (
                  <>
                    <button className="btn ghost sm" aria-label={`Rename ${t.label}`} title="Rename" onClick={() => setRenaming({ id: t.threadId, text: t.label })} data-testid="chat-rename-open">
                      ✎
                    </button>
                  </>
                )}
                {/* A visible close on EVERY tab, not only the open one ("no way out of this chat"). It opens the same
                    confirmation as before; nothing is removed without it. */}
                {t.threadId && (
                  <button className="btn ghost sm" aria-label={`${w.delete} ${t.label}`} title={w.delete} onClick={() => setConfirming(t.threadId)} data-testid={`chat-close-${t.threadId}`}>
                    ×
                  </button>
                )}
              </span>
            ),
          )}
          <button className="tab-btn" aria-label={w.newConversation} title={w.newConversation} onClick={() => open(null)} data-testid="chat-new">
            +
          </button>
        </div>
        {confirming && (
          <div className="needs bad" role="alertdialog" data-testid="chat-delete-confirm" style={{ marginTop: 12 }}>
            <div className="t">{w.deleteTitle}</div>
            <div className="s">{w.deleteMessage}</div>
            <div className="acts">
              <button className="btn stop" onClick={() => remove(confirming)}>{w.delete}</button>
              <button className="btn sec" onClick={() => setConfirming(null)}>
                {w.cancel}
              </button>
            </div>
          </div>
        )}
        {screen.note && <div className="cap selectable" style={{ marginTop: 10 }}>{screen.note}</div>}
        <div className="chat-transcript" style={{ marginTop: 14 }}>
          {screen.items.length === 0 && !here && <p className="cap">{w.empty}</p>}
          {screen.items.map((i) => (
            <Line key={i.id} item={i} onAnswer={answer} onPick={pickOption} busy={answering !== null} sending={here} />
          ))}
          {jobs.map((j) => (
            <ChatJobCard key={j.id} card={j} onResent={() => void api.chatReload().then(setScreen).catch(() => {})} />
          ))}
          {here && (
            <>
              <div className="msg you" data-testid="chat-pending">
                <div className="who">YOU</div>
                <div className="bub" style={{ whiteSpace: 'pre-wrap' }}>
                  {sending}
                </div>
              </div>
              <div className="cap">
                <span className="spinner" /> The assistant is working on it…
              </div>
            </>
          )}
        </div>
        {proposalWords && <div className="cap selectable">{proposalWords}</div>}
        {(screen.statusLine || screen.jobsWaiting) && !failure && (
          <div className="chat-status" data-testid="chat-status">
            <IconClock />
            {screen.statusLine && <span className="selectable">{screen.statusLine}</span>}
            {screen.statusLine && screen.jobsWaiting && <span aria-hidden="true">·</span>}
            {screen.jobsWaiting && (
              <button className="link" onClick={jumpToWaiting} data-testid="chat-jobs-waiting">
                {screen.jobsWaiting}
              </button>
            )}
          </div>
        )}
        {failure && (
          <div className="needs bad" role="alert" data-testid="chat-failure" style={{ marginTop: 10 }}>
            <div className="s selectable">{failure}</div>
          </div>
        )}
        <div className="chat-composer" style={{ marginTop: 14 }}>
          {screen.subject && (
            <div className="cap chat-subject" data-testid="chat-subject">
              {screen.subject.line}{' '}
              <button
                className="link"
                aria-label={`Remove ${screen.subject.line}`}
                onClick={() => void api.chatClearSubject().then(setScreen).catch(() => {})}
                disabled={here}
              >
                {w.removeAttachment}
              </button>
            </div>
          )}
          {picked.length > 0 && (
            <div className="cap row" style={{ flexWrap: 'wrap', gap: 10, marginBottom: 6 }} data-testid="chat-picked">
              {picked.map((p, i) => (
                <span key={`${p.path}-${i}`}>
                  {p.name}{' '}
                  <button className="link" aria-label={`${w.removeAttachment} ${p.name}`} onClick={() => setPicked((all) => all.filter((_, j) => j !== i))} disabled={here}>
                    {w.removeAttachment}
                  </button>
                </span>
              ))}
            </div>
          )}
          <div className="composer">
            <button className="btn ghost" aria-label="Add a photo" title="Add a photo or video" onClick={() => pick(true)} disabled={here} data-testid="chat-add-photo">
              <IconImage />
            </button>
            <button className="btn ghost" aria-label={w.attach} title={`${w.attach} (or drop files here)`} onClick={() => pick(false)} disabled={here} data-testid="chat-attach">
              <IconClip />
            </button>
            <textarea
              aria-label={w.placeholder}
              placeholder={w.placeholder}
              value={text}
              rows={1}
              onChange={(e) => typed(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey) {
                  e.preventDefault()
                  send()
                }
              }}
            />
            {(screen.running || here) && (
              <button className="btn sec sm" onClick={stop} data-testid="chat-stop">
                Stop
              </button>
            )}
            <button className="send" aria-label={w.send} title={w.send} onClick={send} disabled={!text.trim()}>
              <IconSend />
            </button>
          </div>
          <p className="cap" style={{ fontSize: 10.5, marginTop: 6 }}>{w.attachmentPromise}</p>
        </div>
      </div>
    </div>
  )
}
