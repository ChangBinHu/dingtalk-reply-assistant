import Foundation
import CoreGraphics

struct ReplyTask: Decodable {
    let id: String
    let version: Int
    let kind: String
    let target: String
    let profile: String
    let sender: String
    let text: String
    let status: String
    let source: String
    let draft: String?
}

// AX does not expose the public conversation ID. Require a message match as well
// as a name match, and explicit human confirmation. Never match by name alone.
func candidates(_ tasks: [ReplyTask], title: String, visible: [String]) -> [ReplyTask] {
    let matching = tasks.filter {
        $0.source == "live" && $0.kind == "private" && $0.sender == title &&
        !$0.text.isEmpty && visible.contains($0.text)
    }
    guard Set(matching.map { $0.profile + ":" + $0.target }).count == 1 else { return [] }
    return matching.filter { $0.status == "review" }
}

func mayAdopt(sameConversation: Bool, sameEditor: Bool, empty: Bool,
              confirmed: Bool, frontmost: Bool, versionMatches: Bool) -> Bool {
    sameConversation && sameEditor && empty && confirmed && frontmost && versionMatches
}

// A suggestion must be entirely outside DingTalk, including its message list.
// Try the right, left, top and bottom; fail closed for full-screen windows.
func suggestionFrame(editor: CGRect, window: CGRect, screen: CGRect, size: CGSize) -> CGRect? {
    guard size.width <= screen.width, size.height <= screen.height else { return nil }
    let gap: CGFloat = 16
    let y = min(max(editor.minY, screen.minY), screen.maxY-size.height)
    let x = min(max(editor.minX, screen.minX), screen.maxX-size.width)
    let origins = [CGPoint(x:window.maxX+gap,y:y),
                   CGPoint(x:window.minX-gap-size.width,y:y),
                   CGPoint(x:x,y:window.maxY+gap),
                   CGPoint(x:x,y:window.minY-gap-size.height)]
    return origins.map { CGRect(origin:$0,size:size) }.first {
        screen.contains($0) && !$0.intersects(window)
    }
}

func allowedForeground(_ current: String?, ownBundle: String?, hasPanel: Bool) -> Bool {
    guard let current=current else {return false}
    return current == "com.alibaba.DingTalkMac" || (hasPanel && ownBundle != nil && current == ownBundle)
}
