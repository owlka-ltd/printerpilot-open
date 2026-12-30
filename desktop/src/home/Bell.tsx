// THE BELL (mac-19): the history of alerts, where the old Alerts tab used to be. Open ones first, then newest first. A
// row keeps its buttons for as long as they still apply: an open card has the hub's buttons; "It's fine" keeps Undo
// (while nothing has been sent) and Look again; a condition still being reported after he has seen it is "Seen, not
// fixed" (seen is not fixed); only when the printer reports the cause gone is it "Fixed".
//
// The list is the existing alerts feed (`alerts.rs`, read state and all) joined with the hub's open cards; opening the
// bell marks what it shows as read, exactly as the Alerts screen did.
import { useCallback, useEffect, useRef, useState } from 'react'
import { api, type AlertRowView, type AlertsScreen } from '../api'
import { CardActions, type HomeNav } from './CardActions'
import { NoticePicture } from '../NoticePicture'
import { clock, parseMs } from './freshness'
import { homeApi, type HubCard, type Overview } from './homeApi'
import { answerCard, GONE_TEXT, keyOf, undoAnswer, useHomeStore } from './homeStore'
import { Icon } from './icons'
import { openCards } from './layout'

const POLL_MS = 5000

export type BellStatus = 'open' | 'fine' | 'dismissed' | 'seen' | 'fixed' | 'earlier'

/**
 * A feed row's status. Pure. Seen is not fixed: a live row he has read stays "Seen, not fixed" until the printer
 * reports the cause gone ("Fixed"). An aged-out note that never said it recovered is only "Earlier".
 */
export function rowStatus(r: Pick<AlertRowView, 'recovered' | 'unread'>, hasCard: boolean, earlier = false): BellStatus {
  if (r.recovered) return 'fixed'
  if (earlier) return 'earlier'
  if (hasCard) return 'open'
  return r.unread ? 'open' : 'seen'
}

const PILL: Record<BellStatus, { cls: string; text: string }> = {
  open: { cls: 'warn', text: 'Open' },
  fine: { cls: 'grey', text: 'It’s fine' },
  dismissed: { cls: 'grey', text: 'Dismissed' },
  seen: { cls: 'warn', text: 'Seen, not fixed' },
  fixed: { cls: 'ok', text: 'Fixed' },
  earlier: { cls: 'grey', text: 'Earlier' },
}

/** The bell button, top right of every screen. */
export function BellButton({ count, open, onClick }: { count: number; open: boolean; onClick: () => void }) {
  return (
    <button className="rd-sq" onClick={onClick} aria-label={count > 0 ? `Alerts, ${count}` : 'Alerts'} aria-expanded={open} data-testid="bell">
      <Icon name="bell" size={20} />
      {count > 0 && <span className="rd-badge">{Math.min(count, 99)}</span>}
    </button>
  )
}

function Status({ s }: { s: BellStatus }) {
  return (
    <span className={`rd-pill ${PILL[s].cls}`} data-testid="bell-status">
      {PILL[s].text}
    </span>
  )
}

