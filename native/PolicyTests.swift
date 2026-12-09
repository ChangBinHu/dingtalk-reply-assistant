import Foundation
import CoreGraphics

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
    let screen=CGRect(x:-1500,y:-300,width:1500,height:1000)
    let editor=CGRect(x:-900,y:-200,width:600,height:150)
    let size=CGSize(width:490,height:116)
    let placed=suggestionFrame(editor:editor,screen:screen,size:size)!
    assert(!placed.intersects(editor) && placed.minY >= editor.maxY+56)
    assert(suggestionFrame(editor:CGRect(x:-900,y:600,width:600,height:80),screen:screen,size:size) == nil)
    assert(suggestionFrame(editor:editor,screen:CGRect(x:0,y:0,width:400,height:800),size:size) == nil)
    print("PASS: conversation/message matching, ambiguity, samples, groups, adoption gates")
 }
}
