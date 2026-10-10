import SwiftUI

struct ComingSoonView: View {
    let title: String
    let stage: Int

    var body: some View {
        NavigationStack {
            ContentUnavailableView(title, systemImage: "hammer", description: Text("Coming in stage \(stage)."))
                .navigationTitle(title)
        }
    }
}
