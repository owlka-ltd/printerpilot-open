// The printer's controls with no print running, as on the phone (`PrinterControlCards.swift`): heaters, fans, the light
// (with Flash on a Bambu) and the emergency stop. The view is what `controls::build` returns for an idle printer; which
// controls are offered in which state is pinned in Rust (`controls/tests.rs`). This pins what the screen does with it.
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { ControlsView } from '../api'

type Call = { cmd: string; args: Record<string, unknown> }
const calls: Call[] = []
let commandAnswers: unknown[] = []

const idleView: ControlsView = {
  printerId: 'u1',
  expectState: 'idle',
  offered: true,
  note: null,
  canPause: false,
  canResume: false,
  canStop: false,
  canEmergencyStop: true,
  speed: null,
  flow: null,
  heaters: [
    { label: 'Nozzle', heater: 'nozzle', tool: null, current: 24, target: 0, max: 300 },
    { label: 'Bed', heater: 'bed', tool: null, current: 23, target: 0, max: 110 },
  ],
  fans: [{ name: 'exhaust', label: 'Exhaust', pct: 0, controllable: true }],
  light: { on: false, canFlash: true },
  zOffset: null,
  canSkipObjects: false,
  motion: { xySteps: [1, 10, 50], xyDefault: 10, zSteps: [0.1, 1, 10], zDefault: 1 },
  extrude: { retracts: [-1, -5], lengthMin: 1, lengthMax: 50, lengthDefault: 10, speeds: [1, 3, 5, 10], speedDefault: 5 },
  calibrations: [{ kind: 'qgl', title: 'QGL', question: 'Run QGL?', detail: 'The printer will home and move across the bed. Make sure the bed is clear.' }],
  idleOnlyNote: null,
}

vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (cmd: string, args: Record<string, unknown>) => {
    calls.push({ cmd, args })
    if (cmd === 'printer_controls') return view
    if (cmd === 'panel_get') return { ok: false, found: false, status: 404, body: null, message: null }
    if (cmd === 'printer_command') return commandAnswers.shift()
    throw new Error(`unexpected command ${cmd}`)
  },
}))
let view: ControlsView = idleView

import LiveControls from '../LiveControls'

beforeEach(() => {
  calls.length = 0
  commandAnswers = []
  view = idleView
})
afterEach(() => cleanup())

const sent = () => calls.filter((c) => c.cmd === 'printer_command')

