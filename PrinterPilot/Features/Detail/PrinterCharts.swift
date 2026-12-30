import SwiftUI
import Charts

// Ported from an earlier shared kit PrinterCharts (speed profile, ETA history, layer complexity),
// restyled with the reference app palette so it works in light and dark.

private struct ChartFrame<Content: View>: View {
    let title: String
    var trailing: AnyView? = nil
    @ViewBuilder var content: () -> Content

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text(title).font(.ppHeadline).foregroundStyle(Theme.text)
                Spacer()
                if let trailing { trailing }
            }
            content()
        }
    }
}

private func axisStyle() -> some AxisContent {
    AxisMarks(values: .automatic(desiredCount: 4)) {
        AxisGridLine(stroke: StrokeStyle(lineWidth: 0.4)).foregroundStyle(Theme.border)
        AxisValueLabel().font(.ppMicro).foregroundStyle(Theme.muted)
    }
}

// MARK: Speed profile

struct SpeedProfileChart: View, Equatable {
    let data: [SpeedGraphEntry]
    var currentSpeedPct: Int?

    var body: some View {
        ChartFrame(title: "Speed profile") {
            Chart {
                ForEach(data.filter { $0.status == "past" }) { e in
                    LineMark(x: .value("Layer", e.layer), y: .value("Speed %", min(e.optimalPct, 500)), series: .value("s", "past"))
                        .foregroundStyle(Theme.success).lineStyle(StrokeStyle(lineWidth: 1.6))
                }
                ForEach(data.filter { $0.status == "future" }) { e in
                    LineMark(x: .value("Layer", e.layer), y: .value("Speed %", min(e.optimalPct, 500)), series: .value("s", "future"))
                        .foregroundStyle(Theme.success.opacity(0.45)).lineStyle(StrokeStyle(lineWidth: 1, dash: [4, 3]))
                }
                if let cur = data.first(where: { $0.status == "current" }) {
                    PointMark(x: .value("Layer", cur.layer), y: .value("Speed %", min(cur.optimalPct, 500)))
                        .foregroundStyle(Theme.infoBlue).symbolSize(48)
                    RuleMark(x: .value("Current", cur.layer))
                        .foregroundStyle(Theme.infoBlue.opacity(0.5)).lineStyle(StrokeStyle(lineWidth: 1, dash: [3, 3]))
                }
                RuleMark(y: .value("100%", 100))
                    .foregroundStyle(Theme.muted.opacity(0.5)).lineStyle(StrokeStyle(lineWidth: 0.6, dash: [4, 4]))
            }
            .chartXAxisLabel("Layer", alignment: .center)
            .chartXAxis { axisStyle() }
            .chartYAxis { AxisMarks(position: .leading, values: .automatic(desiredCount: 4)) {
                AxisGridLine(stroke: StrokeStyle(lineWidth: 0.4)).foregroundStyle(Theme.border)
                AxisValueLabel().font(.ppMicro).foregroundStyle(Theme.muted)
            } }
            .frame(height: 180)
            .padding(10)
            .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(Theme.chartSurface))
            HStack(spacing: 12) {
                legend(Theme.success, "Optimal %")
                legend(Theme.infoBlue, "Current")
                if let pct = currentSpeedPct {
                    Text("Set: \(pct)%").font(.ppCaptionSemi).foregroundStyle(Theme.markStrong)
                }
            }
        }
    }
}

// MARK: ETA history

struct EtaHistoryChart: View, Equatable {
    let data: [EtaHistoryEntry]

    var body: some View {
        ChartFrame(title: "ETA history", trailing: EtaInfo.drift(data) == nil ? nil : AnyView(driftBadge)) {
            Chart(data) { e in
                LineMark(x: .value("Elapsed", e.elapsedH), y: .value("Finish", e.finishTs))
                    .foregroundStyle(Theme.markStrong).lineStyle(StrokeStyle(lineWidth: 1.8))
                PointMark(x: .value("Elapsed", e.elapsedH), y: .value("Finish", e.finishTs))
                    .foregroundStyle(Theme.mark.opacity(0.45)).symbolSize(10)
            }
            .chartYScale(domain: yDomain)
            .chartXAxisLabel("Elapsed (h)", alignment: .center)
            .chartXAxis { axisStyle() }
            .chartYAxis { AxisMarks(position: .leading, values: .automatic(desiredCount: 4)) { value in
                AxisGridLine(stroke: StrokeStyle(lineWidth: 0.4)).foregroundStyle(Theme.border)
                if let ts = value.as(Double.self) {
                    AxisValueLabel { Text(Format.weekdayTime(Date(timeIntervalSince1970: ts))).font(.ppMicro) }
                        .foregroundStyle(Theme.muted)
                }
            } }
            .frame(height: 190)
            .padding(10)
            .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(Theme.chartSurface))
            if let last = data.last {
                Text("Current ETA: \(FinishWords.text(Date(timeIntervalSince1970: last.finishTs), now: Date()) ?? last.finishStr)").font(.ppCaptionSemi).foregroundStyle(Theme.markStrong)
                    .frame(maxWidth: .infinity, alignment: .trailing)
            }
        }
    }

    @ViewBuilder private var driftBadge: some View {
        if let d = EtaInfo.drift(data) {
            let color: Color = abs(d.seconds) < 900 ? Theme.success : (d.seconds > 0 ? Theme.danger : Theme.success)
            let icon = d.seconds > 900 ? "arrow.up.right" : (d.seconds < -900 ? "arrow.down.right" : "equal")
            HStack(spacing: 4) {
                Image(systemName: icon).font(.system(size: 10, weight: .bold))
                Text(d.label).font(.ppCaptionSemi)
            }
            .foregroundStyle(color)
            .padding(.horizontal, 8).padding(.vertical, 3)
            .background(Capsule().fill(color.opacity(0.16)))
            .accessibilityIdentifier("etaDrift")
        }
    }

    private var yDomain: ClosedRange<Double> {
        let ts = data.map(\.finishTs)
        guard let lo = ts.min(), let hi = ts.max() else { return 0...1 }
        let pad = max((hi - lo) * 0.1, 1800)
        return (lo - pad)...(hi + pad)
    }
}

