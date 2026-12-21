// Headless tests for Events.swift — run by build.sh before the app is assembled.
// JSON lines are the exact shapes offload.py prints with --progress json (_emit / main()).
import Foundation

var failures = 0
func check(_ ok: Bool, _ what: String, line: Int = #line) {
    if !ok { failures += 1; print("FAIL line \(line): \(what)") }
}

// progress events
check(parseOffloadLine(#"{"type": "dst_start", "dst": "/Volumes/A", "total": 12}"#) == .dstStart(dst: "/Volumes/A", total: 12), "dst_start")
check(parseOffloadLine(#"{"type": "file", "dst": "/Volumes/A", "index": 3, "total": 12, "name": "C0003.MP4", "status": "verified", "copy_mib_s": 210.5, "verify_mib_s": 900.1}"#)
      == .file(dst: "/Volumes/A", index: 3, total: 12, name: "C0003.MP4", status: "verified"), "file verified")
check(parseOffloadLine(#"{"type": "file", "dst": "/Volumes/A", "index": 4, "total": 12, "name": "C0004.MP4", "status": "needs_rename", "reason": "conflict", "error": "x"}"#)
      == .file(dst: "/Volumes/A", index: 4, total: 12, name: "C0004.MP4", status: "needs_rename"), "file needs_rename")
check(parseOffloadLine(#"{"type": "phase", "dst": "/Volumes/A", "phase": "mhl_verify", "files": 12}"#) == .phase(dst: "/Volumes/A", phase: "mhl_verify", error: nil), "phase")
check(parseOffloadLine(#"{"type": "phase", "dst": "/Volumes/A", "phase": "mhl_failed", "files": 12, "error": "RuntimeError: boom"}"#)
      == .phase(dst: "/Volumes/A", phase: "mhl_failed", error: "RuntimeError: boom"), "phase failed")

// done: summary per destination, sorted; code is what gates report + eject
let done = #"{"type": "done", "code": 0, "state": "/s.json", "status": "ok", "needs_rename": [], "summary": {"/Volumes/B": {"verified_files": 12, "failed_files": 0, "needs_rename": [], "mhl_path": "/Volumes/B/ascmhl/0001.mhl", "status": "done", "error": null}, "/Volumes/A": {"verified_files": 11, "failed_files": 1, "needs_rename": [{"rel": "x"}], "mhl_path": null, "status": "failed", "error": "e"}}}"#
if case .done(let code, let status, let dsts, let skipped) = parseOffloadLine(done) {
    check(skipped == 0, "done without skipped_photos → 0")
    check(code == 0 && status == "ok", "done code/status")
    check(dsts.map(\.dst) == ["/Volumes/A", "/Volumes/B"], "done sorted")
    check(dsts[0].failed == 1 && dsts[0].needsRename == 1 && dsts[0].mhlPath == nil && dsts[0].error == "e", "done dst A")
    check(dsts[1].verified == 12 && dsts[1].mhlPath == "/Volumes/B/ascmhl/0001.mhl", "done dst B")
} else { check(false, "done not parsed") }

// skip-photos run: the done event carries how many stills stayed on the card
let doneSkip = #"{"type": "done", "code": 0, "status": "ok", "skipped_photos": 24, "summary": {}}"#
if case .done(_, _, _, let skipped) = parseOffloadLine(doneSkip) { check(skipped == 24, "done skipped_photos") }
else { check(false, "done skip not parsed") }

// negatives: plain text, broken JSON, JSON without type, done without code
check(parseOffloadLine("no files to offload under /Volumes/X") == .text("no files to offload under /Volumes/X"), "plain text")
check(parseOffloadLine(#"{"type": "file", "index": "x"}"#) == .text(#"{"type": "file", "index": "x"}"#), "file w/o ints")
check(parseOffloadLine(#"{"nope": 1}"#) == .text(#"{"nope": 1}"#), "no type")
check(parseOffloadLine(#"{"type": "done", "summary": {}}"#) == .text(#"{"type": "done", "summary": {}}"#), "done w/o code is not a pass")
check(parseOffloadLine("{broken") == .text("{broken"), "broken json")

check(isResumeMismatch("resume state does not match this source — it was built from a different card"), "mismatch")
check(!isResumeMismatch("source missing: /Volumes/X"), "not mismatch")

// card detection
let dirs: Set<String> = ["DCIM", "PRIVATE", "Backups"]
check(looksLikeCard(rootEntries: ["DCIM", "MISC"], isDir: { dirs.contains($0) }), "DCIM")
check(looksLikeCard(rootEntries: ["PRIVATE"], isDir: { dirs.contains($0) }), "Sony PRIVATE")
check(looksLikeCard(rootEntries: ["A001C003.braw"], isDir: { _ in false }), "root media")
check(!looksLikeCard(rootEntries: ["Backups", "notes.txt"], isDir: { dirs.contains($0) }), "external drive is not a card")
check(!looksLikeCard(rootEntries: ["DCIM"], isDir: { _ in false }), "a FILE named DCIM is not a card")
check(!looksLikeCard(rootEntries: ["._A.MP4"], isDir: { _ in false }), "AppleDouble only")

check(isUnder("/Volumes/SSD/Footage", "/Volumes/SSD"), "under")
check(isUnder("/Volumes/SSD", "/Volumes/SSD/"), "same")
check(!isUnder("/Volumes/SSD2/Footage", "/Volumes/SSD"), "prefix is not under")

// arming: baseline ignored, once per mount, unmount re-arms
var arm = CardArming(baseline: ["/Volumes/OLD"])
check(!arm.mounted("/Volumes/OLD"), "baseline ignored")
check(arm.mounted("/Volumes/CARD"), "new card starts")
check(!arm.mounted("/Volumes/CARD"), "second event for same mount ignored")
arm.unmounted("/Volumes/CARD")
check(arm.mounted("/Volumes/CARD"), "replug re-arms")

// report file name
var comps = DateComponents(); comps.year = 2026; comps.month = 12; comps.day = 20; comps.hour = 14; comps.minute = 30; comps.second = 15
let d = Calendar(identifier: .gregorian).date(from: comps)!
check(reportFileName(date: d, cardName: "A001") == "2026-12-20_A001_143015.csv", "report name")
check(reportFileName(date: d, cardName: "a/b:c") == "2026-12-20_a_b_c_143015.csv", "report name sanitized")
check(reportFileName(date: d, cardName: "..") == "2026-12-20_card_143015.csv", "report name no dotdot")

if failures > 0 { print("dit-tests: \(failures) failed"); exit(1) }
print("dit-tests: all passed")
