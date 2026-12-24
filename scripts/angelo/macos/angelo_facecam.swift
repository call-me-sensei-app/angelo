// SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
// SPDX-License-Identifier: GPL-2.0-or-later
//
// Angelo on-device macOS Vision + AVFoundation Webcam Facial MoCap helper
// (`Contents/Helpers/angelo_facecam`).
//
// Streams line-delimited JSON ARKit-52 blendshapes & head pose (yaw/pitch/roll)
// over stdout using Apple Vision's Neural Engine face landmark detector with zero
// third-party Python dependencies.

import AVFoundation
import CoreMedia
import Dispatch
import Foundation
import Vision

private let helperVersion = "3.3.2"

private struct Config {
    var showVersion = false
    var probeOnly = false
    var cameraIndex = 0
    var fps = 30.0
}

private func parseArgs(_ args: [String]) -> Config {
    var cfg = Config()
    var i = 1
    while i < args.count {
        switch args[i] {
        case "--version": cfg.showVersion = true
        case "--check", "--probe": cfg.probeOnly = true
        case "--camera":
            if i + 1 < args.count, let v = Int(args[i + 1]) { cfg.cameraIndex = max(0, v); i += 1 }
        case "--fps":
            if i + 1 < args.count, let v = Double(args[i + 1]) { cfg.fps = max(5.0, min(60.0, v)); i += 1 }
        default: break
        }
        i += 1
    }
    return cfg
}

private func emitJSON(_ dict: [String: Any]) {
    if let data = try? JSONSerialization.data(withJSONObject: dict, options: []),
       let line = String(data: data, encoding: .utf8) {
        print(line)
        fflush(stdout)
    }
}

private func clamp01(_ x: Double) -> Double { max(0.0, min(1.0, x)) }

private func regionSpan(_ region: VNFaceLandmarkRegion2D?) -> (minX: Double, maxX: Double, minY: Double, maxY: Double, midY: Double)? {
    guard let r = region, r.pointCount >= 2 else { return nil }
    let pts = r.normalizedPoints
    var minX = Double.greatestFiniteMagnitude, maxX = -Double.greatestFiniteMagnitude
    var minY = Double.greatestFiniteMagnitude, maxY = -Double.greatestFiniteMagnitude
    for p in pts {
        minX = min(minX, Double(p.x)); maxX = max(maxX, Double(p.x))
        minY = min(minY, Double(p.y)); maxY = max(maxY, Double(p.y))
    }
    return (minX, maxX, minY, maxY, 0.5 * (minY + maxY))
}

private func faceToPayload(_ obs: VNFaceObservation) -> [String: Any] {
    var shapes: [String: Double] = [:]
    let lm = obs.landmarks
    if let le = regionSpan(lm?.leftEye) {
        let ear = (le.maxY - le.minY) / max(1e-4, le.maxX - le.minX)
        shapes["eyeBlinkLeft"] = clamp01((0.26 - ear) / 0.16)
        shapes["eyeWideLeft"] = clamp01((ear - 0.34) / 0.16)
    }
    if let re = regionSpan(lm?.rightEye) {
        let ear = (re.maxY - re.minY) / max(1e-4, re.maxX - re.minX)
        shapes["eyeBlinkRight"] = clamp01((0.26 - ear) / 0.16)
        shapes["eyeWideRight"] = clamp01((ear - 0.34) / 0.16)
    }
    if let ol = regionSpan(lm?.outerLips), let il = regionSpan(lm?.innerLips) {
        let openH = max(0.0, il.maxY - il.minY)
        let width = max(1e-4, ol.maxX - ol.minX)
        let jaw = clamp01((openH - 0.015) / 0.14)
        let pucker = clamp01((0.36 - width) / 0.14)
        shapes["jawOpen"] = jaw
        shapes["mouthPucker"] = pucker
        shapes["mouthFunnel"] = clamp01(jaw * 0.4 + pucker * 0.5)
        let pts = lm?.outerLips?.normalizedPoints ?? []
        if pts.count >= 6 {
            let cornerL = Double(pts[0].y) - ol.midY
            let cornerR = Double(pts[pts.count / 2].y) - ol.midY
            shapes["mouthSmileLeft"] = clamp01((cornerL + 0.01) / 0.05)
            shapes["mouthSmileRight"] = clamp01((cornerR + 0.01) / 0.05)
            shapes["mouthFrownLeft"] = clamp01((-cornerL - 0.01) / 0.04)
            shapes["mouthFrownRight"] = clamp01((-cornerR - 0.01) / 0.04)
        }
    }
    if let lb = regionSpan(lm?.leftEyebrow), let le = regionSpan(lm?.leftEye),
       let rb = regionSpan(lm?.rightEyebrow), let re = regionSpan(lm?.rightEye) {
        let lh = lb.midY - le.maxY
        let rh = rb.midY - re.maxY
        let up = clamp01(((lh + rh) * 0.5 - 0.065) / 0.05)
        shapes["browInnerUp"] = up
        shapes["browOuterUpLeft"] = up * 0.85
        shapes["browOuterUpRight"] = up * 0.85
        shapes["browDownLeft"] = clamp01((0.055 - lh) / 0.035)
        shapes["browDownRight"] = clamp01((0.055 - rh) / 0.035)
    }
    let pose: [String: Double] = [
        "headYaw": obs.yaw?.doubleValue ?? 0.0,
        "headPitch": obs.pitch?.doubleValue ?? 0.0,
        "headRoll": obs.roll?.doubleValue ?? 0.0,
    ]
    return ["event": "frame", "blendshapes": shapes, "pose": pose]
}

