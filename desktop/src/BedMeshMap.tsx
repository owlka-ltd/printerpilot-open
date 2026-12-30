// The flat bed map and its colour scale: the phone's `BedMeshMapView.swift`. The bed seen from straight above, a coloured cell per
// measured point (back of the bed at the top), the probe's own points on it as dots, and a click on any cell reads its height.
// Rust (`bed_mesh.rs`) writes every word and decides which cell a click lands on; this file only paints what it is given.
import { useEffect, useRef } from 'react'
import { api, type BedMeshDisplay, type BedMeshPick } from './api'
import { meshColour, meshDotDiameter, meshMapPixels } from './panels'

const OVERLAY_W = 1000

/** One pixel per mesh point, scaled up by the browser: sharp squares when each cell IS a probe measurement, smooth otherwise. */
export function BedMeshMap({
  shown,
  showPoints,
  picked,
  onPick,
}: {
  shown: BedMeshDisplay
  showPoints: boolean
  picked: BedMeshPick | null
  onPick: (p: BedMeshPick | null) => void
}) {
  const grid = shown.mesh.mesh
  const rows = grid.length
  const cols = grid[0]?.length ?? 0
  const w = Math.max(shown.mesh.max[0] - shown.mesh.min[0], 1)
  const d = Math.max(shown.mesh.max[1] - shown.mesh.min[1], 1)
  const overlayH = Math.round(OVERLAY_W / (w / d))
  const base = useRef<HTMLCanvasElement | null>(null)
  const over = useRef<HTMLCanvasElement | null>(null)

  useEffect(() => {
    const ctx = base.current?.getContext?.('2d')
    if (!ctx || !cols || !rows) return
    const image = ctx.createImageData(cols, rows)
    image.data.set(meshMapPixels(grid, shown.lowest, shown.highest))
    ctx.putImageData(image, 0, 0)
  }, [grid, shown.lowest, shown.highest, cols, rows])

  useEffect(() => {
    const ctx = over.current?.getContext?.('2d')
    if (!ctx) return
    ctx.clearRect(0, 0, OVERLAY_W, overlayH)
    if (showPoints && shown.points.length > 0) {
      const dia = meshDotDiameter(OVERLAY_W, overlayH, shown.points.length) * (OVERLAY_W / 340)
      for (const p of shown.points) {
        ctx.beginPath()
        ctx.arc(p.mx * OVERLAY_W, p.my * overlayH, dia / 2, 0, Math.PI * 2)
        ctx.fillStyle = 'rgb(38, 38, 38)'
        if (dia >= 4) {
          ctx.strokeStyle = 'white'
          ctx.lineWidth = 1.5
          ctx.stroke()
        }
        ctx.fill()
      }
    }
    if (picked) {
      ctx.beginPath()
      ctx.arc(picked.mx * OVERLAY_W, picked.my * overlayH, 16, 0, Math.PI * 2)
      ctx.strokeStyle = 'white'
      ctx.lineWidth = 6
      ctx.stroke()
      ctx.strokeStyle = 'black'
      ctx.lineWidth = 3
      ctx.stroke()
    }
  }, [shown.points, showPoints, picked, overlayH])

  const click = async (e: React.MouseEvent<HTMLDivElement>) => {
    const r = e.currentTarget.getBoundingClientRect()
    if (!(r.width > 0 && r.height > 0)) return
    const hit = await api.bedMeshPick(shown.mesh, (e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height, shown.measuredSurface, shown.isDifference)
    if (hit) onPick(hit)
  }

  return (
    <div data-testid="bed-map-block">
      <div className="pp-caption muted" style={{ textAlign: 'center', marginBottom: 4 }}>{shown.mapTop}</div>
      <div
        data-testid="bed-map"
        role="img"
        aria-label={shown.mapLabel}
        onClick={(e) => void click(e)}
        style={{ position: 'relative', width: '100%', maxWidth: `min(100%, ${Math.round(60 * (w / d))}vh)`, margin: '0 auto', aspectRatio: `${w} / ${d}`, cursor: 'crosshair', borderRadius: 6, overflow: 'hidden' }}
      >
        <canvas
          ref={base}
          width={cols}
          height={rows}
          data-testid="bed-map-cells"
          style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', imageRendering: shown.measuredSurface ? 'pixelated' : 'auto' }}
        />
        <canvas ref={over} width={OVERLAY_W} height={overlayH} data-testid="bed-map-marks" style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', pointerEvents: 'none' }} />
      </div>
      <div className="row-between pp-caption muted" style={{ marginTop: 4 }}>
        <span>{shown.mapLeft}</span>
        <span>{shown.mapBottom}</span>
        <span>{shown.mapRight}</span>
      </div>
      <div className="pp-caption selectable" style={{ marginTop: 6, fontVariantNumeric: 'tabular-nums' }} data-testid="bed-map-readout">
        {picked ? picked.readout : shown.mapHint}
      </div>
    </div>
  )
}

/** A colour bar with the millimetres written along it: five numbers from the lowest point to the highest. */
export function BedMeshScaleBar({ shown }: { shown: BedMeshDisplay }) {
  const stops = Array.from({ length: 13 }, (_, i) => meshColour(shown.lowest + ((shown.highest - shown.lowest) * i) / 12, shown.lowest, shown.highest))
  return (
    <div data-testid="bed-scale">
      <div style={{ height: 12, borderRadius: 3, background: `linear-gradient(to right, ${stops.join(', ')})` }} />
      <div className="row-between pp-caption muted" style={{ marginTop: 3, fontVariantNumeric: 'tabular-nums' }}>
        {shown.scaleLabels.map((l, i) => <span key={i}>{l}</span>)}
      </div>
      <div className="pp-caption muted">{shown.scaleNote}</div>
    </div>
  )
}

/** The verdict, the five numbers and the sentences about what was done to them. */
export function BedMeshStatsCard({ shown }: { shown: BedMeshDisplay }) {
  return (
    <div data-testid="bed-stats">
      <div className="pp-headline" data-testid="bed-verdict">{shown.verdict}</div>
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8, marginTop: 8 }}>
        {shown.statRows.map((r) => (
          <div key={r.label}>
            <div className="pp-caption muted">{r.label}</div>
            <div className="pp-body" style={{ fontVariantNumeric: 'tabular-nums' }}>{r.value}</div>
          </div>
        ))}
      </div>
      <div className="pp-caption muted" style={{ marginTop: 6 }}>{shown.pointsLine}</div>
      {shown.notes.map((n) => <div key={n} className="pp-caption muted" style={{ marginTop: 4 }}>{n}</div>)}
    </div>
  )
}
