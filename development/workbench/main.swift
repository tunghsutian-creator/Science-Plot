import AppKit

func directory(_ argument: String) throws -> URL {
    guard argument.hasPrefix("/") else { throw Problem("请指定课题工程的完整路径。") }
    return URL(fileURLWithPath: argument, isDirectory: true)
}

// No NSApplication, browser, sync or persistent session during the installation check.
func selfTest(_ args: [String]) throws {
    guard (2...3).contains(args.count) else { throw Problem("--self-test ROOT [CLI]") }
    let study = try Study(existing: directory(args[1]))
    let executable = args.count == 3 ? URL(fileURLWithPath: args[2]) : Study.cli
    let (service, _) = try study.launch(cli: executable)
    stop(service)
    print("SciPlot 工作台本机地址验证通过，服务已关闭。")
}

final class Workbench: NSObject, NSApplicationDelegate {
    private var sessions = [String: (Process, URL)]()
    private var starting = Set<String>()
    private var choosing = false
    private var receivedFolder = false

    func application(_ application: NSApplication, open urls: [URL]) {
        receivedFolder = true
        for url in urls { open { try Study(existing: url) } }
    }

    func applicationDidFinishLaunching(_ note: Notification) {
        guard !receivedFolder else { return }
        if let path = CommandLine.arguments.dropFirst().first, !path.hasPrefix("-psn_") {
            open { try Study(existing: directory(path)) }
        } else {
            choose()
        }
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows: Bool) -> Bool {
        if !hasVisibleWindows { choose() }
        return false
    }

    private func choose() {
        guard !choosing else { return }
        choosing = true
        defer { choosing = false; finishIfIdle() }
        NSApp.activate(ignoringOtherApps: true)
        let alert = NSAlert()
        alert.messageText = "SciPlot 工作台"
        alert.informativeText = "一篇论文可建一个课题。选择后在默认浏览器中打开。"
        alert.addButton(withTitle: "打开 Polymer-A-B 课题工程")
        alert.addButton(withTitle: "打开其他课题…")
        alert.addButton(withTitle: "新建课题…")
        alert.addButton(withTitle: "取消").keyEquivalent = "\u{1b}"
        switch alert.runModal() {
        case .alertFirstButtonReturn:
            open { try Study(existing: Study.current) }
        case .alertSecondButtonReturn:
            let panel = NSOpenPanel()
            panel.title = "打开课题工程"
            panel.prompt = "打开课题"
            panel.canChooseFiles = false
            panel.canChooseDirectories = true
            panel.directoryURL = Study.documents
            if panel.runModal() == .OK, let folder = panel.url {
                open { try Study(existing: folder) }
            }
        case .alertThirdButtonReturn:
            let dialog = NSAlert()
            dialog.messageText = "新建课题"
            dialog.informativeText = "保存在“文稿”下的“课题名 课题工程”文件夹中。"
            let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 300, height: 26))
            field.placeholderString = "论文简称或课题名"
            dialog.accessoryView = field
            dialog.window.initialFirstResponder = field
            dialog.addButton(withTitle: "创建并打开")
            dialog.addButton(withTitle: "取消")
            while dialog.runModal() == .alertFirstButtonReturn {
                do {
                    let study = try Study(new: field.stringValue)
                    open { study }
                    break
                } catch { dialog.informativeText = error.localizedDescription }
            }
        default: break
        }
    }

    private func open(_ build: () throws -> Study) {
        do {
            let study = try build()
            let key = study.root.path
            if let (process, url) = sessions[key], process.isRunning {
                show(url, service: process)
                return
            }
            guard starting.insert(key).inserted else { return }
            DispatchQueue.global(qos: .userInitiated).async {
                let result = Result { try study.launch() }
                DispatchQueue.main.async {
                    self.starting.remove(key)
                    switch result {
                    case let .success((process, url)):
                        self.sessions[key] = (process, url)
                        DispatchQueue.global(qos: .utility).async {
                            process.waitUntilExit()
                            DispatchQueue.main.async {
                                if self.sessions[key]?.0 === process {
                                    self.sessions.removeValue(forKey: key)
                                    self.finishIfIdle()
                                }
                            }
                        }
                        self.show(url, service: process)
                    case let .failure(error): self.report(error)
                    }
                }
            }
        } catch { report(error) }
    }

    private func show(_ url: URL, service: Process) {
        if !NSWorkspace.shared.open(url) {
            if service.isRunning { service.terminate() }
            report(Problem("请检查默认浏览器设置后重新打开课题。"))
        }
    }

    private func report(_ error: Error) {
        NSApp.activate(ignoringOtherApps: true)
        let alert = NSAlert()
        alert.messageText = "无法打开课题"
        alert.informativeText = error.localizedDescription
        alert.runModal()
        finishIfIdle()
    }

    private func finishIfIdle() {
        if sessions.isEmpty && starting.isEmpty && !choosing {
            NSApp.terminate(nil)
        }
    }

    func applicationWillTerminate(_ note: Notification) {
        for (task, _) in sessions.values where task.isRunning { task.terminate() }
    }
}

let args = Array(CommandLine.arguments.dropFirst())
if args.first == "--self-test" {
    do { try selfTest(args); exit(0) }
    catch {
        FileHandle.standardError.write(Data((error.localizedDescription + "\n").utf8))
        exit(1)
    }
}

// A shortcut may run the executable directly, bypassing Launch Services.
// Forward its directory to the running copy of this same bundle.
if args.count == 1, let folder = try? directory(args[0]),
   let id = Bundle.main.bundleIdentifier,
   NSRunningApplication.runningApplications(withBundleIdentifier: id).contains(where: {
       $0.processIdentifier != getpid() && $0.bundleURL == Bundle.main.bundleURL
   }) {
    NSWorkspace.shared.open([folder], withApplicationAt: Bundle.main.bundleURL,
                            configuration: .init()) { _, error in
        exit(error == nil ? 0 : 1)
    }
    RunLoop.main.run()
    exit(1)
}

let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let workbench = Workbench()
app.delegate = workbench
app.run()
