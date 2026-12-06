// secondchair-tap: system audio capture through a Core Audio process tap (macOS 14.4+).
//
// Capture mode writes 16 kHz mono signed 16-bit little-endian PCM to stdout in frames of
// 640 bytes (20 ms). Diagnostics go to stderr only, so stdout carries nothing but audio.
//
// Exit codes:
//   0  ok (duration reached, SIGINT/SIGTERM, stdout closed, or a probe finished)
//   2  bad command line
//   3  macOS older than 14.4
//   4  tap creation refused (usually the audio capture permission is missing or denied)
//   5  tap or aggregate device could not be created
//   6  IO could not be started on the aggregate device
//
// Written from the Core Audio header names and the public API documentation. It has not been
// compiled or run on a Mac yet (see the report that came with it).

import Foundation
import CoreAudio
import AudioToolbox

let toolVersion = "0.1.0"
let outputRate: Double = 16_000
let frameSamples = 320                 // 20 ms at 16 kHz
let frameBytes = frameSamples * 2      // s16le
let minimumMacOS = OperatingSystemVersion(majorVersion: 14, minorVersion: 4, patchVersion: 0)

enum Code: Int32 {
    case ok = 0
    case usage = 2
    case unsupportedOS = 3
    case permissionDenied = 4
    case tapFailed = 5
    case ioFailed = 6
}

struct Failure: Error {
    let code: Code
    let message: String
}

func say(_ message: String) {
    FileHandle.standardError.write(Data(("secondchair-tap: " + message + "\n").utf8))
}

func die(_ code: Code, _ message: String) -> Never {
    say(message)
    exit(code.rawValue)
}

func describe(_ status: OSStatus) -> String {
    let bytes = withUnsafeBytes(of: status.bigEndian) { Array($0) }
    if bytes.allSatisfy({ $0 >= 0x20 && $0 < 0x7f }), let text = String(bytes: bytes, encoding: .ascii) {
        return "OSStatus \(status) '\(text)'"
    }
    return "OSStatus \(status)"
}

// MARK: - Core Audio property helpers

func address(_ selector: AudioObjectPropertySelector,
             scope: AudioObjectPropertyScope = kAudioObjectPropertyScopeGlobal) -> AudioObjectPropertyAddress {
    AudioObjectPropertyAddress(mSelector: selector, mScope: scope, mElement: kAudioObjectPropertyElementMain)
}

func readValue<T>(_ object: AudioObjectID, _ selector: AudioObjectPropertySelector, initial: T) -> T? {
    var addr = address(selector)
    var value = initial
    var size = UInt32(MemoryLayout<T>.size)
    let status = AudioObjectGetPropertyData(object, &addr, 0, nil, &size, &value)
    return status == noErr ? value : nil
}

func readString(_ object: AudioObjectID, _ selector: AudioObjectPropertySelector) -> String? {
    var addr = address(selector)
    var value: CFString? = nil
    var size = UInt32(MemoryLayout<CFString?>.size)
    let status = AudioObjectGetPropertyData(object, &addr, 0, nil, &size, &value)
    guard status == noErr, let string = value else { return nil }
    return string as String
}

func readArray<T>(_ object: AudioObjectID, _ selector: AudioObjectPropertySelector, of _: T.Type) -> [T] {
    var addr = address(selector)
    var size: UInt32 = 0
    guard AudioObjectGetPropertyDataSize(object, &addr, 0, nil, &size) == noErr, size > 0 else { return [] }
    let count = Int(size) / MemoryLayout<T>.stride
    let buffer = UnsafeMutableRawPointer.allocate(byteCount: Int(size), alignment: MemoryLayout<T>.alignment)
    defer { buffer.deallocate() }
    guard AudioObjectGetPropertyData(object, &addr, 0, nil, &size, buffer) == noErr else { return [] }
    let typed = buffer.bindMemory(to: T.self, capacity: count)
    return Array(UnsafeBufferPointer(start: typed, count: count))
}

func hasOutputStreams(_ device: AudioObjectID) -> Bool {
    var addr = address(kAudioDevicePropertyStreams, scope: kAudioObjectPropertyScopeOutput)
    var size: UInt32 = 0
    return AudioObjectGetPropertyDataSize(device, &addr, 0, nil, &size) == noErr && size > 0
}

