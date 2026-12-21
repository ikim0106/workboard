import SwiftUI

// MARK: - Small pieces

struct ToolBadge: View {
    let tool: String
    var size: CGFloat = 20
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        let claude = tool == "claude"
        let shape = RoundedRectangle(cornerRadius: size * 0.28, style: .continuous)
        shape
            .fill(Theme.tool(tool))
            // Black on a dark card needs an edge to read as a badge.
            .overlay(shape.strokeBorder(Color.white.opacity(!claude && scheme == .dark ? 0.2 : 0), lineWidth: 0.5))
            .overlay(
                MarkShape(mark: claude ? BrandMarks.claude : BrandMarks.openAI)
                    .fill(.white)
                    .padding(size * 0.17)
            )
            .frame(width: size, height: size)
            .help(Theme.toolName(tool))
    }
}

struct StateBadge: View {
    let state: String

    var body: some View {
        switch state {
        case "needs_input":
            pill("Needs you", color: Theme.needsYou, symbol: "hand.raised.fill")
        case "working":
            HStack(spacing: 5) {
                PulsingDot(color: Theme.working)
                Text("Working").font(.system(size: 10.5, weight: .semibold))
            }
            .foregroundStyle(Theme.working)
            .padding(.horizontal, 7).padding(.vertical, 3)
            .background(Capsule().fill(Theme.working.opacity(0.14)))
        case "idle":
            pill("Idle", color: .secondary, symbol: "pause.fill", subtle: true)
        default:
            pill("Closed", color: .secondary, symbol: "moon.zzz.fill", subtle: true)
        }
    }

    private func pill(_ text: String, color: Color, symbol: String, subtle: Bool = false) -> some View {
        HStack(spacing: 4) {
            Image(systemName: symbol).font(.system(size: 8.5, weight: .bold))
            Text(text).font(.system(size: 10.5, weight: .semibold))
        }
        .foregroundStyle(color)
        .padding(.horizontal, 7).padding(.vertical, 3)
        .background(Capsule().fill(subtle ? Color.primary.opacity(0.06) : color.opacity(0.16)))
    }
}

struct PulsingDot: View {
    let color: Color
    @State private var on = false

    var body: some View {
        ZStack {
            Circle().fill(color.opacity(0.35)).frame(width: 11, height: 11).scaleEffect(on ? 1 : 0.4).opacity(on ? 0 : 1)
            Circle().fill(color).frame(width: 6, height: 6)
        }
        .frame(width: 11, height: 11)
        .onAppear {
            withAnimation(.easeOut(duration: 1.2).repeatForever(autoreverses: false)) { on = true }
        }
    }
}

struct MetaLabel: View {
    let symbol: String
    let text: String

    var body: some View {
        HStack(spacing: 3) {
            Image(systemName: symbol).font(.system(size: 9, weight: .semibold))
            Text(text).lineLimit(1)
        }
        .font(.system(size: 11))
        .foregroundStyle(.secondary)
    }
}

struct IconButton: View {
    let symbol: String
    let help: String
    var spinning = false
    let action: () -> Void
    @State private var hovering = false

    var body: some View {
        Button(action: action) {
            ZStack {
                if spinning {
                    // The system spinner, the same one macOS uses everywhere.
                    ProgressView().controlSize(.small).scaleEffect(0.75)
                } else {
                    Image(systemName: symbol).font(.system(size: 12, weight: .semibold))
                }
            }
            .frame(width: 28, height: 28)
            .background(Circle().fill(Color.primary.opacity(hovering ? 0.12 : 0.06)))
        }
        .buttonStyle(.plain)
        .onHover { hovering = $0 }
        .help(help)
    }
}

// MARK: - Status menu

struct StatusMenu: View {
    @EnvironmentObject var store: Store
    let workstream: Workstream

    var body: some View {
        let color = Theme.status(workstream.status)
        Menu {
            ForEach(WorkStatus.allCases) { status in
                Button {
                    store.setStatus(workstream, status)
                } label: {
                    if status.rawValue == workstream.status {
                        Label(status.label, systemImage: "checkmark")
                    } else {
                        Label(status.label, systemImage: status.symbol)
                    }
                }
            }
        } label: {
            HStack(spacing: 5) {
                Circle().fill(color).frame(width: 6, height: 6)
                Text(WorkStatus(rawValue: workstream.status)?.label ?? workstream.status)
                    .font(.system(size: 11, weight: .semibold))
                Image(systemName: "chevron.down").font(.system(size: 7.5, weight: .heavy)).opacity(0.7)
            }
            .foregroundStyle(color)
            .padding(.horizontal, 9).padding(.vertical, 4)
            .background(Capsule().fill(color.opacity(0.15)))
            .overlay(Capsule().strokeBorder(color.opacity(0.25), lineWidth: 0.5))
        }
        .menuStyle(.button)
        .buttonStyle(.plain)
        .menuIndicator(.hidden)
        .fixedSize()
    }
}

