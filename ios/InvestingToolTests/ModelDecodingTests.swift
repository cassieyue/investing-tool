import XCTest
@testable import InvestingTool

final class ModelDecodingTests: XCTestCase {
    private func fixture<T: Decodable>(_ name: String, as type: T.Type) throws -> T {
        let url = try XCTUnwrap(Bundle(for: Self.self).url(forResource: name, withExtension: "json"))
        return try APIClient.decoder.decode(T.self, from: Data(contentsOf: url))
    }

    func testLiveMarketFixtureDecodes() throws {
        let market = try fixture("market", as: MarketResponse.self)
        XCTAssertNotNil(market.macro?.regime)
        XCTAssertLessThanOrEqual(market.sectors.count, 5)
        XCTAssertFalse(market.jobs.isEmpty)
        XCTAssertGreaterThanOrEqual(market.undeliveredAlerts, 0)
    }

    func testMarketWithNullsDecodes() throws {
        let market = try fixture("market_nulls", as: MarketResponse.self)
        XCTAssertNil(market.macro)
        XCTAssertNil(market.screener.runDate)
        XCTAssertEqual(market.screener.shortlist.first?.ticker, "NVDA")
        XCTAssertNil(market.screener.shortlist.first?.compositeScore)
        XCTAssertNil(market.sectors.first?.rankChange)
    }

    func testLiveTickerFixtureDecodes() throws {
        let detail = try fixture("ticker", as: TickerDetail.self)
        XCTAssertEqual(detail.ticker, "NVDA")
        XCTAssertNotNil(detail.signals)
    }

    func testPositionsFixtureDecodes() throws {
        let response = try fixture("positions", as: PositionsResponse.self)
        let allocation = try XCTUnwrap(response.allocations.first)
        XCTAssertEqual(allocation.positions.map(\.ticker), ["AAA", "BBB"])
        XCTAssertEqual(allocation.positions[0].pnlPct ?? 0, 0.2, accuracy: 1e-9)
        XCTAssertNil(allocation.positions[1].lastClose)
    }

    func testServerNotRunningMapsToUnreachable() async {
        let client = APIClient(baseURL: URL(string: "http://127.0.0.1:9")!)
        do {
            _ = try await client.market()
            XCTFail("expected an error")
        } catch let error as APIError {
            XCTAssertEqual(error, .unreachable)
        } catch {
            XCTFail("unexpected error: \(error)")
        }
    }

    func testMovingAverageKeysDecodeWithCapitalM() throws {
        let macro = try APIClient.decoder.decode(
            Macro.self, from: Data(#"{"date":"2026-10-05","spx_vs_200ma":1}"#.utf8))
        XCTAssertEqual(macro.spxVs200Ma, 1)
        let signals = try APIClient.decoder.decode(
            Signals.self, from: Data(#"{"date":"2026-10-05","above_50ma":1,"above_200ma":0}"#.utf8))
        XCTAssertEqual(signals.above50Ma, 1)
        XCTAssertEqual(signals.above200Ma, 0)
    }

    func testLiveSearchFixtureDecodes() throws {
        let results = try fixture("search", as: [TickerSummary].self)
        XCTAssertFalse(results.isEmpty)
        XCTAssertLessThanOrEqual(results.count, 25)
    }

    func testLivePricesFixtureDecodes() throws {
        let prices = try fixture("prices", as: [PricePoint].self)
        XCTAssertFalse(prices.isEmpty)
        XCTAssertNotNil(prices.last?.day)
    }

    func testThesisAndNullSectionsDecode() throws {
        let detail = try fixture("ticker_with_thesis", as: TickerDetail.self)
        XCTAssertEqual(detail.thesis?.thesisText, "Example thesis text.")
        XCTAssertNil(detail.signals)
        XCTAssertNil(detail.financials)
        XCTAssertNil(detail.marketCap)
    }
}
