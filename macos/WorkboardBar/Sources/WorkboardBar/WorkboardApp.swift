import AppKit
import SwiftUI

@main
enum Entry {
    static func main() {
        if CommandLine.arguments.contains("--snapshot") {
            MainActor.assumeIsolated { SnapshotRenderer.run(CommandLine.arguments) }
            return
        }
        WorkboardApp.main()
    }
}

struct WorkboardApp: App {
    @StateObject private var store = Store()

    var body: some Scene {
        MenuBarExtra {
            PanelView()
                .environmentObject(store)
                .onAppear { store.panelVisible(true) }
                .onDisappear { store.panelVisible(false) }
        } label: {
            MenuBarLabel(counts: store.board.counts)
        }
        .menuBarExtraStyle(.window)
    }
}

struct MenuBarLabel: View {
    let counts: Counts

    var body: some View {
        let attention = counts.needsYou + counts.unsorted
        HStack(spacing: 3) {
            Image(systemName: attention > 0 ? "square.stack.3d.up.badge.automatic.fill" : "square.stack.3d.up.fill")
            Text(attention > 0 ? "\(counts.open) · \(attention)!" : "\(counts.open)")
        }
    }
}

/// Renders the panel to a PNG without a screen, for design checks:
/// WorkboardBar --snapshot out.png --json board.json [--dark]
@MainActor
enum SnapshotRenderer {
    static func run(_ args: [String]) {
        func value(after flag: String) -> String? {
            guard let index = args.firstIndex(of: flag), index + 1 < args.count else { return nil }
            return args[index + 1]
        }
        guard let out = value(after: "--snapshot"), let json = value(after: "--json") else {
            FileHandle.standardError.write("usage: --snapshot out.png --json board.json [--dark] [--filter name] [--room points] [--refreshing]\n".data(using: .utf8)!)
            exit(2)
        }
        let dark = args.contains("--dark")
        _ = NSApplication.shared
        NSApp.setActivationPolicy(.prohibited)

        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        guard let data = FileManager.default.contents(atPath: json), let board = try? decoder.decode(Board.self, from: data) else {
            FileHandle.standardError.write("could not read \(json)\n".data(using: .utf8)!)
            exit(1)
        }
        let store = Store(preview: board)
        if let name = value(after: "--filter"), let filter = BoardFilter(rawValue: name) { store.filter = filter }
        if args.contains("--refreshing") { store.manualRefreshing = true }

        // --room N: render the real scrolling panel as if the screen had N points below the menu bar.
        let room = value(after: "--room").flatMap { Double($0) }.map { CGFloat($0) }
        let root = PanelView(scrolls: room != nil, screenRoom: room)
            .environmentObject(store)
            .background(dark ? Color(red: 0.12, green: 0.12, blue: 0.14) : Color(red: 0.96, green: 0.96, blue: 0.97))
            .ignoresSafeArea()
            .environment(\.colorScheme, dark ? .dark : .light)
        let host = NSHostingView(rootView: root)
        host.appearance = NSAppearance(named: dark ? .darkAqua : .aqua)
        var size = host.fittingSize
        host.frame = NSRect(origin: .zero, size: size)
        let window = NSWindow(contentRect: host.frame, styleMask: .borderless, backing: .buffered, defer: false)
        window.contentView = host
        // Measured heights arrive after the first layout; let them settle, then size to fit again,
        // the way the menu bar window does.
        for _ in 0..<3 {
            host.layoutSubtreeIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.3))
            size = host.fittingSize
            window.setContentSize(size)
            host.frame = NSRect(origin: .zero, size: size)
        }

        guard let rep = host.bitmapImageRepForCachingDisplay(in: host.bounds) else { exit(1) }
        host.cacheDisplay(in: host.bounds, to: rep)
        guard let png = rep.representation(using: .png, properties: [:]) else { exit(1) }
        FileManager.default.createFile(atPath: out, contents: png)
        print("wrote \(out) \(Int(size.width))x\(Int(size.height))")
    }
}
