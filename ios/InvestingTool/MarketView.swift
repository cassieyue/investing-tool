import SwiftUI

struct MarketView: View {
    private enum LoadState {
        case loading
        case loaded(MarketResponse)
        case failed(APIError)
    }

    @State private var state: LoadState = .loading
    private let client = APIClient()

    var body: some View {
        NavigationStack {
            content
                .navigationTitle("Market")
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
        } catch is CancellationError {
            return
        } catch let error as URLError where error.code == .cancelled {
            return
        } catch let error as APIError {
            state = .failed(error)
        } catch {
            state = .failed(.server(status: 0, message: error.localizedDescription))
        }
    }
}
