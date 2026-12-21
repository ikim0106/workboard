import SwiftUI

struct PanelView: View {
    @EnvironmentObject var store: Store
    var scrolls = true

    var body: some View {
        VStack(spacing: 0) {
            HeaderView()
                .padding(.horizontal, 16).padding(.top, 16).padding(.bottom, 12)
            StatsRow()
                .padding(.horizontal, 16)
            FilterBar()
                .padding(.horizontal, 16).padding(.top, 12).padding(.bottom, 10)
            Divider().opacity(0.5)
            if scrolls {
                ScrollView(.vertical, showsIndicators: false) { content }
                    .frame(minHeight: 160, maxHeight: 540)
            } else {
                content
            }
            Divider().opacity(0.5)
            FooterView()
                .padding(.horizontal, 16).padding(.vertical, 10)
        }
        .frame(width: 460)
    }

    private var content: some View {
        VStack(alignment: .leading, spacing: 10) {
            if !store.loaded {
                ProgressView().frame(maxWidth: .infinity).padding(40)
            } else if store.board.workstreams.isEmpty && store.board.unsorted.isEmpty && store.board.doneToday.isEmpty {
                EmptyBoard()
            } else {
                if !store.board.unsorted.isEmpty && (store.filter == .all || store.filter == .needsYou) {
                    SectionTitle(title: "Where do these go?", symbol: "questionmark.circle.fill", color: Theme.needsYou, count: store.board.unsorted.count)
                    ForEach(store.board.unsorted) { UnsortedCard(session: $0) }
                    SectionTitle(title: "Workstreams", symbol: "square.stack.3d.up.fill", color: Theme.active, count: store.visibleWorkstreams.count)
                        .padding(.top, 6)
                }
                ForEach(store.visibleWorkstreams) { WorkstreamCard(workstream: $0) }
                if store.visibleWorkstreams.isEmpty {
                    Text("Nothing here right now.")
                        .font(.system(size: 12)).foregroundStyle(.secondary)
                        .frame(maxWidth: .infinity).padding(24)
                }
                if !store.board.doneToday.isEmpty && store.filter == .all {
                    DoneTodaySection(items: store.board.doneToday).padding(.top, 6)
                }
            }
        }
        .padding(14)
    }
}

struct HeaderView: View {
    @EnvironmentObject var store: Store

    var body: some View {
        HStack(spacing: 11) {
            RoundedRectangle(cornerRadius: 9, style: .continuous)
                .fill(LinearGradient(colors: [Theme.brandStart, Theme.brandEnd], startPoint: .topLeading, endPoint: .bottomTrailing))
                .frame(width: 34, height: 34)
                .overlay(Image(systemName: "square.stack.3d.up.fill").font(.system(size: 15, weight: .semibold)).foregroundStyle(.white))
                .shadow(color: Theme.brandStart.opacity(0.35), radius: 6, y: 2)
            VStack(alignment: .leading, spacing: 1) {
                Text("Workboard").font(.system(size: 15, weight: .bold))
                Text(store.board.dateLabel.isEmpty ? " " : store.board.dateLabel)
                    .font(.system(size: 11.5)).foregroundStyle(.secondary)
            }
            Spacer()
            IconButton(symbol: "arrow.clockwise", help: "Refresh", spinning: store.refreshing) {
                Task { await store.refresh() }
            }
            Menu {
                Button("Write today's digest") { store.digest() }
                Button("Open data folder") { store.openDataFolder() }
                Divider()
                Button("Quit Workboard") { NSApplication.shared.terminate(nil) }
            } label: {
                Image(systemName: "ellipsis")
                    .font(.system(size: 12, weight: .bold))
                    .frame(width: 28, height: 28)
                    .background(Circle().fill(Color.primary.opacity(0.06)))
            }
            .menuStyle(.button).buttonStyle(.plain).menuIndicator(.hidden).fixedSize()
        }
    }
}

struct StatsRow: View {
    @EnvironmentObject var store: Store

