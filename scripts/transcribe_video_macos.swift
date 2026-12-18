import AVFoundation
import Foundation
import Speech

struct Phrase: Encodable {
    let start_ms: Int
    let end_ms: Int
    let text: String
}
enum Problem: Error { case input, localModel }

func decode() async throws -> [Phrase] {
    let args = CommandLine.arguments
    guard args.count == 4, let start = Int(args[2]), let end = Int(args[3]),
          0 <= start, start < end, end <= 1_200_000, end - start <= 12_000
          else { throw Problem.input }
    let url = URL(fileURLWithPath: args[1])
    let info = try url.resourceValues(forKeys: [.fileSizeKey, .isRegularFileKey])
    guard info.isRegularFile == true, let bytes = info.fileSize, (1...67_108_864).contains(bytes)
          else { throw Problem.input }
    let locale = Locale(identifier: "en_US")
    guard SpeechTranscriber.isAvailable,
          await SpeechTranscriber.installedLocales.contains(where: { $0.identifier == locale.identifier })
          else { throw Problem.localModel }
    let asset = AVURLAsset(url: url)
    let full = CMTimeGetSeconds(try await asset.load(.duration))
    guard full.isFinite, full <= 1200, Double(end) / 1000 <= full + 0.001,
          let exporter = AVAssetExportSession(asset: asset, presetName: AVAssetExportPresetAppleM4A)
          else { throw Problem.input }
    let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: false,
                                            attributes: [.posixPermissions: 0o700])
    defer { try? FileManager.default.removeItem(at: directory) }
    let clip = directory.appendingPathComponent("voice.m4a")
    exporter.timeRange = CMTimeRange(start: CMTime(value: Int64(start), timescale: 1000),
                                      duration: CMTime(value: Int64(end - start), timescale: 1000))
    try await exporter.export(to: clip, as: .m4a)
    let transcriber = SpeechTranscriber(locale: locale, preset: .timeIndexedTranscriptionWithAlternatives)
    let analyzer = SpeechAnalyzer(modules: [transcriber])
    let reader = try AVAudioFile(forReading: clip)
    async let phrases: [Phrase] = collect(transcriber, span: end - start)
    if let last = try await analyzer.analyzeSequence(from: reader) {
        try await analyzer.finalizeAndFinish(through: last)
    } else {
        await analyzer.cancelAndFinishNow()
    }
    return try await phrases
}

func collect(_ transcriber: SpeechTranscriber, span: Int) async throws -> [Phrase] {
    var rows: [Phrase] = []
    for try await result in transcriber.results where result.isFinal {
        let start = CMTimeGetSeconds(result.range.start)
        let end = CMTimeGetSeconds(result.range.end)
        let text = String(result.text.characters).trimmingCharacters(in: .whitespacesAndNewlines)
        guard start.isFinite, end.isFinite, start >= 0, end > start,
              end <= Double(span + 50) / 1000, rows.count < 32, text.count <= 1000
              else { throw Problem.input }
        let begin = Int((start * 1000).rounded(.down))
        let finish = min(span, Int((end * 1000).rounded(.up)))
        if begin < finish && !text.isEmpty {
            rows.append(Phrase(start_ms: begin, end_ms: finish, text: text))
        }
    }
    return rows
}
do {
    FileHandle.standardOutput.write(try JSONEncoder().encode(await decode()))
} catch {
    FileHandle.standardError.write(Data("Local only transcription failed: \(type(of: error)) \((error as NSError).code)\n".utf8))
    exit(1)
}
