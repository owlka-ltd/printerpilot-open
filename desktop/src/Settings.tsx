// Settings: the phone's Settings screen on the desktop. AI helpers (subscription only), pairing a phone, what the
// assistant remembers, light or dark and text size, and the legal pages.
//
// This file renders and nothing else. The words and the rules are Rust's (`settings.rs`, `memory.rs`):
//   * AI helpers are SUBSCRIPTION ONLY. There is no key field here and no command that takes one; a helper the hub
//     already has that is billed to a key is shown read-only (Rust's `canChange` is false) and can only be removed.
//   * The pairing code is drawn exactly as the hub gave it.
//   * Nothing here is gated on an account: the desktop has no PrinterPilot sign-in.
//   * A note leaves the memory list only after the hub confirms the delete; "Forget everything" and "Remove" are refused
//     by Rust unless told they were confirmed, and this screen passes that only from the confirmation's own button.

import { useCallback, useEffect, useRef, useState } from 'react'
import SiteConnections from './SiteConnections'
import { api, message, type Connection, type ConnectionTest, type ConnectionView, type AiCheckView, type AiHelperRow, type AiView, type MemoryView, type NotifyPrefsView, type PairCodeView, type SettingsPage } from './api'

function AssistantMemory() {
  const [view, setView] = useState<MemoryView | null>(null)
  const [failure, setFailure] = useState<string | null>(null)
  const [confirming, setConfirming] = useState(false)
  const [busy, setBusy] = useState(false)

  const load = useCallback(() => {
    api
      .memoryList()
      .then(setView)
      .catch((e) => setFailure(message(e)))
  }, [])

  useEffect(() => {
    load()
  }, [load])

  const forget = (id: number) => {
    if (busy) return
    setBusy(true)
    setFailure(null)
    api
      .memoryForget(id)
      .then((o) => {
        if (o.view) setView(o.view)
        setFailure(o.done ? null : o.failure)
      })
      .catch((e) => setFailure(message(e)))
      .finally(() => setBusy(false))
  }

  // The ONLY caller of "forget everything", and it only ever passes true: it is the confirmation's own button.
  const confirmForgetAll = () => {
    if (busy) return
    setBusy(true)
    setFailure(null)
    setConfirming(false)
    api
      .memoryForgetAll(true)
      .then((o) => {
        if (o.view) setView(o.view)
        setFailure(o.done ? null : o.failure)
      })
      .catch((e) => setFailure(message(e)))
      .finally(() => setBusy(false))
  }

  if (!view) {
    return failure ? (
      <div className="notice bad pp-body selectable" role="alert">
        {failure}
      </div>
    ) : (
      <div className="muted pp-body">
        <span className="spinner" /> Asking your hub what the assistant has kept…
      </div>
    )
  }
  const w = view.words

  return (
    <section className="stack" data-testid="assistant-memory">
      <h2 className="pp-title" style={{ margin: 0 }}>
        {w.title}
      </h2>
      {view.unavailable && (
        <div className="notice pp-body selectable" data-testid="memory-unavailable">
          <div className="pp-headline">{w.cantLoad}</div>
          {view.unavailable}
        </div>
      )}
      {view.notice && (
        <div className="notice bad pp-body selectable" role="alert">
          {view.notice}
          <div className="pp-caption muted">The list below is the last one your hub sent.</div>
        </div>
      )}
      {!view.unavailable && view.promise && (
        <p className="pp-caption muted selectable" style={{ margin: 0 }} data-testid="memory-promise">
          {view.promise}
        </p>
      )}
      {view.emptyText && (
        <p className="pp-body" style={{ margin: 0 }} data-testid="memory-empty">
          {view.emptyText}
        </p>
      )}
      {view.notes.map((n) => (
        <div className="card ask-card" key={n.id} data-testid={`memory-row-${n.id}`}>
          <div className="pp-body selectable">{n.text}</div>
          <div className="row-between">
            <span className="pp-caption muted">{[n.topic, n.savedText].filter(Boolean).join(' · ')}</span>
            <button className="linklike danger" disabled={busy} onClick={() => forget(n.id)} data-testid={`memory-delete-${n.id}`}>
              {w.delete}
            </button>
          </div>
        </div>
      ))}
      {failure && (
        <div className="pp-caption-semi" style={{ color: 'var(--danger)' }} role="alert" data-testid="memory-failure">
          {failure}
        </div>
      )}
      {view.canForgetAll && !confirming && (
        <div>
          <button className="secondary" disabled={busy} onClick={() => setConfirming(true)} data-testid="memory-forget-all">
            {w.forgetAll}
          </button>
        </div>
      )}
      {confirming && (
        <div className="notice bad stack" role="alertdialog" aria-label={w.confirmTitle} data-testid="memory-confirm">
          <div className="pp-headline">{w.confirmTitle}</div>
          <div className="pp-body">{w.confirmMessage}</div>
          <div className="ask-actions">
            <button className="primary" onClick={confirmForgetAll} data-testid="memory-confirm-yes">
              {w.confirmYes}
            </button>
            <button className="secondary" onClick={() => setConfirming(false)} data-testid="memory-confirm-cancel">
              {w.cancel}
            </button>
          </div>
        </div>
      )}
    </section>
  )
}