    var body: some View {
        let counts = store.board.counts
        HStack(spacing: 8) {
            StatTile(value: counts.open, label: "Open", symbol: "square.stack.3d.up.fill", color: Theme.active, filter: .all)
            StatTile(value: counts.needsYou + counts.unsorted, label: "Needs you", symbol: "hand.raised.fill", color: Theme.needsYou, filter: .needsYou)
            StatTile(value: counts.working, label: "Working", symbol: "sparkles", color: Theme.working, filter: nil)
            StatTile(value: counts.doneToday, label: "Done today", symbol: "checkmark.seal.fill", color: Theme.done, filter: nil)
        }
    }
}

struct StatTile: View {
    @EnvironmentObject var store: Store
    let value: Int
    let label: String
    let symbol: String
    let color: Color
    let filter: BoardFilter?
    @State private var hovering = false

    var body: some View {
        Button {
            if let filter { withAnimation(.snappy) { store.filter = filter } }
        } label: {
            VStack(alignment: .leading, spacing: 6) {
                Image(systemName: symbol)
                    .font(.system(size: 10, weight: .bold))
                    .foregroundStyle(.white)
                    .frame(width: 20, height: 20)
                    .background(Circle().fill(color.gradient))
                Text("\(value)")
                    .font(.system(size: 21, weight: .bold, design: .rounded))
                    .contentTransition(.numericText())
                Text(label)
                    .font(.system(size: 10.5, weight: .medium))
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(10)
            .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(color.opacity(value > 0 ? (hovering ? 0.2 : 0.13) : 0.06)))
            .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).strokeBorder(color.opacity(value > 0 ? 0.25 : 0.08), lineWidth: 0.5))
        }
        .buttonStyle(.plain)
        .onHover { hovering = $0 }
    }
}

struct FilterBar: View {
    @EnvironmentObject var store: Store
    @Namespace private var selection

    var body: some View {
        HStack(spacing: 2) {
            ForEach(BoardFilter.allCases) { filter in
                let selected = store.filter == filter
                Button {
                    withAnimation(.snappy) { store.filter = filter }
                } label: {
                    HStack(spacing: 4) {
                        Text(filter.label)
                        let count = count(for: filter)
                        if count > 0 {
                            Text("\(count)")
                                .font(.system(size: 9.5, weight: .bold).monospacedDigit())
                                .padding(.horizontal, 5).padding(.vertical, 1)
                                .background(Capsule().fill(Color.primary.opacity(selected ? 0.12 : 0.07)))
                        }
                    }
                    .font(.system(size: 11.5, weight: selected ? .semibold : .medium))
                    .foregroundStyle(selected ? .primary : .secondary)
                    .padding(.horizontal, 10).padding(.vertical, 5)
                    .background {
                        if selected {
                            Capsule().fill(Color.primary.opacity(0.1)).matchedGeometryEffect(id: "pill", in: selection)
                        }
                    }
                    .contentShape(Capsule())
                }
                .buttonStyle(.plain)
            }
            Spacer(minLength: 0)
        }
    }

    private func count(for filter: BoardFilter) -> Int {
        let counts = store.board.counts
        switch filter {
        case .all: return counts.open
        case .needsYou: return counts.needsYou + counts.unsorted
        case .active: return counts.active
        case .waiting: return counts.waiting
        case .blocked: return counts.blocked
        }
    }
}

struct SectionTitle: View {
    let title: String
    let symbol: String
    let color: Color
    let count: Int

    var body: some View {
        HStack(spacing: 6) {
            Image(systemName: symbol).font(.system(size: 11, weight: .semibold)).foregroundStyle(color)
            Text(title).font(.system(size: 11.5, weight: .semibold)).foregroundStyle(.secondary)
            Text("\(count)").font(.system(size: 10.5, weight: .bold).monospacedDigit()).foregroundStyle(.tertiary)
            Spacer()
        }
        .textCase(nil)
    }
}

