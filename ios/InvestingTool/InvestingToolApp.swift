import SwiftUI

@main
struct InvestingToolApp: App {
    var body: some Scene {
        WindowGroup {
            TabView {
                MarketView()
                    .tabItem { Label("Market", systemImage: "chart.line.uptrend.xyaxis") }
                TickersView()
                    .tabItem { Label("Tickers", systemImage: "magnifyingglass") }
                ComingSoonView(title: "Portfolio", stage: 3)
                    .tabItem { Label("Portfolio", systemImage: "briefcase") }
            }
        }
    }
}
