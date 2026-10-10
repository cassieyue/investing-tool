import Foundation

enum Tint: Equatable {
    case positive, neutral, negative, unknown
}

/// Pure display logic for the Market tab, kept out of views so it can be unit-tested.
enum MarketFormatting {
    static func tint(forRegime regime: String?) -> Tint {
        switch regime {
        case "Risk-On": .positive
        case "Neutral": .neutral
        case "Risk-Off": .negative
        default: .unknown
        }
    }

    static func tint(forJobStatus status: String) -> Tint {
        switch status {
        case "success": .positive
        case "partial": .neutral
        case "failure": .negative
        default: .unknown
        }
    }

    static func rankArrow(_ change: Int?) -> String {
        guard let change, change != 0 else { return "–" }
        return change > 0 ? "▲\(change)" : "▼\(-change)"
    }

    static func number(_ value: Double?, digits: Int) -> String {
        guard let value else { return "n/a" }
        return String(format: "%.\(digits)f", value)
    }
}