export default function Bell({
  nav,
  onClose,
  onUnread,
}: {
  nav: HomeNav
  onClose: () => void
  onUnread: (n: number) => void
}) {
  const store = useHomeStore()
  const [feed, setFeed] = useState<AlertsScreen | null>(null)
  const [overview, setOverview] = useState<Overview | null>(null)
  const [states, setStates] = useState<Record<string, string>>({})
  const [problem, setProblem] = useState<string | null>(null)
  const [clearing, setClearing] = useState(false)
  const generation = useRef(0)

  const refresh = useCallback(async () => {
    const g = generation.current
    const [f, o, c] = await Promise.allSettled([api.alertsView(), homeApi.overview(), api.printers()])
    if (g !== generation.current) return
    if (f.status === 'fulfilled') {
      setFeed(f.value)
      onUnread(f.value.unread)
      const fresh = f.value.rows.filter((r) => r.unread).map((r) => r.id)
      // READ ON ARRIVAL: what is on screen is marked read; what arrives a moment later is still unread.
      if (fresh.length > 0) {
        await api.alertsMarkRead(fresh).catch(() => {})
        api.alertsUnread().then(onUnread).catch(() => {})
      }
      setProblem(null)
    } else setProblem(String(f.reason))
    if (o.status === 'fulfilled') setOverview(o.value)
    if (c.status === 'fulfilled') setStates(Object.fromEntries(c.value.map((p) => [p.id, p.state_key ?? ''])))
  }, [onUnread])

  useEffect(() => {
    void refresh()
    const t = setInterval(refresh, POLL_MS)
    return () => clearInterval(t)
  }, [refresh])

  const cards: HubCard[] = (overview?.printers ?? []).flatMap((p) => openCards(p, states[p.id]))
  const hubWide = (overview?.cards ?? []).filter((c) => c.printerId === null)
  const cardKeys = new Set(cards.filter((c) => c.alertId).map((c) => keyOf(c.printerId ?? '', c.alertId!)))
  const fineKeys = new Set(store.fine.map((f) => f.key))
  const earlierIds = new Set((feed?.earlier ?? []).map((r) => r.id))
  const statusOf = (r: AlertRowView) => rowStatus(r, false, earlierIds.has(r.id))
  const rows = [...(feed?.rows ?? []), ...(feed?.earlier ?? [])].filter((r) => !cardKeys.has(r.id) && !fineKeys.has(r.id))
  const order: Record<BellStatus, number> = { open: 0, seen: 1, fine: 2, dismissed: 2, fixed: 3, earlier: 4 }
  rows.sort((a, b) => order[statusOf(a)] - order[statusOf(b)])

  const clearAll = () => {
    generation.current += 1
    setClearing(true)
    api
      .alertsClear('all')
      .then((o) => setProblem(o.failed.length > 0 ? o.sentence : null))
      .catch((e) => setProblem(String(e)))
      .finally(() => {
        setClearing(false)
        void refresh()
      })
  }
  const nothing = cards.length === 0 && hubWide.length === 0 && store.fine.length === 0 && rows.length === 0

  return (
    <div className="rd rd-popover" role="dialog" aria-label="Alerts" data-testid="bell-popover">
      <div className="rd-row">
        <div className="rd-grow" style={{ fontWeight: 600, fontSize: 17 }}>
          Alerts
        </div>
        <button className="rd-x" aria-label="Close alerts" onClick={onClose}>
          <Icon name="cross" size={14} />
        </button>
      </div>
      <div className="rd-cap" style={{ fontSize: 13, marginTop: 4 }}>
        Open ones first, then newest first. A row keeps its buttons for as long as they still apply.
      </div>
      {problem && (
        <div className="rd-notice bad selectable" style={{ marginTop: 10 }}>
          {problem}
        </div>
      )}
      {nothing && feed && (
        <div style={{ padding: '18px 0 4px' }} data-testid="bell-empty">
          <div style={{ fontWeight: 600 }}>No alerts</div>
          <div className="rd-cap">{feed.emptyMessage ?? 'Anything a printer reports will appear here.'}</div>
        </div>
      )}
      <div style={{ marginTop: 8 }}>
        {[...hubWide, ...cards].map((c) => (
          <div key={c.id} className="rd-li" style={{ display: 'block' }} data-testid={`bell-card-${c.id}`}>
            <div className="rd-row" style={{ alignItems: 'flex-start' }}>
              <div className="rd-grow" style={{ fontWeight: 600, fontSize: 15 }}>
                {c.title}
              </div>
              <Status s="open" />
            </div>
            <div className="rd-cap selectable" style={{ fontSize: 13, marginTop: 4 }}>
              {[parseMs(c.at) !== null ? clock(parseMs(c.at)) : null, c.body].filter(Boolean).join(' · ')}
            </div>
            {c.pictureUrl && <div style={{ marginTop: 6 }}><NoticePicture address={c.pictureUrl} label={c.title} /></div>}
            <CardActions card={c} stateKey={c.printerId ? states[c.printerId] : null} nav={nav} small wide={false} onChanged={() => void refresh()} />
          </div>
        ))}
        {store.fine.map((f) => (
          <div key={f.key} className="rd-li" style={{ display: 'block' }} data-testid={`bell-fine-${f.key}`}>
            <div className="rd-row" style={{ alignItems: 'flex-start' }}>
              <div className="rd-grow" style={{ fontWeight: 600, fontSize: 15 }}>
                {f.printerName}: {f.title}
              </div>
              <Status s={f.kind === 'fine' ? 'fine' : 'dismissed'} />
            </div>
            <div className="rd-cap selectable" style={{ fontSize: 13, marginTop: 4 }} data-testid="bell-fine-words">
              {clock(f.atMs)} ·{' '}
              {f.problem
                ? `The hub could not do that: ${f.problem}`
                : f.gone
                  ? GONE_TEXT
                  : f.kind === 'fine'
                    ? 'You said it’s fine. That check is off for this print only.'
                    : 'You dismissed this.'}
            </div>
            <div className="rd-acts" style={{ marginTop: 10 }}>
              {!f.gone && (
                <button className="rd-btn sm sec" disabled={f.busy} onClick={() => void undoAnswer(f.key).then(() => refresh())} data-testid="bell-undo">
                  {f.busy ? <span className="rd-spin" /> : null}
                  Undo
                </button>
              )}
              <button className="rd-btn sm sec" onClick={() => nav.openCamera(f.printerId)}>
                Look again
              </button>
            </div>
          </div>
        ))}
        {rows.map((r) => {
          const s = statusOf(r)
          const alertId = r.id.slice(r.id.indexOf('|') + 1)
          return (
            <div key={r.id} className="rd-li" style={{ display: 'block' }} data-testid={`bell-row-${r.id}`}>
              <div className="rd-row" style={{ alignItems: 'flex-start' }}>
                <div className="rd-grow" style={{ fontWeight: 600, fontSize: 15 }}>
                  {r.printerName}: {r.title}
                </div>
                <Status s={s} />
              </div>
              <div className="rd-cap selectable" style={{ fontSize: 13, marginTop: 4 }}>
                {[r.whenText ?? r.atText, r.text, s === 'seen' ? 'You saw this; the printer still reports it.' : null].filter(Boolean).join(' · ')}
              </div>
              {/* The print it is about and what to do, as the old Alerts screen showed them (category, printer, file, time and what
                  to do on every alert). */}
              {r.jobName && (
                <div className="rd-cap selectable rd-ell" style={{ fontSize: 13, marginTop: 2 }} title={r.jobName} data-testid="bell-row-file">
                  {r.jobName}
                </div>
              )}
              {r.advice && (s === 'open' || s === 'seen') && (
                <div className="rd-cap selectable" style={{ fontSize: 13, marginTop: 2 }} data-testid="bell-row-advice">
                  {r.advice}
                </div>
              )}
              {(s === 'open' || s === 'seen') && (
                <div className="rd-acts" style={{ marginTop: 10 }}>
                  <button className="rd-btn sm sec" onClick={() => nav.openPrinter(r.printerId)}>
                    Open printer
                  </button>
                  {r.category === 'errorCode' ? (
                    <button className="rd-btn sm sec" onClick={() => void api.needsYouClear(r.printerId).then(refresh).catch((e) => setProblem(String(e)))}>
                      Clear this error
                    </button>
                  ) : (
                    alertId && r.canDismiss && (
                      <button className="rd-btn sm sec" onClick={() => void answerCard({ printerId: r.printerId, printerName: r.printerName, alertId, title: r.title }, 'dismissed').then(refresh)}>
                        Dismiss
                      </button>
                    )
                  )}
                </div>
              )}
            </div>
          )
        })}
      </div>
      {feed?.canClear && (
        <div className="rd-row" style={{ justifyContent: 'flex-end', marginTop: 12 }}>
          <button className="rd-btn sm ghost" disabled={clearing} onClick={clearAll} data-testid="bell-clear-all">
            {clearing ? 'Clearing…' : 'Clear all'}
          </button>
        </div>
      )}
    </div>
  )
}
