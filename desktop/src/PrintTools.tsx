// THE PRINTTOOLS CARD: what a multi-tool Bambu (the H3C, nine tools) reports for each tool. Read-only; every word is decided
// in Rust (`print_tools.rs`), including "—" for a temperature the printer did not report (never 0) and "No reading yet".
// Nine tools are laid out as a grid of small tiles so none is cramped.

import type { PrintToolRow } from './api'
import { TraySwatch } from './TrayPicker'

export default function PrintTools({ tools }: { tools: PrintToolRow[] | undefined }) {
  if (!tools || tools.length === 0) return null
  return (
    <div className="card detail-card" data-testid="printtools-card">
      <div className="pp-headline">PrintTools</div>
      <div className="printtools-grid" style={{ marginTop: 8 }}>
        {tools.map((t) => (
          <div className="printtool-tile" key={t.index} data-testid={`printtool-${t.index}`}>
            <div className="row-between">
              <span className="pp-caption-semi">{t.label}</span>
              <TraySwatch hex={t.colourHex} />
            </div>
            {t.place && <div className="pp-micro muted">{t.place}</div>}
            <div className="pp-body">{t.temps}</div>
            {t.nozzle && <div className="pp-micro muted">{t.nozzle}</div>}
            {t.purpose && <div className="pp-micro">{t.purpose}</div>}
            {t.note && <div className="pp-micro muted">{t.note}</div>}
          </div>
        ))}
      </div>
    </div>
  )
}
