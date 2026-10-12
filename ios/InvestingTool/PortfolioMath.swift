import Foundation

enum StopStatus: Equatable {
    case ok, near, breached, unknown
}

struct PortfolioTotals: Equatable {
    let cost: Double
    let value: Double
    var pnl: Double { value - cost }
    var pnlPct: Double? { cost > 0 ? value / cost - 1 : nil }
}

/// Pure portfolio logic for the Portfolio tab, kept out of views so it can be unit-tested.
enum PortfolioMath {
    /// Within this fraction above the stop counts as "near".
    static let nearStopThreshold = 0.10

    /// Priced at the last close; an unpriced position counts at entry, matching the API's totals.
    static func value(_ position: Position) -> Double {
        position.shares * (position.lastClose ?? position.entryPrice)
    }

    static func pnlDollars(_ position: Position) -> Double? {
        position.lastClose.map { position.shares * ($0 - position.entryPrice) }
    }

    static func currentWeight(_ position: Position, in allocation: Allocation) -> Double? {
        guard allocation.marketValue > 0 else { return nil }
        return value(position) / allocation.marketValue
    }

    /// True when the weight has drifted from target by more than the position's band, measured
    /// relative to target (portfolio_positions.rebalance_band_pct is a relative band).
    static func needsRebalance(_ position: Position, in allocation: Allocation) -> Bool {
        guard position.targetWeight > 0, let weight = currentWeight(position, in: allocation) else { return false }
        return abs(weight / position.targetWeight - 1) > position.rebalanceBandPct
    }

    static func stopStatus(_ position: Position) -> StopStatus {
        guard let distance = position.pctToStop else { return .unknown }
        if distance < 0 { return .breached }
        if distance <= nearStopThreshold { return .near }
        return .ok
    }

    static func totals(_ allocations: [Allocation]) -> PortfolioTotals {
        PortfolioTotals(cost: allocations.reduce(0) { $0 + $1.costBasis },
                        value: allocations.reduce(0) { $0 + $1.marketValue })
    }

    /// ISO dates sort lexically, so the max string is the latest day.
    static func latestPriceDate(_ allocations: [Allocation]) -> String? {
        allocations.flatMap(\.positions).compactMap(\.lastDate).max()
    }

    private static let dollarFormatter: NumberFormatter = {
        let formatter = NumberFormatter()
        formatter.locale = Locale(identifier: "en_US")
        formatter.numberStyle = .currency
        formatter.maximumFractionDigits = 0
        return formatter
    }()

    static func dollars(_ value: Double) -> String {
        dollarFormatter.string(from: NSNumber(value: value)) ?? "n/a"
    }

    static func signedDollars(_ value: Double?) -> String {
        guard let value else { return "n/a" }
        let rounded = value.rounded()
        if rounded == 0 { return "$0" }
        return (rounded > 0 ? "+" : "-") + dollars(abs(rounded))
    }

    static func weight(_ fraction: Double) -> String {
        String(format: "%.1f%%", fraction * 100)
    }
}
