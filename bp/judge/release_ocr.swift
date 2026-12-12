import Foundation
import Vision
let request = VNRecognizeTextRequest()
request.usesLanguageCorrection = false
try VNImageRequestHandler(url: URL(fileURLWithPath:CommandLine.arguments[1]),options: [:]).perform([request])
for item in request.results ?? [] {
    if let best=item.topCandidates(1).first {
        print(String(format:"%.3f %.3f %@",item.boundingBox.midY,item.boundingBox.midX,best.string))
    }
}
