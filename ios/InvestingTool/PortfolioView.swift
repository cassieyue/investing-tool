import SwiftUI

/// Open positions grouped by allocation, with P&L, weight vs target and distance to the stop loss.
struct PortfolioView: View {
    private enum LoadState {
        case loading
        case loaded(PositionsResponse)
        case failed(APIError)
    }

    @State private var state: LoadState = .loading
    /// Set when a refresh fails after data has loaded: the last data stays on screen under a banner.
    @State private var refreshError: APIError?
    private let client = APIClient()

    var body: some View {
        NavigationStack {
            content
                .navigationTitle("Portfolio")
                .navigationDestination(for: String.self) { TickerDetailView(symbol: $0) }
        }
        .task { await load() }
    }

    @ViewBuilder
    private var content: some View {
        switch state {
        case .loading:
            ProgressView("Loading portfolio…")
        case .failed(let error):
            UnreachableView(error: error) {
                state = .loading
                Task { await load() }
            }
        case .loaded(let response) where response.allocations.isEmpty:
            ContentUnavailableView("No open positions", systemImage: "briefcase",
                                   description: Text("Positions appear here once they're in portfolio_positions."))
                .refreshable { await load() }
        case .loaded(let response):
            List {
                if let refreshError {
                    Section { StaleDataBanner(error: refreshError) }
                }
                Section {
                    PortfolioSummaryCard(totals: PortfolioMath.totals(response.allocations),
                                         asOf: PortfolioMath.latestPriceDate(response.allocations))
                }
                ForEach(response.allocations) { allocation in
                    Section {
                        ForEach(allocation.positions) { position in
                            NavigationLink(value: position.ticker) {
                                PositionRow(position: position, allocation: allocation)
                            }
                        }
                    } header: {
                        AllocationHeader(allocation: allocation)
                    }
                }
            }
            .refreshable { await load() }
        }
    }

    private func load() async {
        do {
            state = .loaded(try await client.positions())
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