func defaultOutputDevice() -> AudioObjectID? {
    let system = AudioObjectID(kAudioObjectSystemObject)
    guard let device = readValue(system, kAudioHardwarePropertyDefaultOutputDevice,
                                 initial: AudioObjectID(kAudioObjectUnknown)),
          device != AudioObjectID(kAudioObjectUnknown) else { return nil }
    return device
}

/// Core Audio process object for a Unix pid, needed to exclude processes from a tap.
func processObject(for pid: pid_t) -> AudioObjectID? {
    var addr = address(kAudioHardwarePropertyTranslatePIDToProcessObject)
    var input = pid
    var output = AudioObjectID(kAudioObjectUnknown)
    var size = UInt32(MemoryLayout<AudioObjectID>.size)
    let status = AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &addr,
                                            UInt32(MemoryLayout<pid_t>.size), &input, &size, &output)
    guard status == noErr, output != AudioObjectID(kAudioObjectUnknown) else { return nil }
    return output
}

func exclusionList(extra: [pid_t]) -> [AudioObjectID] {
    var list: [AudioObjectID] = []
    if let own = processObject(for: getpid()) {
        list.append(own)
    } else {
        say("warning: could not translate our own pid to a process object; our audio is not excluded")
    }
    for pid in extra {
        if let object = processObject(for: pid) {
            list.append(object)
        } else {
            say("warning: pid \(pid) has no audio process object; not excluded")
        }
    }
    return list
}

// MARK: - Sample conversion: any tap format -> mono float -> 16 kHz s16le frames

final class Converter {
    typealias Emit = (UnsafeRawBufferPointer) -> Bool

    private let channels: Int
    private let isFloat: Bool
    private let bytesPerSample: Int
    private let ratio: Int          // integer decimation factor, or 0 for linear interpolation
    private let step: Double        // input samples per output sample
    private let emit: Emit?

    private var input: [Float] = []
    private var position = 0.0
    private var pending: [Int16] = []

    // Statistics, read after the IO proc has stopped.
    private(set) var callbacks = 0
    private(set) var nonZeroSamples = 0
    private(set) var peak: Float = 0

    init(format: AudioStreamBasicDescription, emit: Emit?) {
        channels = max(1, Int(format.mChannelsPerFrame))
        isFloat = format.mFormatFlags & kAudioFormatFlagIsFloat != 0
        bytesPerSample = max(1, Int(format.mBitsPerChannel) / 8)
        step = format.mSampleRate / outputRate
        ratio = (step >= 1 && step == step.rounded()) ? Int(step) : 0
        self.emit = emit
    }

    private func sample(_ base: UnsafeRawPointer, _ index: Int) -> Float {
        if isFloat {
            return base.load(fromByteOffset: index * 4, as: Float.self)
        }
        return Float(base.load(fromByteOffset: index * 2, as: Int16.self)) / 32768
    }

    /// Downmix one IO callback's input to mono floats.
    private func mono(_ list: UnsafePointer<AudioBufferList>) -> [Float] {
        let buffers = UnsafeMutableAudioBufferListPointer(UnsafeMutablePointer(mutating: list))
        guard let first = buffers.first else { return [] }
        // One buffer with several channels is interleaved; several buffers are one channel each.
        let interleaved = buffers.count == 1 && channels > 1
        let perBuffer = interleaved ? channels : 1
        let frames = Int(first.mDataByteSize) / (bytesPerSample * perBuffer)
        var sums = [Float](repeating: 0, count: frames)
        for buffer in buffers {
            guard let data = buffer.mData else { continue }
            for frame in 0..<frames {
                for c in 0..<perBuffer {
                    sums[frame] += sample(UnsafeRawPointer(data), frame * perBuffer + c)
                }
            }
        }
        let scale = 1 / Float(max(1, interleaved ? channels : buffers.count))
        return sums.map { $0 * scale }
    }

