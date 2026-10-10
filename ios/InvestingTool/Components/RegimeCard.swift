import SwiftUI

struct RegimeCard: View {
    let macro: Macro?

    var body: some View {
        if let macro {
            let tint = MarketFormatting.tint(forRegime: macro.regime).color
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Text(macro.regime ?? "Unknown")
                        .font(.headline)
                        .padding(.horizontal, 12)
                        .padding(.vertical, 4)
                        .foregroundStyle(tint)
                        .background(tint.opacity(0.15), in: Capsule())
                    Spacer()
                    if let score = macro.regimeScore {
                        Text("\(score)/5").font(.title3.bold()).monospacedDigit()
                    }
                }
                Text("VIX \(MarketFormatting.number(macro.vix, digits: 1)) · 10y–2y \(MarketFormatting.number(macro.yieldCurve, digits: 2))")
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                Text(spxLine(macro.spxVs200ma))
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                Text("As of \(macro.date)")
                    .font(.caption)
                    .foregroundStyle(.tertiary)
            }
            .padding(.vertical, 4)
        } else {
            Text("No macro signals yet.").foregroundStyle(.secondary)
        }
    }

    private func spxLine(_ value: Int?) -> String {
        switch value {
        case 1: "SPX above its 200-day average"
        case 0: "SPX below its 200-day average"
        default: "SPX vs 200-day average: n/a"
        }
    }
}
