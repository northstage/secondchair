// secondchair-screen: reads the text of ONE window (a coding editor, a document, a whiteboard) with ScreenCaptureKit
// and Apple's on-device text recognition (Vision). Recognized text and its positions are all this process reports,
// except on request: the stdin line "image" adds a downscaled JPEG of the window to that one read (a diagram text
// recognition cannot describe). The image is never written to disk.
//
//   secondchair-screen --list-windows                      one JSON line per window that could be read
//   secondchair-screen --window-id N [--once]              watch (or read once) that window
//   secondchair-screen --match "coderpad,excalidraw"       pick the largest window whose title or app matches
//   options: --settle 2.0  seconds the window must stay unchanged before it is read
//            --min-gap 4.0 minimum seconds between two reads
//            --poll 1.0    seconds between looks at the window
//   stdin: the line "read" forces a read at once (the "read screen" key); "image" forces a read that also carries
//          the window as a JPEG (long edge at most 1568 px) in the field "image" (base64).
//
// stdout carries JSON lines only (type: window | read | paused | gone | error); diagnostics go to stderr.
// Never read: windows of video calls and of secondchair itself (see `denied`), re-checked on every look because a
// browser window changes its title when the tab changes.
//
// Exit codes: 0 ok, 2 bad command line, 3 macOS older than 14, 4 screen recording permission missing,
//             5 no such window, 6 capture failed.

import Foundation
import ScreenCaptureKit
import Vision
import CoreGraphics
import AppKit
import ImageIO
import UniformTypeIdentifiers

let toolVersion = "0.1.0"

func say(_ message: String) {
    FileHandle.standardError.write(Data(("secondchair-screen: " + message + "\n").utf8))
}

func emit(_ object: [String: Any]) {
    guard let data = try? JSONSerialization.data(withJSONObject: object, options: [.sortedKeys]),
          var line = String(data: data, encoding: .utf8) else { return }
    line += "\n"
    FileHandle.standardOutput.write(Data(line.utf8))
}

func die(_ code: Int32, _ message: String, kind: String = "error") -> Never {
    say(message)
    emit(["type": kind, "code": code, "message": message])
    exit(code)
}

// MARK: - what is never read

let deniedWords = ["secondchair", "google meet", "meet -", "meet –", "zoom", "microsoft teams", "webex", "facetime", "skype"]

func denied(app: String, title: String) -> Bool {
    let text = (app + " " + title).lowercased()
    if deniedWords.contains(where: { text.contains($0) }) { return true }
    return title.lowercased().hasPrefix("meet")
}

// MARK: - command line

struct Options {
    var list = false
    var once = false
    var windowID: UInt32? = nil
    var match: [String] = []
    var settle = 2.0
    var minGap = 4.0
    var poll = 1.0
    var languages = ["en-US"]
}

func parse(_ args: [String]) -> Options {
    var o = Options()
    var i = 1
    func value() -> String {
        i += 1
        guard i < args.count else { die(2, "missing value for \(args[i - 1])") }
        return args[i]
    }
    while i < args.count {
        switch args[i] {
        case "--list-windows": o.list = true
        case "--once": o.once = true
        case "--window-id":
            guard let n = UInt32(value()) else { die(2, "--window-id needs a number") }
            o.windowID = n
        case "--match": o.match = value().lowercased().split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }
        case "--settle": o.settle = Double(value()) ?? o.settle
        case "--min-gap": o.minGap = Double(value()) ?? o.minGap
        case "--poll": o.poll = Double(value()) ?? o.poll
        case "--languages": o.languages = value().split(separator: ",").map(String.init)
        case "--version": print(toolVersion); exit(0)
        default: die(2, "unknown option \(args[i])")
        }
        i += 1
    }
    if !o.list && o.windowID == nil && o.match.isEmpty { die(2, "give --list-windows, --window-id or --match") }
    return o
}

// MARK: - windows

func readableWindows() async throws -> [SCWindow] {
    let content = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: true)
    return content.windows.filter { w in
        w.frame.width >= 200 && w.frame.height >= 150 && w.windowLayer == 0
            && !denied(app: w.owningApplication?.applicationName ?? "", title: w.title ?? "")
    }
}