// ------------------------------------------------------------------- Look: light or dark, text size

const APPEARANCE_KEY = 'pp.appearance'
const TEXT_SIZE_KEY = 'pp.textSize'
const TEXT_SCALE_KEY = 'pp.textScale'

/** Applies the saved look to the window. Called once at start-up and whenever it is changed here. */
export function applySavedLook() {
  const root = document.documentElement
  const look = localStorage.getItem(APPEARANCE_KEY)
  if (look === 'light' || look === 'dark') root.dataset.theme = look
  else delete root.dataset.theme
  const scale = Number(localStorage.getItem(TEXT_SCALE_KEY) ?? '1')
  ;(root.style as CSSStyleDeclaration & { zoom: string }).zoom = scale > 0.5 && scale < 2 ? String(scale) : '1'
}

function Look({ page }: { page: SettingsPage }) {
  const [look, setLook] = useState(localStorage.getItem(APPEARANCE_KEY) ?? 'system')
  const [size, setSize] = useState(localStorage.getItem(TEXT_SIZE_KEY) ?? 'standard')
  const w = page.words
  return (
    <section className="card settings-section" data-testid="settings-look">
      <h2 className="pp-title" style={{ margin: 0 }}>{w.look}</h2>
      <label className="row-between">
        <span className="pp-body">{w.lightOrDark}</span>
        <select
          value={look}
          onChange={(e) => {
            setLook(e.target.value)
            localStorage.setItem(APPEARANCE_KEY, e.target.value)
            applySavedLook()
          }}
        >
          {page.appearance.map((c) => (
            <option key={c.id} value={c.id}>{c.title}</option>
          ))}
        </select>
      </label>
      <label className="row-between">
        <span className="pp-body">{w.textSize}</span>
        <select
          value={size}
          onChange={(e) => {
            const choice = page.textSizes.find((c) => c.id === e.target.value)
            setSize(e.target.value)
            localStorage.setItem(TEXT_SIZE_KEY, e.target.value)
            localStorage.setItem(TEXT_SCALE_KEY, String(choice?.scale ?? 1))
            applySavedLook()
          }}
        >
          {page.textSizes.map((c) => (
            <option key={c.id} value={c.id}>{c.title}</option>
          ))}
        </select>
      </label>
      <div className="pp-caption muted">{w.textSizeNote}</div>
    </section>
  )
}

// ------------------------------------------------------------------- Pair a phone

function PairPhone({ page }: { page: SettingsPage }) {
  const [code, setCode] = useState<PairCodeView | null>(null)
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<string | null>(null)
  const w = page.words
  const ask = () => {
    setBusy(true)
    setFailure(null)
    api
      .pairPhoneCode()
      .then(setCode)
      .catch((e) => {
        setCode(null)
        setFailure(message(e))
      })
      .finally(() => setBusy(false))
  }
  return (
    <section className="card settings-section" data-testid="settings-pair-phone">
      <h2 className="pp-title" style={{ margin: 0 }}>{w.pairPhone}</h2>
      <div className="pp-body muted">{w.pairPhoneDetail}</div>
      {code?.code && (
        <>
          <div className="big-code" data-testid="pair-code">{code.code}</div>
          {code.how && <div className="pp-caption muted">{code.how}</div>}
          {code.safetyTitle && <div className="pp-caption-semi" style={{ marginTop: 4 }}>{code.safetyTitle}</div>}
          {code.fingerprint && <div className="pp-body selectable">{code.fingerprint}</div>}
          {code.safetyBody && (
            <div className={`pp-caption${code.safetyNeedsAction ? ' bad-text' : ' muted'}`}>{code.safetyBody}</div>
          )}
        </>
      )}
      {(code?.problem || failure) && (
        <div className="pp-caption bad-text selectable" role="alert">{code?.problem ?? failure}</div>
      )}
      <div>
        <button className="secondary" disabled={busy} onClick={ask} data-testid="pair-code-show">
          {busy ? w.makingCode : w.showCode}
        </button>
      </div>
    </section>
  )
}

