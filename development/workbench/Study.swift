import Foundation

struct Problem: LocalizedError {
    let message: String
    init(_ message: String) { self.message = message }
    var errorDescription: String? { message }
}

struct Study {
    static let home = FileManager.default.homeDirectoryForCurrentUser
    static let documents = home.appendingPathComponent("Documents", isDirectory: true)
    static let current = documents.appendingPathComponent("Polymer-A-B 课题工程", isDirectory: true)
    static let cli = home.appendingPathComponent("Library/Application Support/SciPlot/Workbench/skill/scripts/sciplot")

    let root: URL
    private let title: String?

    init(existing: URL) throws {
        let index = existing.appendingPathComponent(".sciplot-study.json")
        guard existing.isFileURL,
              (try? existing.resourceValues(forKeys: [.fileResourceTypeKey]).fileResourceType) == .directory,
              (try? index.resourceValues(forKeys: [.fileResourceTypeKey]).fileResourceType) == .regular,
              FileManager.default.isReadableFile(atPath: index.path) else {
            throw Problem("请选择可读取的 SciPlot 课题工程文件夹。")
        }
        root = existing.standardizedFileURL
        title = nil
    }

    init(new name: String, in parent: URL = documents) throws {
        let name = name.trimmingCharacters(in: .whitespacesAndNewlines)
        let leaf = name + " 课题工程"
        let forbidden = CharacterSet(charactersIn: "/\\:").union(.controlCharacters)
        guard !name.isEmpty, !name.hasPrefix("."), !name.hasPrefix("-"),
              name.unicodeScalars.count <= 160, leaf.utf8.count <= 255,
              name.rangeOfCharacter(from: forbidden) == nil else {
            throw Problem("请输入简短的课题名。请勿以点或短横线开头，或使用斜杠、反斜杠、冒号。")
        }
        root = parent.appendingPathComponent(leaf, isDirectory: true)
        title = name
        try checkUnused()
    }

    private func checkUnused() throws {
        var info = stat()
        guard lstat(root.path, &info) != 0, errno == ENOENT else {
            throw Problem("“\(root.lastPathComponent)”已存在或无法访问。请换个名称，或打开已有课题。")
        }
    }

    func launch(cli: URL = cli) throws -> (Process, URL) {
        if let name = title {
            try checkUnused()
            let (task, output) = try invoke(cli, ["--new", name, "--json"])
            task.waitUntilExit()
            guard task.terminationStatus == 0,
                  let result = try? JSONSerialization.jsonObject(with: output) as? [String: Any],
                  result["ok"] as? Bool == true else {
                throw Problem("未能新建课题。请检查文稿目录的访问权限或更换课题名。")
            }
            _ = try Study(existing: root)
        }
        let (task, output) = try invoke(cli, ["--serve", "--no-open"])
        let line = String(decoding: output, as: UTF8.self)
        // The local service uses secrets.token_urlsafe(32), a single path component.
        guard task.isRunning,
              line.range(of: #"^http://127\.0\.0\.1:[1-9][0-9]{0,4}/[A-Za-z0-9_-]{43}/\z"#,
                         options: .regularExpression) != nil,
              let url = URL(string: line), let port = url.port, port <= 65535 else {
            stop(task)
            throw Problem("无法打开课题。请检查工程是否完整，并确认已允许访问课题文件夹。")
        }
        return (task, url)
    }

    private func invoke(_ executable: URL, _ args: [String]) throws -> (Process, Data) {
        let task = Process()
        task.executableURL = executable
        task.arguments = ["study", root.path] + args
        task.standardInput = FileHandle.nullDevice
        task.standardError = FileHandle.nullDevice
        let pipe = Pipe()
        task.standardOutput = pipe
        do { try task.run() } catch {
            throw Problem("未找到可用的 SciPlot 工作台组件，请检查安装。")
        }
        // Never write the private URL to a file, log, or process argument.
        let input = pipe.fileHandleForReading
        var descriptor = pollfd(fd: input.fileDescriptor, events: Int16(POLLIN), revents: 0)
        var bytes = Data()
        let deadline = ProcessInfo.processInfo.systemUptime + 30
        while bytes.count < 65536 && ProcessInfo.processInfo.systemUptime < deadline {
            let status = poll(&descriptor, 1, 500)
            if status < 0 && errno != EINTR { break }
            if status <= 0 { continue }
            let chunk = input.availableData
            if chunk.isEmpty { break }
            bytes.append(chunk)
            if let end = bytes.firstIndex(of: 10) { return (task, bytes.prefix(upTo: end)) }
        }
        stop(task)
        throw Problem("工作台启动失败或超时。请检查课题文件夹和安装。")
    }
}

func stop(_ task: Process) {
    if task.isRunning { task.terminate() }
    task.waitUntilExit()
}
