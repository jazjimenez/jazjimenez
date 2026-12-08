// Cut the person out of a portrait for the header, keeping the photo as it is.
//
//   swift tools/portrait_cutout.swift <photo> <out-dir> [size]
//
// Writes <out-dir>/portrait.jpg (the photo) and <out-dir>/portrait-mask.png
// (white = person, black = background), both size x size, cropped to a square
// from the top of the photo (keeps head and shoulders). build.py lays the photo
// over the name lines through the mask. macOS only (uses Vision); run it once
// per new photo and commit the two files.
import AppKit
import CoreImage
import Foundation
import Vision

let args = CommandLine.arguments
guard args.count >= 3 else {
    FileHandle.standardError.write("usage: portrait_cutout.swift <photo> <out-dir> [size]\n".data(using: .utf8)!)
    exit(2)
}
let size = args.count > 3 ? Int(args[3])! : 660
let outDir = URL(fileURLWithPath: args[2])

guard let ns = NSImage(contentsOfFile: args[1]),
      let full = ns.cgImage(forProposedRect: nil, context: nil, hints: nil) else {
    FileHandle.standardError.write("cannot read image\n".data(using: .utf8)!)
    exit(1)
}
let side = min(full.width, full.height)
guard let cg = full.cropping(to: CGRect(x: (full.width - side) / 2, y: 0, width: side, height: side)) else {
    exit(1)
}

let request = VNGeneratePersonSegmentationRequest()
request.qualityLevel = .accurate
request.outputPixelFormat = kCVPixelFormatType_OneComponent8
try VNImageRequestHandler(cgImage: cg, options: [:]).perform([request])
guard let maskBuffer = request.results?.first?.pixelBuffer else {
    FileHandle.standardError.write("no person found\n".data(using: .utf8)!)
    exit(1)
}

let ctx = CIContext()
let photo = CIImage(cgImage: cg)
let scale = CGFloat(size) / photo.extent.width
let photoOut = photo.transformed(by: CGAffineTransform(scaleX: scale, y: scale))
var mask = CIImage(cvPixelBuffer: maskBuffer)
mask = mask.transformed(by: CGAffineTransform(scaleX: CGFloat(size) / mask.extent.width,
                                              y: CGFloat(size) / mask.extent.height))

let srgb = CGColorSpace(name: CGColorSpace.sRGB)!
try ctx.writeJPEGRepresentation(of: photoOut, to: outDir.appendingPathComponent("portrait.jpg"),
                                colorSpace: srgb,
                                options: [CIImageRepresentationOption(rawValue: kCGImageDestinationLossyCompressionQuality as String): 0.82])
try ctx.writePNGRepresentation(of: mask, to: outDir.appendingPathComponent("portrait-mask.png"),
                               format: .L8, colorSpace: CGColorSpaceCreateDeviceGray())
print("wrote portrait.jpg and portrait-mask.png (\(size)x\(size)) to \(outDir.path)")
