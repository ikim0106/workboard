import Foundation

struct Board: Decodable {
    var generatedAt: Double = 0
    var dateLabel: String = ""
    var ghosttyOk: Bool = true
    var counts: Counts = Counts()
    var unsorted: [Session] = []
    var workstreams: [Workstream] = []
    var doneToday: [DoneItem] = []
    var error: String?

    init() {}

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        generatedAt = try c.decodeIfPresent(Double.self, forKey: .generatedAt) ?? 0
        dateLabel = try c.decodeIfPresent(String.self, forKey: .dateLabel) ?? ""
        ghosttyOk = try c.decodeIfPresent(Bool.self, forKey: .ghosttyOk) ?? true
        counts = try c.decodeIfPresent(Counts.self, forKey: .counts) ?? Counts()
        unsorted = try c.decodeIfPresent([Session].self, forKey: .unsorted) ?? []
        workstreams = try c.decodeIfPresent([Workstream].self, forKey: .workstreams) ?? []
        doneToday = try c.decodeIfPresent([DoneItem].self, forKey: .doneToday) ?? []
        error = try c.decodeIfPresent(String.self, forKey: .error)
    }

    enum CodingKeys: String, CodingKey {
        case generatedAt, dateLabel, ghosttyOk, counts, unsorted, workstreams, doneToday, error
    }
}

struct Counts: Decodable {
    var open = 0
    var active = 0
    var waiting = 0
    var blocked = 0
    var needsYou = 0
    var working = 0
    var unsorted = 0
    var doneToday = 0
}

struct Ref: Decodable, Hashable {
    let id: String
    let title: String
}

struct Session: Decodable, Identifiable, Hashable {
    let id: String
    let tool: String
    let title: String
    let state: String
    let live: Bool
    let lastEventAt: Double
    let repo: String?
    let branch: String?
    let promptCount: Int
    var sorting: Bool?
    var suggestedWorkstream: Ref?
    var suggestedTitle: String?

    var lastEvent: Date { Date(timeIntervalSince1970: lastEventAt) }
}

struct Workstream: Decodable, Identifiable, Hashable {
    let id: String
    let title: String
    let status: String
    let repo: String?
    let branch: String?
    let lastActivityAt: Double
    let statusChangedAt: Double
    let needsYou: Bool
    let working: Bool
    let liveSessions: Int
    let sessions: [Session]
    let sessionTotal: Int

    var lastActivity: Date { Date(timeIntervalSince1970: lastActivityAt) }
}

struct DoneItem: Decodable, Identifiable, Hashable {
    let id: String
    let title: String
    let statusChangedAt: Double

    var doneAt: Date { Date(timeIntervalSince1970: statusChangedAt) }
}

enum WorkStatus: String, CaseIterable, Identifiable {
    case active, waiting, blocked, done, dropped

    var id: String { rawValue }

    var label: String { rawValue.capitalized }

    var symbol: String {
        switch self {
        case .active: return "bolt.fill"
        case .waiting: return "hourglass"
        case .blocked: return "nosign"
        case .done: return "checkmark.circle.fill"
        case .dropped: return "archivebox.fill"
        }
    }
}

enum BoardFilter: String, CaseIterable, Identifiable {
    case all, needsYou, active, waiting, blocked

    var id: String { rawValue }

    var label: String {
        switch self {
        case .all: return "All"
        case .needsYou: return "Needs you"
        case .active: return "Active"
        case .waiting: return "Waiting"
        case .blocked: return "Blocked"
        }
    }

    func includes(_ ws: Workstream) -> Bool {
        switch self {
        case .all: return true
        case .needsYou: return ws.needsYou
        case .active, .waiting, .blocked: return ws.status == rawValue
        }
    }
}
