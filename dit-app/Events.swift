// Events.swift — pure logic for arkiv DIT (no UI, no processes), run headless by tests/main.swift.
//
// The app drives offload.py --progress json; every stdout line it prints in that mode is one
// JSON object (offload.py `_emit` + the final `done` line in `main`). Anything else (a
// ValueError text, a traceback) is kept as plain text for the log.
import Foundation

struct DstSummary: Equatable {
    var dst: String
    var verified: Int
    var failed: Int
    var needsRename: Int
    var mhlPath: String?
    var status: String
    var error: String?
}

enum OffloadEvent: Equatable {
    case dstStart(dst: String, total: Int)
    case file(dst: String, index: Int, total: Int, name: String, status: String)
    case phase(dst: String, phase: String, error: String?)
    case done(code: Int, status: String, dsts: [DstSummary], skippedPhotos: Int)
    case text(String)
}

private func int(_ v: Any?) -> Int? {
    if let i = v as? Int { return i }
    if let d = v as? Double { return Int(d) }
    if let n = v as? NSNumber { return n.intValue }
    return nil
}

func parseOffloadLine(_ raw: String) -> OffloadEvent {
    let line = raw.trimmingCharacters(in: .whitespacesAndNewlines)
    guard line.hasPrefix("{"), let data = line.data(using: .utf8),
          let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
          let type = obj["type"] as? String else { return .text(line) }
    let dst = obj["dst"] as? String ?? ""
    switch type {
    case "dst_start":
        return .dstStart(dst: dst, total: int(obj["total"]) ?? 0)
    case "file":
        guard let i = int(obj["index"]), let n = int(obj["total"]) else { return .text(line) }
        return .file(dst: dst, index: i, total: n, name: obj["name"] as? String ?? "",
                     status: obj["status"] as? String ?? "")
    case "phase":
        return .phase(dst: dst, phase: obj["phase"] as? String ?? "", error: obj["error"] as? String)
    case "done":
        guard let code = int(obj["code"]) else { return .text(line) }
        var dsts: [DstSummary] = []
        for (k, v) in (obj["summary"] as? [String: Any]) ?? [:] {
            let s = v as? [String: Any] ?? [:]
            dsts.append(DstSummary(dst: k, verified: int(s["verified_files"]) ?? 0, failed: int(s["failed_files"]) ?? 0,
                                   needsRename: (s["needs_rename"] as? [Any])?.count ?? 0,
                                   mhlPath: s["mhl_path"] as? String, status: s["status"] as? String ?? "",
                                   error: s["error"] as? String))
        }
        dsts.sort { $0.dst < $1.dst }
        return .done(code: code, status: obj["status"] as? String ?? "", dsts: dsts,
                     skippedPhotos: int(obj["skipped_photos"]) ?? 0)
    default:
        return .text(line)
    }
}

/// offload.py refuses a --resume state built from another card (or a changed card) before it
/// copies anything. The app then starts that card over with a fresh state file.
func isResumeMismatch(_ text: String) -> Bool {
    text.contains("resume state does not match this source")
}

// MARK: - card detection (mirrors offload._looks_like_card, plus Sony's PRIVATE/M4ROOT)

let cardMediaExts: Set<String> = [
    "mp4", "mov", "m4v", "mts", "mxf", "avi", "insv", "360",
    "braw", "r3d", "ari",
    "jpg", "jpeg", "heic", "dng", "arw", "cr2", "cr3", "nef", "raf",
    "wav", "aif", "aiff",
]

/// `rootEntries`: names directly under the volume root; `isDir(name)` for those names.
func looksLikeCard(rootEntries: [String], isDir: (String) -> Bool) -> Bool {
    if rootEntries.contains(where: { $0 == "DCIM" && isDir($0) }) { return true }
    if rootEntries.contains(where: { $0 == "PRIVATE" && isDir($0) }) { return true }   // Sony XAVC: PRIVATE/M4ROOT
    for name in rootEntries.prefix(200) where !name.hasPrefix(".") && !isDir(name) {
        if cardMediaExts.contains((name as NSString).pathExtension.lowercased()) { return true }
    }
    return false
}

/// True if `path` is `volume` or inside it. A destination drive must never be taken for a card.
func isUnder(_ path: String, _ volume: String) -> Bool {
    let p = (path as NSString).standardizingPath, v = (volume as NSString).standardizingPath
    return p == v || p.hasPrefix(v.hasSuffix("/") ? v : v + "/")
}

/// Auto-start arming, the same rule as offload.run_card_watch: volumes already mounted when
/// the app starts are ignored; a card starts once per continuous mount; only an unmount
/// re-arms it (so a slow offload or a re-scan never fires twice).
struct CardArming {
    private(set) var handled: Set<String>
    init(baseline: [String]) { handled = Set(baseline) }
    /// true = start an offload for this newly mounted card now.
    mutating func mounted(_ volume: String) -> Bool { handled.insert(volume).inserted }
    mutating func unmounted(_ volume: String) { handled.remove(volume) }
}

/// "2026-12-20_A001_143015.csv" — card name reduced to a safe single path segment.
func reportFileName(date: Date, cardName: String) -> String {
    let f = DateFormatter()
    f.locale = Locale(identifier: "en_US_POSIX")
    f.dateFormat = "yyyy-MM-dd_HHmmss"
    let stamp = f.string(from: date)
    let bad = CharacterSet(charactersIn: "/\\:*?\"<>|").union(.controlCharacters)
    var safe = cardName.components(separatedBy: bad).joined(separator: "_").trimmingCharacters(in: .whitespaces)
    if safe.isEmpty || safe.hasPrefix(".") { safe = "card" }
    let parts = stamp.split(separator: "_")
    return "\(parts[0])_\(safe)_\(parts[1]).csv"
}
