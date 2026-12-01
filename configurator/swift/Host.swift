// SPDX-License-Identifier: GPL-2.0-only
// Client of daysetta-hostd, the Linux base's settings service (macOS reaches it on the private link, 192.168.77.1:8700).
import Foundation

struct WifiNetwork: Codable, Identifiable { var ssid: String; var signal: Int; var security: String; var in_use: Bool; var id: String { ssid } }
struct WifiScan: Codable { var networks: [WifiNetwork]; var error: String? }
struct NetDevice: Codable { var device: String; var type: String; var state: String; var connection: String }
struct NetworkInfo: Codable { var devices: [NetDevice]; var connectivity: String }
struct BTDevice: Codable, Identifiable { var mac: String; var name: String; var paired: Bool; var connected: Bool; var id: String { mac } }
struct BTInfo: Codable { var powered: Bool; var devices: [BTDevice]; var error: String? }
struct GPUInfo: Codable, Identifiable { var card: String; var driver: String; var render_node: Bool; var id: String { card } }
struct AudioCard: Codable, Identifiable { var card: String; var id_: String; var id: String { card }
    enum CodingKeys: String, CodingKey { case card; case id_ = "id" } }
struct Hardware: Codable { var gpus: [GPUInfo]; var audio: [AudioCard] }
struct DisplayInfo: Codable { var framebuffer: String }
struct Config: Codable { var GPU_MODE: String?; var CPUS: String?; var FB_WIDTH: String?; var FB_HEIGHT: String? }
struct DriverModule: Codable, Identifiable { var name: String; var loaded: Bool; var persist: Bool; var hardware: Bool; var id: String { name } }
struct DriverCategory: Codable, Identifiable { var category: String; var modules: [DriverModule]; var id: String { category } }
struct Drivers: Codable { var categories: [DriverCategory] }
struct Status: Codable { var uptime_s: Int; var ncpu: Int; var mem_total_mb: Int; var kernel: String }
struct Caps: Codable { var table: String }
struct Reply: Codable { var ok: Bool?; var message: String?; var error: String? }

enum HostError: Error, LocalizedError {
    case unreachable
    var errorDescription: String? { "The DaySetta base is not answering (192.168.77.1:8700)." }
}

enum Host {
    static let base = URL(string: "http://192.168.77.1:8700/api/")!
    static let session: URLSession = {
        let c = URLSessionConfiguration.ephemeral; c.timeoutIntervalForRequest = 60; c.waitsForConnectivity = false
        return URLSession(configuration: c)
    }()

    static func get<T: Decodable>(_ path: String, as: T.Type = T.self) async throws -> T {
        do {
            let (d, _) = try await session.data(from: base.appendingPathComponent(path))
            return try JSONDecoder().decode(T.self, from: d)
        } catch let e as DecodingError { throw e } catch { throw HostError.unreachable }
    }

    @discardableResult
    static func post(_ path: String, _ body: [String: Any] = [:]) async throws -> Reply {
        var r = URLRequest(url: base.appendingPathComponent(path)); r.httpMethod = "POST"
        r.httpBody = try JSONSerialization.data(withJSONObject: body)
        do {
            let (d, _) = try await session.data(for: r)
            return try JSONDecoder().decode(Reply.self, from: d)
        } catch let e as DecodingError { throw e } catch { throw HostError.unreachable }
    }
}
