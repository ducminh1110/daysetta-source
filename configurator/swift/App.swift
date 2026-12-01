// SPDX-License-Identifier: GPL-2.0-only
// DaySetta Configurator: Wi-Fi, Bluetooth, graphics, drivers and power of the Linux base, from inside macOS.
import SwiftUI

enum Pane: String, CaseIterable, Identifiable {
    case wifi = "Wi-Fi", bluetooth = "Bluetooth", graphics = "Display & Graphics", drivers = "Drivers", sound = "Sound", power = "Power", about = "About"
    var id: String { rawValue }
    var symbol: String {
        switch self {
        case .wifi: return "wifi"
        case .bluetooth: return "dot.radiowaves.right"
        case .graphics: return "display"
        case .drivers: return "puzzlepiece.extension"
        case .sound: return "speaker.wave.2"
        case .power: return "power"
        case .about: return "info.circle"
        }
    }
    var tint: Color {
        switch self {
        case .wifi, .bluetooth: return .blue
        case .graphics: return .indigo
        case .drivers: return .orange
        case .sound: return .pink
        case .power, .about: return .gray
        }
    }
}

@main
struct ConfiguratorApp: App {
    var body: some Scene {
        WindowGroup("DaySetta Configurator") { RootView().frame(minWidth: 760, minHeight: 500) }
            .defaultSize(width: 940, height: 660)
    }
}

struct RootView: View {
    @State private var pane: Pane? = .wifi
    var body: some View {
        NavigationSplitView {
            List(Pane.allCases, selection: $pane) { p in
                Label { Text(p.rawValue) } icon: {
                    Image(systemName: p.symbol).foregroundStyle(.white).frame(width: 22, height: 22)
                        .background(p.tint.gradient, in: RoundedRectangle(cornerRadius: 6))
                }.tag(p)
            }.navigationSplitViewColumnWidth(min: 190, ideal: 210, max: 260)
        } detail: {
            switch pane ?? .wifi {
            case .wifi: WifiPane()
            case .bluetooth: BluetoothPane()
            case .graphics: GraphicsPane()
            case .drivers: DriversPane()
            case .sound: SoundPane()
            case .power: PowerPane()
            case .about: AboutPane()
            }
        }
    }
}

/// One pane's loading state, with the message the user sees when the base does not answer.
struct Loadable<Content: View>: View {
    let title: String
    let load: () async throws -> Void
    let content: () -> Content
    @State private var error: String?
    var body: some View {
        Group {
            if let error {
                ContentUnavailableView("Can't reach the base", systemImage: "exclamationmark.triangle", description: Text(error))
            } else { content() }
        }
        .navigationTitle(title)
        .task { await run() }
        .toolbar { ToolbarItem { Button { Task { await run() } } label: { Image(systemName: "arrow.clockwise") }.help("Reload") } }
    }
    func run() async { do { try await load(); error = nil } catch { self.error = error.localizedDescription } }
}

struct WifiPane: View {
    @State private var nets: [WifiNetwork] = []
    @State private var info: NetworkInfo?
    @State private var scanning = false
    @State private var joining: WifiNetwork?
    @State private var password = ""
    @State private var message = ""
    var body: some View {
        Loadable(title: "Wi-Fi", load: refresh) {
            Form {
                Section {
                    LabeledContent("Status", value: info?.connectivity.capitalized ?? "…")
                    if !(info?.devices.contains { $0.type == "wifi" } ?? true) { Text("No Wi-Fi adapter found: macOS uses the wired network of the base.").foregroundStyle(.secondary) }
                }
                Section("Networks") {
                    if scanning { ProgressView().controlSize(.small) }
                    ForEach(nets) { n in
                        HStack {
                            VStack(alignment: .leading) { Text(n.ssid); Text(n.security.isEmpty || n.security == "--" ? "Open" : n.security).font(.caption).foregroundStyle(.secondary) }
                            Spacer()
                            Image(systemName: "wifi", variableValue: Double(n.signal) / 100).foregroundStyle(.secondary)
                            if n.in_use { Text("Connected").font(.caption).foregroundStyle(.green) }
                            Button(n.in_use ? "Disconnect" : "Join") { n.in_use ? disconnect() : startJoin(n) }
                        }
                    }
                }
                if !message.isEmpty { Text(message).foregroundStyle(.secondary) }
            }.formStyle(.grouped)
        }
        .sheet(item: $joining) { n in
            VStack(spacing: 14) {
                Text("Password for “\(n.ssid)”").font(.headline)
                SecureField("Password", text: $password).textFieldStyle(.roundedBorder).frame(width: 260)
                HStack { Button("Cancel") { joining = nil }; Button("Join") { join(n) }.keyboardShortcut(.defaultAction) }
            }.padding(24)
        }
    }
    func refresh() async throws {
        info = try await Host.get("network", as: NetworkInfo.self)
        scanning = true; defer { scanning = false }
        nets = try await Host.get("wifi/scan", as: WifiScan.self).networks
    }
    func startJoin(_ n: WifiNetwork) { if n.security.isEmpty || n.security == "--" { password = ""; join(n) } else { password = ""; joining = n } }
    func join(_ n: WifiNetwork) {
        joining = nil; message = "Connecting to \(n.ssid)…"
        Task { let r = try? await Host.post("wifi/connect", ["ssid": n.ssid, "password": password]); message = r?.ok == true ? "Connected" : (r?.message ?? r?.error ?? "Failed"); try? await refresh() }
    }
    func disconnect() { Task { _ = try? await Host.post("wifi/disconnect"); try? await refresh() } }
}

