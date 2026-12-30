// "Macros and settings" and the tier chip's sheet. Rust decides every word (`printer_source.rs`, `abilities.rs`, tested there);
// this pins what the screens DO with them: secrets stay off until switched on, the assistant switch is a separate one that
// goes away with the first, one fetch happens only on the button, and the chip opens the sheet.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

type Call = { cmd: string; args: Record<string, unknown> }
const calls: Call[] = []

const secrets = (show: boolean, share: boolean) => ({
  show,
  showLabel: 'Show passwords and keys too',
  showNote: 'This only shows them on this screen. The assistant does not see them.',
  shareOffered: show,
  share: share && show,
  shareLabel: 'Let the assistant see them too',
  shareNote:
    share && show
      ? 'The assistant will be sent these values with your next question, and it runs in the cloud.'
      : 'Off: your questions are answered with the values still hidden.',
})
const vendor = (downloaded: { repo: string; path: string; line: string }[] = []) => ({
  heading: "The maker's firmware",
  intro: 'This is open source. Nothing is downloaded unless you ask for a file.',
  repos: [{ id: 'sovol', name: 'Sovol3d/SV08', line: "Sovol's Klipper (GPL-3.0)" }],
  repoId: 'sovol',
  placeholder: 'File to download, e.g. klippy/extras/purifier.py',
  button: 'Download this file',
  downloaded,
})
const screenFor = (show: boolean, share: boolean) => ({
  title: 'Macros and settings',
  none: null,
  macros: {
    heading: 'Macros on SV08 Max (1)',
    rows: [
      {
        name: 'resume',
        subtitle: 'Resume the print',
        description: 'Resume the print',
        renamedNote: "This macro runs instead of Klipper's RESUME_BASE.",
        gcode: 'RESUME_BASE\nG28 Z',
        variablesHeading: 'Its variables',
        variables: ['state: idle'],
      },
    ],
    note: show ? null : '1 value is hidden: api_key in macro resume.',
  },
  files: { heading: 'Config files', paths: ['printer.cfg'] },
  vendor: vendor(),
  secrets: secrets(show, share),
  ask: { title: 'Ask why it did something', suggestions: ['Why did it home Z when I resumed?', 'What does my pause macro do?'] },
})

let askFails = false
let noMacros = false
let failNextRead = false
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: Record<string, unknown>) => {
    calls.push({ cmd, args })
    if (cmd === 'printer_source' && failNextRead) {
      failNextRead = false
      throw new Error('The hub did not answer.')
    }
    if (cmd === 'printer_source')
      return noMacros
        ? { title: 'Macros and settings', none: { title: "This printer can't show that", message: 'A1 has no macros the hub can read.' }, macros: null, files: null, vendor: null, secrets: secrets(false, false), ask: null }
        : screenFor(args.showSecrets as boolean, args.shareWithAssistant as boolean)
    if (cmd === 'printer_ask_why') {
      if (askFails) throw new Error('No AI is set up on this hub.')
      return { answered: true, answer: 'It homes Z first.', facts: ['macro resume: G28 Z'], footer: 'Nothing was changed.' }
    }
    if (cmd === 'printer_source_secrets') return secrets(args.show as boolean, args.share as boolean)
    if (cmd === 'printer_config_file') return { path: args.path, note: null, text: args.showSecrets ? 'api_key: s3cret' : 'api_key: [hidden]', problem: null }
    if (cmd === 'printer_source_fetch')
      return {
        file: { path: 'klippy/extras/purifier.py', cite: 'Sovol3d/SV08 at 0123456', licence: 'GPL-3.0', url: 'u', text: '# purifier', fetchedLine: 'Downloaded just now.' },
        vendor: vendor([{ repo: 'sovol', path: 'klippy/extras/purifier.py', line: 'Downloaded: klippy/extras/purifier.py at 0123456' }]),
      }
    throw new Error(`unexpected command ${cmd}`)
  },
}))

import PrinterSource from '../PrinterSource'
import { AbilitiesSheet } from '../PrinterDetail'

beforeEach(() => {
  calls.length = 0
  noMacros = false
  failNextRead = false
  askFails = false
})
afterEach(() => cleanup())

