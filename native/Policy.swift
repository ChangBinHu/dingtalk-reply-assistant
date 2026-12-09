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

struct InlineSuggestionLayout {
    let text: CGRect
    let action: CGRect
}

// Keep the native placeholder line clear. Both layers stay inside the editor;
// text is click-through, and only the small action strip receives mouse events.
func inlineSuggestionLayout(editor: CGRect, screen: CGRect) -> InlineSuggestionLayout? {
    guard editor.width >= 280, editor.height >= 50, screen.contains(editor) else {return nil}
    let actionWidth=min(230,editor.width-32)
    let action=CGRect(x:editor.maxX-actionWidth-8,y:editor.maxY-23,width:actionWidth,height:22)
    let height=min(60,editor.height-32)
    let text=CGRect(x:editor.minX+8,y:editor.maxY-26-height,width:editor.width-16,height:height)
    guard editor.contains(text), editor.contains(action), !text.intersects(action) else {return nil}
    return InlineSuggestionLayout(text:text,action:action)
}

func allowedForeground(_ current: String?, ownBundle: String?, hasPanel: Bool) -> Bool {
    guard let current=current else {return false}
    return current == "com.alibaba.DingTalkMac" || (hasPanel && ownBundle != nil && current == ownBundle)
}
