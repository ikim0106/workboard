import AppKit
import Foundation

/// Talks to the `wb` command line: reads the board as JSON and runs actions.
@MainActor
final class Store: ObservableObject {
    @Published var board = Board()
    @Published var loaded = false
    @Published var failure: String?
    @Published var updatedAt: Date?
    /// True only while a refresh the user asked for runs; background polls stay silent.
    @Published var manualRefreshing = false
    @Published var filter: BoardFilter = .all

    private let python: String
    private let script: String
    private var timer: Timer?
    private var panelOpen = false
    private var polling = false
    private let preview: Bool

    init() {
        let info = Bundle.main.infoDictionary ?? [:]
        let env = ProcessInfo.processInfo.environment
        python = env["WORKBOARD_PYTHON"] ?? info["WBPython"] as? String ?? "/usr/bin/python3"
        script = env["WORKBOARD_WB"] ?? info["WBScript"] as? String ?? "\(NSHomeDirectory())/dev/workboard/bin/wb"
        preview = false
        schedule()
        Task { await refresh() }
    }

    init(preview board: Board) {
        python = ""
        script = ""
        preview = true
        self.board = board
        loaded = true
        updatedAt = Date(timeIntervalSince1970: board.generatedAt)
    }

    var visibleWorkstreams: [Workstream] {
        board.workstreams.filter { filter.includes($0) }
    }

    func panelVisible(_ visible: Bool) {
        panelOpen = visible
        schedule()
        if visible { Task { await refresh() } }
    }

    private func schedule() {
        guard !preview else { return }
        timer?.invalidate()
        let interval: TimeInterval = panelOpen ? 3 : 20
        timer = Timer.scheduledTimer(withTimeInterval: interval, repeats: true) { [weak self] _ in
            Task { @MainActor in await self?.refresh() }
        }
    }

    /// The Refresh button: shows the spinner for at least half a second so it never flickers.
    func refreshNow() async {
        guard !preview, !manualRefreshing else { return }
        manualRefreshing = true
        let started = Date()
        await refresh()
        let shown = Date().timeIntervalSince(started)
        if shown < 0.5 { try? await Task.sleep(nanoseconds: UInt64((0.5 - shown) * 1_000_000_000)) }
        manualRefreshing = false
    }

    func refresh() async {
        guard !preview, !polling else { return }
        polling = true
        defer { polling = false }
        let (status, output) = await run(["json"])
        guard status == 0 else {
            failure = "The board could not be read (wb exited \(status))."
            return
        }
        do {
            let decoder = JSONDecoder()
            decoder.keyDecodingStrategy = .convertFromSnakeCase
            let next = try decoder.decode(Board.self, from: output)
            board = next
            failure = next.error
            loaded = true
            updatedAt = Date()
        } catch {
            failure = "The board could not be read."
        }
    }

    func perform(_ args: [String]) {
        guard !preview else { return }
        Task {
            _ = await run(args)
            await refresh()
        }
    }

    func setStatus(_ ws: Workstream, _ status: WorkStatus) { perform(["status", ws.id, status.rawValue]) }
    func reopen(_ item: DoneItem) { perform(["status", item.id, WorkStatus.active.rawValue]) }
    func go(_ session: Session) { perform(["go", session.id]) }
    func goWorkstream(_ ws: Workstream) { perform(["go-ws", ws.id]) }
    func rename(_ ws: Workstream, to title: String) { perform(["rename", ws.id, title]) }
    func attach(_ session: Session, to ws: Ref) { perform(["attach", session.id, ws.id]) }
    func newWorkstream(_ session: Session, title: String?) {
        if let title, !title.isEmpty {
            perform(["new", session.id, title])
        } else {
            perform(["new", session.id, "--use-suggested"])
        }
    }
    func dismiss(_ session: Session) { perform(["dismiss", session.id]) }
    func digest() { perform(["today"]) }

    func openDataFolder() {
        NSWorkspace.shared.open(URL(fileURLWithPath: "\(NSHomeDirectory())/.workboard"))
    }

    private func run(_ args: [String]) async -> (Int32, Data) {
        let python = self.python
        let script = self.script
        return await Task.detached {
            let process = Process()
            process.executableURL = URL(fileURLWithPath: python)
            process.arguments = [script] + args
            var env = ProcessInfo.processInfo.environment
            env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
            process.environment = env
            let pipe = Pipe()
            process.standardOutput = pipe
            process.standardError = FileHandle.nullDevice
            do {
                try process.run()
            } catch {
                return (Int32(-1), Data())
            }
            let data = pipe.fileHandleForReading.readDataToEndOfFile()
            process.waitUntilExit()
            return (process.terminationStatus, data)
        }.value
    }
}