const reads = () => calls.filter((c) => c.cmd === 'printer_source')
const last = <T,>(xs: T[]): T => xs[xs.length - 1]
const draw = () => render(<PrinterSource printerId="sv08" printerName="SV08 Max" onClose={() => {}} />)

describe('the macros and settings screen', () => {
  // MUTATION: start with showSecrets true -> red.
  it('opens with the secrets hidden, says what the hub hid, and offers no assistant switch', async () => {
    draw()
    await screen.findByText('Macros on SV08 Max (1)')
    expect(reads()[0].args).toMatchObject({ printerId: 'sv08', showSecrets: false, shareWithAssistant: false })
    expect(screen.getByTestId('hidden-note').textContent).toBe('1 value is hidden: api_key in macro resume.')
    expect(screen.queryByText('Let the assistant see them too')).toBeNull()
    expect(calls.every((c) => c.cmd === 'printer_source')).toBe(true)
  })

  // MUTATION: offer the second switch while the first is off, or send share=true with show=false -> red.
  it('offers the assistant switch only while the values are shown, and withdraws it when they are hidden again', async () => {
    draw()
    await screen.findByText('Macros on SV08 Max (1)')
    fireEvent.click(screen.getByLabelText('Show passwords and keys too'))
    const share = await screen.findByLabelText('Let the assistant see them too')
    expect((share as HTMLInputElement).checked).toBe(false)
    expect(screen.getByText('Off: your questions are answered with the values still hidden.')).toBeTruthy()
    fireEvent.click(share)
    await screen.findByText('The assistant will be sent these values with your next question, and it runs in the cloud.')
    fireEvent.click(screen.getByLabelText('Show passwords and keys too'))
    await waitFor(() => expect(last(reads()).args).toMatchObject({ showSecrets: false, shareWithAssistant: false }))
    await screen.findByText('Macros on SV08 Max (1)')
    expect(screen.queryByLabelText('Let the assistant see them too')).toBeNull()
  })

  const ask = async (q: string) => {
    fireEvent.change(screen.getByTestId('ask-why-field'), { target: { value: q } })
    fireEvent.click(screen.getByTestId('ask-why-submit'))
  }
  const asks = () => calls.filter((c) => c.cmd === 'printer_ask_why')

  // MUTATION: ask with share=true while show is off, or ignore the share switch -> red.
  it('the question carries the secrets switches as they are, and the parent going off sends false on the next ask', async () => {
    draw()
    await screen.findByText('Ask why it did something')
    await ask('Why did it home Z?')
    await screen.findByTestId('ask-why-answer')
    expect(asks()[0].args).toEqual({ printerId: 'sv08', question: 'Why did it home Z?', showSecrets: false, shareWithAssistant: false })
    fireEvent.click(screen.getByLabelText('Show passwords and keys too'))
    fireEvent.click(await screen.findByLabelText('Let the assistant see them too'))
    await screen.findByText('The assistant will be sent these values with your next question, and it runs in the cloud.')
    await ask('Again?')
    await screen.findByTestId('ask-why-answer')
    expect(last(asks()).args).toMatchObject({ showSecrets: true, shareWithAssistant: true })
    fireEvent.click(screen.getByLabelText('Show passwords and keys too'))
    await screen.findByText('Macros on SV08 Max (1)')
    await waitFor(() => expect(screen.queryByLabelText('Let the assistant see them too')).toBeNull())
    await ask('And now?')
    await screen.findByTestId('ask-why-answer')
    expect(last(asks()).args).toMatchObject({ showSecrets: false, shareWithAssistant: false })
    // Only the question and two booleans ever leave this window for it: no secret value.
    expect(JSON.stringify(asks())).not.toContain('s3cret')
  })

  // MUTATION: swallow the failure, or replace the hub's sentence -> red.
  it('shows the hub\'s refusal in its own words', async () => {
    askFails = true
    draw()
    await screen.findByText('Ask why it did something')
    await ask('Why?')
    expect((await screen.findByTestId('ask-why-failed')).textContent).toBe('No AI is set up on this hub.')
  })

  it('draws the question card for a printer with macros and not for one without', async () => {
    noMacros = true
    draw()
    await screen.findByTestId('source-none')
    expect(screen.queryByTestId('ask-why-card')).toBeNull()
  })

  // MUTATION: drop `if (!on) setScreen(null)` from setShowSecrets -> red.
  it('hiding takes the revealed values off the screen even when the reload fails', async () => {
    draw()
    fireEvent.click(await screen.findByLabelText('Show passwords and keys too'))
    await screen.findByText('Config files')
    failNextRead = true
    fireEvent.click(screen.getByLabelText('Show passwords and keys too'))
    await waitFor(() => expect(screen.queryByText('Config files')).toBeNull())
  })

  it('opens a macro in full, and a config file read with the screen\'s secrets setting', async () => {
    draw()
    fireEvent.click(await screen.findByLabelText('Macro resume'))
    expect(screen.getByTestId('macro-body').textContent).toBe('RESUME_BASE\nG28 Z')
    expect(screen.getByText("This macro runs instead of Klipper's RESUME_BASE.")).toBeTruthy()
    fireEvent.click(screen.getByText('‹ Back'))
    fireEvent.click(await screen.findByLabelText('Show passwords and keys too'))
    await screen.findByText('Config files')
    fireEvent.click(screen.getByText('printer.cfg'))
    await screen.findByText('api_key: s3cret')
    expect(last(calls.filter((c) => c.cmd === 'printer_config_file')).args).toEqual({ printerId: 'sv08', path: 'printer.cfg', showSecrets: true })
  })

  // MUTATION: fetch on typing, or let an empty path through -> red.
  it('downloads one file only when the button is pressed, and lists it afterwards', async () => {
    draw()
    await screen.findByText("The maker's firmware")
    const button = screen.getByText('Download this file') as HTMLButtonElement
    expect(button.disabled).toBe(true)
    fireEvent.change(screen.getByLabelText('File to download, e.g. klippy/extras/purifier.py'), { target: { value: 'klippy/extras/purifier.py' } })
    expect(calls.some((c) => c.cmd === 'printer_source_fetch')).toBe(false)
    fireEvent.click(button)
    await screen.findByText('Downloaded: klippy/extras/purifier.py at 0123456')
    expect(calls.filter((c) => c.cmd === 'printer_source_fetch')).toEqual([
      { cmd: 'printer_source_fetch', args: { printerId: 'sv08', repo: 'sovol', path: 'klippy/extras/purifier.py' } },
    ])
  })

  it('says plainly when the printer has no macros, and draws nothing else', async () => {
    noMacros = true
    draw()
    await screen.findByTestId('source-none')
    expect(screen.getByText('A1 has no macros the hub can read.')).toBeTruthy()
    expect(screen.queryByTestId('source-secrets')).toBeNull()
  })
})

