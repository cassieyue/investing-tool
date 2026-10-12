import SwiftUI

struct PortfolioSummaryCard: View {
    let totals: PortfolioTotals
    let asOf: String?

    var body: some View {
        let tint: Color = totals.pnl >= 0 ? .green : .red
        VStack(alignment: .leading, spacing: 6) {
            Text(PortfolioMath.dollars(totals.value)).font(.largeTitle.bold()).monospacedDigit()
            HStack(spacing: 6) {
                Text(PortfolioMath.signedDollars(totals.pnl))
                Text("(\(TickerFormatting.signedPercent(totals.pnlPct)))")
            }
            .font(.headline)
            .foregroundStyle(tint)
            .monospacedDigit()
            Text("Cost \(PortfolioMath.dollars(totals.cost))" + (asOf.map { " · prices as of \($0)" } ?? ""))
                .font(.caption)
                .foregroundStyle(.secondary)
        }
        .padding(.vertical, 4)
    }
}

struct AllocationHeader: View {
    let allocation: Allocation

    var body: some View {
        HStack {
            Text(allocation.name)
            Spacer()
            Text("\(PortfolioMath.dollars(allocation.marketValue)) · \(TickerFormatting.signedPercent(allocation.pnlPct))")
                .monospacedDigit()
        }
    }
}

struct PositionRow: View {
    let position: Position
    let allocation: Allocation

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .firstTextBaseline) {
                Text(position.ticker).font(.body.bold())
                Spacer()
                if position.lastClose == nil {
                    Text("No price").foregroundStyle(.secondary)
                } else {
                    Text(TickerFormatting.signedPercent(position.pnlPct))
                        .foregroundStyle((position.pnlPct ?? 0) >= 0 ? .green : .red)
                        .monospacedDigit()
                }
            }
            HStack {
                Text("\(String(format: "%.1f", position.shares)) sh · \(PortfolioMath.dollars(PortfolioMath.value(position)))")
                Spacer()
                Text(PortfolioMath.signedDollars(PortfolioMath.pnlDollars(position)))
            }
            .font(.subheadline)
            .foregroundStyle(.secondary)
            .monospacedDigit()
            HStack(spacing: 8) {
                weightText
                if PortfolioMath.needsRebalance(position, in: allocation) {
                    badge("Rebalance", .orange)
                }
                Spacer()
                stopText
            }
            .font(.caption)
        }
        .padding(.vertical, 2)
    }

    private var weightText: some View {
        let current = PortfolioMath.currentWeight(position, in: allocation).map(PortfolioMath.weight) ?? "n/a"
        return Text("\(current) / \(PortfolioMath.weight(position.targetWeight)) target")
            .foregroundStyle(.secondary)
            .monospacedDigit()
    }

    @ViewBuilder
    private var stopText: some View {
        let stop = String(format: "$%.2f", position.stopLossPrice)
        switch PortfolioMath.stopStatus(position) {
        case .breached:
            badge("Below stop", .red)
        case .near:
            badge("Near stop", .orange)
        case .ok:
            Text("\(TickerFormatting.signedPercent(position.pctToStop)) above stop")
                .foregroundStyle(.secondary)
                .monospacedDigit()
        case .unknown:
            Text("Stop \(stop)").foregroundStyle(.secondary)
        }
    }

    private func badge(_ text: String, _ color: Color) -> some View {
        Text(text)
            .bold()
            .padding(.horizontal, 6)
            .padding(.vertical, 2)
            .foregroundStyle(color)
            .background(color.opacity(0.15), in: Capsule())
    }
}
