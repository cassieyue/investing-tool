import SwiftUI

struct UnreachableView: View {
    let error: APIError
    let retry: () -> Void

    var body: some View {
        ContentUnavailableView {
            Label(error == .unreachable ? "Can't reach the API" : "Something went wrong",
                  systemImage: "wifi.exclamationmark")
        } description: {
            if error == .unreachable {
                Text("Start it on your Mac from the investing-tool folder:\n`python3 -m api.server`")
            } else {
                Text(error.errorDescription ?? "")
            }
        } actions: {
            Button("Retry", action: retry).buttonStyle(.borderedProminent)
        }
    }
}
