import SwiftUI

struct ScreenerList: View {
    let screener: Screener

    var body: some View {
        if screener.shortlist.isEmpty {
            Text("No names passed the screen.").foregroundStyle(.secondary)
        } else {
            ForEach(screener.shortlist) { pick in
                NavigationLink(value: pick.ticker) {
                    HStack {
                        Text(pick.ticker).font(.body.bold())
                        Spacer()
                        Text(MarketFormatting.number(pick.compositeScore, digits: 2))
                            .monospacedDigit()
                            .foregroundStyle(.secondary)
                    }
                }
            }
        }
    }
}