private final class CaptureRunner: NSObject, AVCaptureVideoDataOutputSampleBufferDelegate {
    let minInterval: Double
    var lastSent: Double = 0.0
    let seqHandler = VNSequenceRequestHandler()
    let landmarksRequest = VNDetectFaceLandmarksRequest()

    init(fps: Double) { self.minInterval = 1.0 / max(5.0, fps) }

    func captureOutput(_ output: AVCaptureOutput, didOutput sampleBuffer: CMSampleBuffer, from connection: AVCaptureConnection) {
        autoreleasepool {
            let now = CFAbsoluteTimeGetCurrent()
            if now - lastSent < minInterval { return }
            lastSent = now
            guard let pb = CMSampleBufferGetImageBuffer(sampleBuffer) else { return }
            if (try? seqHandler.perform([landmarksRequest], on: pb, orientation: .leftMirrored)) != nil,
               let face = landmarksRequest.results?.first {
                emitJSON(faceToPayload(face))
            }
        }
    }
}

private func listVideoDevices() -> [AVCaptureDevice] {
    let discovery = AVCaptureDevice.DiscoverySession(
        deviceTypes: [.builtInWideAngleCamera, .external],
        mediaType: .video,
        position: .unspecified
    )
    return discovery.devices
}

private func authName(_ s: AVAuthorizationStatus) -> String {
    switch s {
    case .authorized: return "authorized"
    case .notDetermined: return "not_determined"
    case .denied: return "denied"
    case .restricted: return "restricted"
    @unknown default: return "unknown"
    }
}

private let cfg = parseArgs(CommandLine.arguments)
if cfg.showVersion {
    emitJSON(["event": "version", "version": helperVersion, "backend": "apple_vision"])
    exit(0)
}
let devices = listVideoDevices()
let status = AVCaptureDevice.authorizationStatus(for: .video)
if cfg.probeOnly {
    emitJSON([
        "event": "probe",
        "version": helperVersion,
        "backend": "apple_vision",
        "available": !devices.isEmpty && status != .denied && status != .restricted,
        "camera_count": devices.count,
        "auth_status": authName(status),
    ])
    exit(0)
}
guard !devices.isEmpty else {
    emitJSON(["event": "error", "code": "no_camera", "message": "No macOS camera device detected."])
    exit(2)
}
let dev = devices[min(cfg.cameraIndex, devices.count - 1)]
let session = AVCaptureSession()
session.sessionPreset = .vga640x480
guard let input = try? AVCaptureDeviceInput(device: dev), session.canAddInput(input) else {
    emitJSON(["event": "error", "code": "camera_open_failed", "message": "Unable to open camera input."])
    exit(3)
}
session.addInput(input)
let output = AVCaptureVideoDataOutput()
output.alwaysDiscardsLateVideoFrames = true
private let runner = CaptureRunner(fps: cfg.fps)
let queue = DispatchQueue(label: "studio.hyperbond.angelo.facecam")
output.setSampleBufferDelegate(runner, queue: queue)
guard session.canAddOutput(output) else {
    emitJSON(["event": "error", "code": "output_failed", "message": "Unable to attach video output."])
    exit(4)
}
session.addOutput(output)
emitJSON(["event": "ready", "version": helperVersion, "backend": "apple_vision", "device": dev.localizedName])
session.startRunning()
RunLoop.main.run()
