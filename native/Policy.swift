import Foundation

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
