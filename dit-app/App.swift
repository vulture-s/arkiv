// arkiv DIT — standalone Mac app for card offload: copy to several drives, hash-verify every
// file, write ASC MHL, then a camera report and eject. No arkiv server or library needed.
//
// The app does not copy, hash or report by itself. It runs arkiv's own scripts with a bundled
// portable Python and reads their output:
//   offload.py --src <card> --dst <A> --dst <B> --progress json --resume <state>
//   camera_report.py --from-dir <card> --output <reports>/<date>_<card>_<time>.csv
// Only offload exit code 0 ("every clip on every drive verified, with a manifest") counts as
// done: only then is the report written and the card ejected. Nothing ever deletes or formats
// the card (offload.py is copy-only; the app's one card action is eject).
import AppKit
import SwiftUI

// MARK: - locations

enum Paths {
    static let support = FileManager.default.homeDirectoryForCurrentUser
        .appendingPathComponent("Library/Application Support/arkiv DIT")
    static let state = support.appendingPathComponent("state")
    static let logs = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Logs/arkiv DIT")
    static let defaultReports = FileManager.default.homeDirectoryForCurrentUser
        .appendingPathComponent("Movies/arkiv DIT/reports")

    static var resources: URL { Bundle.main.resourceURL ?? URL(fileURLWithPath: ".") }
    /// Dev overrides (build.sh smoke run): ARKIV_DIT_PYTHON / ARKIV_DIT_SRC.
    static var python: URL {
        if let p = ProcessInfo.processInfo.environment["ARKIV_DIT_PYTHON"] { return URL(fileURLWithPath: p) }
        return resources.appendingPathComponent("python/bin/python3")
    }
    static var src: URL {
        if let p = ProcessInfo.processInfo.environment["ARKIV_DIT_SRC"] { return URL(fileURLWithPath: p) }
        return resources.appendingPathComponent("arkiv")
    }
    static var sitePackages: URL { resources.appendingPathComponent("site-packages") }
    static var exiftool: URL { resources.appendingPathComponent("exiftool/exiftool") }
}

func resolved(_ path: String) -> String { URL(fileURLWithPath: path).resolvingSymlinksInPath().path }

func arkivInstalled() -> Bool {
    let fm = FileManager.default, home = fm.homeDirectoryForCurrentUser.path
    return ["/Applications/arkiv.app", home + "/Applications/arkiv.app", home + "/.arkiv"].contains { fm.fileExists(atPath: $0) }
}

// MARK: - cards

struct Card: Identifiable, Hashable {
    let id: String        // mount path
    let name: String
    let uuid: String?
}

func scanCards(excluding dsts: [String]) -> [Card] {
    let fm = FileManager.default
    let keys: [URLResourceKey] = [.volumeIsLocalKey, .volumeIsRootFileSystemKey, .volumeUUIDStringKey, .volumeNameKey]
    let vols = fm.mountedVolumeURLs(includingResourceValuesForKeys: keys, options: [.skipHiddenVolumes]) ?? []
    var out: [Card] = []
    for v in vols {
        guard let rv = try? v.resourceValues(forKeys: Set(keys)) else { continue }
        if rv.volumeIsRootFileSystem == true || rv.volumeIsLocal == false { continue }   // system disk, NAS shares
        if dsts.contains(where: { isUnder($0, v.path) }) { continue }                    // a destination drive is never a card
        guard let entries = try? fm.contentsOfDirectory(atPath: v.path) else { continue }
        let isDir: (String) -> Bool = { name in
            var d: ObjCBool = false
            return fm.fileExists(atPath: v.appendingPathComponent(name).path, isDirectory: &d) && d.boolValue
        }
        if looksLikeCard(rootEntries: entries.sorted(), isDir: isDir) {
            out.append(Card(id: v.path, name: rv.volumeName ?? v.lastPathComponent, uuid: rv.volumeUUIDString))
        }
    }
    return out.sorted { $0.name < $1.name }
}

// MARK: - model

struct DstProgress: Identifiable {
    var id: String { dst }
    let dst: String
    var done = 0
    var total = 0
    var failed = 0
    var phase = "copy"
}

