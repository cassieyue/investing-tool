import SwiftUI

/// One security: price chart, trend signals, TTM financials and the stored thesis.
struct TickerDetailView: View {
    private enum LoadState {
        case loading
        case loaded(TickerDetail, [PricePoint])
        case failed(APIError)
    }

    let symbol: String
    @State private var state: LoadState = .loading
    private let client = APIClient()

    var body: some View {
        content
            .navigationTitle(symbol)
            .navigationBarTitleDisplayMode(.inline)
            .task { await load() }
    }

    @ViewBuilder
    private var content: some View {
        switch state {
        case .loading:
            ProgressView("Loading \(symbol)…")
        case .failed(let error) where error.isNotFound:
            ContentUnavailableView("Ticker not found", systemImage: "questionmark.circle",
                                   description: Text("\(symbol) isn't in the security master."))
        case .failed(let error):
            UnreachableView(error: error) {
                state = .loading
                Task { await load() }
            }
        case .loaded(let detail, let prices):
            List {
                Section { TickerHeader(detail: detail) }
                Section("Price") { PriceChartCard(prices: prices) }
                Section(header: Text("Trend signals") + Text(detail.signals.map { " · \($0.date)" } ?? "")) {
                    SignalsCard(signals: detail.signals)
                }
                Section(header: Text("Financials (TTM)") + Text(detail.financials.map { " · \($0.reportDate)" } ?? "")) {
                    FinancialsCard(financials: detail.financials)
                }
                Section("Thesis") { ThesisCard(thesis: detail.thesis) }
            }
            .refreshable { await load() }
        }
    }

    private func load() async {
        do {
            async let detail = client.ticker(symbol)
            async let prices = client.prices(symbol)
            state = .loaded(try await detail, try await prices)
        } catch {
            if let mapped = APIError.from(error) { state = .failed(mapped) }
        }
    }
}
