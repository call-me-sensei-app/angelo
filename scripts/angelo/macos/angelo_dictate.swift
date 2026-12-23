// SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Angelo on-device macOS Speech dictation helper (`Contents/Helpers/angelo_dictate`).
//
// Streams line-delimited JSON events over stdout so Angelo's Python host can insert live
// dictated text into the chat composer without shelling out to external tools.
//
// Usage:
//   angelo_dictate --version
//   angelo_dictate --check [--locale en-US]
//   angelo_dictate [--locale en-US] [--on-device-only | --allow-cloud-fallback] [--max-seconds 120]

import AVFoundation
import Dispatch
import Foundation
import Speech

private let helperVersion = "3.3.0"

private struct Config {
    var showVersion = false
    var probeOnly = false
    var localeIdentifier: String?
    var requireOnDevice = true
    var allowCloudFallback = false
    var maxSeconds = 120
}

private func parseArguments(_ args: [String]) -> Config {
    var cfg = Config()
    var i = 1
    while i < args.count {
        let arg = args[i]
        switch arg {
        case "--version":
            cfg.showVersion = true
        case "--check", "--probe":
            cfg.probeOnly = true
        case "--on-device-only":
            cfg.requireOnDevice = true
            cfg.allowCloudFallback = false
        case "--allow-cloud-fallback":
            cfg.requireOnDevice = false
            cfg.allowCloudFallback = true
        case "--locale":
            if i + 1 < args.count {
                i += 1
                cfg.localeIdentifier = args[i]
            }
        case "--max-seconds":
            if i + 1 < args.count {
                i += 1
                if let parsed = Int(args[i]) {
                    cfg.maxSeconds = max(1, min(600, parsed))
                }
            }
        default:
            break
        }
        i += 1
    }
    return cfg
}

private func authorizationName(_ status: SFSpeechRecognizerAuthorizationStatus) -> String {
    switch status {
    case .authorized:
        return "authorized"
    case .denied:
        return "denied"
    case .restricted:
        return "restricted"
    case .notDetermined:
        return "not_determined"
    @unknown default:
        return "unknown"
    }
}

private func emitJSON(_ object: [String: Any]) {
    guard JSONSerialization.isValidJSONObject(object),
          let data = try? JSONSerialization.data(withJSONObject: object, options: [.sortedKeys]),
          var line = String(data: data, encoding: .utf8) else {
        return
    }
    line.append("\n")
    if let bytes = line.data(using: .utf8) {
        FileHandle.standardOutput.write(bytes)
    }
}

private func resolvedLocale(_ identifier: String?) -> Locale {
    if let raw = identifier?.trimmingCharacters(in: .whitespacesAndNewlines), !raw.isEmpty {
        return Locale(identifier: raw)
    }
    return Locale.current
}

private final class DictationSession: @unchecked Sendable {
    private let lock = NSLock()
    private let config: Config
    private let locale: Locale
    private let audioEngine = AVAudioEngine()
    private var recognitionRequest: SFSpeechAudioBufferRecognitionRequest?
    private var recognitionTask: SFSpeechRecognitionTask?
    private var lastTranscript = ""
    private var finished = false
    private var sigIntSource: DispatchSourceSignal?
    private var sigTermSource: DispatchSourceSignal?
    private var timerSource: DispatchSourceTimer?

    init(config: Config, locale: Locale) {
        self.config = config
        self.locale = locale
    }