struct RunResult {
    let card: String
    let code: Int32
    let dsts: [DstSummary]
    var reportPath: String?
    var reportNote: String?
    var ejected = false
    var message: String
    var skippedPhotos = 0
    var ok: Bool { code == 0 }
    /// Everything on the card is backed up — the only state in which the card may be wiped.
    var cardFullyCopied: Bool { ok && skippedPhotos == 0 }
}

@MainActor
final class Model: ObservableObject {
    // settings
    @Published var dsts: [String] { didSet { save() } }
    @Published var organize: String { didSet { save() } }
    @Published var reportDir: String { didSet { save() } }
    @Published var project: String { didSet { save() } }
    @Published var dp: String { didSet { save() } }
    @Published var autoStart: Bool { didSet { save() } }
    @Published var autoEject: Bool { didSet { save() } }
    @Published var makeReport: Bool { didSet { save() } }
    /// Leave DCIM stills for a separate photo tool (offload --skip-photos). Off = whole card.
    @Published var skipPhotos: Bool { didSet { save() } }

    // state
    @Published var cards: [Card] = []
    @Published var running: Card?
    @Published var stage = ""            // 「拷貝與驗證」/「產生報告」/「退出記憶卡」
    @Published var progress: [DstProgress] = []
    @Published var current = ""
    @Published var result: RunResult?
    @Published var queue: [Card] = []
    @Published var log: [String] = []
    @Published var logFile: URL?
    @Published var showArkivTip = false

    private var arming: CardArming
    private var proc: Process?
    private var cancelled = false
    private var logHandle: FileHandle?
    private var lastDone: OffloadEvent?
    private var textLines: [String] = []
    private var activity: NSObjectProtocol?
    private let d = UserDefaults.standard

    init() {
        dsts = d.stringArray(forKey: "dsts") ?? []
        organize = d.string(forKey: "organize") ?? ""
        reportDir = d.string(forKey: "reportDir") ?? Paths.defaultReports.path
        project = d.string(forKey: "project") ?? ""
        dp = d.string(forKey: "dp") ?? ""
        autoStart = d.object(forKey: "autoStart") as? Bool ?? true
        autoEject = d.object(forKey: "autoEject") as? Bool ?? true
        makeReport = d.object(forKey: "makeReport") as? Bool ?? true
        skipPhotos = d.object(forKey: "skipPhotos") as? Bool ?? false
        // Cards already in the reader when the app opens are listed but NOT auto-started.
        arming = CardArming(baseline: [])
        let initial = scanCards(excluding: dsts)
        arming = CardArming(baseline: initial.map(\.id))
        cards = initial
        let nc = NSWorkspace.shared.notificationCenter
        nc.addObserver(forName: NSWorkspace.didMountNotification, object: nil, queue: .main) { [weak self] n in
            let path = (n.userInfo?[NSWorkspace.volumeURLUserInfoKey] as? URL)?.path
            MainActor.assumeIsolated { self?.volumeMounted(path) }
        }
        nc.addObserver(forName: NSWorkspace.didUnmountNotification, object: nil, queue: .main) { [weak self] n in
            let path = (n.userInfo?[NSWorkspace.volumeURLUserInfoKey] as? URL)?.path
            MainActor.assumeIsolated { self?.volumeUnmounted(path) }
        }
    }

    private func save() {
        d.set(dsts, forKey: "dsts"); d.set(organize, forKey: "organize"); d.set(reportDir, forKey: "reportDir")
        d.set(project, forKey: "project"); d.set(dp, forKey: "dp")
        d.set(autoStart, forKey: "autoStart"); d.set(autoEject, forKey: "autoEject"); d.set(makeReport, forKey: "makeReport")
        d.set(skipPhotos, forKey: "skipPhotos")
    }

    var busy: Bool { running != nil }

    func refresh() { cards = scanCards(excluding: dsts) }

    private func volumeMounted(_ path: String?) {
        refresh()
        guard let path, let card = cards.first(where: { $0.id == path }) else { return }
        guard arming.mounted(card.id), autoStart else { return }
        append("偵測到記憶卡：\(card.name)")
        if busy {
            if !queue.contains(card) && running?.id != card.id { queue.append(card); append("排隊中：\(card.name)") }
        } else {
            start(card)
        }
    }

    private func volumeUnmounted(_ path: String?) {
        if let path {
            arming.unmounted(path)
            queue.removeAll { $0.id == path }
        }
        refresh()
    }

