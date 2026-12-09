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
    assert(allowedForeground("com.alibaba.DingTalkMac", ownBundle:"local.dingcode.floating", hasPanel:false))
    assert(allowedForeground("local.dingcode.floating", ownBundle:"local.dingcode.floating", hasPanel:true))
    assert(!allowedForeground("local.dingcode.floating", ownBundle:"local.dingcode.floating", hasPanel:false))
    assert(!allowedForeground("com.other.app", ownBundle:"local.dingcode.floating", hasPanel:true))
    assert(!allowedForeground(nil, ownBundle:nil, hasPanel:true))
    let screen=CGRect(x:-1500,y:-300,width:1500,height:1000)
    let window=CGRect(x:-1450,y:-250,width:900,height:900)
    let editor=CGRect(x:-1000,y:-200,width:400,height:150)
    let size=CGSize(width:490,height:116)
    let placed=suggestionFrame(editor:editor,window:window,screen:screen,size:size)!
    assert(!placed.intersects(window) && screen.contains(placed))
    assert(placed.minX >= window.maxX+16)
    let rightWindow=CGRect(x:-950,y:-250,width:900,height:900)
    let left=suggestionFrame(editor:editor,window:rightWindow,screen:screen,size:size)!
    assert(left.maxX <= rightWindow.minX-16)
    assert(suggestionFrame(editor:editor,window:screen,screen:screen,size:size) == nil)
    let wide=CGRect(x:-1500,y:-300,width:1500,height:700)
    let above=suggestionFrame(editor:editor,window:wide,screen:screen,size:size)!
    assert(above.minY >= wide.maxY+16 && !above.intersects(wide))
    print("PASS: conversation/message matching, ambiguity, samples, groups, adoption gates")
 }
}
