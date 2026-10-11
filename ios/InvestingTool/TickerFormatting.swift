import Foundation

/// Chart windows over the one year of closes the detail screen loads once.
enum ChartRange: String, CaseIterable, Identifiable {
    case oneMonth = "1M"
    case threeMonths = "3M"
    case sixMonths = "6M"
    case oneYear = "1Y"

    var id: String { rawValue }

    /// Trading days in the window.
    var days: Int {
        switch self {
        case .oneMonth: 21
        case .threeMonths: 63
        case .sixMonths: 126
        case .oneYear: 252
        }
    }

    /// The most recent `days` points that have a close, oldest first.
    func slice(_ points: [PricePoint]) -> [PricePoint] {
        Array(points.filter { $0.close != nil }.suffix(days))
    }
}

/// Pure display logic for the Tickers tab, kept out of views so it can be unit-tested.
enum TickerFormatting {
    static func compactDollars(_ value: Double?) -> String {
        guard let value else { return "n/a" }
        let sign = value < 0 ? "-" : ""
        let magnitude = abs(value)
        switch magnitude {
        case 1e12...: return sign + String(format: "$%.2fT", magnitude / 1e12)
        case 1e9...: return sign + String(format: "$%.1fB", magnitude / 1e9)
        case 1e6...: return sign + String(format: "$%.1fM", magnitude / 1e6)
        case 1e3...: return sign + String(format: "$%.0fK", magnitude / 1e3)
        default: return sign + String(format: "$%.0f", magnitude)
        }
    }

    static func signedPercent(_ fraction: Double?) -> String {
        guard let fraction else { return "n/a" }
        let pct = fraction * 100
        return pct > 0 ? String(format: "+%.1f%%", pct) : String(format: "%.1f%%", pct)
    }

    static func rsiLabel(_ rsi: Double?) -> String? {
        guard let rsi else { return nil }
        if rsi >= 70 { return "overbought" }
        if rsi <= 30 { return "oversold" }
        return nil
    }

    static func flag(_ value: Int?) -> String {
        switch value {
        case 1: "✓"
        case 0: "✗"
        default: "n/a"
        }
    }

    /// Change from the first to the last close in `points`; nil with fewer than two points or a zero start.
    static func change(_ points: [PricePoint]) -> Double? {
        guard points.count >= 2, let first = points.first?.close, let last = points.last?.close, first != 0 else {
            return nil
        }
        return last / first - 1
    }

    /// The API sends "" for an unknown sector; treat it like a missing value.
    static func present(_ text: String?) -> String? {
        guard let text, !text.isEmpty else { return nil }
        return text
    }
}
