import SwiftUI

enum Theme {
    static let active = Color(red: 0.29, green: 0.53, blue: 1.00)
    static let waiting = Color(red: 0.96, green: 0.68, blue: 0.13)
    static let blocked = Color(red: 0.94, green: 0.33, blue: 0.33)
    static let done = Color(red: 0.22, green: 0.76, blue: 0.47)
    static let dropped = Color(white: 0.55)
    static let needsYou = Color(red: 1.00, green: 0.55, blue: 0.18)
    static let working = Color(red: 0.60, green: 0.45, blue: 1.00)
    static let claude = Color(red: 0.85, green: 0.47, blue: 0.34)
    static let codex = Color(red: 0.25, green: 0.70, blue: 0.85)
    static let brandStart = Color(red: 0.42, green: 0.38, blue: 1.00)
    static let brandEnd = Color(red: 0.78, green: 0.36, blue: 0.95)

    static func status(_ status: String) -> Color {
        switch status {
        case "active": return active
        case "waiting": return waiting
        case "blocked": return blocked
        case "done": return done
        default: return dropped
        }
    }

    static func tool(_ tool: String) -> Color { tool == "claude" ? claude : codex }

    static func toolSymbol(_ tool: String) -> String { tool == "claude" ? "sparkle" : "chevron.left.forwardslash.chevron.right" }

    static func toolName(_ tool: String) -> String { tool == "claude" ? "Claude" : "Codex" }
}

enum Relative {
    static func short(_ date: Date, now: Date = Date()) -> String {
        let seconds = max(0, now.timeIntervalSince(date))
        switch seconds {
        case ..<60: return "now"
        case ..<3600: return "\(Int(seconds / 60))m"
        case ..<86400: return "\(Int(seconds / 3600))h"
        default: return "\(Int(seconds / 86400))d"
        }
    }
}
