// The filament card on a printer's page, and the sheet that corrects a reel (weigh it, or add one). The phone's
// `FilamentLeftRows` and `FilamentCorrectSheet`, placed where `PrinterDetailView` places them: straight after the
// header card.
//
// This file renders and nothing else. Every word and figure is decided in Rust (`filament.rs`). The one rule it
// keeps from the phone: a reel whose level is not known shows NO number (Rust words it "Not known"), and the hub's
// own sentence under each figure is shown whole, never shortened.
//
// A hub without the filament route gives `null` and there is no card. A failed read clears the card rather than
// leaving a stale figure up. After a write the card is read again.
import { useEffect, useRef, useState } from 'react'
import { CONFIRM_TIMEOUT_MS, DIDNT_TAKE, norm, shownColour, stageOf, type PendingColour } from './slotColour'
import { api, message, type AmsView, type FilamentRow, type PaletteColour, type FilamentView, type MaterialSwatch, type SpoolList, type SpoolPresetMade } from './api'

export default function Filament({
  printerId,
  printerName = '',
  stateKey,
  materials = [],
  palette = [],
  ams,
  expectState = '',
}: {
  printerId: string
  /** Named in the "it is in My presets for ..." line after a preset is made from a spool. */
  printerName?: string
  stateKey: string
  /** The swatches the printer reports, decided in Rust (`materials.rs`). */
  materials?: MaterialSwatch[]
  /** Wave 3 (a): the 24 named colours, empty when nothing here can be set. */
  palette?: PaletteColour[]
  /** Wave 3 (b): the AMS humidity lines. */
  ams?: AmsView
  /** The state on screen, sent with a colour change so the hub can refuse if the printer moved on. */
  expectState?: string
}) {
  const [view, setView] = useState<FilamentView | null>(null)
  const [correcting, setCorrecting] = useState<FilamentRow | null>(null)
  // The slot whose fullness answer is on its way, and the hub's refusal for a slot, word for word.
  const [sending, setSending] = useState<number | null>(null)
  const [refused, setRefused] = useState<Record<number, string>>({})

  const answer = (slot: number, fraction: number) => {
    setSending(slot)
    setRefused(({ [slot]: _x, ...rest }) => rest)
    api
      .filamentFullness({ printerId, slot, fraction })
      .then(() => load().then(setView))
      .catch((e) => setRefused((cur) => ({ ...cur, [slot]: message(e) })))
      .finally(() => setSending(null))
  }

  const load = () =>
    api
      .printerFilament(printerId)
      .then((v) => v)
      .catch(() => null)

  // Read again whenever the printer changes state: a finished print is settled by the hub before it answers, which
  // is exactly when a reel's figure changes.
  useEffect(() => {
    let live = true
    void load().then((v) => live && setView(v))
    return () => {
      live = false
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [printerId, stateKey])

  // The phone shows the card when the printer reports any material OR the hub answered about reels.
  // Wave 3 (a): a printer that stores no colour (SV08 Max) has no swatches of its own; the hub's reels give it dots, saved on the hub.
  const swatches = [...materials, ...(view?.hubColours ?? [])]
  const colours = palette.length > 0 ? palette : view?.hubPalette ?? []
  if (!view && materials.length === 0) return null
  return (
    <>
    <div className="card detail-card" data-testid="filament-card">
      <div className="pp-headline">Filament</div>
      {ams && ams.lines.length > 0 && <AmsLines ams={ams} />}
      {swatches.length > 0 && (
        <MaterialsStrip
          swatches={swatches}
          palette={colours}
          printerId={printerId}
          expectState={expectState}
          onHubSaved={() => load().then(setView)}
        />
      )}
      {ams && ams.lines.length === 0 && ams.footnote && (
        <div className="pp-caption muted" data-testid="ams-footnote">{ams.footnote}</div>
      )}
      <div className="lines" style={{ marginTop: 8 }}>
        {(view?.rows ?? []).map((row, i) => (
          <div key={i}>
          <button
            type="button"
            className="choice"
            aria-label={row.spoken}
            onClick={() => setCorrecting(row)}
            style={{ display: 'block' }}
          >
            {row.reel ? (
              <>
                <div className="row-between">
                  <span className="pp-caption-semi">
                    {row.slotLabel && <span className="pp-micro muted">{row.slotLabel} </span>}
                    {row.reel.name}
                  </span>
                  <span className={row.reel.uncertain ? 'pp-caption' : 'pp-caption-semi'} data-tone={row.reel.tone}>
                    {row.reel.uncertain && <span aria-hidden="true">? </span>}
                    {row.reel.headline}
                  </span>
                </div>
                {row.reel.aside && <div className="pp-micro muted">{row.reel.aside}</div>}
                <div className="pp-micro muted">{row.reel.confidenceText}</div>
                <Forecast row={row} />
              </>
            ) : (
              row.offer && (
                <>
                <div className="row-between">
                  <span className="pp-caption muted">
                    {row.slotLabel && <span className="pp-micro">{row.slotLabel} </span>}
                    {row.offer.title}
                    {row.offer.note && ` ${row.offer.note}`}
                  </span>
                  <span className="pp-caption-semi">{row.offer.action}</span>
                </div>
                <Forecast row={row} />
                </>
              )
            )}
          </button>
          {row.fullness && (
            <div className="pp-caption" data-testid={`fullness-${row.fullness.slot}`} style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', padding: '2px 0 6px' }}>
              <span className="muted">{row.fullness.question}</span>
              {row.fullness.choices.map((c) => (
                <button
                  key={c.fraction}
                  type="button"
                  className="secondary"
                  style={{ padding: '2px 12px', minHeight: 0 }}
                  disabled={sending === row.fullness!.slot}
                  data-testid={`fullness-${row.fullness!.slot}-${c.fraction}`}
                  aria-label={`${row.fullness!.question} ${c.label}`}
                  onClick={() => answer(row.fullness!.slot, c.fraction)}
                >
                  {c.label}
                </button>
              ))}
              {refused[row.fullness.slot] && (
                <div className="notice bad pp-caption selectable" role="alert" style={{ flexBasis: '100%' }}>
                  {refused[row.fullness.slot]}
                </div>
              )}
            </div>
          )}
          </div>
        ))}
      </div>
      {correcting && (
        <CorrectSheet
          printerId={printerId}
          row={correcting}
          onClose={() => setCorrecting(null)}
          onDone={() => {
            setCorrecting(null)
            void load().then(setView)
          }}
        />
      )}
    </div>
    <Spools printerId={printerId} printerName={printerName} />
    </>
  )
}

/** The AMS humidity header lines (wave 3 b). Rust wrote every word; amber with "damp" only when Rust says it is over its limit. */
function AmsLines({ ams }: { ams: AmsView }) {
  return (
    <div data-testid="ams-lines" style={{ marginBottom: 6 }}>
      {ams.lines.map((l) => (
        <div key={l.unit} className="pp-caption" data-testid={`ams-line-${l.unit}`} data-damp={l.damp ? 'true' : 'false'} aria-label={l.spoken}>
          <span className={l.damp ? 'bad-text' : undefined} style={l.damp ? { color: 'var(--amber, #c77d00)', fontWeight: 600 } : undefined}>
            {l.text}
            {l.damp && ' · damp'}
          </span>
          {l.drying && <span className="muted"> · {l.drying}</span>}
          {l.note && <span className="muted"> {l.note}</span>}
        </div>
      ))}
      {ams.footnote && (
        <div className="pp-micro muted" data-testid="ams-footnote">{ams.footnote}</div>
      )}
    </div>
  )
}

/** Wave 3 (d): run-out and usual-rate words under a reel's figure. Nothing when the hub has no honest forecast. */
function Forecast({ row }: { row: FilamentRow }) {
  if (!row.forecast || row.forecast.length === 0) return null
  return (
    <>
      {row.forecast.map((f, i) => (
        <div
          key={i}
          className="pp-micro"
          data-testid="reel-forecast"
          data-tone={f.tone}
          title={f.basis ?? undefined}
          style={f.tone === 'warning' ? { color: 'var(--amber, #c77d00)', fontWeight: 600 } : undefined}
        >
          {f.tone === 'quiet' ? <span className="muted">{f.text}</span> : f.text}
        </div>
      ))}
    </>
  )
}

/**
 * The phone's `MaterialsStrip`: a dot per loaded material, the slot in use ringed. Rust decided every word and whether a dot may be
 * tapped. A tappable dot opens the colour popover (wave 3 a); the colour shows at once with "Saving...", the printer's next report
 * is the proof, and ten seconds without it puts the old colour back (slotColour.ts).
 */
export function MaterialsStrip({
  swatches,
  palette = [],
  printerId = '',
  expectState = '',
  onHubSaved,
}: {
  swatches: MaterialSwatch[]
  palette?: PaletteColour[]
  printerId?: string
  expectState?: string
  /** Called after the hub saved a colour on its own record; read the card again so the new colour is the one shown. */
  onHubSaved?: () => Promise<unknown>
}) {
  const [open, setOpen] = useState<string | null>(null)
  const [asking, setAsking] = useState<{ slot: string; hex: string } | null>(null)
  const [pending, setPending] = useState<Record<string, PendingColour>>({})
  const [failed, setFailed] = useState<Record<string, string>>({})
  const [now, setNow] = useState(() => Date.now())
  const timers = useRef<Record<string, ReturnType<typeof setTimeout>>>({})

  const reported = (slot: string) => swatches.find((m) => (m.slot ?? '') === slot)?.colour
  // The printer's own report landing clears a pending colour; a timer flips the rest to failed at ten seconds.
  useEffect(() => {
    for (const [slot, p] of Object.entries(pending)) {
      if (norm(reported(slot)) === norm(p.hex)) {
        clearTimeout(timers.current[slot])
        setPending((cur) => {
          const { [slot]: _gone, ...rest } = cur
          return rest
        })
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [swatches])
  useEffect(() => () => Object.values(timers.current).forEach(clearTimeout), [])

  const send = (m: MaterialSwatch, hex: string, confirmed: boolean) => {
    const slot = m.slot ?? ''
    const was = m.colour
    const started = Date.now()
    setNow(started)
    setOpen(null)
    setAsking(null)
    setFailed(({ [slot]: _x, ...rest }) => rest)
    setPending((cur) => ({ ...cur, [slot]: { slot, hex, was, startedAt: started } }))
    clearTimeout(timers.current[slot])
    const fail = (text: string) => {
      clearTimeout(timers.current[slot])
      setPending(({ [slot]: _x, ...rest }) => rest)
      setFailed((cur) => ({ ...cur, [slot]: text }))
    }
    if (m.savesInHub) {
      // Saved on the hub's own record: the hub's answer IS the proof, nothing goes to the printer, so there is no ten-second wait for
      // the printer's report and no mid-print question. A refusal comes back in the hub's own words.
      api
        .saveReelColour(printerId, Number(slot), hex)
        .then(() => (onHubSaved ? onHubSaved() : undefined))
        .then(() => setPending(({ [slot]: _x, ...rest }) => rest))
        .catch((e) => fail(message(e)))
      return
    }
    timers.current[slot] = setTimeout(() => {
      setNow(Date.now())
      setPending((cur) => {
        if (!cur[slot]) return cur
        setFailed((f) => ({ ...f, [slot]: DIDNT_TAKE }))
        const { [slot]: _x, ...rest } = cur
        return rest
      })
    }, CONFIRM_TIMEOUT_MS)
    api
      .printerCommand(printerId, expectState, { kind: 'slotColour', slot: Number(slot), colourHex: hex }, null, confirmed)
      .then((o) => {
        if (o.kind === 'sent') return
        // The hub said no (or wanted a card this app did not ask for): nothing was sent, so the old colour comes straight back.
        fail(o.kind === 'needsConfirm' ? `${o.card.title}. ${o.card.whatHappens}`.trim() : o.message)
      })
      .catch((e) => fail(message(e)))
  }

  const choose = (m: MaterialSwatch, hex: string) => {
    if (m.midPrintConfirm && !m.savesInHub) setAsking({ slot: m.slot ?? '', hex })
    else send(m, hex, false)
  }

  return (
    // Above six swatches (the H3C's AMS 3H holds nine) the strip becomes an even grid so nothing is squeezed; six or fewer
    // draw exactly as before.
    <div className={swatches.length > 6 ? 'materials-strip materials-grid' : 'materials-strip'} data-testid="materials-strip">
      {swatches.map((m, i) => {
        const slot = m.slot ?? ''
        const p = pending[slot]
        const stage = p ? stageOf(p, m.colour, now) : null
        const colour = shownColour(m.colour, p, stage === 'done' ? 'done' : p ? 'saving' : null)
        const dot = (
          <>
            <span className={`material-dot${m.unconfirmed ? ' hatched' : ''}`} style={{ background: colour }} />
            {p && <span className="spinner" data-testid={`swatch-saving-${slot}`} aria-hidden="true" />}
            {m.text && <span className="pp-caption material-text">{m.text}</span>}
            {m.low && <span className="pp-caption-semi material-low">{m.low}</span>}
          </>
        )
        const plain = !m.settable && !p
        if (plain)
          return (
            <span key={i} className="material" role="img" aria-label={m.spoken} data-active={m.active ? 'true' : 'false'}>
              {dot}
            </span>
          )
        return (
          <span key={i} className="material-wrap" style={{ position: 'relative' }}>
            {m.settable ? (
              <button
                type="button"
                className="material linklike"
                data-testid={`swatch-set-${slot}`}
                data-active={m.active ? 'true' : 'false'}
                aria-label={`${m.place}, ${m.colourName ?? 'colour'}${m.unconfirmed ? ', colour typed in' : ''}. Click to change the colour.`}
                onClick={() => setOpen(open === slot ? null : slot)}
                style={{ background: 'none', border: 0, padding: 0, cursor: 'pointer' }}
              >
                {dot}
              </button>
            ) : (
              <span className="material" role="img" aria-label={m.spoken} data-active={m.active ? 'true' : 'false'}>
                {dot}
              </span>
            )}
            {p && (
              <span className="pp-micro muted" data-testid={`swatch-saving-text-${slot}`}>
                Saving…
              </span>
            )}
            {open === slot && m.settable && (
              <ColourPopover
                m={m}
                palette={palette}
                asking={asking?.slot === slot ? asking : null}
                onPick={(hex) => choose(m, hex)}
                onYes={() => asking && send(m, asking.hex, true)}
                onNo={() => setAsking(null)}
                onClose={() => {
                  setOpen(null)
                  setAsking(null)
                }}
              />
            )}
          </span>
        )
      })}
      {swatches.some((m) => m.unconfirmed) && (
        <span className="pp-caption material-note" data-testid="materials-typed-in" style={{ flexBasis: '100%', gridColumn: '1 / -1' }}>
          Hatched: colour typed in, not read from the reel.
        </span>
      )}
      {swatches.some((m) => m.unverified) && (
        <span className="pp-caption material-note" data-testid="materials-unverified" style={{ flexBasis: '100%', gridColumn: '1 / -1' }}>
          Not confirmed yet: the printer has not reported this reel itself.
        </span>
      )}
      {swatches.map((m) => {
        const slot = m.slot ?? ''
        const text = failed[slot]
        if (!m.runsOut && !m.notSettableWhy && !text) return null
        return (
          <span key={`n${slot}`} style={{ flexBasis: '100%', gridColumn: '1 / -1' }}>
            {m.runsOut && (
              <span className="pp-caption" data-testid={`runs-out-${slot}`} style={{ color: 'var(--amber, #c77d00)', fontWeight: 600, display: 'block' }}>
                {m.place}: {m.runsOut}
              </span>
            )}
            {m.notSettableWhy && (
              <span className="pp-caption muted" data-testid={`not-settable-${slot}`} style={{ display: 'block' }}>
                {m.place}: {m.notSettableWhy}
              </span>
            )}
            {text && (
              <span className="pp-caption bad-text" role="status" data-testid={`swatch-failed-${slot}`} style={{ display: 'block' }}>
                {text}{' '}
                {m.settable && pending[slot] === undefined && (
                  <button type="button" className="secondary" data-testid={`swatch-retry-${slot}`} onClick={() => setOpen(slot)}>
                    Try again
                  </button>
                )}
              </span>
            )}
          </span>
        )
      })}
    </div>
  )
}

/** The colour popover: the 24 named colours, "Same as another reel", and an exact colour. Mid-print it asks first, in the hub's words. */
function ColourPopover({
  m,
  palette,
  asking,
  onPick,
  onYes,
  onNo,
  onClose,
}: {
  m: MaterialSwatch
  palette: PaletteColour[]
  asking: { slot: string; hex: string } | null
  onPick: (hex: string) => void
  onYes: () => void
  onNo: () => void
  onClose: () => void
}) {
  const [exact, setExact] = useState(m.colour)
  if (asking) {
    return (
      <div className="card colour-popover" role="dialog" aria-label={`Colour of ${m.place}`} data-testid="colour-popover" style={popoverStyle}>
        <p className="pp-body selectable" data-testid="colour-confirm">{m.midPrintConfirm}</p>
        <div className="ctl-buttons">
          <button className="primary" data-testid="colour-confirm-yes" onClick={onYes}>Change it</button>
          <button className="secondary" data-testid="colour-confirm-no" onClick={onNo}>Not now</button>
        </div>
      </div>
    )
  }
  return (
    <div className="card colour-popover" role="dialog" aria-label={`Colour of ${m.place}`} data-testid="colour-popover" style={popoverStyle}>
      <div className="row-between">
        <div className="pp-headline">Colour of {m.place}</div>
        <button className="secondary" onClick={onClose}>Close</button>
      </div>
      <div className="pp-caption muted" data-testid="colour-now">
        Now: {m.colourName}
        {m.unconfirmed ? ' (typed in)' : ''}
      </div>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(6, 1fr)', gap: 8, marginTop: 8 }}>
        {palette.map((c) => (
          <button
            key={c.name}
            type="button"
            data-testid={`colour-${c.name}`}
            aria-label={c.name}
            title={c.name}
            onClick={() => onPick(c.hex)}
            style={{ background: 'none', border: 0, padding: 0, cursor: 'pointer', textAlign: 'center' }}
          >
            <span className="material-dot" style={{ background: c.hex, display: 'inline-block', width: 28, height: 28, borderRadius: 14, outline: norm(c.hex) === norm(m.colour) ? '2px solid currentColor' : 'none' }} />
            <span className="pp-micro" style={{ display: 'block' }}>{c.name}</span>
          </button>
        ))}
      </div>
      {m.colourNote && (
        <div className="pp-caption muted" data-testid="colour-note" style={{ marginTop: 8 }}>
          {m.colourNote}
        </div>
      )}
      {m.sameAs && m.sameAs.length > 0 && (
        <div style={{ marginTop: 10 }} data-testid="colour-same-as">
          <div className="pp-caption-semi">Same as another reel</div>
          <div style={{ display: 'flex', gap: 8, marginTop: 4 }}>
            {m.sameAs.map((hex) => (
              <button key={hex} type="button" aria-label={`Same as ${hex}`} onClick={() => onPick(hex)} style={{ background: 'none', border: 0, padding: 0, cursor: 'pointer' }}>
                <span className="material-dot" style={{ background: hex, display: 'inline-block', width: 28, height: 28, borderRadius: 14 }} />
              </button>
            ))}
          </div>
        </div>
      )}
      <div style={{ marginTop: 10 }}>
        <div className="pp-caption-semi">Exact colour</div>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginTop: 4 }}>
          <input type="color" aria-label="Exact colour" data-testid="colour-exact" value={exact.toLowerCase()} onChange={(e) => setExact(e.target.value)} />
          <button type="button" className="secondary" data-testid="colour-exact-use" onClick={() => onPick(exact)}>Use this colour</button>
        </div>
      </div>
    </div>
  )
}

const popoverStyle: React.CSSProperties = { position: 'absolute', zIndex: 20, top: '100%', left: 0, width: 340, padding: 12 }

function CorrectSheet({
  printerId,
  row,
  onClose,
  onDone,
}: {
  printerId: string
  row: FilamentRow
  onClose: () => void
  onDone: () => void
}) {
  const s = row.sheet
  const [grams, setGrams] = useState('')
  const [material, setMaterial] = useState('')
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<string | null>(null)
  const weighing = s.reelId !== null
  const ready = weighing ? grams.trim() !== '' : material.trim() !== ''

  const save = () => {
    setBusy(true)
    setFailure(null)
    const done = weighing
      ? api.filamentWeigh(s.reelId as string, grams)
      : api.filamentAddReel(printerId, s.slot, material, grams)
    done
      .then(onDone)
      .catch((e) => {
        setFailure(message(e))
        setBusy(false)
      })
  }

  return (
    <div className="sheet-back" role="dialog" aria-modal="true" aria-label={s.title} data-testid="filament-sheet">
      <div className="sheet">
        <div className="row-between">
          <h2 className="pp-title" style={{ margin: 0 }}>
            {s.title}
          </h2>
          <button className="secondary" onClick={onClose}>
            Close
          </button>
        </div>
        {weighing && (
          <div style={{ marginTop: 14 }}>
            <div className="pp-headline selectable">{s.reelName}</div>
            <div className="pp-body">{s.headline}</div>
            <div className="pp-caption muted selectable">{s.confidenceText}</div>
          </div>
        )}
        <div style={{ marginTop: 14 }}>
          <div className="pp-caption-semi">{s.heading}</div>
          <div className="pp-micro muted">{s.intro}</div>
          {!weighing && (
            <input
              type="text"
              aria-label={s.materialLabel ?? 'Material'}
              placeholder={s.materialLabel ?? ''}
              value={material}
              onChange={(e) => setMaterial(e.target.value)}
              style={{ marginTop: 8, width: '100%' }}
            />
          )}
          <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginTop: 8 }}>
            <input
              type="text"
              inputMode="decimal"
              aria-label={s.gramsLabel}
              placeholder={s.gramsLabel}
              value={grams}
              onChange={(e) => setGrams(e.target.value)}
              style={{ flex: 1 }}
            />
            <span className="pp-body muted">g</span>
          </div>
          {s.gramsNote && <div className="pp-micro muted">{s.gramsNote}</div>}
          <button style={{ marginTop: 12 }} disabled={busy || !ready} onClick={save}>
            {busy ? s.busyButton : s.button}
          </button>
        </div>
        {failure && (
          <div className="notice bad pp-body selectable" role="alert" style={{ marginTop: 14 }}>
            {failure}
          </div>
        )}
      </div>
    </div>
  )
}

/**
 * The printer's Spoolman spools, each with "Make a preset" (`spool_preset.rs`). Drawn ONLY when the hub says the printer has
 * Spoolman and spools: most printers never will, and an empty heading would be noise. The button is the hub's offer; where it
 * offered none, its reason is shown instead. Pressing it is the one write: a preset in the hub's My presets.
 */
export function Spools({ printerId, printerName }: { printerId: string; printerName: string }) {
  const [list, setList] = useState<SpoolList | null>(null)
  const [busy, setBusy] = useState<number | null>(null)
  const [made, setMade] = useState<{ id: number; result: SpoolPresetMade } | null>(null)
  const [failure, setFailure] = useState<{ id: number; text: string } | null>(null)
  const read = () => api.spoolmanSpools(printerId).catch(() => null)
  useEffect(() => {
    let live = true
    setMade(null)
    setFailure(null)
    void read().then((l) => live && setList(l))
    return () => {
      live = false
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [printerId])
  if (!list) return null
  const make = (id: number) => {
    setBusy(id)
    setFailure(null)
    api
      .spoolMakePreset(printerId, printerName, id)
      .then((result) => {
        setMade({ id, result })
        // The hub now names the preset on the spool: read the list again so the button says "Update".
        return read().then((l) => l && setList(l))
      })
      .catch((e) => setFailure({ id, text: message(e) }))
      .finally(() => setBusy(null))
  }
  return (
    <div className="card detail-card" data-testid="spoolman-card">
      <div className="pp-headline">{list.heading}</div>
      {list.note && <div className="pp-caption muted selectable">{list.note}</div>}
      <div className="lines" style={{ marginTop: 8 }}>
        {list.spools.map((sp) => (
          <div key={sp.id} className="stack" data-testid={`spool-${sp.id}`} style={{ gap: 4, paddingBottom: 8 }}>
            <div className="row-between">
              <span style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                {sp.colour && <span className="swatch" style={{ background: sp.colour, width: 14, height: 14 }} aria-hidden="true" />}
                <span>
                  <span className="pp-body-medium selectable">{sp.title}</span>
                  <br />
                  <span className="pp-caption muted">{sp.subtitle}</span>
                </span>
              </span>
              {sp.button && (
                <button className="secondary" disabled={busy !== null} onClick={() => make(sp.id)} data-testid={`spool-make-${sp.id}`}>
                  {busy === sp.id ? 'Making…' : sp.button}
                </button>
              )}
            </div>
            {sp.presetName && <div className="pp-caption muted selectable">{sp.presetName}</div>}
            {sp.whyNot && <div className="pp-caption muted selectable" data-testid={`spool-why-${sp.id}`}>{sp.whyNot}</div>}
            {failure?.id === sp.id && (
              <div className="notice bad pp-caption selectable" role="alert">
                {failure.text}
              </div>
            )}
            {made?.id === sp.id && (
              <div className="notice good" data-testid={`spool-made-${sp.id}`}>
                <div className="pp-caption-semi">{made.result.title}: {made.result.name}</div>
                {made.result.basedOn && <div className="pp-caption muted">{made.result.basedOn}</div>}
                {made.result.set.map((l, i) => (
                  <div key={`s${i}`} className="pp-caption selectable">{l}</div>
                ))}
                {made.result.notes.map((n, i) => (
                  <div key={`n${i}`} className="pp-caption selectable">{n}</div>
                ))}
                <div className="pp-caption muted">{made.result.whereText}</div>
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  )
}