// MARK: - Session row

struct SessionRow: View {
    @EnvironmentObject var store: Store
    let session: Session
    var moveTargets: [Ref] = []
    @State private var hovering = false

    var body: some View {
        Button {
            store.go(session)
        } label: {
            HStack(spacing: 8) {
                ToolBadge(tool: session.tool, size: 18)
                    .opacity(session.live ? 1 : 0.45)
                Text(session.title)
                    .font(.system(size: 12))
                    .foregroundStyle(session.live ? .primary : .secondary)
                    .lineLimit(1)
                    .truncationMode(.tail)
                Spacer(minLength: 6)
                // Both stay in the layout and only fade, so hovering never changes the row's size.
                ZStack(alignment: .trailing) {
                    StateBadge(state: session.state)
                        .opacity(hovering ? 0 : 1)
                    HStack(spacing: 3) {
                        Text(session.live ? "Go to tab" : "Resume")
                        Image(systemName: session.live ? "arrow.up.forward" : "arrow.clockwise")
                            .font(.system(size: 8.5, weight: .bold))
                    }
                    .font(.system(size: 10.5, weight: .semibold))
                    .foregroundStyle(Theme.active)
                    .fixedSize()
                    .opacity(hovering ? 1 : 0)
                }
                .animation(.easeOut(duration: 0.12), value: hovering)
                Text(Relative.short(session.lastEvent))
                    .font(.system(size: 10.5).monospacedDigit())
                    .foregroundStyle(.tertiary)
                    .frame(width: 26, alignment: .trailing)
            }
            .padding(.horizontal, 8).padding(.vertical, 6)
            .background(RoundedRectangle(cornerRadius: 8, style: .continuous).fill(Color.primary.opacity(hovering ? 0.07 : 0)))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { hovering = $0 }
        .contextMenu {
            Button(session.live ? "Go to tab" : "Resume in new tab") { store.go(session) }
            if !moveTargets.isEmpty {
                Menu("Move to") {
                    ForEach(moveTargets, id: \.self) { target in
                        Button(target.title) { store.attach(session, to: target) }
                    }
                }
            }
            Button("Split into new workstream") { store.newWorkstream(session, title: session.title) }
        }
    }
}

// MARK: - Workstream card

struct WorkstreamCard: View {
    @EnvironmentObject var store: Store
    let workstream: Workstream
    @State private var hovering = false
    @State private var expanded = false
    @State private var renaming = false
    @State private var draft = ""

    private var color: Color { Theme.status(workstream.status) }
    private var moveTargets: [Ref] {
        store.board.workstreams.filter { $0.id != workstream.id }.map { Ref(id: $0.id, title: $0.title) }
    }

    var body: some View {
        HStack(alignment: .top, spacing: 0) {
            RoundedRectangle(cornerRadius: 2, style: .continuous)
                .fill(color.gradient)
                .frame(width: 4)
                .padding(.vertical, 2)
            VStack(alignment: .leading, spacing: 8) {
                header
                meta
                sessions
            }
            .padding(.leading, 12)
        }
        .padding(12)
        .background(
            RoundedRectangle(cornerRadius: 14, style: .continuous)
                .fill(Color.primary.opacity(hovering ? 0.075 : 0.045))
        )
        .overlay(
            RoundedRectangle(cornerRadius: 14, style: .continuous)
                .strokeBorder(workstream.needsYou ? Theme.needsYou.opacity(0.7) : Color.primary.opacity(0.07), lineWidth: workstream.needsYou ? 1.2 : 0.5)
        )
        .onHover { hovering = $0 }
        .contextMenu {
            Button("Go to latest session") { store.goWorkstream(workstream) }
            Button("Rename…") { startRename() }
            Menu("Status") {
                ForEach(WorkStatus.allCases) { status in
                    Button(status.label) { store.setStatus(workstream, status) }
                }
            }
        }
    }

