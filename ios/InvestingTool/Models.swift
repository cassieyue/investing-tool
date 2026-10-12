import Foundation

struct MarketResponse: Decodable, Equatable {
    let macro: Macro?
    let sectors: [Sector]
    let sectorDate: String?
    let screener: Screener
    let jobs: [Job]
    let undeliveredAlerts: Int
}

struct Macro: Decodable, Equatable {
    let date: String
    let regime: String?
    let regimeScore: Int?
    let vix: Double?
    let yieldCurve: Double?
    let spxVs200Ma: Int?
    let breadthPct: Double?
}

struct Sector: Decodable, Equatable, Identifiable {
    let sector: String
    let rank: Int
    let rankChange: Int?
    let compositeScore: Double?
    var id: String { sector }
}

struct Screener: Decodable, Equatable {
    let profile: String
    let runDate: String?
    let shortlist: [Pick]
}

struct Pick: Decodable, Equatable, Identifiable {
    let ticker: String
    let compositeScore: Double?
    var id: String { ticker }
}

struct Job: Decodable, Equatable, Identifiable {
    let jobName: String
    let runDate: String
    let status: String
    var id: String { jobName }
}

struct TickerSummary: Decodable, Equatable, Identifiable {
    let ticker: String
    let name: String
    let sector: String?
    let securityType: String
    var id: String { ticker }
}

struct TickerDetail: Decodable, Equatable {
    let ticker: String
    let name: String
    let sector: String?
    let industry: String?
    let securityType: String
    let marketCap: Double?
    let signals: Signals?
    let financials: Financials?
    let thesis: Thesis?
}

struct Signals: Decodable, Equatable {
    let date: String
    let above50Ma: Int?
    let above200Ma: Int?
    let maAlignment: Int?
    let rsi: Double?
    let macdSignal: String?
    let rsVsSector: Double?
}

struct Financials: Decodable, Equatable {
    let period: String
    let reportDate: String
    let revenue: Double?
    let grossProfit: Double?
    let ebitda: Double?
    let netIncome: Double?
    let epsDiluted: Double?
    let fcf: Double?
    let peTtm: Double?
    let evEbitdaTtm: Double?
    let revenueGrowthTtm: Double?
}

struct Thesis: Decodable, Equatable {
    let date: String
    let thesisText: String
}

struct PricePoint: Decodable, Equatable {
    let date: String
    let close: Double?

    private static let dayFormatter: DateFormatter = {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = TimeZone(identifier: "UTC")
        formatter.dateFormat = "yyyy-MM-dd"
        return formatter
    }()

    /// The trading day as a Date (UTC midnight) for charting; nil if the API sent an unexpected format.
    var day: Date? { Self.dayFormatter.date(from: date) }
}

struct PositionsResponse: Decodable, Equatable {
    let allocations: [Allocation]
}

struct Allocation: Decodable, Equatable, Identifiable {
    let name: String
    let positions: [Position]
    let costBasis: Double
    let marketValue: Double
    let pnlPct: Double?
    var id: String { name }
}

struct Position: Decodable, Equatable, Identifiable {
    let ticker: String
    let targetWeight: Double
    let entryDate: String
    let entryPrice: Double
    let shares: Double
    let lastClose: Double?
    let lastDate: String?
    let pnlPct: Double?
    let stopLossPrice: Double
    let pctToStop: Double?
    let rebalanceBandPct: Double
    let status: String
    var id: String { ticker }
}