    private func resample() {
        var out: [Int16] = []
        if ratio > 0 {
            // Box average over each block of `ratio` input samples (a crude low-pass for speech).
            var block = 0
            while (block + 1) * ratio <= input.count {
                var total: Float = 0
                for i in (block * ratio)..<((block + 1) * ratio) { total += input[i] }
                out.append(toInt16(total / Float(ratio)))
                block += 1
            }
            input.removeFirst(block * ratio)
        } else {
            // Linear interpolation for other rates.
            while Int(position) + 1 < input.count {
                let i = Int(position)
                let frac = Float(position - Double(i))
                out.append(toInt16(input[i] + (input[i + 1] - input[i]) * frac))
                position += step
            }
            let consumed = min(Int(position), input.count)
            input.removeFirst(consumed)
            position -= Double(consumed)
        }
        pending.append(contentsOf: out)
    }

    private func toInt16(_ value: Float) -> Int16 {
        let scaled = (value * 32767).rounded()
        return Int16(max(-32768, min(32767, scaled)))
    }

    /// Called on the IO queue for each callback. Returns false when stdout is gone.
    func consume(_ list: UnsafePointer<AudioBufferList>) -> Bool {
        callbacks += 1
        let samples = mono(list)
        for value in samples {
            let magnitude = abs(value)
            if magnitude > 0 { nonZeroSamples += 1 }
            if magnitude > peak { peak = magnitude }
        }
        input.append(contentsOf: samples)
        resample()
        guard let emit = emit else {
            pending.removeAll(keepingCapacity: true)   // probe mode: stats only
            return true
        }
        while pending.count >= frameSamples {
            let frame: [Int16] = Array(pending[0..<frameSamples])
            pending.removeFirst(frameSamples)
            let ok = frame.withUnsafeBytes { emit($0) }
            if !ok { return false }
        }
        return true
    }
}

func writeFrameToStdout(_ bytes: UnsafeRawBufferPointer) -> Bool {
    let written = fwrite(bytes.baseAddress, 1, bytes.count, stdout)
    fflush(stdout)
    return written == bytes.count
}

// MARK: - Tap session: tap -> aggregate device -> IO proc

final class TapSession {
    private(set) var tap = AudioObjectID(kAudioObjectUnknown)
    private(set) var device = AudioObjectID(kAudioObjectUnknown)
    private var ioProc: AudioDeviceIOProcID? = nil
    private var started = false
    private(set) var format = AudioStreamBasicDescription()
    private(set) var outputName = ""
    private(set) var outputUID = ""

    func create(excluding objects: [AudioObjectID]) throws {
        guard let output = defaultOutputDevice(),
              let uid = readString(output, kAudioDevicePropertyDeviceUID) else {
            throw Failure(code: .tapFailed, message: "no default output device with a UID")
        }
        outputUID = uid
        outputName = readString(output, kAudioObjectPropertyName) ?? ""

        // Mono global tap of all processes except the excluded ones.
        let description = CATapDescription(monoGlobalTapButExcludeProcesses: objects)
        let tapUUID = UUID()
        description.uuid = tapUUID
        description.muteBehavior = .unmuted
        description.isPrivate = true
        let tapStatus = AudioHardwareCreateProcessTap(description, &tap)
        if tapStatus != noErr {
            if tapStatus == kAudioHardwareIllegalOperationError {
                throw Failure(code: .permissionDenied,
                              message: "creating the audio tap was refused (\(describe(tapStatus))). "
                                + "Allow audio capture for this app under System Settings > Privacy & Security, "
                                + "then run again.")
            }
            throw Failure(code: .tapFailed, message: "AudioHardwareCreateProcessTap failed: \(describe(tapStatus))")
        }

        let aggregate: [String: Any] = [
            kAudioAggregateDeviceNameKey: "secondchair-tap",
            kAudioAggregateDeviceUIDKey: UUID().uuidString,
            kAudioAggregateDeviceMainSubDeviceKey: uid,
            kAudioAggregateDeviceIsPrivateKey: true,
            kAudioAggregateDeviceIsStackedKey: false,
            kAudioAggregateDeviceTapAutoStartKey: true,
            kAudioAggregateDeviceSubDeviceListKey: [[kAudioSubDeviceUIDKey: uid]],
            kAudioAggregateDeviceTapListKey: [[
                kAudioSubTapUIDKey: tapUUID.uuidString,
                kAudioSubTapDriftCompensationKey: true,
            ]],
        ]
        let deviceStatus = AudioHardwareCreateAggregateDevice(aggregate as CFDictionary, &device)
        if deviceStatus != noErr {
            throw Failure(code: .tapFailed, message: "AudioHardwareCreateAggregateDevice failed: \(describe(deviceStatus))")
        }

        guard let tapFormat = readValue(tap, kAudioTapPropertyFormat, initial: AudioStreamBasicDescription()) else {
            throw Failure(code: .tapFailed, message: "could not read the tap's stream format")
        }
        format = tapFormat
    }