func describe(_ w: SCWindow) -> [String: Any] {
    ["id": w.windowID, "app": w.owningApplication?.applicationName ?? "", "title": w.title ?? "",
     "width": Int(w.frame.width), "height": Int(w.frame.height)]
}

func pick(_ windows: [SCWindow], _ o: Options) -> SCWindow? {
    if let id = o.windowID { return windows.first { $0.windowID == id } }
    let hits = windows.filter { w in
        let text = ((w.owningApplication?.applicationName ?? "") + " " + (w.title ?? "")).lowercased()
        return o.match.contains { text.contains($0) }
    }
    return hits.max { $0.frame.width * $0.frame.height < $1.frame.width * $1.frame.height }
}

// MARK: - capture, change detection, recognition

/// ScreenCaptureKit needs the window server connection of the process; a command line tool has none until this runs.
func connectToWindowServer() { _ = NSApplication.shared }

func capture(_ window: SCWindow) async throws -> CGImage {
    connectToWindowServer()
    let filter = SCContentFilter(desktopIndependentWindow: window)
    let config = SCStreamConfiguration()
    let scale = 2.0
    config.width = min(Int(window.frame.width * scale), 3840)
    config.height = min(Int(window.frame.height * scale), 2400)
    config.showsCursor = false
    return try await SCScreenshotManager.captureImage(contentFilter: filter, configuration: config)
}

/// The window as base64 JPEG, small enough for a model request (long edge at most `maxEdge`).
func jpegBase64(_ image: CGImage, maxEdge: Int = 1568, quality: Double = 0.7) -> String? {
    let scale = min(1.0, Double(maxEdge) / Double(max(image.width, image.height)))
    let w = max(1, Int(Double(image.width) * scale)), h = max(1, Int(Double(image.height) * scale))
    guard let context = CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0,
                                  space: CGColorSpaceCreateDeviceRGB(),
                                  bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) else { return nil }
    context.interpolationQuality = .high
    context.draw(image, in: CGRect(x: 0, y: 0, width: w, height: h))
    guard let small = context.makeImage() else { return nil }
    let data = NSMutableData()
    guard let target = CGImageDestinationCreateWithData(data, UTType.jpeg.identifier as CFString, 1, nil) else { return nil }
    CGImageDestinationAddImage(target, small, [kCGImageDestinationLossyCompressionQuality: quality] as CFDictionary)
    guard CGImageDestinationFinalize(target) else { return nil }
    return (data as Data).base64EncodedString()
}

/// 32x32 gray thumbnail: cheap to compare, blind to a blinking cursor, sensitive to a new line of text.
func thumbnail(_ image: CGImage) -> [UInt8] {
    let side = 32
    var pixels = [UInt8](repeating: 0, count: side * side)
    pixels.withUnsafeMutableBytes { raw in
        guard let ctx = CGContext(data: raw.baseAddress, width: side, height: side, bitsPerComponent: 8, bytesPerRow: side,
                                  space: CGColorSpaceCreateDeviceGray(), bitmapInfo: CGImageAlphaInfo.none.rawValue) else { return }
        ctx.interpolationQuality = .medium
        ctx.draw(image, in: CGRect(x: 0, y: 0, width: side, height: side))
    }
    return pixels
}

func distance(_ a: [UInt8], _ b: [UInt8]) -> Int {
    guard a.count == b.count else { return Int.max }
    var d = 0
    for i in 0..<a.count where abs(Int(a[i]) - Int(b[i])) > 24 { d += 1 }
    return d
}

func recognize(_ image: CGImage, languages: [String]) throws -> [[String: Any]] {
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.usesLanguageCorrection = false        // code and commands are not prose
    request.recognitionLanguages = languages
    try VNImageRequestHandler(cgImage: image, options: [:]).perform([request])
    var lines: [[String: Any]] = []
    for observation in request.results ?? [] {
        guard let best = observation.topCandidates(1).first else { continue }
        let b = observation.boundingBox           // normalized, origin bottom-left
        lines.append(["t": best.string, "x": b.minX, "y": 1 - b.maxY, "w": b.width, "h": b.height,
                      "c": Double(best.confidence)])
    }
    return lines
}

// MARK: - stdin: "read" forces a read