struct BluetoothPane: View {
    @State private var bt: BTInfo?
    @State private var message = ""
    var body: some View {
        Loadable(title: "Bluetooth", load: refresh) {
            Form {
                Section {
                    Toggle("Bluetooth", isOn: Binding(get: { bt?.powered ?? false }, set: { v in Task { _ = try? await Host.post("bluetooth/power", ["on": v]); try? await refresh() } }))
                    if let e = bt?.error, !e.isEmpty, bt?.devices.isEmpty ?? true { Text(e).foregroundStyle(.secondary) }
                }
                Section("Devices") {
                    ForEach(bt?.devices ?? []) { d in
                        HStack {
                            VStack(alignment: .leading) { Text(d.name); Text(d.mac).font(.caption).foregroundStyle(.secondary) }
                            Spacer()
                            if d.connected { Text("Connected").font(.caption).foregroundStyle(.green) } else if d.paired { Text("Paired").font(.caption).foregroundStyle(.secondary) }
                            Button(d.connected ? "Disconnect" : d.paired ? "Connect" : "Pair") { act(d.connected ? "disconnect" : d.paired ? "connect" : "pair", d) }
                            Button("Remove") { act("remove", d) }
                        }
                    }
                    Button("Scan for devices") { message = "Scanning…"; Task { _ = try? await Host.post("bluetooth/scan"); message = ""; try? await refresh() } }
                }
                if !message.isEmpty { Text(message).foregroundStyle(.secondary) }
            }.formStyle(.grouped)
        }
    }
    func refresh() async throws { bt = try await Host.get("bluetooth", as: BTInfo.self) }
    func act(_ a: String, _ d: BTDevice) { message = "Working…"; Task { let r = try? await Host.post("bluetooth/\(a)", ["mac": d.mac]); message = r?.ok == true ? "" : (r?.message ?? r?.error ?? "Failed"); try? await refresh() } }
}

struct GraphicsPane: View {
    @State private var mode = "minimal"
    @State private var cpus = "auto"
    @State private var width = "auto"
    @State private var height = "auto"
    @State private var hw: Hardware?
    @State private var native = ""
    @State private var message = ""
    @State private var confirmRestart = false
    var body: some View {
        Loadable(title: "Display & Graphics", load: refresh) {
            Form {
                Section {
                    Picker("Graphics mode", selection: $mode) { Text("Full").tag("full"); Text("Minimal").tag("minimal") }.pickerStyle(.segmented)
                    Text(mode == "full" ? "Full: a machine with a physical GPU. Hardware graphics through the Linux GPU driver." : "Minimal: a virtual GPU or none. macOS draws on the CPU.").font(.caption).foregroundStyle(.secondary)
                    LabeledContent("Processors for macOS") { TextField("auto", text: $cpus).frame(width: 70).multilineTextAlignment(.trailing) }
                    LabeledContent("Resolution") { HStack { TextField("auto", text: $width).frame(width: 70); Text("×"); TextField("auto", text: $height).frame(width: 70) } }
                    Text("Native: \(native). Changes apply the next time the machine starts.").font(.caption).foregroundStyle(.secondary)
                }
                Section("Graphics adapters") {
                    ForEach(hw?.gpus ?? []) { g in LabeledContent(g.card, value: g.driver + (g.render_node ? " · 3D capable" : " · display only")) }
                    if hw?.gpus.isEmpty ?? true { Text("No GPU").foregroundStyle(.secondary) }
                }
                Section {
                    HStack { Button("Save") { save() }.keyboardShortcut(.defaultAction); Button("Restart now…") { confirmRestart = true }; Text(message).foregroundStyle(.secondary) }
                }
            }.formStyle(.grouped)
        }
        .confirmationDialog("Restart the machine now?", isPresented: $confirmRestart) { Button("Restart", role: .destructive) { Task { _ = try? await Host.post("power", ["action": "restart"]) } } }
    }
    func refresh() async throws {
        let c = try await Host.get("config", as: Config.self); mode = c.GPU_MODE ?? "minimal"; cpus = c.CPUS ?? "auto"; width = c.FB_WIDTH ?? "auto"; height = c.FB_HEIGHT ?? "auto"
        hw = try await Host.get("hardware", as: Hardware.self); native = (try await Host.get("displays", as: DisplayInfo.self)).framebuffer
    }
    func save() { Task { let r = try? await Host.post("config", ["GPU_MODE": mode, "CPUS": cpus, "FB_WIDTH": width, "FB_HEIGHT": height]); message = r?.ok == true ? "Saved: applies at restart" : (r?.error ?? "Failed") } }
}