    private var header: some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            if renaming {
                TextField("Workstream name", text: $draft)
                    .textFieldStyle(.roundedBorder)
                    .font(.system(size: 13, weight: .semibold))
                    .onSubmit {
                        let title = draft.trimmingCharacters(in: .whitespacesAndNewlines)
                        if !title.isEmpty { store.rename(workstream, to: title) }
                        renaming = false
                    }
                    .onExitCommand { renaming = false }
            } else {
                Text(workstream.title)
                    .font(.system(size: 13.5, weight: .semibold))
                    .lineLimit(2)
                    .fixedSize(horizontal: false, vertical: true)
                    .onTapGesture(count: 2) { startRename() }
            }
            Spacer(minLength: 8)
            StatusMenu(workstream: workstream)
        }
    }

    private var meta: some View {
        HStack(spacing: 10) {
            if let repo = workstream.repo { MetaLabel(symbol: "folder.fill", text: repo) }
            if let branch = workstream.branch { MetaLabel(symbol: "arrow.triangle.branch", text: branch) }
            MetaLabel(symbol: "clock.fill", text: Relative.short(workstream.lastActivity))
            Spacer(minLength: 0)
            if workstream.liveSessions > 0 {
                HStack(spacing: 4) {
                    Circle().fill(Theme.done).frame(width: 5, height: 5)
                    Text("\(workstream.liveSessions) running")
                }
                .font(.system(size: 10.5, weight: .medium))
                .foregroundStyle(.secondary)
            }
        }
    }

    @ViewBuilder
    private var sessions: some View {
        let shown = expanded ? workstream.sessions : Array(workstream.sessions.prefix(2))
        if !shown.isEmpty {
            VStack(spacing: 1) {
                ForEach(shown) { session in
                    SessionRow(session: session, moveTargets: moveTargets)
                }
                let hidden = workstream.sessionTotal - shown.count
                if hidden > 0 || expanded {
                    Button {
                        withAnimation(.snappy) { expanded.toggle() }
                    } label: {
                        Text(expanded ? "Show less" : "\(hidden) more session\(hidden == 1 ? "" : "s")")
                            .font(.system(size: 10.5, weight: .medium))
                            .foregroundStyle(.secondary)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(.horizontal, 8).padding(.top, 3)
                    }
                    .buttonStyle(.plain)
                }
            }
            .padding(4)
            .background(RoundedRectangle(cornerRadius: 10, style: .continuous).fill(Color.primary.opacity(0.035)))
        }
    }

    private func startRename() {
        draft = workstream.title
        renaming = true
    }
}

// MARK: - Unsorted card

struct UnsortedCard: View {
    @EnvironmentObject var store: Store
    let session: Session

    private var targets: [Ref] { store.board.workstreams.map { Ref(id: $0.id, title: $0.title) } }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 9) {
                ToolBadge(tool: session.tool, size: 22)
                VStack(alignment: .leading, spacing: 2) {
                    Text(session.title).font(.system(size: 12.5, weight: .semibold)).lineLimit(1)
                    HStack(spacing: 8) {
                        if let repo = session.repo { MetaLabel(symbol: "folder.fill", text: repo) }
                        if let branch = session.branch { MetaLabel(symbol: "arrow.triangle.branch", text: branch) }
                    }
                }
                Spacer(minLength: 4)
                Button { store.dismiss(session) } label: {
                    Image(systemName: "xmark").font(.system(size: 9, weight: .bold)).foregroundStyle(.secondary)
                        .frame(width: 20, height: 20).background(Circle().fill(Color.primary.opacity(0.06)))
                }
                .buttonStyle(.plain)
                .help("Leave this session off the board")
            }
            if session.sorting == true {
                HStack(spacing: 6) {
                    ProgressView().controlSize(.mini)
                    Text("Sorting…").font(.system(size: 11)).foregroundStyle(.secondary)
                }
            } else {
                HStack(spacing: 6) {
                    if let suggested = session.suggestedWorkstream {
                        PrimaryChip(title: "Add to \(suggested.title)", symbol: "arrow.turn.down.right") {
                            store.attach(session, to: suggested)
                        }
                    } else {
                        PrimaryChip(title: "New: \(session.suggestedTitle ?? session.title)", symbol: "plus") {
                            store.newWorkstream(session, title: session.suggestedTitle ?? session.title)
                        }
                    }
                    Menu {
                        ForEach(targets, id: \.self) { target in
                            Button(target.title) { store.attach(session, to: target) }
                        }
                        Divider()
                        Button("New workstream from this session") { store.newWorkstream(session, title: session.title) }
                    } label: {
                        Text("Move to…")
                            .font(.system(size: 11, weight: .medium))
                            .padding(.horizontal, 9).padding(.vertical, 5)
                            .background(Capsule().fill(Color.primary.opacity(0.07)))
                    }
                    .menuStyle(.button).buttonStyle(.plain).menuIndicator(.hidden).fixedSize()
                    Spacer(minLength: 0)
                }
            }
        }
        .padding(12)
        .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(Theme.needsYou.opacity(0.07)))
        .overlay(
            RoundedRectangle(cornerRadius: 14, style: .continuous)
                .strokeBorder(Theme.needsYou.opacity(0.45), style: StrokeStyle(lineWidth: 1, dash: [4, 3]))
        )
    }
}

struct PrimaryChip: View {
    let title: String
    let symbol: String
    let action: () -> Void
    @State private var hovering = false

    var body: some View {
        Button(action: action) {
            HStack(spacing: 5) {
                Image(systemName: symbol).font(.system(size: 9, weight: .bold))
                Text(title).font(.system(size: 11, weight: .semibold)).lineLimit(1)
            }
            .foregroundStyle(.white)
            .padding(.horizontal, 10).padding(.vertical, 5)
            .background(Capsule().fill(Theme.active.opacity(hovering ? 1 : 0.9)))
        }
        .buttonStyle(.plain)
        .onHover { hovering = $0 }
    }
}
