// Turn a photo into a grid of tones for the halftone portrait in the header.
//
//   swift tools/avatar_tones.swift <image> <out.json> [size]
//
// Uses macOS Vision to cut the person out, so the background becomes blank paper.
// Writes {"size": N, "tones": [...]}: N*N values, 0 = paper, 1 = full ink, row by row.
// macOS only; build.py reads the JSON, so the GitHub Action never needs this.
import AppKit
import CoreImage
import Foundation
import Vision

let args = CommandLine.arguments
guard args.count >= 3 else {
    FileHandle.standardError.write("usage: avatar_tones.swift <image> <out.json> [size]\n".data(using: .utf8)!)
    exit(2)
}
let size = args.count > 3 ? Int(args[3])! : 120

guard let ns = NSImage(contentsOfFile: args[1]),
      let full = ns.cgImage(forProposedRect: nil, context: nil, hints: nil) else {
    FileHandle.standardError.write("cannot read image\n".data(using: .utf8)!)
    exit(1)
}
// The tone grid is square. A tall portrait is cropped to a square from the top
// (keeps head and shoulders); a wide one is cropped to its centre.
let side = min(full.width, full.height)
let cropX = (full.width - side) / 2
guard let cg = full.cropping(to: CGRect(x: cropX, y: 0, width: side, height: side)) else {
    FileHandle.standardError.write("cannot crop image\n".data(using: .utf8)!)
    exit(1)
}

// 1. Person mask
let request = VNGeneratePersonSegmentationRequest()
request.qualityLevel = .accurate
request.outputPixelFormat = kCVPixelFormatType_OneComponent8
try VNImageRequestHandler(cgImage: cg, options: [:]).perform([request])
guard let maskBuffer = request.results?.first?.pixelBuffer else {
    FileHandle.standardError.write("no person found\n".data(using: .utf8)!)
    exit(1)
}

// 2. Grey photo and mask, both resized to size x size
let ctx = CIContext()
let photo = CIImage(cgImage: cg)
var mask = CIImage(cvPixelBuffer: maskBuffer)
mask = mask.transformed(by: CGAffineTransform(scaleX: photo.extent.width / mask.extent.width,
                                              y: photo.extent.height / mask.extent.height))

func pixels(_ img: CIImage) -> [UInt8] {
    let scaled = img.transformed(by: CGAffineTransform(scaleX: CGFloat(size) / img.extent.width,
                                                       y: CGFloat(size) / img.extent.height))
    var out = [UInt8](repeating: 0, count: size * size)
    ctx.render(scaled, toBitmap: &out, rowBytes: size,
               bounds: CGRect(x: 0, y: 0, width: size, height: size),
               format: .L8, colorSpace: CGColorSpaceCreateDeviceGray())
    return out
}
let grey = pixels(photo)
let alpha = pixels(mask)

// 3. Tone = darkness inside the person, nothing outside
var tones: [Double] = []
for i in 0..<(size * size) {
    let dark = 1.0 - Double(grey[i]) / 255.0
    let a = Double(alpha[i]) / 255.0
    tones.append((dark * a * 1000).rounded() / 1000)
}
let json = try JSONSerialization.data(withJSONObject: ["size": size, "tones": tones])
try json.write(to: URL(fileURLWithPath: args[2]))
print("wrote \(args[2]) (\(size)x\(size))")