    func run() -> Int32 {
        guard let recognizer = SFSpeechRecognizer(locale: locale) else {
            emitJSON([
                "event": "error",
                "code": "unsupported_locale",
                "message": "Speech recognition is not supported for locale \(locale.identifier).",
            ])
            return 2
        }

        if config.requireOnDevice && !recognizer.supportsOnDeviceRecognition {
            emitJSON([
                "event": "error",
                "code": "on_device_unavailable",
                "message": "On-device macOS Speech model is unavailable for locale \(locale.identifier).",
            ])
            return 3
        }

        let authSemaphore = DispatchSemaphore(value: 0)
        var authStatus = SFSpeechRecognizer.authorizationStatus()
        if authStatus == .notDetermined {
            SFSpeechRecognizer.requestAuthorization { status in
                authStatus = status
                authSemaphore.signal()
            }
            _ = authSemaphore.wait(timeout: .now() + 30)
        }

        guard authStatus == .authorized else {
            emitJSON([
                "event": "error",
                "code": "permission_denied",
                "authorization": authorizationName(authStatus),
                "message": "macOS Speech Recognition permission is required in System Settings > Privacy & Security.",
            ])
            return 4
        }

        let request = SFSpeechAudioBufferRecognitionRequest()
        request.shouldReportPartialResults = true
        let useOnDevice = recognizer.supportsOnDeviceRecognition && !config.allowCloudFallback
        if useOnDevice || config.requireOnDevice {
            request.requiresOnDeviceRecognition = true
        }
        recognitionRequest = request

        let inputNode = audioEngine.inputNode
        let format = inputNode.outputFormat(forBus: 0)
        inputNode.removeTap(onBus: 0)
        inputNode.installTap(onBus: 0, bufferSize: 1024, format: format) { buffer, _ in
            request.append(buffer)
        }

        do {
            audioEngine.prepare()
            try audioEngine.start()
        } catch {
            inputNode.removeTap(onBus: 0)
            emitJSON([
                "event": "error",
                "code": "audio_engine_failed",
                "message": "Unable to start macOS microphone capture: \(error.localizedDescription)",
            ])
            return 5
        }

        emitJSON([
            "event": "ready",
            "on_device": request.requiresOnDeviceRecognition,
            "locale": locale.identifier,
            "version": helperVersion,
        ])

        installShutdownHandlers()

        let doneSemaphore = DispatchSemaphore(value: 0)
        var exitCode: Int32 = 0

        recognitionTask = recognizer.recognitionTask(with: request) { [weak self] result, error in
            guard let self = self else { return }
            if let result = result {
                let text = result.bestTranscription.formattedString
                self.setTranscript(text)
                if result.isFinal {
                    emitJSON([
                        "event": "final",
                        "text": text,
                        "on_device": request.requiresOnDeviceRecognition,
                    ])
                    self.stopInternal()
                    doneSemaphore.signal()
                    return
                } else {
                    emitJSON([
                        "event": "partial",
                        "text": text,
                        "on_device": request.requiresOnDeviceRecognition,
                    ])
                }
            }
            if let error = error {
                let wasStopped = self.markFinished()
                if !wasStopped {
                    let text = self.currentTranscript()
                    if !text.isEmpty {
                        emitJSON([
                            "event": "final",
                            "text": text,
                            "on_device": request.requiresOnDeviceRecognition,
                        ])
                    } else {
                        emitJSON([
                            "event": "error",
                            "code": "recognition_error",
                            "message": error.localizedDescription,
                        ])
                        exitCode = 6
                    }
                    self.stopAudio()
                    doneSemaphore.signal()
                }
            }
        }

        doneSemaphore.wait()
        return exitCode
    }

    private func setTranscript(_ text: String) {
        lock.lock()
        lastTranscript = text
        lock.unlock()
    }

    private func currentTranscript() -> String {
        lock.lock()
        let text = lastTranscript
        lock.unlock()
        return text
    }

    private func markFinished() -> Bool {
        lock.lock()
        let prev = finished
        finished = true
        lock.unlock()
        return prev
    }

    private func stopAudio() {
        if audioEngine.isRunning {
            audioEngine.stop()
            audioEngine.inputNode.removeTap(onBus: 0)
        }
        recognitionRequest?.endAudio()
    }

    private func stopInternal() {
        _ = markFinished()
        stopAudio()
        sigIntSource?.cancel()
        sigTermSource?.cancel()
        timerSource?.cancel()
    }

    private func installShutdownHandlers() {
        signal(SIGINT, SIG_IGN)
        signal(SIGTERM, SIG_IGN)
        let queue = DispatchQueue(label: "studio.angelo.dictate.signals")

        let handleStop: @Sendable () -> Void = { [weak self] in
            guard let self = self else { return }
            self.stopAudio()
            self.recognitionTask?.finish()
        }

        let intSrc = DispatchSource.makeSignalSource(signal: SIGINT, queue: queue)
        intSrc.setEventHandler(handler: handleStop)
        intSrc.resume()
        sigIntSource = intSrc

        let termSrc = DispatchSource.makeSignalSource(signal: SIGTERM, queue: queue)
        termSrc.setEventHandler(handler: handleStop)
        termSrc.resume()
        sigTermSource = termSrc

        let timer = DispatchSource.makeTimerSource(queue: queue)
        timer.schedule(deadline: .now() + .seconds(config.maxSeconds))
        timer.setEventHandler(handler: handleStop)
        timer.resume()
        timerSource = timer
    }
}

private func runMain() -> Int32 {
    let config = parseArguments(CommandLine.arguments)
    if config.showVersion {
        print("angelo_dictate \(helperVersion)")
        return 0
    }

    let locale = resolvedLocale(config.localeIdentifier)
    if config.probeOnly {
        let recognizer = SFSpeechRecognizer(locale: locale)
        let auth = SFSpeechRecognizer.authorizationStatus()
        emitJSON([
            "event": "probe",
            "version": helperVersion,
            "locale": locale.identifier,
            "available": recognizer?.isAvailable ?? false,
            "on_device": recognizer?.supportsOnDeviceRecognition ?? false,
            "authorization": authorizationName(auth),
        ])
        return 0
    }

    let session = DictationSession(config: config, locale: locale)
    return session.run()
}

exit(runMain())
