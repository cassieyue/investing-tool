import XCTest
@testable import InvestingTool

final class TickerFormattingTests: XCTestCase {
    func testCompactDollars() {
        XCTAssertEqual(TickerFormatting.compactDollars(4.2e12), "$4.20T")
        XCTAssertEqual(TickerFormatting.compactDollars(3.502e11), "$350.2B")
        XCTAssertEqual(TickerFormatting.compactDollars(1.23e7), "$12.3M")
        XCTAssertEqual(TickerFormatting.compactDollars(950_000), "$950K")
        XCTAssertEqual(TickerFormatting.compactDollars(-2.5e9), "-$2.5B")
        XCTAssertEqual(TickerFormatting.compactDollars(nil), "n/a")
    }

    func testSignedPercent() {
        XCTAssertEqual(TickerFormatting.signedPercent(0.2346), "+23.5%")
        XCTAssertEqual(TickerFormatting.signedPercent(-0.051), "-5.1%")
        XCTAssertEqual(TickerFormatting.signedPercent(0), "0.0%")
        XCTAssertEqual(TickerFormatting.signedPercent(nil), "n/a")
    }

    func testRSILabel() {
        XCTAssertEqual(TickerFormatting.rsiLabel(75), "overbought")
        XCTAssertEqual(TickerFormatting.rsiLabel(70), "overbought")
        XCTAssertEqual(TickerFormatting.rsiLabel(25), "oversold")
        XCTAssertEqual(TickerFormatting.rsiLabel(30), "oversold")
        XCTAssertNil(TickerFormatting.rsiLabel(50))
        XCTAssertNil(TickerFormatting.rsiLabel(nil))
    }

    func testFlag() {
        XCTAssertEqual(TickerFormatting.flag(1), "✓")
        XCTAssertEqual(TickerFormatting.flag(0), "✗")
        XCTAssertEqual(TickerFormatting.flag(nil), "n/a")
    }

    private func points(_ closes: [Double?]) -> [PricePoint] {
        closes.enumerated().map { i, close in PricePoint(date: String(format: "2026-01-%02d", i + 1), close: close) }
    }

    func testRangeSliceTakesMostRecentDaysAndDropsNilCloses() {
        let all = points(Array(repeating: 1.0, count: 300).enumerated().map { Double($0.offset) })
        XCTAssertEqual(ChartRange.oneMonth.slice(all).count, 21)
        XCTAssertEqual(ChartRange.oneMonth.slice(all).last?.close, 299)
        XCTAssertEqual(ChartRange.oneYear.slice(all).count, 252)
        XCTAssertEqual(ChartRange.threeMonths.slice(points([1, nil, 3])).map(\.close), [1, 3])
    }

    func testChange() {
        XCTAssertEqual(TickerFormatting.change(points([100, 90, 125])) ?? 0, 0.25, accuracy: 1e-9)
        XCTAssertNil(TickerFormatting.change(points([100])))
        XCTAssertNil(TickerFormatting.change(points([0, 5])))
    }

    func testPricePointDayParsesISODate() {
        let day = PricePoint(date: "2026-10-08", close: 1).day
        let parts = Calendar(identifier: .gregorian).dateComponents(in: TimeZone(identifier: "UTC")!, from: try! XCTUnwrap(day))
        XCTAssertEqual([parts.year, parts.month, parts.day], [2026, 10, 8])
        XCTAssertNil(PricePoint(date: "bad", close: 1).day)
    }

    func testAPIErrorMapping() {
        XCTAssertNil(APIError.from(CancellationError()))
        XCTAssertNil(APIError.from(URLError(.cancelled)))
        XCTAssertEqual(APIError.from(APIError.unreachable), .unreachable)
        XCTAssertEqual(APIError.from(URLError(.badServerResponse)), .transport(URLError(.badServerResponse).localizedDescription))
    }

    func testNotFound() {
        XCTAssertTrue(APIError.server(status: 404, message: "unknown ticker: ZZZ").isNotFound)
        XCTAssertFalse(APIError.server(status: 500, message: "x").isNotFound)
        XCTAssertFalse(APIError.unreachable.isNotFound)
    }
}
