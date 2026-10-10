import SwiftUI

struct SectorList: View {
    let sectors: [Sector]

    var body: some View {
        if sectors.isEmpty {
            Text("No sector ranks yet.").foregroundStyle(.secondary)
        } else {
            ForEach(sectors) { sector in
                HStack {
                    Text("\(sector.rank).")
                        .monospacedDigit()
                        .foregroundStyle(.secondary)
                        .frame(width: 28, alignment: .leading)
                    Text(sector.sector)
                    Spacer()
                    Text(MarketFormatting.rankArrow(sector.rankChange))
                        .monospacedDigit()
                        .foregroundStyle(arrowColor(sector.rankChange))
                }
            }
        }
    }

    private func arrowColor(_ change: Int?) -> Color {
        guard let change, change != 0 else { return .secondary }
        return change > 0 ? .green : .red
    }
}