    func startIO(queue: DispatchQueue, block: @escaping AudioDeviceIOBlock) throws {
        let created = AudioDeviceCreateIOProcIDWithBlock(&ioProc, device, queue, block)
        guard created == noErr else {
            throw Failure(code: .ioFailed, message: "AudioDeviceCreateIOProcIDWithBlock failed: \(describe(created))")
        }
        let status = AudioDeviceStart(device, ioProc)
        guard status == noErr else {
            throw Failure(code: .ioFailed, message: "AudioDeviceStart failed: \(describe(status))")
        }
        started = true
    }

    func teardown() {
        if device != AudioObjectID(kAudioObjectUnknown) {
            if started { AudioDeviceStop(device, ioProc) }
            if let proc = ioProc { AudioDeviceDestroyIOProcID(device, proc) }
            ioProc = nil
            AudioHardwareDestroyAggregateDevice(device)
            device = AudioObjectID(kAudioObjectUnknown)
        }
        if tap != AudioObjectID(kAudioObjectUnknown) {
            AudioHardwareDestroyProcessTap(tap)
            tap = AudioObjectID(kAudioObjectUnknown)
        }
        started = false
    }
}

// MARK: - Modes

let captureQueue = DispatchQueue(label: "secondchair.tap.io")
var activeSession: TapSession? = nil
var signalSources: [DispatchSourceSignal] = []

func shutdown(_ code: Code) -> Never {
    activeSession?.teardown()
    exit(code.rawValue)
}

func writeJSON(_ object: [String: Any]) {
    let data = (try? JSONSerialization.data(withJSONObject: object, options: [.sortedKeys, .prettyPrinted]))
        ?? Data("{}".utf8)
    FileHandle.standardOutput.write(data)
    FileHandle.standardOutput.write(Data("\n".utf8))
}

func architecture() -> String {
    #if arch(arm64)
    return "arm64"
    #else
    return "x86_64"
    #endif
}

func runCapture(duration: Double, extraPIDs: [pid_t]) -> Never {
    let session = TapSession()
    activeSession = session
    do {
        try session.create(excluding: exclusionList(extra: extraPIDs))
        let converter = Converter(format: session.format) { bytes in
            let ok = writeFrameToStdout(bytes)
            if !ok {
                DispatchQueue.main.async { shutdown(.ok) }   // reader went away
            }
            return ok
        }
        try session.startIO(queue: captureQueue) { _, input, _, _, _ in
            _ = converter.consume(input)
        }
        captureQueue.asyncAfter(deadline: .now() + 3) {
            if converter.nonZeroSamples == 0 {
                say("no non-silent audio after 3 s; expected if nothing is playing, otherwise check the audio capture permission")
            }
        }
        say("capturing from \"\(session.outputName)\" (\(session.outputUID)), tap format \(session.format.mSampleRate) Hz, \(session.format.mChannelsPerFrame) ch")
    } catch let failure as Failure {
        session.teardown()
        die(failure.code, failure.message)
    } catch {
        session.teardown()
        die(.tapFailed, "unexpected error: \(error)")
    }

    for sig in [SIGINT, SIGTERM] {
        signal(sig, SIG_IGN)
        let source = DispatchSource.makeSignalSource(signal: sig, queue: .main)
        source.setEventHandler { shutdown(.ok) }
        source.resume()
        signalSources.append(source)
    }
    if duration > 0 {
        DispatchQueue.main.asyncAfter(deadline: .now() + duration) { shutdown(.ok) }
    }
    dispatchMain()
}

