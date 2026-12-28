// Renders the anchored dot-gain ramp sheet v2 from tools/ramp-sheet-v2.json:
// A4 portrait, 1 page, 7 rows x 9 cols. Each row is a ramp strip:
//   col 0 = 0% white anchor, cols 1..7 = intermediate coverage patches,
//   col 8 = 100% black anchor.
// Per-row anchors let tools/fit_lut.py normalize each row locally, removing the
// old top-left/bottom-right global-anchor bias. Patch gray = 1 - pct/100.
// Usage: swift tools/make-ramp-sheet2.swift <out.pdf>
// The JSON is read from the directory next to this script.

import Foundation
import CoreGraphics
import CoreText

let scriptDir = (CommandLine.arguments[0] as NSString).deletingLastPathComponent
let jsonPath = (scriptDir as NSString).appendingPathComponent("ramp-sheet-v2.json")
guard let jsonData = try? Data(contentsOf: URL(fileURLWithPath: jsonPath)),
      let json = (try? JSONSerialization.jsonObject(with: jsonData)) as? [String: Any] else {
  FileHandle.standardError.write("cannot read ramp-sheet-v2.json at \(jsonPath)\n".data(using: .utf8)!)
  exit(1)
}

func num(_ key: String) -> CGFloat { (json[key] as? NSNumber)?.doubleValue ?? 0 }
func ival(_ key: String) -> Int { (json[key] as? NSNumber)?.intValue ?? 0 }

let pageW = num("page_w_pt")
let pageH = num("page_h_pt")
let marginX = num("margin_x_pt")
let marginTop = num("margin_top_pt")
let cols = ival("cols")
let rows = ival("rows")
let cellW = num("cell_w_pt")
let cellH = num("cell_h_pt")
let patchInsetX = num("patch_inset_x_pt")
let patchW = num("patch_w_pt")
let patchOffsetY = num("patch_offset_y_pt")
let patchH = num("patch_h_pt")

guard let rowCoverage = json["row_coverage_pct"] as? [[NSNumber]] else {
  FileHandle.standardError.write("missing or invalid row_coverage_pct\n".data(using: .utf8)!)
  exit(1)
}

func gray(_ v: CGFloat) -> CGColor { CGColor(red: v, green: v, blue: v, alpha: 1) }

func drawText(_ text: String, size: CGFloat, color: CGColor, x: CGFloat,
              baselineFromTop: CGFloat, ctx: CGContext) {
  let font = CTFontCreateWithName("Helvetica" as CFString, size, nil)
  let attrs: [NSAttributedString.Key: Any] = [
    NSAttributedString.Key(kCTFontAttributeName as String): font,
    NSAttributedString.Key(kCTForegroundColorAttributeName as String): color,
  ]
  let line = CTLineCreateWithAttributedString(NSAttributedString(string: text, attributes: attrs))
  ctx.textPosition = CGPoint(x: x, y: pageH - baselineFromTop)
  CTLineDraw(line, ctx)
}

let outputPath = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "ramp-sheet-v2.pdf"
var mediaBox = CGRect(x: 0, y: 0, width: pageW, height: pageH)
guard let ctx = CGContext(URL(fileURLWithPath: outputPath) as CFURL, mediaBox: &mediaBox, nil) else {
  FileHandle.standardError.write("cannot create PDF at \(outputPath)\n".data(using: .utf8)!)
  exit(1)
}
ctx.beginPDFPage(nil)
ctx.setFillColor(gray(1))
ctx.fill(CGRect(x: 0, y: 0, width: pageW, height: pageH))

for r in 0..<min(rows, rowCoverage.count) {
  let row = rowCoverage[r]
  let cellTop = marginTop + CGFloat(r) * cellH
  for c in 0..<min(cols, row.count) {
    let pct = row[c].doubleValue
    let cellX = marginX + CGFloat(c) * cellW
    let patchX = cellX + patchInsetX
    drawText("\(Int(pct.rounded()))%", size: 6, color: gray(0), x: patchX,
             baselineFromTop: cellTop + 10, ctx: ctx)
    let level = 1 - CGFloat(pct) / 100
    ctx.setFillColor(gray(level))
    let patchTop = cellTop + patchOffsetY
    ctx.fill(CGRect(x: patchX, y: pageH - (patchTop + patchH), width: patchW, height: patchH))
    ctx.setFillColor(gray(0))
  }
}
ctx.endPDFPage()
ctx.closePDF()
print("wrote \(outputPath)")
