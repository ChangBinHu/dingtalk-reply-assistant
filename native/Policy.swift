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
    let event_key: String?
    let snapshot: ReplySnapshot?
}

struct ReplySnapshot: Decodable {
    struct Images: Decodable {let count:Int?}
    struct Message: Decodable {let message_id:String?;let text:String?}
    struct Context: Decodable {let current:Message?;let nearby:[Message]?}
    let images:Images?
    let conversation_context:Context?
}

// Image-only AX content has no stable media ID. Require an explicit, server-resolved
// navigation binding AND a visible full-text anchor from the verified conversation.
// Display and adoption still independently reconcile current reply state.
func imageNavigationCandidates(_ tasks:[ReplyTask], navigation:ReplyNavigation?, title:String,
                               isGroup:Bool, visible:[String]) -> [ReplyTask] {
    guard let link=navigation,link.title == title,
          link.kind == (isGroup ? "group" : "private") else {return []}
    let matches=tasks.filter { task in
        guard task.id == link.id,task.version == link.version,task.target == link.target,
              task.profile == link.profile,task.kind == link.kind,task.source == "live",
              task.status == "review",isGroup || task.sender == title,
              task.text.contains("[图片消息](mediaId="),
              (task.snapshot?.images?.count ?? 0)>0,
              let context=task.snapshot?.conversation_context,
              let mid=context.current?.message_id,!mid.isEmpty,
              task.event_key?.hasSuffix(":"+mid) == true,
              let anchor=context.nearby?.last?.text,anchor.count>=8,
              !anchor.contains("[图片消息]") else {return false}
        return visible.contains(anchor)
    }
    return matches.count == 1 ? matches : []
}

struct ReplyCheckContext: Equatable {
    let key:String
    let chat:String
    let messages:[String]
    init(task:ReplyTask,chat:String,messages:[String]) {
        key=task.id+":"+String(task.version)+":"+task.profile+":"+task.target
        self.chat=chat;self.messages=messages
    }
}

struct CheckedReply: Decodable {
    let verified:Bool
    let task:ReplyTask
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
    let actionWidth=min(360,editor.width-100)
    let action=CGRect(x:editor.maxX-actionWidth-8,y:editor.maxY-23,width:actionWidth,height:22)
    let height=editor.height-32
    let text=CGRect(x:editor.minX+8,y:editor.maxY-26-height,width:editor.width-16,height:height)
    guard editor.contains(text), editor.contains(action), !text.intersects(action) else {return nil}
    return InlineSuggestionLayout(text:text,action:action)
}

func allowedForeground(_ current: String?, ownBundle: String?, hasPanel: Bool) -> Bool {
    guard let current=current else {return false}
    return current == "com.alibaba.DingTalkMac" || (hasPanel && ownBundle != nil && current == ownBundle)
}

// One physical Enter gesture must never both adopt and reach DingTalk.
struct EnterAdoptionGesture {
    enum Decision { case pass, consume, adopt }
    private var held = false
    mutating func handle(down: Bool, repeatKey: Bool, eligible: Bool, pending: Bool, plain: Bool) -> Decision {
        if !down {
            let consumed=held
            held=false
            return consumed ? .consume : .pass
        }
        if held {return .consume}
        if pending {held=true;return .consume}
        guard plain, !repeatKey, eligible else {return .pass}
        held=true
        return .adopt
    }
}

func suggestionOverflows(contentHeight: CGFloat, viewportHeight: CGFloat) -> Bool {
    contentHeight > viewportHeight + 1
}

func shouldExpandSuggestion(overflow: Bool, preference: Bool?) -> Bool {
    overflow && (preference ?? true)
}

// Hide before IME composition starts, but not for navigation or shortcuts.
func shouldHideForTyping(focusedEditor: Bool, characters: String?, commandOrControl: Bool) -> Bool {
    guard focusedEditor, !commandOrControl, let characters=characters else {return false}
    return characters.unicodeScalars.contains {
        !CharacterSet.controlCharacters.contains($0) && !(0xF700...0xF8FF).contains($0.value)
    }
}