struct DoneTodaySection: View {
    @EnvironmentObject var store: Store
    let items: [DoneItem]
    @State private var open = true

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Button {
                withAnimation(.snappy) { open.toggle() }
            } label: {
                HStack(spacing: 6) {
                    Image(systemName: "checkmark.seal.fill").font(.system(size: 11, weight: .semibold)).foregroundStyle(Theme.done)
                    Text("Done today").font(.system(size: 11.5, weight: .semibold)).foregroundStyle(.secondary)
                    Text("\(items.count)").font(.system(size: 10.5, weight: .bold)).foregroundStyle(.tertiary)
                    Spacer()
                    Image(systemName: "chevron.right").font(.system(size: 9, weight: .bold)).foregroundStyle(.tertiary)
                        .rotationEffect(.degrees(open ? 90 : 0))
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            if open {
                ForEach(items) { item in DoneRow(item: item) }
            }
        }
    }
}

struct DoneRow: View {
    @EnvironmentObject var store: Store
    let item: DoneItem
    @State private var hovering = false

    var body: some View {
        HStack(spacing: 8) {
            Image(systemName: "checkmark.circle.fill").foregroundStyle(Theme.done).font(.system(size: 13))
            Text(item.title).font(.system(size: 12)).strikethrough(color: .secondary).foregroundStyle(.secondary).lineLimit(1)
            Spacer()
            if hovering {
                Button("Reopen") { store.reopen(item) }
                    .buttonStyle(.plain).font(.system(size: 10.5, weight: .semibold)).foregroundStyle(Theme.active)
            } else {
                Text(item.doneAt, style: .time).font(.system(size: 10.5)).foregroundStyle(.tertiary)
            }
        }
        .padding(.horizontal, 10).padding(.vertical, 7)
        .background(RoundedRectangle(cornerRadius: 9, style: .continuous).fill(Theme.done.opacity(hovering ? 0.1 : 0.05)))
        .onHover { hovering = $0 }
    }
}

struct EmptyBoard: View {
    var body: some View {
        VStack(spacing: 10) {
            Image(systemName: "square.stack.3d.up.slash.fill")
                .font(.system(size: 34, weight: .semibold))
                .foregroundStyle(LinearGradient(colors: [Theme.brandStart, Theme.brandEnd], startPoint: .top, endPoint: .bottom))
            Text("Nothing on the board yet").font(.system(size: 14, weight: .semibold))
            Text("Start a Claude or Codex session in Ghostty.\nIt shows up here within a few seconds.")
                .font(.system(size: 11.5)).foregroundStyle(.secondary).multilineTextAlignment(.center)
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 36)
    }
}

struct FooterView: View {
    @EnvironmentObject var store: Store

    var body: some View {
        HStack(spacing: 8) {
            if let failure = store.failure {
                Label(failure, systemImage: "exclamationmark.triangle.fill")
                    .font(.system(size: 10.5)).foregroundStyle(Theme.blocked).lineLimit(1)
            } else if !store.board.ghosttyOk {
                Label("Allow Workboard to control Ghostty to link tabs", systemImage: "exclamationmark.triangle.fill")
                    .font(.system(size: 10.5)).foregroundStyle(Theme.waiting).lineLimit(1)
            } else if let updated = store.updatedAt {
                HStack(spacing: 5) {
                    Circle().fill(Theme.done).frame(width: 6, height: 6)
                    Text("Updated \(Relative.short(updated)) ago".replacingOccurrences(of: "now ago", with: "just now"))
                }
                .font(.system(size: 10.5)).foregroundStyle(.secondary)
            }
            Spacer()
            Button { store.digest() } label: {
                HStack(spacing: 5) {
                    Image(systemName: "doc.text.fill").font(.system(size: 10, weight: .semibold))
                    Text("Today's digest").font(.system(size: 11.5, weight: .semibold))
                }
                .foregroundStyle(.white)
                .padding(.horizontal, 12).padding(.vertical, 6)
                .background(Capsule().fill(LinearGradient(colors: [Theme.brandStart, Theme.brandEnd], startPoint: .leading, endPoint: .trailing)))
            }
            .buttonStyle(.plain)
        }
    }
}
