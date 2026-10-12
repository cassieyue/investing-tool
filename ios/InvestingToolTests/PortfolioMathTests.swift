import XCTest
@testable import InvestingTool

final class PortfolioMathTests: XCTestCase {
    private func position(_ ticker: String, entry: Double = 100, shares: Double = 10, last: Double?,
                          target: Double = 0.5, stop: Double = 75, band: Double = 0.2) -> Position {
        Position(ticker: ticker, targetWeight: target, entryDate: "2026-07-01", entryPrice: entry, shares: shares,
                 lastClose: last, lastDate: last == nil ? nil : "2026-10-09",
                 pnlPct: last.map { $0 / entry - 1 }, stopLossPrice: stop,
                 pctToStop: last.map { $0 / stop - 1 }, rebalanceBandPct: band, status: "open")
    }

    private func allocation(_ positions: [Position]) -> Allocation {
        let cost = positions.reduce(0) { $0 + $1.entryPrice * $1.shares }
        let value = positions.reduce(0) { $0 + PortfolioMath.value($1) }
        return Allocation(name: "basket", positions: positions, costBasis: cost, marketValue: value,
                          pnlPct: cost > 0 ? value / cost - 1 : nil)
    }

    func testValueUsesLastCloseElseEntry() {
        XCTAssertEqual(PortfolioMath.value(position("A", last: 120)), 1200)
        XCTAssertEqual(PortfolioMath.value(position("B", last: nil)), 1000)
    }

    func testPnLDollars() {
        XCTAssertEqual(PortfolioMath.pnlDollars(position("A", last: 120)), 200)
        XCTAssertNil(PortfolioMath.pnlDollars(position("B", last: nil)))
    }

    func testCurrentWeightAndRebalance() {
        // A worth 1500, B worth 500 → weights 0.75 / 0.25 against targets 0.5 / 0.5.
        let a = position("A", last: 150), b = position("B", last: 50)
        let basket = allocation([a, b])
        XCTAssertEqual(PortfolioMath.currentWeight(a, in: basket) ?? 0, 0.75, accuracy: 1e-9)
        XCTAssertTrue(PortfolioMath.needsRebalance(a, in: basket))   // 0.75/0.5 - 1 = +50% > 20%
        XCTAssertTrue(PortfolioMath.needsRebalance(b, in: basket))   // -50%

        let c = position("C", last: 110), d = position("D", last: 100)
        let balanced = allocation([c, d])                            // 0.524 / 0.476 → ±4.8%
        XCTAssertFalse(PortfolioMath.needsRebalance(c, in: balanced))
        XCTAssertFalse(PortfolioMath.needsRebalance(d, in: balanced))
    }

    func testRebalanceIgnoresZeroTargetAndEmptyAllocation() {
        let zero = position("Z", last: 100, target: 0)
        XCTAssertFalse(PortfolioMath.needsRebalance(zero, in: allocation([zero])))
        let empty = Allocation(name: "x", positions: [], costBasis: 0, marketValue: 0, pnlPct: nil)
        XCTAssertNil(PortfolioMath.currentWeight(position("A", last: 1), in: empty))
    }

    func testStopStatus() {
        XCTAssertEqual(PortfolioMath.stopStatus(position("A", last: 120)), .ok)       // 60% above
        XCTAssertEqual(PortfolioMath.stopStatus(position("A", last: 80)), .near)      // 6.7% above
        XCTAssertEqual(PortfolioMath.stopStatus(position("A", last: 75)), .near)      // exactly at stop
        XCTAssertEqual(PortfolioMath.stopStatus(position("A", last: 70)), .breached)
        XCTAssertEqual(PortfolioMath.stopStatus(position("A", last: nil)), .unknown)
    }

    func testTotalsAcrossAllocations() {
        let one = allocation([position("A", last: 120)])            // cost 1000, value 1200
        let two = allocation([position("B", last: 90)])             // cost 1000, value 900
        let totals = PortfolioMath.totals([one, two])
        XCTAssertEqual(totals.cost, 2000)
        XCTAssertEqual(totals.value, 2100)
        XCTAssertEqual(totals.pnl, 100)
        XCTAssertEqual(totals.pnlPct ?? 0, 0.05, accuracy: 1e-9)
        XCTAssertNil(PortfolioMath.totals([]).pnlPct)
    }

    func testLatestPriceDate() {
        let basket = allocation([position("A", last: 1), position("B", last: nil)])
        XCTAssertEqual(PortfolioMath.latestPriceDate([basket]), "2026-10-09")
        XCTAssertNil(PortfolioMath.latestPriceDate([allocation([position("B", last: nil)])]))
    }

    func testDollarFormatting() {
        XCTAssertEqual(PortfolioMath.dollars(11694.4), "$11,694")
        XCTAssertEqual(PortfolioMath.signedDollars(1234.6), "+$1,235")
        XCTAssertEqual(PortfolioMath.signedDollars(-56.2), "-$56")
        XCTAssertEqual(PortfolioMath.signedDollars(0), "$0")
        XCTAssertEqual(PortfolioMath.signedDollars(nil), "n/a")
        XCTAssertEqual(PortfolioMath.weight(0.2714), "27.1%")
    }

    func testPositionsFixtureCarriesRebalanceBand() throws {
        let url = try XCTUnwrap(Bundle(for: Self.self).url(forResource: "positions", withExtension: "json"))
        let response = try APIClient.decoder.decode(PositionsResponse.self, from: Data(contentsOf: url))
        XCTAssertEqual(response.allocations.first?.positions.first?.rebalanceBandPct, 0.2)
    }
}
