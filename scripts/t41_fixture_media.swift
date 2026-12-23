import AppKit
import AVFoundation
import CoreVideo
import Foundation

// Generated-only fixtures for the local staging operator. No source file or camera access.
let args = CommandLine.arguments
precondition(args.count == 3 || (args.count == 4 && args[3] == "image-only"))
let root = URL(fileURLWithPath: args[1], isDirectory: true)
let voice = URL(fileURLWithPath: args[2])
let width = 640, height = 360

func frame(_ label: String, color: NSColor) -> CGImage {
    let image = NSImage(size: NSSize(width: width, height: height))
    image.lockFocus()
    color.setFill()
    NSBezierPath(rect: NSRect(x: 0, y: 0, width: width, height: height)).fill()
    let attributes: [NSAttributedString.Key: Any] = [.font: NSFont.systemFont(ofSize: 32, weight: .bold), .foregroundColor: NSColor.white]
    (label as NSString).draw(at: NSPoint(x: 30, y: 165), withAttributes: attributes)
    image.unlockFocus()
    var rect = NSRect(x: 0, y: 0, width: width, height: height)
    return image.cgImage(forProposedRect: &rect, context: nil, hints: nil)!
}

let still = NSBitmapImageRep(cgImage: frame("IMAGE MARKER: ORCHID 73", color: .systemBlue))
try still.representation(using: .png, properties: [:])!.write(to: root.appendingPathComponent("image.png"), options: .withoutOverwriting)

if args.count == 4 { exit(0) }

let silent = root.appendingPathComponent("silent.mp4")
let writer = try AVAssetWriter(outputURL: silent, fileType: .mp4)
let input = AVAssetWriterInput(mediaType: .video, outputSettings: [AVVideoCodecKey: AVVideoCodecType.h264,
    AVVideoWidthKey: width, AVVideoHeightKey: height, AVVideoCompressionPropertiesKey: [AVVideoAverageBitRateKey: 250_000]])
let adaptor = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: input, sourcePixelBufferAttributes: [
    kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32ARGB,
    kCVPixelBufferWidthKey as String: width, kCVPixelBufferHeightKey as String: height])
precondition(writer.canAdd(input)); writer.add(input)
precondition(writer.startWriting()); writer.startSession(atSourceTime: .zero)
let frames = [frame("VIDEO SCENE 1: MAPLE 17", color: .darkGray),
              frame("VIDEO SCENE 2: COBALT 29", color: .systemBlue),
              frame("VIDEO SCENE 3: AMBER 61", color: .systemOrange)]
for index in 0..<180 {
    let deadline = Date().addingTimeInterval(5)
    while !input.isReadyForMoreMediaData {
        precondition(Date() < deadline && writer.status == .writing)
        Thread.sleep(forTimeInterval: 0.01)
    }
    var buffer: CVPixelBuffer?
    precondition(CVPixelBufferPoolCreatePixelBuffer(kCFAllocatorDefault, adaptor.pixelBufferPool!, &buffer) == kCVReturnSuccess)
    let pixel = buffer!
    CVPixelBufferLockBaseAddress(pixel, [])
    let ctx = CGContext(data: CVPixelBufferGetBaseAddress(pixel), width: width, height: height, bitsPerComponent: 8,
                        bytesPerRow: CVPixelBufferGetBytesPerRow(pixel), space: CGColorSpaceCreateDeviceRGB(),
                        bitmapInfo: CGImageAlphaInfo.noneSkipFirst.rawValue)!
    ctx.draw(frames[index / 60], in: CGRect(x: 0, y: 0, width: width, height: height))
    CVPixelBufferUnlockBaseAddress(pixel, [])
    precondition(adaptor.append(pixel, withPresentationTime: CMTime(value: Int64(index), timescale: 12)))
}
input.markAsFinished()
writer.endSession(atSourceTime: CMTime(value: 180, timescale: 12))
let done = DispatchSemaphore(value: 0)
writer.finishWriting { done.signal() }
precondition(done.wait(timeout: .now() + 20) == .success && writer.status == .completed)

let mix = AVMutableComposition()
let videoAsset = AVURLAsset(url: silent), audioAsset = AVURLAsset(url: voice)
let videoTrack = mix.addMutableTrack(withMediaType: .video, preferredTrackID: kCMPersistentTrackID_Invalid)!
try videoTrack.insertTimeRange(CMTimeRange(start: .zero, duration: CMTime(seconds: 15, preferredTimescale: 600)), of: videoAsset.tracks(withMediaType: .video)[0], at: .zero)
let audioTrack = mix.addMutableTrack(withMediaType: .audio, preferredTrackID: kCMPersistentTrackID_Invalid)!
let audioDuration = CMTimeMinimum(audioAsset.duration, CMTime(seconds: 15, preferredTimescale: 600))
precondition(audioDuration.seconds > 0)
try audioTrack.insertTimeRange(CMTimeRange(start: .zero, duration: audioDuration), of: audioAsset.tracks(withMediaType: .audio)[0], at: .zero)
let exporter = AVAssetExportSession(asset: mix, presetName: AVAssetExportPresetHighestQuality)!
exporter.outputURL = root.appendingPathComponent("video.mp4")
exporter.outputFileType = .mp4
let exported = DispatchSemaphore(value: 0)
exporter.exportAsynchronously { exported.signal() }
precondition(exported.wait(timeout: .now() + 60) == .success && exporter.status == .completed)
try FileManager.default.removeItem(at: silent)