describe('controls on an idle printer', () => {
  // MUTATION: make LiveControls return null unless canPause/canResume/canStop -> red.
  it('shows the heaters, fans, light and emergency stop, and none of the print controls', async () => {
    render(<LiveControls printerId="u1" />)
    await screen.findByText('Temperatures')
    expect(screen.getByText('Nozzle')).toBeTruthy()
    expect(screen.getByText('Bed')).toBeTruthy()
    expect(screen.getByText('Exhaust')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Flash' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Emergency stop' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Pause' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Cancel print' })).toBeNull()
  })

  // TWO TAPS, NEVER A CARD. MUTATION: send on the first tap, or send without customerConfirmed (the hub would then card it) ->
  // red.
  it('the emergency stop asks Are you sure in the app at once, sends nothing until Yes, then sends M112 confirmed', async () => {
    commandAnswers = [{ kind: 'sent', response: null }]
    render(<LiveControls printerId="u1" />)
    fireEvent.click(await screen.findByRole('button', { name: 'Emergency stop' }))
    expect(screen.getByRole('dialog', { name: 'Emergency stop?' })).toBeTruthy() // in the same frame: no hub round trip
    expect(sent()).toHaveLength(0)
    const stops = screen.getAllByRole('button', { name: 'Emergency stop' })
    fireEvent.click(stops[stops.length - 1])
    await waitFor(() => expect(sent()).toHaveLength(1))
    expect(sent()[0].args).toMatchObject({ expectState: 'idle', request: { kind: 'emergencyStop' }, confirmToken: null, customerConfirmed: true })
    await screen.findByText(/Emergency stop sent/)
    expect(screen.queryByText('Please check this first')).toBeNull()
  })

  it('Cancel on the emergency stop question sends nothing', async () => {
    render(<LiveControls printerId="u1" />)
    fireEvent.click(await screen.findByRole('button', { name: 'Emergency stop' }))
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('dialog', { name: 'Emergency stop?' })).toBeNull()
    expect(sent()).toHaveLength(0)
  })

  // MUTATION: drop `flash: true` from the Flash button's request -> red.
  it('Flash asks for the flashing light', async () => {
    commandAnswers = [{ kind: 'sent', response: null }]
    render(<LiveControls printerId="u1" />)
    fireEvent.click(await screen.findByRole('button', { name: 'Flash' }))
    await waitFor(() => expect(sent()).toHaveLength(1))
    expect(sent()[0].args.request).toEqual({ kind: 'light', on: true, flash: true })
  })

  it('no Flash and no emergency stop when Rust does not offer them', async () => {
    view = { ...idleView, canEmergencyStop: false, light: { on: true, canFlash: false } }
    render(<LiveControls printerId="u1" />)
    await screen.findByText('Temperatures')
    expect(screen.queryByRole('button', { name: 'Flash' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Emergency stop' })).toBeNull()
  })
})

describe('moving, extruding and calibrating on an idle printer', () => {
  // MUTATION: jog with the Z step on X/Y, or ignore the picked step -> red.
  it('jogs by the step picked, homes, and pushes the chosen length at the chosen speed', async () => {
    commandAnswers = [{ kind: 'sent', response: null }, { kind: 'sent', response: null }, { kind: 'sent', response: null }, { kind: 'sent', response: null }]
    render(<LiveControls printerId="u1" />)
    fireEvent.click(await screen.findByRole('button', { name: '50 mm' }))
    fireEvent.click(screen.getByRole('button', { name: 'X -50' }))
    await waitFor(() => expect(sent()).toHaveLength(1))
    expect(sent()[0].args).toMatchObject({ expectState: 'idle', request: { kind: 'jog', axis: 'X', distance: -50 }, customerConfirmed: false })
    fireEvent.click(screen.getByRole('button', { name: 'Home all' }))
    await waitFor(() => expect(sent()).toHaveLength(2))
    expect(sent()[1].args.request).toEqual({ kind: 'home', axes: 'ALL' })
    fireEvent.click(screen.getByRole('button', { name: '3 mm/s' }))
    fireEvent.click(screen.getByRole('button', { name: '-5 mm' }))
    await waitFor(() => expect(sent()).toHaveLength(3))
    expect(sent()[2].args.request).toEqual({ kind: 'extrude', length: -5, speed: 3 })
    fireEvent.click(screen.getByRole('button', { name: 'Z -1' }))
    await waitFor(() => expect(sent()).toHaveLength(4))
    expect(sent()[3].args.request).toEqual({ kind: 'jog', axis: 'Z', distance: -1 })
  })

  // MUTATION: send the calibration straight from the tile -> red.
  it('a calibration asks first, in the app, and sends only on Run', async () => {
    commandAnswers = [{ kind: 'sent', response: null }]
    render(<LiveControls printerId="u1" />)
    fireEvent.click(await screen.findByRole('button', { name: 'QGL' }))
    await screen.findByText('Run QGL?')
    expect(screen.getByText(/Make sure the bed is clear/)).toBeTruthy()
    expect(sent()).toHaveLength(0)
    fireEvent.click(screen.getByRole('button', { name: 'Run' }))
    await waitFor(() => expect(sent()).toHaveLength(1))
    expect(sent()[0].args.request).toEqual({ kind: 'calibrate', calibration: 'qgl' })
  })

  it('while a print runs, says why instead of offering them', async () => {
    view = { ...idleView, motion: null, extrude: null, calibrations: [], idleOnlyNote: 'Only available when the printer is idle.' }
    render(<LiveControls printerId="u1" />)
    await screen.findByText(/Only available when the printer is idle/)
    expect(screen.queryByRole('button', { name: 'Home all' })).toBeNull()
  })
})
