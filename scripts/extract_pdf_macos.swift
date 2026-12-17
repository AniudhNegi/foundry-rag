import AppKit
import PDFKit
import Vision

struct ExtractedPage: Encodable {
    let page: Int
    let method: String
    let text: String
}

enum ExtractionError: Error {
    case invalidArguments, unreadablePDF, invalidRange, invalidPage, renderFailed
}

func extract(_ page: PDFPage, number: Int) throws -> ExtractedPage {
    let text = (page.string ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    if !text.isEmpty {
        return ExtractedPage(page: number, method: "text", text: text)
    }

    // Bound the raster size even when the source declares a very large page box.
    let box = page.bounds(for: .cropBox)
    let longest = max(box.width, box.height)
    guard longest.isFinite, longest > 0,
          box.width.isFinite, box.width > 0, box.height.isFinite, box.height > 0 else {
        throw ExtractionError.invalidPage
    }
    let size = NSSize(width: max(1, (box.width / longest * 2048).rounded()),
                      height: max(1, (box.height / longest * 2048).rounded()))
    guard let image = page.thumbnail(of: size, for: .cropBox)
        .cgImage(forProposedRect: nil, context: nil, hints: nil) else {
        throw ExtractionError.renderFailed
    }

    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.usesLanguageCorrection = false
    try VNImageRequestHandler(cgImage: image, options: [:]).perform([request])
    let lines = (request.results ?? []).compactMap { $0.topCandidates(1).first?.string }
    return ExtractedPage(page: number, method: "ocr", text: lines.joined(separator: "\n"))
}

func run() throws {
    let args = CommandLine.arguments
    guard args.count == 4, let first = Int(args[2]), let count = Int(args[3]),
          first > 0, (1...64).contains(count) else {
        throw ExtractionError.invalidArguments
    }
    let url = URL(fileURLWithPath: args[1])
    guard let pdf = PDFDocument(url: url), !pdf.isEncrypted else {
        throw ExtractionError.unreadablePDF
    }
    // Check the original range before adding offsets.
    guard first <= pdf.pageCount, count <= pdf.pageCount - first + 1 else {
        throw ExtractionError.invalidRange
    }

    let encoder = JSONEncoder()
    for offset in 0..<count {
        try autoreleasepool {
            let number = first + offset
            guard let page = pdf.page(at: number - 1) else {
                throw ExtractionError.invalidPage
            }
            let record = try extract(page, number: number)
            FileHandle.standardOutput.write(try encoder.encode(record))
            FileHandle.standardOutput.write(Data([10]))
        }
    }
}

do {
    try run()
} catch {
    // Do not print input paths, PDF text, or framework errors containing them.
    let reason: String
    switch error {
    case ExtractionError.invalidArguments:
        reason = "Usage: extract_pdf_macos.swift PDF FIRST_PAGE PAGE_COUNT (1–64)"
    case ExtractionError.unreadablePDF:
        reason = "Cannot read an unencrypted PDF"
    case ExtractionError.invalidRange:
        reason = "Page range falls outside the document"
    default:
        reason = "PDF page extraction failed"
    }
    FileHandle.standardError.write(Data((reason + "\n").utf8))
    exit(1)
}
