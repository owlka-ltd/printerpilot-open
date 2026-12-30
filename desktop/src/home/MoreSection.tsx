// MORE (mac-04 right column; phone-04b). One list, each row opening the existing screen for it: files on the printer,
// bed mesh, calibration, macros, console, charts, config, printer settings, remove. Everything the old long printer
// page showed is reachable from here (pinned by home/__tests__/printer-page.test.tsx).
import { useState, type ReactNode } from 'react'
import { AbilitiesSheet } from '../PrinterDetail'
import ConsoleRow from '../Console'
import Calibration from '../Calibration'
import PrinterManage from '../PrinterManage'
import PrinterSource from '../PrinterSource'
import PrintTools from '../PrintTools'
import StartScreen, { PrinterFiles } from '../StartScreen'
import { BedMeshSection, MacrosSection, SystemSection, TempExtras, TempGraphSection } from '../PrinterPanels'
import type { PanelPrinter, PrinterDetail, StartFrom } from '../api'
import { Icon, type IconName } from './icons'
import { isActive } from './locks'
import { useControlsView } from './ControlSection'
import { Confirm, PressEnding, usePress } from './Press'

type Panel = 'files' | 'mesh' | 'calibration' | 'macros' | 'console' | 'charts' | 'config' | 'settings' | 'remove' | null

function Row({ icon, title, sub, locked, danger, onOpen, testId }: { icon: IconName; title: string; sub?: string | null; locked?: boolean; danger?: boolean; onOpen: () => void; testId: string }) {
  return (
    <button className="rd-li" onClick={onOpen} data-testid={testId}>
      <span className="rd-li-ic">
        <Icon name={icon} size={18} />
      </span>
      <span className="rd-grow">
        <div className="ti" style={danger ? { color: 'var(--danger)' } : undefined}>
          {title}
        </div>
        {sub && <div className="su">{sub}</div>}
      </span>
      <span style={{ color: '#9aa29d' }}>
        <Icon name={locked ? 'lock' : 'chevron'} size={17} />
      </span>
    </button>
  )
}