    // MARK: preflight

    func problemsBeforeStart(_ card: Card) -> String? {
        if dsts.isEmpty { return "還沒設定目的地。" }
        let fm = FileManager.default
        for dst in dsts {
            var isDir: ObjCBool = false
            if !fm.fileExists(atPath: dst, isDirectory: &isDir) || !isDir.boolValue {
                return "目的地不存在：\(dst)（硬碟沒接上？）"
            }
            if isUnder(dst, card.id) { return "目的地在記憶卡裡面：\(dst)" }
        }
        if !fm.isExecutableFile(atPath: Paths.python.path) { return "App 內建的 Python 不見了：\(Paths.python.path)" }
        return nil
    }

    // MARK: run

    func start(_ card: Card) {
        guard !busy else { if !queue.contains(card) { queue.append(card) }; return }
        result = nil
        showArkivTip = false
        openLog(card)
        if let p = problemsBeforeStart(card) {
            append("沒有開始：\(p)")
            result = RunResult(card: card.name, code: 2, dsts: [], message: p)
            closeLog()
            return
        }
        running = card
        cancelled = false
        progress = dsts.map { DstProgress(dst: resolved($0)) }
        activity = ProcessInfo.processInfo.beginActivity(options: [.userInitiated, .idleSystemSleepDisabled],
                                                          reason: "arkiv DIT：拷貝記憶卡")
        Task { await runCard(card) }
    }

    func cancel() {
        cancelled = true
        proc?.terminate()
    }

    private func statePath(_ card: Card) -> URL {
        let key = (card.uuid ?? card.name).replacingOccurrences(of: "/", with: "_")
        return Paths.state.appendingPathComponent("\(key).json")
    }

    private func runCard(_ card: Card) async {
        defer {
            if let a = activity { ProcessInfo.processInfo.endActivity(a); activity = nil }
            running = nil
            stage = ""
            closeLog()
            NSApp.requestUserAttention(.informationalRequest)
            if let next = queue.first {
                queue.removeFirst()
                if cards.contains(where: { $0.id == next.id }) { start(next) }
            }
        }
        try? FileManager.default.createDirectory(at: Paths.state, withIntermediateDirectories: true)
        let state = statePath(card)
        stage = "拷貝與驗證"
        var rc = await offload(card, state: state)
        if rc == 4, textLines.contains(where: isResumeMismatch), !cancelled {
            // Nothing was copied: the saved state belongs to an earlier card with the same id.
            let f = DateFormatter(); f.dateFormat = "yyyyMMdd-HHmmss"
            let aside = state.deletingPathExtension().appendingPathExtension("mismatch-\(f.string(from: Date())).json")
            try? FileManager.default.moveItem(at: state, to: aside)
            append("上次的進度檔屬於另一張卡，已改名保留（\(aside.lastPathComponent)），重新開始。")
            progress = dsts.map { DstProgress(dst: resolved($0)) }
            rc = await offload(card, state: state)
        }

        guard !cancelled else {
            finish(RunResult(card: card.name, code: rc, dsts: [], message: "已中止。再按一次開始會從中斷的地方接著拷。"))
            return
        }
        guard case .done(let code, _, let summaries, let skipped) = lastDone else {
            let why = textLines.last ?? "offload 沒有回報結果（rc=\(rc)）"
            finish(RunResult(card: card.name, code: rc == 0 ? 1 : rc, dsts: [], message: why))
            return
        }
        var res = RunResult(card: card.name, code: Int32(code), dsts: summaries, message: "")
        if code != 0 {
            res.message = failureText(summaries)
            finish(res)
            return
        }
        res.skippedPhotos = skipped
        res.message = skipped > 0
            ? "影片與其他檔案已拷到全部 \(dsts.count) 個目的地並驗證通過，MHL 已寫入。卡上還有 \(skipped) 張照片沒拷（設定為交給其他工具）。"
            : "全部 \(dsts.count) 個目的地都拷完並驗證通過，MHL 已寫入。"

        if makeReport {
            stage = "產生報告"
            let (path, note) = await report(card)
            res.reportPath = path
            res.reportNote = note
            showArkivTip = path != nil && !arkivInstalled()
        }
        if autoEject {
            stage = "退出記憶卡"
            do {
                try NSWorkspace.shared.unmountAndEjectDevice(at: URL(fileURLWithPath: card.id))
                res.ejected = true
                append("已退出 \(card.name)")
            } catch {
                append("退出失敗：\(error.localizedDescription)")
            }
        }
        finish(res)
    }