// ------------------------------------------------------------------- AI helpers (subscription only)

function HelperCard({
  helper,
  view,
  busy,
  run,
}: {
  helper: AiHelperRow
  view: AiView
  busy: boolean
  run: (p: Promise<AiView>) => void
}) {
  const w = view.words
  const [modelName, setModelName] = useState(helper.model)
  const [confirmRemove, setConfirmRemove] = useState(false)
  useEffect(() => {
    setModelName(helper.model)
  }, [helper.model])
  const notice = view.noticeRow === helper.id ? view.notice : null
  const ok = helper.state === 'ready' || helper.state === 'inUse'
  return (
    <div className="card settings-section" data-testid={`ai-row-${helper.id}`}>
      <div className="row-between">
        <div>
          <div className="pp-headline">{helper.name}</div>
          {helper.company && <div className="pp-caption muted">{helper.company}</div>}
        </div>
        <span className={`pp-caption-semi${ok ? ' ok-text' : ' muted'}`}>{helper.statusText}</span>
      </div>
      <div className="pp-body">{helper.explanation}</div>
      {helper.canChange && (
        <>
          <div className="pp-caption-semi muted">{w.noKey}</div>
          <div className="pp-caption muted">{w.noKeyDetail}</div>
          {helper.fix && <div className="pp-caption-semi bad-text">{helper.fix}</div>}
          <label className="field-label">
            <span className="pp-caption-semi">{w.whichModel}</span>
            <input
              className="pp-field"
              value={modelName}
              placeholder={w.modelPlaceholder}
              spellCheck={false}
              onChange={(e) => setModelName(e.target.value)}
            />
          </label>
          <div className="pp-caption muted">{w.modelHint}</div>
        </>
      )}
      <div className="ask-actions">
        {helper.canChange && (
          <button
            className="primary"
            disabled={busy || !modelName.trim() || (helper.setUp && modelName === helper.model)}
            onClick={() => run(api.aiSave(helper.id, modelName))}
          >
            {busy ? w.working : helper.saveLabel}
          </button>
        )}
        {helper.canMakeDefault && (
          <button className="secondary" disabled={busy} onClick={() => run(api.aiMakeDefault(helper.id))}>
            Use {helper.name} for PrinterPilot
          </button>
        )}
        {helper.canTest && (
          <button className="secondary" disabled={busy} onClick={() => run(api.aiTest(helper.id))}>
            {w.test}
          </button>
        )}
        {helper.setUp && !confirmRemove && (
          <button className="linklike danger" disabled={busy} onClick={() => setConfirmRemove(true)}>
            Remove {helper.name}
          </button>
        )}
      </div>
      {confirmRemove && (
        <div className="notice bad stack" role="alertdialog" aria-label={`Remove ${helper.name}?`}>
          <div className="pp-headline">Remove {helper.name}?</div>
          <div className="pp-body">{w.removeConfirmMessage}</div>
          <div className="ask-actions">
            <button
              className="primary"
              onClick={() => {
                setConfirmRemove(false)
                run(api.aiRemove(helper.id, true))
              }}
            >
              {w.removeConfirmYes}
            </button>
            <button className="secondary" onClick={() => setConfirmRemove(false)}>{w.removeConfirmNo}</button>
          </div>
        </div>
      )}
      {notice && (
        <div className={`pp-caption-semi ${notice.ok ? 'ok-text' : 'bad-text'} selectable`} role="status">{notice.text}</div>
      )}
    </div>
  )
}