// A foreground observation must remain stable; switching away resets the dwell.
struct ViewedReminderTracker {
    private var context=""
    private var since: [String:Double]=[:]
    private var lastObservation: Double?
    mutating func observe(keys: Set<String>, context: String, now: Double) -> Set<String> {
        if self.context != context || lastObservation.map({now-$0>3}) == true {since.removeAll();self.context=context}
        lastObservation=now
        since=since.filter {keys.contains($0.key)}
        for key in keys where since[key] == nil {since[key]=now}
        return Set(keys.filter {now-(since[$0] ?? now)>=2})
    }
}
func reminderMessageVisible(kind: String, sender: String, text: String, title: String,
                            isGroup: Bool, visible: [String]) -> Bool {
    guard !text.isEmpty else {return false}
    if kind == "private" {return !isGroup && sender == title && visible.contains(text)}
    guard kind == "group",isGroup else {return false}
    // AX represents @all as an attachment. Do not fuzzy-match other mentions.
    func normalize(_ value: String) -> String {
        value.replacingOccurrences(of:"@所有人",with:"").replacingOccurrences(of:"[未知]",with:"")
            .filter {!$0.isWhitespace}
    }
    let body=normalize(text)
    return body.count>=12 && visible.contains {normalize($0)==body}
}

struct ReplyNavigation {
    let id: String
    let version: Int
    let kind: String
    let target: String
    let profile: String
    let title: String
}
func normalizedGroupMessage(_ text: String) -> String {
    text.replacingOccurrences(of:"@所有人",with:"")
        .replacingOccurrences(of:"[未知]",with:"")
        .replacingOccurrences(of:"\u{FFFC}",with:"")
        .replacingOccurrences(of:"\u{200B}",with:"")
        .replacingOccurrences(of:"**",with:"")
        .replacingOccurrences(of:"(?m)^\\s*(?:[-]\\s+|[•●]\\s*)",with:"",options:.regularExpression)
        .filter {!$0.isWhitespace}
}
// DWS encodes images as media references and mentions as names, while AX
// exposes both as attachments. Preserve the complete body and attachment count.
func groupMessageMatches(_ original: String, _ rendered: String) -> Bool {
    let plain=normalizedGroupMessage(original)
    if plain.count>=12 && plain == normalizedGroupMessage(rendered) {return true}
    var expected=original.replacingOccurrences(
        of:"\\[图片消息\\]\\(mediaId=[^\\)\\r\\n]+\\)",with:"\u{FFFC}",options:.regularExpression)
    expected=expected.replacingOccurrences(
        of:"(^|\\s|cc)@[\\p{L}\\p{N}_-]+(?=\\s|$)",with:"$1\u{FFFC}",options:.regularExpression)
    let actual=rendered.replacingOccurrences(of:"[未知]",with:"\u{FFFC}")
        .replacingOccurrences(of:"[附带的图像]",with:"\u{FFFC}")
    let count=expected.filter {$0 == "\u{FFFC}"}.count
    let body=normalizedGroupMessage(expected)
    guard count>0,body.count>=12,actual.filter({$0 == "\u{FFFC}"}).count == count else {return false}
    return body == normalizedGroupMessage(actual)
}

func groupCandidates(_ tasks: [ReplyTask], navigation: ReplyNavigation?, title: String,
                     isGroup: Bool, visible: [String]) -> [ReplyTask] {
    guard let link=navigation,link.kind == "group",isGroup,title == link.title else {return []}
    return tasks.filter { task in
        let original=normalizedGroupMessage(task.text)
        return task.id == link.id && task.version == link.version && task.kind == "group" &&
            task.source == "live" && task.status == "review" && task.target == link.target && task.profile == link.profile &&
            original.count>=12 && visible.contains {groupMessageMatches(task.text,$0)}
    }
}

// Recovery is read-only and still needs server-side conversation resolution.
func groupRecoveryCandidates(_ tasks: [ReplyTask], visible: [String]) -> [ReplyTask] {
    let matches=tasks.filter {task in
        task.kind == "group" && task.source == "live" && task.status == "review" &&
            visible.contains {groupMessageMatches(task.text,$0)}
    }
    return matches.count == 1 ? matches : []
}

// Display-only prefetch. Adoption must always perform a new reconciliation.
struct DisplayPrefetch {
    let reply:CheckedReply
    let completedAt:Double
    func matches(_ task:ReplyTask, now:Double) -> Bool {
        let checked=reply.task
        return now>=completedAt && now-completedAt<=5 && reply.verified &&
            checked.status == "review" && task.status == "review" &&
            checked.id == task.id && checked.version == task.version &&
            checked.profile == task.profile && checked.target == task.target && checked.kind == task.kind
    }
}

// Message IDs are stable across draft revisions; viewed items cannot be restored.
struct ReminderVisibility {
    var viewed:Set<String> = []
    var hidden:Set<String> = []
    func isHidden(_ id:String) -> Bool {viewed.contains(id) || hidden.contains(id)}
    mutating func markViewed(_ id:String) {viewed.insert(id);hidden.remove(id)}
    mutating func markAllViewed(_ ids:[String]) {for id in ids {markViewed(id)}}
    mutating func hide(_ id:String) {if !viewed.contains(id) {hidden.insert(id)}}
    mutating func restoreHidden() {hidden.removeAll()}
}