    private func failureText(_ s: [DstSummary]) -> String {
        var parts: [String] = []
        for x in s where x.status != "done" || x.failed > 0 || x.needsRename > 0 || x.error != nil {
            var p = "\((x.dst as NSString).lastPathComponent)："
            if x.failed > 0 { p += "\(x.failed) 個檔失敗 " }
            if x.needsRename > 0 { p += "\(x.needsRename) 個檔名衝突（要人決定新檔名，請在 arkiv 的 /dit 頁處理）" }
            if let e = x.error { p += e }
            parts.append(p)
        }
        return "沒有全部通過，不要清卡。" + (parts.isEmpty ? "" : "\n" + parts.joined(separator: "\n"))
    }

    private func finish(_ r: RunResult) {
        result = r
        append("結果：\(r.message)")
        NSSound(named: r.ok ? "Glass" : "Basso")?.play()
        refresh()
    }

    private func offload(_ card: Card, state: URL) async -> Int32 {
        lastDone = nil
        textLines = []
        var args = [Paths.src.appendingPathComponent("offload.py").path, "--src", card.id]
        for dst in dsts { args += ["--dst", dst] }
        args += ["--progress", "json", "--resume", state.path]
        let t = organize.trimmingCharacters(in: .whitespaces)
        if !t.isEmpty { args += ["--organize", t] }
        if skipPhotos { args.append("--skip-photos") }
        append("開始：\(card.name) → \(dsts.joined(separator: "、"))")
        return await runPython(args) { [weak self] line, isErr in
            guard let self else { return }
            if isErr { self.append("⚠️ \(line)"); self.textLines.append(line); return }
            let ev = parseOffloadLine(line)
            switch ev {
            case .dstStart(let dst, let total):
                self.update(dst) { $0.total = total; $0.phase = "copy" }
            case .file(let dst, let i, let n, let name, let status):
                self.current = name
                self.update(dst) { p in
                    p.total = n; p.done = i
                    if status == "failed" || status == "needs_rename" { p.failed += 1 }
                }
                if status == "failed" || status == "needs_rename" { self.append("\(status)：\(name) → \(dst)") }
            case .phase(let dst, let phase, let err):
                self.update(dst) { $0.phase = phase }
                self.append("\((dst as NSString).lastPathComponent)：\(phase)\(err.map { " \($0)" } ?? "")")
            case .done:
                self.lastDone = ev
                self.append(line)
            case .text(let s):
                self.textLines.append(s)
                self.append(s)
            }
        }
    }

    private func update(_ dst: String, _ f: (inout DstProgress) -> Void) {
        // offload.py keys destinations by Path.resolve(); progress rows use the same resolved path.
        if let i = progress.firstIndex(where: { $0.dst == dst }) {
            f(&progress[i])
        } else {
            var p = DstProgress(dst: dst); f(&p); progress.append(p)
        }
    }

    private func report(_ card: Card) async -> (String?, String?) {
        let dir = URL(fileURLWithPath: (reportDir as NSString).expandingTildeInPath)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let out = dir.appendingPathComponent(reportFileName(date: Date(), cardName: card.name))
        var warnings: [String] = []
        let rc = await runPython([Paths.src.appendingPathComponent("camera_report.py").path,
                                  "--from-dir", card.id, "--output", out.path,
                                  "--project", project, "--dp", dp]) { [weak self] line, isErr in
            if isErr { warnings.append(line) }
            self?.append(isErr ? "⚠️ \(line)" : line)
        }
        let warn = warnings.filter { $0.hasPrefix("warning:") }.map { String($0.dropFirst(9)) }
        switch rc {
        case 0: return (out.path, warn.isEmpty ? nil : warn.joined(separator: "\n"))
        case 1: return (nil, "卡上沒有影片，沒有產生報告（照片卡不需要）。")
        default: return (nil, "報告沒有產生（rc=\(rc)）：\(warnings.last ?? "")")
        }
    }

    // MARK: process