function ClaudeSignIn({ view, busy, run }: { view: AiView; busy: boolean; run: (p: Promise<AiView>) => void }) {
  const [waiting, setWaiting] = useState<string | null>(null)
  const [code, setCode] = useState('')
  const [failure, setFailure] = useState<string | null>(null)
  const w = view.words
  const c = view.claude
  if (!c) return null
  const start = (signIn: string | null) => {
    setFailure(null)
    api
      .aiSignInStart(signIn)
      .then((r) => {
        run(Promise.resolve(r.view))
        if (r.url) {
          setWaiting(r.url)
          void api.askOpenLink(r.url).catch((e) => setFailure(message(e)))
        }
      })
      .catch((e) => setFailure(message(e)))
  }
  const notice = view.noticeRow === null ? view.notice : null
  return (
    <div className="card settings-section" data-testid="claude-sign-in">
      <div className="pp-caption-semi muted">{w.signInTitle}</div>
      <div className="pp-headline selectable">{c.headline}</div>
      {c.notice && <div className="notice bad pp-body">{c.notice}</div>}
      {c.signIns.map((s) => (
        <div key={s.id} className="stack" style={{ gap: 3 }}>
          <div className="row-between">
            <span className="pp-body-medium selectable">{s.label}</span>
            {s.inUse && <span className="pp-caption-semi ok-text">{w.inUse}</span>}
          </div>
          <div className="pp-caption muted">{s.location}</div>
          {s.plan && <div className="pp-caption muted">{s.plan}</div>}
          {s.unreadable && <div className="pp-caption muted">{s.unreadable}</div>}
          <div className="ask-actions">
            {s.canUse && (
              <button className="secondary" disabled={busy} onClick={() => run(api.aiSignInUse(s.id))}>
                {w.useThisOne}
              </button>
            )}
            {s.canSignIn && (
              <button className="secondary" disabled={busy || waiting !== null} onClick={() => start(s.id)}>
                {w.signIn}
              </button>
            )}
          </div>
        </div>
      ))}
      {waiting && (
        <div className="stack">
          <div className="pp-body">{w.stepOne}</div>
          <div>
            <button className="primary" onClick={() => void api.askOpenLink(waiting).catch((e) => setFailure(message(e)))}>
              {w.openClaude}
            </button>
          </div>
          <div className="pp-body">{w.stepTwo}</div>
          <input
            className="pp-field"
            value={code}
            placeholder={w.codePlaceholder}
            spellCheck={false}
            autoComplete="off"
            onChange={(e) => setCode(e.target.value)}
          />
          <div className="ask-actions">
            <button
              className="primary"
              disabled={busy || !code.trim()}
              onClick={() => {
                const sent = code
                setCode('')
                setWaiting(null)
                run(api.aiSignInFinish(sent))
              }}
            >
              {busy ? w.finishing : w.finish}
            </button>
            <button
              className="secondary"
              onClick={() => {
                setCode('')
                setWaiting(null)
              }}
            >
              {w.cancel}
            </button>
          </div>
        </div>
      )}
      {(notice || failure) && (
        <div className={`pp-caption-semi ${notice?.ok && !failure ? 'ok-text' : 'bad-text'} selectable`} role="status">
          {failure ?? notice?.text}
        </div>
      )}
    </div>
  )
}

function AiHelpers() {
  const [view, setView] = useState<AiView | null>(null)
  const [failure, setFailure] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    api.aiHelpers().then(setView).catch((e) => setFailure(message(e)))
  }, [])
  const run = (p: Promise<AiView>) => {
    setBusy(true)
    setFailure(null)
    p.then(setView)
      .catch((e) => setFailure(message(e)))
      .finally(() => setBusy(false))
  }
  return (
    <section className="settings-section" data-testid="ai-helpers">
      <h2 className="pp-title" style={{ margin: 0 }}>
        {view?.words.title ?? 'AI helpers'}
      </h2>
      {view && (
        <>
          <div className="pp-headline">{view.words.claim}</div>
          <div className="pp-body-medium">{view.words.claimDetail}</div>
          <div className="pp-body muted">{view.words.byHand}</div>
          <div className="pp-caption muted">{view.subtitle}</div>
        </>
      )}
      {!view && !failure && (
        <div className="muted pp-body">
          <span className="spinner" /> Asking your hub which AI helpers it has…
        </div>
      )}
      {failure && <div className="notice bad pp-body selectable" role="alert">{failure}</div>}
      {view?.unavailable && <div className="notice pp-body selectable">{view.unavailable}</div>}
      {view && !view.unavailable && <ClaudeSignIn view={view} busy={busy} run={run} />}
      {view && !view.unavailable && view.rows.map((r) => <HelperCard key={r.id} helper={r} view={view} busy={busy} run={run} />)}
    </section>
  )
}

// ------------------------------------------------------------------- Legal and contact

