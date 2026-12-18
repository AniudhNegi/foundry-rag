import AVFoundation
import Foundation
import Vision

struct FrameText: Encodable {
    let requested_ms: Int
    let frame_ms: Int
    let lines: [String]
}

enum ExtractError: Error { case invalidInput, outsideMedia }

func run() async throws {
    let args = CommandLine.arguments
    guard (3...14).contains(args.count) else { throw ExtractError.invalidInput }
    let durationOnly = args.count == 3 && args[2] == "--duration"
    let values = args.dropFirst(2).compactMap(Int.init)
    guard durationOnly || (values.count == args.count - 2 && values.allSatisfy({ (0..<1_200_000).contains($0) }))
        else { throw ExtractError.invalidInput }
    let url = URL(fileURLWithPath: args[1])
    let info = try url.resourceValues(forKeys: [.fileSizeKey, .isRegularFileKey])
    guard info.isRegularFile == true, let bytes = info.fileSize, (1...67_108_864).contains(bytes)
        else { throw ExtractError.invalidInput }

    let asset = AVURLAsset(url: url)
    let duration = CMTimeGetSeconds(try await asset.load(.duration))
    guard duration.isFinite, duration > 0, duration <= 1200 else { throw ExtractError.outsideMedia }
    if durationOnly {
        print(Int((duration * 1000).rounded(.down)))
        return
    }
    let generator = AVAssetImageGenerator(asset: asset)
    generator.appliesPreferredTrackTransform = true
    generator.maximumSize = CGSize(width: 1600, height: 1600)
    generator.requestedTimeToleranceBefore = .zero
    generator.requestedTimeToleranceAfter = .zero
    var frames: [FrameText] = []
    for ms in values {
        guard Double(ms) / 1000 < duration else { throw ExtractError.outsideMedia }
        let (frame, actual) = try await generator.image(at: CMTime(value: Int64(ms), timescale: 1000))
        let stamp = CMTimeGetSeconds(actual)
        guard stamp.isFinite, 0 <= stamp, stamp < duration else { throw ExtractError.outsideMedia }
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: frame, orientation: .up).perform([request])
        let lines = (request.results ?? []).prefix(64).compactMap {
            $0.topCandidates(1).first.map { String($0.string.prefix(500)) }
        }
        frames.append(FrameText(requested_ms: ms, frame_ms: Int((stamp * 1000).rounded(.down)), lines: lines))
    }
    FileHandle.standardOutput.write(try JSONEncoder().encode(frames))
}

do {
    try await run()
} catch {
    FileHandle.standardError.write(Data("Local video frame extraction failed\n".utf8))
    exit(1)
}