    private func runPython(_ args: [String], onLine: @escaping @MainActor (String, Bool) -> Void) async -> Int32 {
        await withCheckedContinuation { (cont: CheckedContinuation<Int32, Never>) in
            let p = Process()
            p.executableURL = Paths.python
            p.arguments = ["-s", "-u"] + args
            p.currentDirectoryURL = Paths.state
            var env = ProcessInfo.processInfo.environment
            env["PYTHONPATH"] = Paths.sitePackages.path
            env["PYTHONNOUSERSITE"] = "1"
            env["PYTHONDONTWRITEBYTECODE"] = "1"        // the bundle is signed: never write into it
            env["PYTHONIOENCODING"] = "utf-8"
            env["ARKIV_PARENT_PID"] = String(getpid())  // orphan_guard: quit the app → offload stops (resumable)
            env["ARKIV_PROJECT_ROOT"] = Paths.support.path
            if FileManager.default.isExecutableFile(atPath: Paths.exiftool.path) {
                env["ARKIV_EXIFTOOL_PATH"] = Paths.exiftool.path
            }
            p.environment = env
            let out = Pipe(), err = Pipe()
            p.standardOutput = out
            p.standardError = err
            // One blocking reader per pipe; lines reach the main queue in order, and the exit
            // code only after both pipes hit EOF (so the final `done` line is always handled).
            let readers = DispatchGroup()
            func pump(_ fh: FileHandle, isErr: Bool) {
                readers.enter()
                DispatchQueue.global(qos: .userInitiated).async {
                    var data = Data()
                    func emit(_ bytes: Data) {
                        let s = String(decoding: bytes, as: UTF8.self)
                        if !s.trimmingCharacters(in: .whitespaces).isEmpty {
                            DispatchQueue.main.async { MainActor.assumeIsolated { onLine(s, isErr) } }
                        }
                    }
                    while true {
                        let chunk = fh.availableData
                        if chunk.isEmpty { break }
                        data.append(chunk)
                        while let nl = data.firstIndex(of: 0x0A) {
                            emit(data[data.startIndex..<nl])
                            data.removeSubrange(data.startIndex...nl)
                        }
                    }
                    if !data.isEmpty { emit(data) }
                    readers.leave()
                }
            }
            p.terminationHandler = { proc in
                let rc = proc.terminationStatus
                readers.notify(queue: .main) { cont.resume(returning: rc) }
            }
            do {
                try p.run()
                proc = p
                pump(out.fileHandleForReading, isErr: false)
                pump(err.fileHandleForReading, isErr: true)
            } catch {
                append("無法啟動 Python：\(error.localizedDescription)")
                cont.resume(returning: 127)
            }
        }
    }

    // MARK: log

    private func openLog(_ card: Card) {
        try? FileManager.default.createDirectory(at: Paths.logs, withIntermediateDirectories: true)
        let f = DateFormatter(); f.dateFormat = "yyyy-MM-dd_HHmmss"
        let url = Paths.logs.appendingPathComponent("\(f.string(from: Date()))_\(card.name).log")
        FileManager.default.createFile(atPath: url.path, contents: nil)
        logHandle = try? FileHandle(forWritingTo: url)
        logFile = url
        log = []
    }

    private func closeLog() { try? logHandle?.close(); logHandle = nil }

    func append(_ s: String) {
        log.append(s)
        if log.count > 500 { log.removeFirst(log.count - 500) }
        logHandle?.write(Data((s + "\n").utf8))
    }

    // MARK: settings helpers

    func addDestination() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.canCreateDirectories = true
        panel.prompt = "加入目的地"
        if panel.runModal() == .OK, let u = panel.url, !dsts.contains(u.path) {
            dsts.append(u.path)
            refresh()
        }
    }

    func chooseReportDir() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.canCreateDirectories = true
        if panel.runModal() == .OK, let u = panel.url { reportDir = u.path }
    }
}

// MARK: - UI

