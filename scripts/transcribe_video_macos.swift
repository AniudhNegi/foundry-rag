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
    let compressed = try AVAudioFile(forReading: clip)
    guard let format = await SpeechAnalyzer.bestAvailableAudioFormat(compatibleWith: [transcriber],
                                                                      considering: compressed.processingFormat),
          let converter = AVAudioConverter(from: compressed.processingFormat, to: format),
          (1...1_200_000).contains(compressed.length),
          let input = AVAudioPCMBuffer(pcmFormat: compressed.processingFormat,
                                       frameCapacity: AVAudioFrameCount(compressed.length)) else { throw Problem.input }
    try compressed.read(into: input)
    let rate = format.sampleRate / input.format.sampleRate
    let capacity = Int(ceil(Double(input.frameLength) * rate)) + 4096
    guard (1...1_200_000).contains(capacity),
          let output = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: AVAudioFrameCount(capacity))
          else { throw Problem.input }
    var supplied = false
    var conversionError: NSError?
    let status = converter.convert(to: output, error: &conversionError) { _, inputStatus in
        if supplied {
            inputStatus.pointee = .endOfStream
            return nil
        }
        supplied = true
        inputStatus.pointee = .haveData
        return input
    }
    guard status != .error, conversionError == nil, output.frameLength > 0 else { throw Problem.input }
    let pcm = directory.appendingPathComponent("speech.caf")
    do {
        let file = try AVAudioFile(forWriting: pcm, settings: format.settings,
                                   commonFormat: format.commonFormat, interleaved: format.isInterleaved)
        try file.write(from: output)
    }
    let reader = try AVAudioFile(forReading: pcm)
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
