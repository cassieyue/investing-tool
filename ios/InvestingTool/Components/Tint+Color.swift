import SwiftUI

extension Tint {
    var color: Color {
        switch self {
        case .positive: .green
        case .neutral: .orange
        case .negative: .red
        case .unknown: .gray
        }
    }
}
