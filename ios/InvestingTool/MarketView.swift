import SwiftUI

struct MarketView: View {
    private enum LoadState {
        case loading
        case loaded(MarketResponse)
        case failed(APIError)
    }

    @State private var state: LoadState = .loading
    /// Set when a refresh fails after data has loaded: the last data stays on screen under a banner.
    @State private var refreshError: APIError?
    private let client = APIClient()

    var body: some View {
        NavigationStack {
            content
                .navigationTitle("Market")
                .navigationDestination(for: String.self) { TickerDetailView(symbol: $0) }
        }
        .task { await load() }
    }

    @ViewBuilder
    private var content: some View {
        switch state {
        case .loading:
            ProgressView("Loading market…")
        case .failed(let error):
            UnreachableView(error: error) {
                state = .loading
                Task { await load() }
            }
        case .loaded(let market):
            List {
                if let refreshError {
                    Section { StaleDataBanner(error: refreshError) }
                }
                Section("Macro regime") {
                    RegimeCard(macro: market.macro)
                }
                Section(header: Text("Top sectors") + Text(market.sectorDate.map { " · \($0)" } ?? "")) {
                    SectorList(sectors: market.sectors)
                }
                Section(header: Text("Screener · \(market.screener.profile)")
                            + Text(market.screener.runDate.map { " · \($0)" } ?? "")) {
                    ScreenerList(screener: market.screener)
                }
                Section("Pipeline") {
                    PipelineCard(jobs: market.jobs, undeliveredAlerts: market.undeliveredAlerts)
                }
            }
            .refreshable { await load() }
        }
    }

    private func load() async {
        do {
            state = .loaded(try await client.market())
            refreshError = nil
        } catch {
            guard let mapped = APIError.from(error) else { return }
            if case .loaded = state {
                refreshError = mapped
            } else {
                state = .failed(mapped)
            }
        }
    }
}

struct StaleDataBanner: View {
    let error: APIError

    var body: some View {
        Label {
            VStack(alignment: .leading, spacing: 2) {
                Text(error == .unreachable ? "Can't reach the API" : "Refresh failed").font(.subheadline.bold())
                Text("Showing the last data loaded. Pull down to try again.")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
        } icon: {
            Image(systemName: "wifi.exclamationmark").foregroundStyle(.orange)
        }
    }
}