function Legal({ page }: { page: SettingsPage }) {
  const [failure, setFailure] = useState<string | null>(null)
  return (
    <section className="card settings-section" data-testid="settings-legal">
      <h2 className="pp-title" style={{ margin: 0 }}>{page.words.legal}</h2>
      {page.links.map((l) => (
        <button
          key={l.id}
          className="tile"
          onClick={() => {
            setFailure(null)
            api.settingsOpenLink(l.id).catch((e) => setFailure(message(e)))
          }}
        >
          <div className="pp-body-medium">{l.title}</div>
          <div className="pp-caption muted">{l.subtitle}</div>
        </button>
      ))}
      {failure && <div className="pp-caption bad-text" role="alert">{failure}</div>}
    </section>
  )
}

/** How much room the hub's print recordings take. Shown only when the hub says; never a guess. */
function RecordingSpace() {
  const [text, setText] = useState<string | null>(null)
  useEffect(() => {
    api.recordingSpace().then(setText).catch(() => setText(null))
  }, [])
  if (!text) return null
  return (
    <section className="card settings-section" data-testid="settings-recording-space">
      <div className="pp-body-medium">Print recordings</div>
      <div className="pp-caption muted">{text}</div>
    </section>
  )
}

/** Which alerts reach this computer (`notify.rs`). The phone keeps its own switches; nothing here changes them. */
function Notifications() {
  const [v, setV] = useState<NotifyPrefsView | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  useEffect(() => {
    api.notifyPrefs().then(setV).catch((e) => setProblem(message(e)))
  }, [])
  if (!v) return problem ? <div className="notice bad pp-body">{problem}</div> : null
  return (
    <section className="card settings-section" data-testid="settings-notifications">
      <h2 className="pp-title" style={{ margin: 0 }}>Notifications</h2>
      <p className="pp-body">{v.intro}</p>
      <p className="pp-caption muted">{v.detail}</p>
      <div className="lines">
        {v.rows.map((r) => (
          <label key={r.event} className="row-between" style={{ gap: 12 }}>
            <span>
              <span className="pp-body-medium">{r.title}</span>
              <br />
              <span className="pp-caption muted">{r.detail}</span>
            </span>
            <input
              type="checkbox"
              checked={r.on}
              aria-label={r.title}
              onChange={(e) =>
                void api
                  .notifySet(r.event, e.target.checked)
                  .then((nv) => {
                    setV(nv)
                    setProblem(null)
                  })
                  .catch((err) => setProblem(message(err)))
              }
            />
          </label>
        ))}
      </div>
      {problem && <div className="notice bad pp-body" role="alert">{problem}</div>}
      <p className="pp-caption muted">{v.elsewhere}</p>
    </section>
  )
}

/** The hub's camera check, Off/On per printer (`ai_check.rs`). A tap shows at once, then goes to the hub; a refusal puts it back. */
function CameraCheck() {
  const [v, setV] = useState<AiCheckView | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  // A printer whose PUT is on its way. A second tap on it is ignored until the hub has answered, so an earlier failure
  // can never revert a later success and the last thing shown is always what the hub holds. The ref answers at once
  // (two taps in one frame); the state only draws the switch disabled.
  const inFlight = useRef<Set<string>>(new Set())
  const [busy, setBusy] = useState<string[]>([])
  useEffect(() => {
    api.aiCheckView().then(setV).catch((e) => setProblem(message(e)))
  }, [])
  const setRow = (id: string, on: boolean) =>
    setV((cur) => (cur ? { ...cur, rows: cur.rows.map((x) => (x.printerId === id ? { ...x, on } : x)) } : cur))
  if (!v) return problem ? <div className="notice bad pp-body">{problem}</div> : null
  if (!v.unavailable && v.rows.length === 0) return null
  return (
    <section className="card settings-section" data-testid="settings-camera-check">
      <h2 className="pp-title" style={{ margin: 0 }}>{v.label}</h2>
      <p className="pp-body">{v.explain}</p>
      {v.unavailable ? (
        <p className="pp-caption muted" data-testid="camera-check-old-hub">{v.unavailable}</p>
      ) : (
        <div className="lines">
          {v.rows.map((cam) => (
            <label key={cam.printerId} className="row-between" style={{ gap: 12 }}>
              <span className="pp-body-medium">{cam.name}</span>
              <span className="row-between" style={{ gap: 8 }}>
                <span className="pp-caption muted">{cam.on ? 'On' : 'Off'}</span>
                <input
                  type="checkbox"
                  role="switch"
                  checked={cam.on}
                  aria-label={`Camera check for ${cam.name}`}
                  disabled={busy.includes(cam.printerId)}
                  onChange={(e) => {
                    const id = cam.printerId
                    if (inFlight.current.has(id)) return
                    inFlight.current.add(id)
                    setBusy((b) => [...b, id])
                    const was = cam.on
                    const want = e.target.checked
                    setProblem(null)
                    setRow(id, want)
                    api
                      .aiCheckSet(id, want)
                      .then((now) => {
                        if (now.unavailable) setV((cur) => (cur ? { ...cur, unavailable: now.unavailable, rows: [] } : cur))
                        else setRow(id, now.on)
                      })
                      .catch((err) => {
                        setRow(id, was)
                        setProblem(message(err))
                      })
                      .finally(() => {
                        inFlight.current.delete(id)
                        setBusy((b) => b.filter((x) => x !== id))
                      })
                  }}
                />
              </span>
            </label>
          ))}
        </div>
      )}
      {problem && <div className="notice bad pp-body" role="alert">{problem}</div>}
    </section>
  )
}

