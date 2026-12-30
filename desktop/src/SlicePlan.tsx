// "What your changes did": the plan card after a slice that carried setting changes, and the calm note when the hub has none.
//
// Draws what Rust (`slice_ask.rs`) decided: the hub's own numbers, signed, and each setting's before and after. Nothing here
// asks for anything; the screen that owns the finished slice calls `slicePlan` once and hands the answer in.

import type { PlanView } from './api'

export default function SlicePlan({ plan }: { plan: PlanView }) {
  if (plan.kind === 'note') {
    return (
      <div className="pp-caption muted selectable" data-testid="slice-plan-note">
        {plan.text}
      </div>
    )
  }
  return (
    <div className="card detail-card slice-plan" data-testid="slice-plan">
      <div className="pp-headline">{plan.title}</div>
      <div className="pp-body selectable" data-testid="slice-plan-deltas">
        {plan.deltas}
      </div>
      {plan.risks.length > 0 && (
        <div data-testid="slice-plan-risks">
          {plan.risks.map((r, i) => (
            <div key={i} className="pp-caption tone-warning selectable">
              {r}
            </div>
          ))}
        </div>
      )}
      <details data-testid="slice-plan-changes">
        <summary className="pp-caption-semi">{plan.changesLabel}</summary>
        <div className="stack" style={{ marginTop: 6 }}>
          {plan.changes.map((c) => (
            <div key={c.key} data-testid={`slice-plan-change-${c.key}`}>
              <div className="pp-body-medium">{c.label}</div>
              <div className="pp-caption muted selectable">{`${c.from} → ${c.to}`}</div>
            </div>
          ))}
        </div>
      </details>
    </div>
  )
}