struct ContentView: View {
    @StateObject var m = Model()
    @State var showSettings = false

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                destinations
                cardsSection
                if m.busy { progressSection }
                if let r = m.result { resultSection(r) }
                settings
                logSection
            }
            .padding(20)
        }
        .frame(minWidth: 680, minHeight: 640)
    }

    var destinations: some View {
        GroupBox {
            VStack(alignment: .leading, spacing: 6) {
                if m.dsts.isEmpty {
                    Text("還沒有目的地。DIT 的基本盤是兩顆不同的硬碟。").foregroundStyle(.secondary)
                }
                ForEach(m.dsts, id: \.self) { dst in
                    HStack {
                        Image(systemName: FileManager.default.fileExists(atPath: dst) ? "externaldrive.fill" : "externaldrive.badge.xmark")
                            .foregroundStyle(FileManager.default.fileExists(atPath: dst) ? Color.accentColor : .red)
                        Text(dst).font(.callout.monospaced()).lineLimit(1).truncationMode(.middle)
                        Spacer()
                        Button(role: .destructive) { m.dsts.removeAll { $0 == dst } } label: { Image(systemName: "minus.circle") }
                            .buttonStyle(.borderless).disabled(m.busy).help("從清單移除（不會刪任何檔案）")
                    }
                }
                HStack {
                    Button("加入目的地…", action: m.addDestination).disabled(m.busy)
                    if m.dsts.count == 1 {
                        Text("建議再加一顆：只有一份備份時，那顆碟壞了就沒了。").font(.caption).foregroundStyle(.orange)
                    }
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        } label: { Text("備份目的地").font(.headline) }
    }

    var cardsSection: some View {
        GroupBox {
            VStack(alignment: .leading, spacing: 6) {
                if m.cards.isEmpty {
                    Text(m.autoStart ? "插入記憶卡就會自動開始。" : "沒有偵測到記憶卡。").foregroundStyle(.secondary)
                }
                ForEach(m.cards) { c in
                    HStack {
                        Image(systemName: "sdcard.fill")
                        Text(c.name)
                        Text(c.id).font(.caption.monospaced()).foregroundStyle(.secondary)
                        Spacer()
                        if m.running?.id == c.id {
                            Text("處理中").foregroundStyle(.secondary)
                        } else if m.queue.contains(c) {
                            Text("排隊中").foregroundStyle(.secondary)
                        } else {
                            Button("開始") { m.start(c) }.disabled(m.dsts.isEmpty)
                        }
                    }
                }
                HStack {
                    Toggle("插卡自動開始", isOn: $m.autoStart)
                    Toggle("全部通過後自動退卡", isOn: $m.autoEject)
                    Toggle("產生 camera report", isOn: $m.makeReport)
                    Toggle("照片交給其他工具", isOn: $m.skipPhotos)
                        .help("打開後 DCIM 裡的照片不拷，只拷影片、聲音與附屬檔；卡上會留著照片，確認照片處理完才能清卡。")
                    Spacer()
                    Button("重新掃描", action: m.refresh).disabled(m.busy)
                }
                .font(.callout)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        } label: { Text("記憶卡").font(.headline) }
    }

    var progressSection: some View {
        GroupBox {
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Text("\(m.running?.name ?? "")・\(m.stage)").font(.headline)
                    Spacer()
                    Button("中止", role: .cancel, action: m.cancel)
                }
                ForEach(m.progress) { p in
                    VStack(alignment: .leading, spacing: 2) {
                        ProgressView(value: Double(p.done), total: Double(max(p.total, 1)))
                        HStack {
                            Text((p.dst as NSString).lastPathComponent).font(.callout)
                            Text(phaseLabel(p)).font(.callout).foregroundStyle(.secondary).monospacedDigit()
                            if p.failed > 0 { Text("失敗 \(p.failed)").foregroundStyle(.red).font(.callout) }
                        }
                    }
                }
                if !m.current.isEmpty { Text(m.current).font(.caption.monospaced()).foregroundStyle(.secondary) }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        } label: { Text("進行中").font(.headline) }
    }

    func phaseLabel(_ p: DstProgress) -> String {
        switch p.phase {
        case "mhl_write": return "寫 MHL…"
        case "mhl_verify": return "重讀全部檔案驗證 MHL…（大卡要一段時間）"
        case "mhl_failed": return "MHL 失敗"
        default: return p.total > 0 ? "\(p.done)/\(p.total)" : "準備中…"
        }
    }

    func resultSection(_ r: RunResult) -> some View {
        GroupBox {
            VStack(alignment: .leading, spacing: 8) {
                Label(r.ok ? "\(r.card)：完成" : "\(r.card)：未完成", systemImage: r.ok ? "checkmark.seal.fill" : "xmark.octagon.fill")
                    .font(.title3.bold()).foregroundStyle(r.ok ? .green : .red)
                Text(r.message).textSelection(.enabled)
                ForEach(r.dsts, id: \.dst) { s in
                    Text("\((s.dst as NSString).lastPathComponent)：驗證 \(s.verified)・失敗 \(s.failed)\(s.mhlPath != nil ? "・MHL ✓" : "")")
                        .font(.caption.monospaced()).foregroundStyle(.secondary)
                }
                if let path = r.reportPath {
                    HStack {
                        Text("Camera report：\((path as NSString).lastPathComponent)").font(.callout)
                        Button("在 Finder 顯示") { NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: path)]) }
                            .buttonStyle(.link)
                    }
                    Text("Resolve：File → Import Metadata from CSV").font(.caption).foregroundStyle(.secondary)
                }
                if let note = r.reportNote { Text(note).font(.caption).foregroundStyle(.orange) }
                if r.cardFullyCopied {
                    Text(r.ejected ? "記憶卡已退出，可以拔卡。格式化請回相機做。"
                                   : "可以清卡。格式化請回相機做（App 不會刪卡上的任何東西）。")
                        .font(.callout)
                } else if r.ok {
                    Text("還不能清卡：卡上 \(r.skippedPhotos) 張照片這次沒拷，用照片工具確認完成後才能格式化。")
                        .font(.callout).foregroundStyle(.orange)
                }
                if m.showArkivTip { arkivTip }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        } label: { Text("結果").font(.headline) }
    }

    var arkivTip: some View {
        VStack(alignment: .leading, spacing: 6) {
            Divider()
            Text("要進剪輯了嗎？").font(.headline)
            Text("arkiv 會把這批素材做成可以用中文搜尋的素材庫：逐字稿、畫面描述、評分，並直接送進 DaVinci Resolve（外掛匯入、clip 顏色、標記）。報告裡的 Notes／Rating 欄也會由 arkiv 補上。")
                .font(.callout).fixedSize(horizontal: false, vertical: true)
            HStack {
                Link("下載 arkiv", destination: URL(string: "https://github.com/vulture-s/arkiv/releases/latest")!)
                Link("了解更多", destination: URL(string: "https://vulture-s.github.io/arkiv/")!)
            }
        }
    }

    var settings: some View {
        DisclosureGroup("設定") {
            Form {
                TextField("資料夾結構", text: $m.organize, prompt: Text("留空＝照卡上的結構；例：{date}/{camera}/{reel}"))
                HStack {
                    Text("報告存放").frame(width: 70, alignment: .leading)
                    Text(m.reportDir).font(.callout.monospaced()).lineLimit(1).truncationMode(.middle)
                    Button("選擇…", action: m.chooseReportDir)
                }
                TextField("專案名稱（報告表頭）", text: $m.project)
                TextField("攝影指導 DP（報告表頭）", text: $m.dp)
            }
            .disabled(m.busy)
            .padding(.top, 6)
            Text("報告寫在備份碟以外的地方：寫進備份碟的話，下一次拷貝的 MHL 會把它當成素材記錄、之後改寫就會被判成資料變動。")
                .font(.caption).foregroundStyle(.secondary)
        }
    }

    var logSection: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text("紀錄").font(.caption).foregroundStyle(.secondary)
                Spacer()
                if let f = m.logFile {
                    Button("在 Finder 顯示紀錄檔") { NSWorkspace.shared.activateFileViewerSelecting([f]) }
                        .buttonStyle(.link).font(.caption)
                }
            }
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 1) {
                        ForEach(Array(m.log.enumerated()), id: \.offset) { i, s in
                            Text(s).font(.caption.monospaced()).textSelection(.enabled).id(i)
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                .onChange(of: m.log.count) { _, n in proxy.scrollTo(n - 1, anchor: .bottom) }
            }
            .frame(height: 160)
            .padding(6)
            .background(Color(nsColor: .textBackgroundColor))
            .clipShape(RoundedRectangle(cornerRadius: 6))
        }
    }
}

@main
struct ArkivDITApp: App {
    var body: some Scene {
        WindowGroup("arkiv DIT") { ContentView() }
            .windowResizability(.contentMinSize)
    }
}
