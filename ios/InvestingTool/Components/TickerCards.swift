import Charts
import SwiftUI

struct TickerHeader: View {
    let detail: TickerDetail

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(detail.name).font(.title3.bold())
            let classification = [TickerFormatting.present(detail.sector), TickerFormatting.present(detail.industry)]
                .compactMap { $0 }
                .joined(separator: " · ")
            if !classification.isEmpty {
                Text(classification).font(.subheadline).foregroundStyle(.secondary)
            }
            Text("Market cap \(TickerFormatting.compactDollars(detail.marketCap))")
                .font(.subheadline)
                .foregroundStyle(.secondary)
        }
        .padding(.vertical, 4)
    }
}

struct PriceChartCard: View {
    let prices: [PricePoint]
    @State private var range: ChartRange = .oneYear

    var body: some View {
        let points = range.slice(prices)
        let change = TickerFormatting.change(points)
        let tint: Color = (change ?? 0) >= 0 ? .green : .red

        VStack(alignment: .leading, spacing: 12) {
            if let last = points.last, let close = last.close {
                HStack(alignment: .firstTextBaseline) {
                    Text(String(format: "$%.2f", close)).font(.title2.bold()).monospacedDigit()
                    Text(TickerFormatting.signedPercent(change)).foregroundStyle(tint).monospacedDigit()
                    Spacer()
                    Text(last.date).font(.caption).foregroundStyle(.secondary)
                }
            }
            if points.count >= 2 {
                Chart(points, id: \.date) { point in
                    if let day = point.day, let close = point.close {
                        LineMark(x: .value("Date", day), y: .value("Close", close))
                            .foregroundStyle(tint)
                    }
                }
                .chartYScale(domain: .automatic(includesZero: false))
                .frame(height: 180)
            } else {
                Text("Not enough price history.").foregroundStyle(.secondary)
            }
            Picker("Range", selection: $range) {
                ForEach(ChartRange.allCases) { Text($0.rawValue).tag($0) }
            }
            .pickerStyle(.segmented)
        }
        .padding(.vertical, 4)
    }
}

struct SignalsCard: View {
    let signals: Signals?

    var body: some View {
        if let signals {
            row("Above 50-day average", TickerFormatting.flag(signals.above50Ma))
            row("Above 200-day average", TickerFormatting.flag(signals.above200Ma))
            row("Golden-cross alignment", TickerFormatting.flag(signals.maAlignment))
            row("RSI (14)", rsiText(signals.rsi))
            row("MACD", signals.macdSignal ?? "n/a")
            row("Strength vs sector", MarketFormatting.number(signals.rsVsSector, digits: 2))
        } else {
            Text("No signals yet.").foregroundStyle(.secondary)
        }
    }

    private func rsiText(_ rsi: Double?) -> String {
        let value = MarketFormatting.number(rsi, digits: 0)
        return TickerFormatting.rsiLabel(rsi).map { "\(value) · \($0)" } ?? value
    }
}

struct FinancialsCard: View {
    let financials: Financials?

    var body: some View {
        if let financials {
            row("Revenue", TickerFormatting.compactDollars(financials.revenue))
            row("Revenue growth", TickerFormatting.signedPercent(financials.revenueGrowthTtm))
            row("Net income", TickerFormatting.compactDollars(financials.netIncome))
            row("Free cash flow", TickerFormatting.compactDollars(financials.fcf))
            row("P/E", MarketFormatting.number(financials.peTtm, digits: 1))
            row("EV/EBITDA", MarketFormatting.number(financials.evEbitdaTtm, digits: 1))
        } else {
            Text("No financials on file.").foregroundStyle(.secondary)
        }
    }
}

struct ThesisCard: View {
    let thesis: Thesis?

    var body: some View {
        if let thesis {
            VStack(alignment: .leading, spacing: 6) {
                Text(thesis.thesisText)
                Text("Written \(thesis.date)").font(.caption).foregroundStyle(.secondary)
            }
        } else {
            Text("No thesis yet. Generate one in Claude Code.").foregroundStyle(.secondary)
        }
    }
}

private func row(_ label: String, _ value: String) -> some View {
    HStack {
        Text(label)
        Spacer()
        Text(value).monospacedDigit().foregroundStyle(.secondary)
    }
}
