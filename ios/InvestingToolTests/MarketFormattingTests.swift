import XCTest
@testable import InvestingTool

final class MarketFormattingTests: XCTestCase {
    func testRegimeTint() {
        XCTAssertEqual(MarketFormatting.tint(forRegime: "Risk-On"), .positive)
        XCTAssertEqual(MarketFormatting.tint(forRegime: "Neutral"), .neutral)
        XCTAssertEqual(MarketFormatting.tint(forRegime: "Risk-Off"), .negative)
        XCTAssertEqual(MarketFormatting.tint(forRegime: nil), .unknown)
    }

    func testJobStatusTint() {
        XCTAssertEqual(MarketFormatting.tint(forJobStatus: "success"), .positive)
        XCTAssertEqual(MarketFormatting.tint(forJobStatus: "partial"), .neutral)
        XCTAssertEqual(MarketFormatting.tint(forJobStatus: "failure"), .negative)
        XCTAssertEqual(MarketFormatting.tint(forJobStatus: "running"), .unknown)
    }

    func testRankArrow() {
        XCTAssertEqual(MarketFormatting.rankArrow(3), "▲3")
        XCTAssertEqual(MarketFormatting.rankArrow(-2), "▼2")
        XCTAssertEqual(MarketFormatting.rankArrow(0), "–")
        XCTAssertEqual(MarketFormatting.rankArrow(nil), "–")
    }

    func testNumber() {
        XCTAssertEqual(MarketFormatting.number(15.3100004, digits: 1), "15.3")
        XCTAssertEqual(MarketFormatting.number(1.255, digits: 2), "1.25")
        XCTAssertEqual(MarketFormatting.number(nil, digits: 2), "n/a")
    }
}
