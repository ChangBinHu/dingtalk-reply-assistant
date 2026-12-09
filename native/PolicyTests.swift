import Foundation

@main struct PolicyTests {
 static func main() throws {
    func task(_ overrides: [String: Any] = [:]) throws -> ReplyTask {
        var row: [String: Any] = ["id":"one", "version":1, "kind":"private", "target":"u1", "profile":"corp", "sender":"同事", "text":"问题", "status":"review", "source":"live"]
        row.merge(overrides) { _, new in new }
        return try JSONDecoder().decode(ReplyTask.self, from: JSONSerialization.data(withJSONObject: row))
    }
    let one = try task()
    assert(candidates([one], title:"同事", visible:["问题"]).count == 1)
    assert(candidates([one], title:"同事", visible:[]).isEmpty)
    assert(candidates([one], title:"其他人", visible:["问题"]).isEmpty)
    let other = try task(["target":"u2"]), sample = try task(["source":"sample"]), group = try task(["kind":"group"])
    assert(candidates([one, other], title:"同事", visible:["问题"]).isEmpty)
    assert(candidates([sample], title:"同事", visible:["问题"]).isEmpty)
    assert(candidates([group], title:"同事", visible:["问题"]).isEmpty)
    assert(mayAdopt(sameConversation:true,sameEditor:true,empty:true,confirmed:true,frontmost:true,versionMatches:true))
    for n in 0..<6 {
        var flags = Array(repeating:true,count:6); flags[n] = false
        assert(!mayAdopt(sameConversation:flags[0],sameEditor:flags[1],empty:flags[2],confirmed:flags[3],frontmost:flags[4],versionMatches:flags[5]))
    }
    print("PASS: conversation/message matching, ambiguity, samples, groups, adoption gates")
 }
}