/** How this computer reaches the hub, a test, and (through the relay) forgetting it. The phone's ConnectionSettingsView. */
function ConnectionSection({ onForgotten }: { onForgotten?: (c: Connection) => void }) {
  const [v, setV] = useState<ConnectionView | null>(null)
  const [test, setTest] = useState<ConnectionTest | null>(null)
  const [busy, setBusy] = useState(false)
  const [asking, setAsking] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  useEffect(() => {
    api.connectionView().then(setV).catch(() => {})
  }, [])
  if (!v) return null
  return (
    <section className="card settings-section" data-testid="settings-connection">
      <h2 className="pp-title" style={{ margin: 0 }}>Connection</h2>
      <p className="pp-body">{v.how}</p>
      <div className="ctl-buttons">
        <button
          className="secondary"
          disabled={busy}
          onClick={() => {
            setBusy(true)
            setTest(null)
            api.connectionTest().then(setTest).catch((e) => setTest({ ok: false, line: message(e) })).finally(() => setBusy(false))
          }}
        >
          {v.testLabel}
        </button>
        {v.canForget && (
          <button className="secondary danger" disabled={busy} onClick={() => setAsking(true)}>
            {v.forgetLabel}
          </button>
        )}
      </div>
      {test && (
        <div className={`pp-caption selectable${test.ok ? ' muted' : ' bad-text'}`} role="status" style={{ marginTop: 6 }}>
          {test.line}
        </div>
      )}
      {problem && <div className="notice bad pp-body" role="alert">{problem}</div>}
      {asking && (
        <div className="sheet-back" role="dialog" aria-modal="true" aria-label={v.forgetQuestion}>
          <div className="sheet">
            <div className="pp-title">{v.forgetQuestion}</div>
            <p className="pp-body selectable">{v.forgetDetail}</p>
            <div className="ctl-buttons">
              <button
                className="primary"
                onClick={() => {
                  setAsking(false)
                  api
                    .connectionForget()
                    .then((c) => onForgotten?.(c))
                    .catch((e) => setProblem(message(e)))
                }}
              >
                {v.forgetYes}
              </button>
              <button className="secondary" onClick={() => setAsking(false)}>
                {v.forgetNo}
              </button>
            </div>
          </div>
        </div>
      )}
    </section>
  )
}

export default function Settings({ onForgotten }: { onForgotten?: (c: Connection) => void } = {}) {
  const [page, setPage] = useState<SettingsPage | null>(null)
  useEffect(() => {
    api.settingsPage().then(setPage).catch(() => setPage(null))
  }, [])
  return (
    <>
      <div className="page-head">
        <h1 className="pp-large-title" style={{ margin: 0 }}>
          {page?.words.title ?? 'Settings'}
        </h1>
      </div>
      <div className="ask-screen stack" style={{ gap: 18 }}>
        <AiHelpers />
        {page && <PairPhone page={page} />}
        <ConnectionSection onForgotten={onForgotten} />
        <SiteConnections />
        <AssistantMemory />
        <Notifications />
        <CameraCheck />
        <RecordingSpace />
        {page && <Look page={page} />}
        {page && page.links.length > 0 && <Legal page={page} />}
        {page && <div className="pp-micro muted">{page.version}</div>}
      </div>
    </>
  )
}