// MARK: Complexity

struct ComplexityChart: View, Equatable {
    let data: [SpeedGraphEntry]

    var body: some View {
        ChartFrame(title: "Layer complexity") {
            Chart {
                ForEach(data) { e in
                    AreaMark(x: .value("Layer", e.layer), y: .value("Alpha", min(e.alpha, 2)))
                        .foregroundStyle(.linearGradient(colors: [Theme.danger.opacity(0.3), Theme.danger.opacity(0.04)], startPoint: .top, endPoint: .bottom))
                }
                ForEach(data.filter { $0.status == "past" }) { e in
                    LineMark(x: .value("Layer", e.layer), y: .value("Alpha", min(e.alpha, 2)), series: .value("s", "past"))
                        .foregroundStyle(Theme.danger).lineStyle(StrokeStyle(lineWidth: 1.6))
                }
                ForEach(data.filter { $0.status == "future" }) { e in
                    LineMark(x: .value("Layer", e.layer), y: .value("Alpha", min(e.alpha, 2)), series: .value("s", "future"))
                        .foregroundStyle(Theme.danger.opacity(0.45)).lineStyle(StrokeStyle(lineWidth: 1, dash: [4, 3]))
                }
                if let cur = data.first(where: { $0.status == "current" }) {
                    PointMark(x: .value("Layer", cur.layer), y: .value("Alpha", min(cur.alpha, 2)))
                        .foregroundStyle(Theme.infoBlue).symbolSize(48)
                    RuleMark(x: .value("Current", cur.layer))
                        .foregroundStyle(Theme.infoBlue.opacity(0.5)).lineStyle(StrokeStyle(lineWidth: 1, dash: [3, 3]))
                }
            }
            .chartXAxisLabel("Layer", alignment: .center)
            .chartXAxis { axisStyle() }
            .chartYAxis { AxisMarks(position: .leading, values: .automatic(desiredCount: 4)) {
                AxisGridLine(stroke: StrokeStyle(lineWidth: 0.4)).foregroundStyle(Theme.border)
                AxisValueLabel().font(.ppMicro).foregroundStyle(Theme.muted)
            } }
            .frame(height: 180)
            .padding(10)
            .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(Theme.chartSurface))
            HStack(spacing: 14) {
                Text("Low α = simple").font(.ppCaption).foregroundStyle(Theme.success)
                Text("High α = complex").font(.ppCaption).foregroundStyle(Theme.danger)
            }
        }
    }
}

private func legend(_ color: Color, _ label: String) -> some View {
    HStack(spacing: 5) {
        Circle().fill(color).frame(width: 7, height: 7)
        Text(label).font(.ppCaption).foregroundStyle(Theme.muted)
    }
}

/// The analytics block on a printer's page. The data comes from `GET /v1/printers/{id}/analytics`
/// (loaded by the page, because a modifier on an empty view never runs); nothing is shown when
/// the hub has none (idle printer, or a hub without the extension).
struct PrinterAnalyticsSection: View {
    let printer: Printer
    let analytics: PrinterAnalytics?

    var body: some View {
        // RESPONSIVENESS (audit). Three Swift Charts cost about 400 ms of main thread to build on an SV08 data, and they sit at
        // the BOTTOM of the printer page. So (1) the stack is LAZY: a chart is built when it is scrolled to, not while the page is
        // opening; and (2) each chart is EQUATABLE: the page redraws every time the printer reports, and an unchanged chart is no longer
        // rebuilt each time (it was: opening and closing the bed sheet rebuilt all three).
        if let a = analytics, !a.isEmpty {
            LazyVStack(spacing: 14) {
                if !a.etaHistory.isEmpty { Card { EtaHistoryChart(data: a.etaHistory).equatable() } }
                if !a.speedGraph.isEmpty {
                    Card { SpeedProfileChart(data: a.speedGraph, currentSpeedPct: printer.speedFactor.map { Int(($0 * 100).rounded()) }).equatable() }
                    Card { ComplexityChart(data: a.speedGraph).equatable() }
                }
            }
        }
    }
}
