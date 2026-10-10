import Foundation

enum APIError: Error, Equatable, LocalizedError {
    case unreachable
    case server(status: Int, message: String)
    case decoding(String)

    var errorDescription: String? {
        switch self {
        case .unreachable: "Can't reach the API."
        case .server(let status, let message): "Server error \(status): \(message)"
        case .decoding(let detail): "Unexpected response: \(detail)"
        }
    }
}

/// Talks to the investing-tool API (`python3 -m api.server`). The simulator shares the Mac's localhost.
struct APIClient {
    static let defaultBaseURL = URL(string: "http://localhost:8765")!

    static let decoder: JSONDecoder = {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return decoder
    }()

    private static let unreachableCodes: Set<URLError.Code> = [
        .cannotConnectToHost, .cannotFindHost, .timedOut, .networkConnectionLost, .notConnectedToInternet,
    ]

    var baseURL: URL = APIClient.defaultBaseURL
    var session: URLSession = .shared

    func market() async throws -> MarketResponse {
        try await get("market")
    }

    func get<T: Decodable>(_ path: String, query: [URLQueryItem] = []) async throws -> T {
        var components = URLComponents(url: baseURL.appendingPathComponent(path), resolvingAgainstBaseURL: false)!
        if !query.isEmpty { components.queryItems = query }
        let request = URLRequest(url: components.url!, timeoutInterval: 10)

        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.data(for: request)
        } catch let error as URLError where Self.unreachableCodes.contains(error.code) {
            throw APIError.unreachable
        }

        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        guard (200..<300).contains(status) else {
            let message = (try? JSONDecoder().decode([String: String].self, from: data))?["error"] ?? "HTTP \(status)"
            throw APIError.server(status: status, message: message)
        }
        do {
            return try Self.decoder.decode(T.self, from: data)
        } catch {
            throw APIError.decoding(String(describing: error))
        }
    }
}
