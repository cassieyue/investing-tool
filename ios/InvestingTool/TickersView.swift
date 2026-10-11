import SwiftUI

/// Search over the API's securities; tapping a result opens `TickerDetailView`.
struct TickersView: View {
    private enum SearchState {
        case idle
        case loading
        case results([TickerSummary])
        case failed(APIError)
    }

    @State private var query = ""
    @State private var state: SearchState = .idle
    private let client = APIClient()

    var body: some View {
        NavigationStack {
            content
                .navigationTitle("Tickers")
                .searchable(text: $query, prompt: "Ticker or company")
                .autocorrectionDisabled()
                .textInputAutocapitalization(.characters)
                .navigationDestination(for: String.self) { TickerDetailView(symbol: $0) }
        }
        // Re-runs on every keystroke; the previous run is cancelled, so the sleep debounces.
        .task(id: query) { await search() }
    }

    @ViewBuilder
    private var content: some View {
        switch state {
        case .idle:
            ContentUnavailableView("Search by ticker or name", systemImage: "magnifyingglass",
                                   description: Text("Try NVDA or Microsoft."))
        case .loading:
            ProgressView()
        case .failed(let error):
            UnreachableView(error: error) { Task { await search() } }
        case .results(let results) where results.isEmpty:
            ContentUnavailableView.search(text: query)
        case .results(let results):
            List(results) { result in
                NavigationLink(value: result.ticker) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(result.ticker).font(.body.bold())
                        Text(result.name).font(.subheadline).lineLimit(1)
                        if let sector = TickerFormatting.present(result.sector) {
                            Text(sector).font(.caption).foregroundStyle(.secondary)
                        }
                    }
                }
            }
        }
    }

    private func search() async {
        let text = query.trimmingCharacters(in: .whitespaces)
        guard !text.isEmpty else {
            state = .idle
            return
        }
        do {
            try await Task.sleep(for: .milliseconds(300))
            if case .idle = state { state = .loading }
            state = .results(try await client.search(text))
        } catch {
            if let mapped = APIError.from(error) { state = .failed(mapped) }
        }
    }
}
