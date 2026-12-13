import Foundation
import CoreGraphics

func renderGlyph(w: Int, h: Int, draw: (CGContext) -> Void) -> String {
    var pixels = [UInt8](repeating: 0, count: w * h)
    let cs = CGColorSpaceCreateDeviceGray()
    let ctx = CGContext(data: &pixels, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w, space: cs, bitmapInfo: 0)!
    ctx.setAllowsAntialiasing(true)
    ctx.setShouldAntialias(true)
    ctx.setFillColor(gray: 0.0, alpha: 1.0)
    ctx.fill(CGRect(x: 0, y: 0, width: w, height: h))
    ctx.setStrokeColor(gray: 1.0, alpha: 1.0)
    ctx.setFillColor(gray: 1.0, alpha: 1.0)
    draw(ctx)

    var nibs = ""
    let ramp = Array(" .:-=+*#%@")
    for y in 0..<h {
        var line = ""
        for x in 0..<w {
            let v = Int(pixels[y * w + x])
            let n = min(15, (v + 8) / 17)
            nibs += String(format: "%x", n)
            line.append(ramp[n * 9 / 15])
        }
        print(String(format: "%2d: %@", y, line))
    }
    return nibs
}

// 1. Hand-crafted, exact integer pixel-snapped 17x17 Status Bar Icon (U+E701)
// Matches stock 0x08088fe4 glyphs (lh=25, bl=5, h=17, oy=-1):
// - Solid 2px (#f) straight horizontal & vertical borders (zero outer/inner gray blur!)
// - Clean 1px rounded corners
// - Solid 2x2 top hotshoe rail tabs (x=4..5, x=11..12, y=2..3)
// - Perfectly centered 5x5 round single-contact pin at (8, 9) (3px top/bot gap, 4px L/R gap)
let statusRows: [String] = [
    "008fffffffffff800", // y=0
    "09fffffffffffff90", // y=1
    "8fc0ff00000ff0cf8", // y=2
    "ff00ff00000ff00ff", // y=3
    "ff0000000000000ff", // y=4
    "ff0000000000000ff", // y=5
    "ff0000000000000ff", // y=6
    "ff00004fff40000ff", // y=7
    "ff0000fffff0000ff", // y=8
    "ff0000fffff0000ff", // y=9
    "ff0000fffff0000ff", // y=10
    "ff00004fff40000ff", // y=11
    "ff0000000000000ff", // y=12
    "ff0000000000000ff", // y=13
    "8fc00000000000cf8", // y=14
    "09fffffffffffff90", // y=15
    "008fffffffffff800", // y=16
]
precondition(statusRows.count == 17 && statusRows.allSatisfy { $0.count == 17 })
let nibsStatus = statusRows.joined()

print("=== U+E701 Status Bar Icon (17x17 pixel-snapped, lh=25, bl=5) ===")
for (y, row) in statusRows.enumerated() {
    print(String(format: "%2d: %@", y, row))
}

print("\n=== U+E702 Quick Menu Icon (42x42 integer-aligned, lh=49, bl=6) ===")
// Exact integer-aligned 4px stroke on outer frame (x=1..5 and x=37..41, y=1..5 and y=37..41)
// Exact integer-aligned 4px wide top hotshoe rail tabs (x=10..14 and x=28..32)
// Bold centered 14px diameter single-contact pin at (21, 19)
let nibsQM = renderGlyph(w: 42, h: 42) { ctx in
    let outer = CGPath(roundedRect: CGRect(x: 3.0, y: 3.0, width: 36.0, height: 36.0), cornerWidth: 6.0, cornerHeight: 6.0, transform: nil)
    ctx.setLineWidth(4.0)
    ctx.addPath(outer)
    ctx.strokePath()
    let tabL = CGPath(roundedRect: CGRect(x: 10.0, y: 30.0, width: 4.0, height: 8.0), cornerWidth: 1.0, cornerHeight: 1.0, transform: nil)
    let tabR = CGPath(roundedRect: CGRect(x: 28.0, y: 30.0, width: 4.0, height: 8.0), cornerWidth: 1.0, cornerHeight: 1.0, transform: nil)
    ctx.addPath(tabL)
    ctx.addPath(tabR)
    ctx.fillPath()
    ctx.fillEllipse(in: CGRect(x: 14.0, y: 12.0, width: 14.0, height: 14.0))
}

let outDict: [String: Any] = [
    "0808463c": [
        "lh": 49,
        "bl": 6,
        "glyphs": [[
            "cp": 0xE702,
            "ch": "SC_QM_ICON",
            "w": 42,
            "h": 42,
            "ox": 4,
            "oy": -2,
            "adv": 800,
            "nibbles": nibsQM
        ]]
    ],
    "08088fe4": [
        "lh": 25,
        "bl": 5,
        "glyphs": [[
            "cp": 0xE701,
            "ch": "SC_STATUS_ICON",
            "w": 17,
            "h": 17,
            "ox": 1,
            "oy": -1,
            "adv": 304,
            "nibbles": nibsStatus
        ]]
    ]
]

let scriptDir = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
let jsonURL = scriptDir.appendingPathComponent("glyphs_qm.json")
let outData = try JSONSerialization.data(withJSONObject: outDict, options: [.prettyPrinted])
try outData.write(to: jsonURL)
print("\nWrote pixel-snapped icon fonts to \(jsonURL.path)!")