describe('the tier chip sheet', () => {
  const a = {
    chip: { word: 'Control', tone: 'control' as const, label: 'Control pairing. What this printer can do.' },
    title: 'Bambu A1',
    pairedFor: 'Paired for control',
    canHeading: 'What you can do from here',
    can: 'See its camera and pause a print.',
    cannotHeading: 'Not on this printer',
    cannot: 'Read its own settings and macros.',
    cannotReason: 'This is what the printer itself lets PrinterPilot do. Nothing is switched off at this end.',
  }
  it('shows both lines and the reason, and closes', () => {
    const close = vi.fn()
    render(<AbilitiesSheet a={a} onClose={close} />)
    expect(screen.getByText('Paired for control')).toBeTruthy()
    expect(screen.getByTestId('abilities-can').textContent).toBe('See its camera and pause a print.')
    expect(screen.getByTestId('abilities-cannot').textContent).toBe('Read its own settings and macros.')
    expect(screen.getByText(/Nothing is switched off at this end/)).toBeTruthy()
    fireEvent.click(screen.getByText('Done'))
    expect(close).toHaveBeenCalled()
  })
  it('leaves out a heading that has nothing under it', () => {
    render(<AbilitiesSheet a={{ ...a, cannot: null, cannotReason: null }} onClose={() => {}} />)
    expect(screen.queryByText('Not on this printer')).toBeNull()
  })
})
