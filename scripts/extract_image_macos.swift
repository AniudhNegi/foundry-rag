import CoreGraphics
import Foundation
import ImageIO
import Vision

struct Line: Encodable {
    let text: String
    let box: [Double]
}
struct Result: Encodable {
    let width: Int
    let height: Int
    let lines: [Line]
}
enum ImageError: Error { case input }

func run() throws {
    guard CommandLine.arguments.count == 2 else { throw ImageError.input }
    let url = URL(fileURLWithPath: CommandLine.arguments[1])
    let values = try url.resourceValues(forKeys: [.fileSizeKey, .isRegularFileKey])
    guard values.isRegularFile == true, let bytes = values.fileSize,
          bytes > 32, bytes <= 12 * 1024 * 1024,
          let source = CGImageSourceCreateWithURL(url as CFURL, nil),
          CGImageSourceGetType(source) as String? == "public.png",
          CGImageSourceGetCount(source) == 1,
          let properties = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any],
          let width = properties[kCGImagePropertyPixelWidth] as? Int,
          let height = properties[kCGImagePropertyPixelHeight] as? Int,
          (1...4096).contains(width), (1...4096).contains(height), width * height <= 12_000_000,
          let image = CGImageSourceCreateImageAtIndex(source, 0, nil),
          image.width == width, image.height == height else { throw ImageError.input }
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.usesLanguageCorrection = false
    try VNImageRequestHandler(cgImage: image, orientation: .up, options: [:]).perform([request])
    func unit(_ number: CGFloat) -> Double { min(1, max(0, Double(number))) }
    let lines = (request.results ?? []).prefix(256).compactMap { observation -> Line? in
        guard let text = observation.topCandidates(1).first?.string, !text.isEmpty else { return nil }
        let box = observation.boundingBox
        let rect = [unit(box.minX), unit(1 - box.maxY), unit(box.maxX), unit(1 - box.minY)]
        guard rect[0] < rect[2], rect[1] < rect[3] else { return nil }
        return Line(text: String(text.prefix(1200)), box: rect)
    }
    FileHandle.standardOutput.write(try JSONEncoder().encode(Result(width: width, height: height, lines: lines)))
}

do {
    try run()
} catch {
    FileHandle.standardError.write(Data("Local image OCR failed\n".utf8))
    exit(1)
}