func runSelfTest() -> Never {
    let session = TapSession()
    activeSession = session
    var report: [String: Any] = [
        "tool": "secondchair-tap",
        "version": toolVersion,
        "macos": ProcessInfo.processInfo.operatingSystemVersionString,
        "arch": architecture(),
        "plays_audio": false,
    ]
    var code = Code.ok
    do {
        try session.create(excluding: exclusionList(extra: []))
        report["tap_api"] = "ok"
        report["output_device"] = session.outputName
        let converter = Converter(format: session.format, emit: nil)
        try session.startIO(queue: captureQueue) { _, input, _, _, _ in
            _ = converter.consume(input)
        }
        Thread.sleep(forTimeInterval: 1.0)
        session.teardown()
        report["probe"] = [
            "seconds": 1,
            "callbacks": converter.callbacks,
            "nonzero_samples": converter.nonZeroSamples,
            "peak": Double(converter.peak),
        ]
        // Permission cannot be queried directly. Denied capture usually shows up as silence.
        report["permission"] = converter.nonZeroSamples > 0 ? "granted" : "unknown (no audio seen; play a sound and retry)"
        report["ok"] = converter.callbacks > 0
    } catch let failure as Failure {
        session.teardown()
        report["tap_api"] = failure.message
        report["ok"] = false
        report["exit_code"] = Int(failure.code.rawValue)
        code = failure.code
    } catch {
        session.teardown()
        report["ok"] = false
        code = .tapFailed
    }
    writeJSON(report)
    exit(code.rawValue)
}

func listDevices() -> Never {
    let system = AudioObjectID(kAudioObjectSystemObject)
    let defaultOutput = defaultOutputDevice() ?? AudioObjectID(kAudioObjectUnknown)
    var devices: [[String: Any]] = []
    for device in readArray(system, kAudioHardwarePropertyDevices, of: AudioObjectID.self) {
        devices.append([
            "id": Int(device),
            "name": readString(device, kAudioObjectPropertyName) ?? "",
            "uid": readString(device, kAudioDevicePropertyDeviceUID) ?? "",
            "sample_rate": readValue(device, kAudioDevicePropertyNominalSampleRate, initial: Float64(0)) ?? 0,
            "has_output": hasOutputStreams(device),
            "is_default_output": device == defaultOutput,
        ])
    }
    writeJSON(["devices": devices])
    exit(0)
}

func usage() -> String {
    """
    usage: secondchair-tap [--duration SECONDS] [--exclude-pid PID]...
           secondchair-tap --list-devices
           secondchair-tap --self-test

    Default: write 16 kHz mono s16le PCM of the system output to stdout (640-byte frames) until
    SIGINT/SIGTERM or --duration. Our own process is always excluded. Exit codes: 0 ok, 2 usage,
    3 macOS older than 14.4, 4 permission refused, 5 tap/device setup failed, 6 IO failed.
    """
}

// MARK: - Entry point

enum Mode { case capture, listDevices, selfTest }

var mode = Mode.capture
var duration = 0.0
var extraPIDs: [pid_t] = []

var argIterator = CommandLine.arguments.dropFirst().makeIterator()
while let arg = argIterator.next() {
    switch arg {
    case "--duration":
        guard let value = argIterator.next(), let seconds = Double(value), seconds >= 0 else {
            die(.usage, "--duration needs a number of seconds (0 = until stopped)")
        }
        duration = seconds
    case "--exclude-pid":
        guard let value = argIterator.next(), let pid = Int32(value), pid > 0 else {
            die(.usage, "--exclude-pid needs a process id")
        }
        extraPIDs.append(pid)
    case "--list-devices":
        mode = .listDevices
    case "--self-test":
        mode = .selfTest
    case "--help", "-h":
        print(usage())
        exit(0)
    default:
        die(.usage, "unknown argument \(arg)\n\(usage())")
    }
}

if !ProcessInfo.processInfo.isOperatingSystemAtLeast(minimumMacOS) {
    die(.unsupportedOS, "needs macOS 14.4 or newer for Core Audio process taps (this is \(ProcessInfo.processInfo.operatingSystemVersionString))")
}

signal(SIGPIPE, SIG_IGN)

switch mode {
case .capture:
    runCapture(duration: duration, extraPIDs: extraPIDs)
case .listDevices:
    listDevices()
case .selfTest:
    runSelfTest()
}