struct DriversPane: View {
    @State private var cats: [DriverCategory] = []
    @State private var other = ""
    @State private var message = ""
    var body: some View {
        Loadable(title: "Drivers", load: refresh) {
            Form {
                Section { Text("Drivers load into the Linux base, which owns the hardware. “Detected” means the machine has a device that wants the driver.").font(.caption).foregroundStyle(.secondary) }
                ForEach(cats) { c in
                    let shown = c.modules.filter { $0.hardware || $0.loaded || $0.persist }
                    if !shown.isEmpty {
                        Section(c.category) {
                            ForEach(shown) { m in
                                HStack {
                                    Text(m.name)
                                    if m.hardware { Text("Detected").font(.caption).padding(.horizontal, 6).background(.blue.opacity(0.15), in: Capsule()) }
                                    Spacer()
                                    Button(m.loaded ? "Unload" : "Load") { act(m.loaded ? "unload" : "load", m.name) }
                                    Toggle("At startup", isOn: Binding(get: { m.persist }, set: { v in Task { _ = try? await Host.post("drivers/persist", ["module": m.name, "enabled": v]); try? await refresh() } })).labelsHidden()
                                }
                            }
                        }
                    }
                }
                Section("Load another driver") { HStack { TextField("module name", text: $other); Button("Load") { act("load", other) } } }
                if !message.isEmpty { Text(message).foregroundStyle(.secondary) }
            }.formStyle(.grouped)
        }
    }
    func refresh() async throws { cats = try await Host.get("drivers", as: Drivers.self).categories }
    func act(_ a: String, _ m: String) { Task { let r = try? await Host.post("drivers/\(a)", ["module": m]); message = r?.ok == true ? "Done" : (r?.message ?? r?.error ?? "Failed"); try? await refresh() } }
}

struct SoundPane: View {
    @State private var hw: Hardware?
    var body: some View {
        Loadable(title: "Sound", load: { hw = try await Host.get("hardware", as: Hardware.self) }) {
            Form {
                Section("Sound cards") {
                    ForEach(hw?.audio ?? []) { a in LabeledContent(a.id_, value: a.card) }
                    if hw?.audio.isEmpty ?? true { Text("No sound card found by the Linux base. Load a sound driver in Drivers (Sound), for example snd_hda_intel or snd_usb_audio.").foregroundStyle(.secondary) }
                }
            }.formStyle(.grouped)
        }
    }
}

struct PowerPane: View {
    @State private var ask: String?
    var body: some View {
        Form {
            Section {
                LabeledContent("Restart") { Button("Restart…") { ask = "restart" } }
                LabeledContent("Shut Down") { Button("Shut Down…") { ask = "shutdown" } }
                Text("This restarts or powers off the whole machine: the Linux base and macOS.").font(.caption).foregroundStyle(.secondary)
            }
        }.formStyle(.grouped).navigationTitle("Power")
        .confirmationDialog(ask == "restart" ? "Restart the machine?" : "Shut down the machine?", isPresented: Binding(get: { ask != nil }, set: { if !$0 { ask = nil } })) {
            Button(ask == "restart" ? "Restart" : "Shut Down", role: .destructive) { let a = ask ?? ""; Task { _ = try? await Host.post("power", ["action": a]) } }
        }
    }
}

struct AboutPane: View {
    @State private var st: Status?
    @State private var caps = ""
    var body: some View {
        Loadable(title: "About", load: { st = try await Host.get("status", as: Status.self); caps = (try await Host.get("caps", as: Caps.self)).table }) {
            Form {
                Section("Linux base") {
                    LabeledContent("Kernel", value: st?.kernel ?? "…")
                    LabeledContent("Processors", value: "\(st?.ncpu ?? 0)")
                    LabeledContent("Memory", value: "\(st?.mem_total_mb ?? 0) MB")
                    LabeledContent("Uptime", value: "\((st?.uptime_s ?? 0) / 60) min")
                }
                Section("This machine and how each feature is covered") { Text(caps).font(.system(.caption, design: .monospaced)).textSelection(.enabled) }
            }.formStyle(.grouped)
        }
    }
}
