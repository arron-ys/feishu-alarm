// Only return labels needed for the guide and attendance checks. Never log chat text.
import Foundation
import Vision

struct Label: Encodable {
    let text: String
    let x, y: CGFloat
    let confidence: Float
}

let request = VNRecognizeTextRequest()
request.recognitionLevel = .accurate
request.recognitionLanguages = ["zh-Hans", "en-US"]
request.usesLanguageCorrection = false
let handler = VNImageRequestHandler(data: FileHandle.standardInput.readDataToEndOfFile(), options: [:])
try handler.perform([request])
let allowed = "^(假勤(机器人)?|消息|工作台|日历|云文档|更多|[上下]班极速打卡成功|一步小窗|稍后提示|下一步|允许|取消|确定|拒绝|同意|我知道了|[0-9]{1,2}:[0-9]{2})$"
let labels = (request.results ?? []).compactMap { item -> Label? in
    guard let candidate = item.topCandidates(1).first else { return nil }
    let text = candidate.string.filter { !$0.isWhitespace }
    guard text.range(of: allowed, options: .regularExpression) != nil else { return nil }
    return Label(text: text, x: item.boundingBox.midX, y: 1 - item.boundingBox.midY,
                 confidence: candidate.confidence)
}
FileHandle.standardOutput.write(try JSONEncoder().encode(labels))
