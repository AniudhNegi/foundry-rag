import AppKit
import PDFKit

func scan(_ text: String) -> PDFPage {
    let size = NSSize(width: 800, height: 320)
    let image = NSImage(size: size, flipped: false) { rect in
        NSColor.white.setFill()
        rect.fill()
        (text as NSString).draw(at: NSPoint(x: 60, y: 145), withAttributes: [
            .font: NSFont.systemFont(ofSize: 36, weight: .semibold),
            .foregroundColor: NSColor.black,
        ])
        return true
    }
    return PDFPage(image: image)!
}

precondition(CommandLine.arguments.count == 2)
let pdf = PDFDocument()
pdf.insert(scan("FIRST PAGE CONTROL"), at: 0)
pdf.insert(scan("INSPECTION RESULT GREEN"), at: 1)
let url = URL(fileURLWithPath: CommandLine.arguments[1])
precondition(pdf.write(to: url))
let reopened = PDFDocument(url: url)!
precondition(reopened.pageCount == 2 && (reopened.page(at: 1)?.string ?? "").isEmpty)