final class Flag: @unchecked Sendable {
    private let lock = NSLock()
    private var on = false
    func set() { lock.lock(); on = true; lock.unlock() }
    func take() -> Bool { lock.lock(); defer { lock.unlock() }; let v = on; on = false; return v }
}

let forceRead = Flag()
let wantImage = Flag()

func listenForCommands() {
    DispatchQueue.global().async {
        while let line = readLine() {
            switch line.trimmingCharacters(in: .whitespaces).lowercased() {
            case "read": forceRead.set()
            case "image": wantImage.set(); forceRead.set()
            default: break
            }
        }
        exit(0)                                   // stdin closed: the app that started this is gone
    }
}

// MARK: - main

guard ProcessInfo.processInfo.isOperatingSystemAtLeast(OperatingSystemVersion(majorVersion: 14, minorVersion: 0, patchVersion: 0)) else {
    die(3, "macOS 14 or newer is required")
}
let options = parse(CommandLine.arguments)

if !CGPreflightScreenCaptureAccess() {
    _ = CGRequestScreenCaptureAccess()           // shows the system prompt the first time; the user decides
    die(4, "screen recording permission is missing: allow this app in System Settings > Privacy & Security > Screen & System Audio Recording, then start again")
}

do {
    let windows = try await readableWindows()
    if options.list {
        for w in windows { emit(["type": "window"].merging(describe(w)) { a, _ in a }) }
        exit(0)
    }
    guard let first = pick(windows, options) else { die(5, "no readable window matches", kind: "gone") }
    let id = first.windowID
    emit(["type": "window"].merging(describe(first)) { a, _ in a })
    listenForCommands()

    var lastFrame: [UInt8] = []
    var lastRead: [UInt8] = []
    var changedAt = Date.distantPast
    var readAt = Date.distantPast
    var dirty = true                              // the first look always reads
    var warmedUp = false
    var captureFailures = 0
    while true {
        guard let window = try await readableWindows().first(where: { $0.windowID == id }) else {
            // gone, or its title became one that is never read (a browser tab switched to the call)
            let all = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: true)
            if all.windows.contains(where: { $0.windowID == id }) {
                emit(["type": "paused", "reason": "this window shows something that is never read"])
                try await Task.sleep(nanoseconds: UInt64(options.poll * 1_000_000_000))
                continue
            }
            die(5, "the window is gone", kind: "gone")
        }
        let image: CGImage
        do {
            image = try await capture(window)
            captureFailures = 0
        } catch {
            // a window that moves, is covered or changes space makes one capture fail: wait and look again, give up on a run of failures
            captureFailures += 1
            if captureFailures >= 5 { die(6, "capture failed: \(error.localizedDescription)") }
            emit(["type": "paused", "reason": "the window could not be captured just now, trying again"])
            try await Task.sleep(nanoseconds: UInt64(options.poll * 1_000_000_000))
            continue
        }
        if !warmedUp {                            // the first recognition loads the model (about 12 s): do it while the window settles
            warmedUp = true
            let languages = options.languages
            Task.detached { _ = try? recognize(image, languages: languages) }
        }
        let frame = thumbnail(image)
        let now = Date()
        if lastFrame.isEmpty || distance(frame, lastFrame) > 3 {
            changedAt = now
            if distance(frame, lastRead) > 3 { dirty = true }
        }
        lastFrame = frame
        let forced = forceRead.take()
        let settled = now.timeIntervalSince(changedAt) >= options.settle
        let gapOK = now.timeIntervalSince(readAt) >= options.minGap
        if forced || (dirty && settled && gapOK) || options.once {
            let t0 = Date()
            let lines = try recognize(image, languages: options.languages)
            var row: [String: Any] = ["type": "read", "window": describe(window), "width": image.width, "height": image.height,
                                      "ms": Int(Date().timeIntervalSince(t0) * 1000), "forced": forced, "lines": lines]
            if wantImage.take(), let picture = jpegBase64(image) { row["image"] = picture }
            emit(row)
            lastRead = frame
            readAt = now
            dirty = false
            if options.once { exit(0) }
        }
        try await Task.sleep(nanoseconds: UInt64(options.poll * 1_000_000_000))
    }
} catch {
    die(6, "failed: \(error.localizedDescription)")
}