/** A panel opened from More: the existing screen, full width, with a way back. */
function Panel({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  return (
    <div className="rd-scrim" onClick={onClose}>
      <div className="rd-dialog" role="dialog" aria-modal="true" aria-label={title} onClick={(e) => e.stopPropagation()} style={{ width: 760 }} data-testid={`more-panel`}>
        <div className="rd-row" style={{ marginBottom: 12 }}>
          <h2 className="rd-grow">{title}</h2>
          <button className="rd-x" aria-label="Close" onClick={onClose} data-testid="more-close">
            <Icon name="cross" size={14} />
          </button>
        </div>
        <div className="detail" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>{children}</div>
      </div>
    </div>
  )
}

export default function MoreSection({
  printerId,
  d,
  info,
  stateKey,
  openSettings,
  onRemoved,
  onChanged,
}: {
  printerId: string
  d: PrinterDetail | null
  info: PanelPrinter | null
  stateKey: string
  openSettings?: boolean
  onRemoved: () => void
  onChanged: () => void
}) {
  const [panel, setPanel] = useState<Panel>(openSettings ? 'settings' : null)
  const [starting, setStarting] = useState<StartFrom | null>(null)
  const [consoleSignal, setConsoleSignal] = useState(0)
  const [showSource, setShowSource] = useState(false)
  const [abilities, setAbilities] = useState(false)
  const [calibrateAsk, setCalibrateAsk] = useState<{ kind: string; title: string; question: string; detail: string } | null>(null)
  const controls = useControlsView(printerId)
  const press = usePress(printerId, controls.view?.expectState ?? stateKey, onChanged)
  const active = isActive(stateKey)
  const name = d?.name ?? info?.name ?? ''
  const close = () => setPanel(null)

  if (showSource && info) return <PrinterSource printerId={printerId} printerName={info.name} onClose={() => setShowSource(false)} />

  return (
    <div data-testid="more-section">
      <div className="rd-card" style={{ padding: '18px 20px' }}>
        <Row icon="file" title="Files on this printer" sub="Search, print, delete, layers" onOpen={() => setPanel('files')} testId="more-files" />
        <Row icon="grid" title="Bed mesh" sub="See the bed's shape, measure again" onOpen={() => setPanel('mesh')} testId="more-mesh" />
        <Row icon="ruler" title="Calibration" sub={active ? 'Locked while printing' : 'Measure the bed, tune the printer, print a test'} locked={active} onOpen={() => setPanel('calibration')} testId="more-calibration" />
        <Row icon="bolt" title="Macros" sub="The printer's own commands" onOpen={() => setPanel('macros')} testId="more-macros" />
        <Row icon="console" title="Console" sub="Send a command yourself" onOpen={() => setPanel('console')} testId="more-console" />
        <Row icon="chart" title="Charts" sub="Temperatures and speed" onOpen={() => setPanel('charts')} testId="more-charts" />
        <Row icon="pencil" title="Config" sub={active ? 'View · saving is locked while printing' : 'View the printer’s config files'} locked={active} onOpen={() => setShowSource(true)} testId="more-config" />
        <Row icon="settings" title="Printer settings" sub="Name, colour, address, cameras, what it can do" onOpen={() => setPanel('settings')} testId="more-settings" />
        <Row icon="trash" title="Remove this printer" danger onOpen={() => setPanel('remove')} testId="more-remove" />
      </div>

      {panel === 'files' && (
        <Panel title="Files on this printer" onClose={close}>
          <PrinterFiles printerId={printerId} stateKey={d?.stateLabel ?? stateKey} info={info} onStart={setStarting} />
        </Panel>
      )}
      {panel === 'mesh' && (
        <Panel title="Bed mesh" onClose={close}>
          <BedMeshSection printerId={printerId} info={info} />
        </Panel>
      )}
      {panel === 'calibration' && (
        <Panel title="Calibration" onClose={close}>
          {active ? (
            <div className="rd-notice plain">Calibration moves the head and heats the bed, so it waits until the print is finished. The lock row in Control lets one command through if you need it now.</div>
          ) : (
            <>
              {(controls.view?.calibrations ?? []).length > 0 && (
                <div className="rd-card">
                  {controls.view!.calibrations.map((c) => (
                    <div key={c.kind} className="rd-kv">
                      <span>
                        <div style={{ fontWeight: 600 }}>{c.title}</div>
                        <div className="rd-cap">{c.detail}</div>
                      </span>
                      <button className="rd-btn sm" onClick={() => setCalibrateAsk(c)}>
                        Run
                      </button>
                    </div>
                  ))}
                </div>
              )}
              <PressEnding p={press} />
              <Calibration printerId={printerId} printerName={name} onClose={close} />
            </>
          )}
        </Panel>
      )}
      {panel === 'macros' && (
        <Panel title="Macros" onClose={close}>
          <MacrosSection
            printerId={printerId}
            info={info}
            onOpenConsole={() => {
              setPanel('console')
              setConsoleSignal((n) => n + 1)
            }}
            onOpenSource={() => setShowSource(true)}
          />
        </Panel>
      )}
      {panel === 'console' && (
        <Panel title="Console" onClose={close}>
          <ConsoleRow printerId={printerId} openSignal={consoleSignal} />
        </Panel>
      )}
      {panel === 'charts' && (
        <Panel title="Charts" onClose={close}>
          <TempGraphSection printerId={printerId} info={info} />
          {d && d.charts.length === 0 && d.chartsNote && <div className="rd-cap selectable">{d.chartsNote}</div>}
          {d && d.temps.length > 0 && (
            <div className="rd-card">
              {d.temps.map((t) => (
                <div className="rd-kv" key={t.label}>
                  <span>{t.label}</span>
                  <span>{t.text}</span>
                </div>
              ))}
              <TempExtras printerId={printerId} info={info} />
            </div>
          )}
        </Panel>
      )}
      {panel === 'settings' && (
        <Panel title="Printer settings" onClose={close}>
          {d?.abilities && (
            <div className="rd-row">
              <span className="rd-cap">What this printer can do from here:</span>
              <button className="rd-btn sm sec" onClick={() => setAbilities(true)} data-testid="tier-chip">
                {d.abilities.chip.word}
              </button>
            </div>
          )}
          <PrinterManage printerId={printerId} onRemoved={onRemoved} />
          <PrintTools tools={d?.printTools} />
          <SystemSection printerId={printerId} info={info} />
          {d && (
            <div className="rd-card">
              <div className="rd-h3">Alerts the printer reports</div>
              {d.alerts.length === 0 ? (
                <div className="rd-cap" style={{ marginTop: 6 }}>The printer has no alerts.</div>
              ) : (
                d.alerts.map((a, i) => (
                  <div className="rd-kv" key={i}>
                    <span className="selectable">{a.text}</span>
                    <span className="rd-cap">{a.atText ?? a.levelWord}</span>
                  </div>
                ))
              )}
            </div>
          )}
        </Panel>
      )}
      {panel === 'remove' && (
        <Panel title="Remove this printer" onClose={close}>
          <PrinterManage printerId={printerId} onRemoved={onRemoved} />
        </Panel>
      )}
      {abilities && d?.abilities && <AbilitiesSheet a={d.abilities} onClose={() => setAbilities(false)} />}
      {starting && <StartScreen from={starting} onClose={() => setStarting(null)} onDone={onChanged} />}
      {calibrateAsk && (
        <Confirm
          title={calibrateAsk.question}
          body={calibrateAsk.detail}
          yes="Run"
          no="Cancel"
          danger={false}
          onNo={() => setCalibrateAsk(null)}
          onYes={() => {
            const k = calibrateAsk.kind
            setCalibrateAsk(null)
            void press.send('other', { kind: 'command', request: { kind: 'calibrate', calibration: k } })
          }}
        />
      )}
    </div>
  )
}
