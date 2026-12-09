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
    let checked=ReplyCheckContext(task:one,chat:"同事",messages:["问题"])
    assert(checked == ReplyCheckContext(task:one,chat:"同事",messages:["问题"]))
    assert(checked != ReplyCheckContext(task:one,chat:"同事",messages:["问题","我的回复","ok"]))
    assert(checked != ReplyCheckContext(task:one,chat:"其他会话",messages:["问题"]))
    let revised=try task(["version":2])
    assert(checked != ReplyCheckContext(task:revised,chat:"同事",messages:["问题"]))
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
    assert(shouldHideForTyping(focusedEditor:true,characters:"a",commandOrControl:false))
    assert(shouldHideForTyping(focusedEditor:true,characters:"你",commandOrControl:false))
    assert(!shouldHideForTyping(focusedEditor:false,characters:"a",commandOrControl:false))
    assert(!shouldHideForTyping(focusedEditor:true,characters:"a",commandOrControl:true))
    for value in ["", "\r", "\t", "\u{7f}", "\u{f700}", "\u{1b}"] {
        assert(!shouldHideForTyping(focusedEditor:true,characters:value,commandOrControl:false))
    }
    var enter=EnterAdoptionGesture()
    assert(enter.handle(down:true, repeatKey:false, eligible:false, pending:false, plain:true) == .pass)
    assert(enter.handle(down:true, repeatKey:false, eligible:true, pending:false, plain:false) == .pass)
    assert(enter.handle(down:true, repeatKey:false, eligible:true, pending:false, plain:true) == .adopt)
    assert(enter.handle(down:true, repeatKey:true, eligible:false, pending:false, plain:true) == .consume)
    assert(enter.handle(down:false, repeatKey:false, eligible:false, pending:true, plain:true) == .consume)
    assert(enter.handle(down:true, repeatKey:false, eligible:false, pending:true, plain:true) == .consume)
    assert(enter.handle(down:false, repeatKey:false, eligible:false, pending:false, plain:true) == .consume)
    assert(enter.handle(down:true, repeatKey:false, eligible:false, pending:false, plain:true) == .pass)
    assert(enter.handle(down:true, repeatKey:true, eligible:true, pending:false, plain:true) == .pass)
    assert(shouldExpandSuggestion(overflow:true, preference:nil))
    assert(!shouldExpandSuggestion(overflow:false, preference:nil))
    assert(!shouldExpandSuggestion(overflow:true, preference:false))
    assert(!shouldExpandSuggestion(overflow:false, preference:true))
    assert(suggestionOverflows(contentHeight:200, viewportHeight:60))
    assert(!suggestionOverflows(contentHeight:60, viewportHeight:60))
    let groupTask=try task(["kind":"group","target":"cid1","text":"@所有人 模型变更：\n- 模型A已**路由**至模型B，价格更低"])
    let link=ReplyNavigation(id:"one",version:1,kind:"group",target:"cid1",profile:"corp",title:"研发群")
    let rendered=["\u{FFFC} 模型变更：\n●\u{200B}模型A已**路由**至模型B，价格更低"]
    assert(groupCandidates([groupTask],navigation:link,title:"研发群",isGroup:true,visible:rendered).count==1)
    assert(groupCandidates([groupTask],navigation:link,title:"其他群",isGroup:true,visible:rendered).isEmpty)
    assert(groupCandidates([groupTask],navigation:link,title:"研发群",isGroup:false,visible:rendered).isEmpty)
    assert(groupCandidates([groupTask],navigation:link,title:"研发群",isGroup:true,visible:[]).isEmpty)
    let wrongGroup=try task(["kind":"group","target":"cid2","text":groupTask.text])
    assert(groupCandidates([wrongGroup],navigation:link,title:"研发群",isGroup:true,visible:rendered).isEmpty)
    let newGroupDraft=try task(["kind":"group","target":"cid1","text":groupTask.text,"version":2])
    assert(groupCandidates([newGroupDraft],navigation:link,title:"研发群",isGroup:true,visible:rendered).isEmpty)
    let ccTask=try task(["kind":"group","target":"cid1","text":"gpt共鸣模式7宝石和10宝石，各开1%观察\ncc@陆紫涵04 @胡长斌 @许芮25 @黄中01 "])
    let ccRendered="gpt共鸣模式7宝石和10宝石，各开1%观察\ncc\u{FFFC}\u{FFFC}\u{FFFC}\u{FFFC}"
    assert(groupCandidates([ccTask],navigation:link,title:"研发群",isGroup:true,visible:[ccRendered]).count==1)
    assert(groupCandidates([ccTask],navigation:link,title:"研发群",isGroup:true,visible:[ccRendered.replacingOccurrences(of:"1%",with:"10%")]).isEmpty)
    assert(groupCandidates([ccTask],navigation:link,title:"研发群",isGroup:true,visible:[String(ccRendered.dropLast())]).isEmpty)
    let richOriginal="[图片消息](mediaId=test-image)这里聊天重置功能要做吗，我看原来角色聊天室点击会调用/service/message/clear-message接口 @胡长斌"
    let richRendered="\u{FFFC}\n这里聊天重置功能要做吗，我看原来角色聊天室点击会调用/service/message/clear-message接口 \u{FFFC}"
    assert(groupMessageMatches(richOriginal,richRendered))
    assert(!groupMessageMatches(richOriginal,richRendered.replacingOccurrences(of:"clear-message",with:"delete-message")))
    assert(!groupMessageMatches(richOriginal,String(richRendered.dropLast())))
    assert(!groupMessageMatches("[图片消息](mediaId=x) @胡长斌","\u{FFFC} \u{FFFC}"))
    let recover=try task(["kind":"group","target":"cid1","text":richOriginal])
    assert(groupRecoveryCandidates([recover],visible:[richRendered]).count==1)
    let ambiguous=try task(["id":"two","kind":"group","target":"cid2","text":richOriginal])
    assert(groupRecoveryCandidates([recover,ambiguous],visible:[richRendered]).isEmpty)
    assert(groupRecoveryCandidates([recover],visible:[]).isEmpty)
    var viewed=ViewedReminderTracker()
    assert(viewed.observe(keys:["one:1"],context:"chat",now:0).isEmpty)
    assert(viewed.observe(keys:["one:1"],context:"chat",now:1).isEmpty)
    assert(viewed.observe(keys:["one:1"],context:"chat",now:2)==["one:1"])
    assert(viewed.observe(keys:["one:2"],context:"chat",now:3).isEmpty)
    assert(viewed.observe(keys:[],context:"",now:4).isEmpty)
    assert(viewed.observe(keys:["one:2"],context:"chat",now:5).isEmpty)
    assert(viewed.observe(keys:["one:2"],context:"other",now:7).isEmpty)
    assert(viewed.observe(keys:["one:2"],context:"other",now:30).isEmpty)
    assert(reminderMessageVisible(kind:"private",sender:"同事",text:"完整问题",title:"同事",isGroup:false,visible:["完整问题"]))
    assert(!reminderMessageVisible(kind:"private",sender:"同事",text:"完整问题",title:"别人",isGroup:false,visible:["完整问题"]))
    assert(!reminderMessageVisible(kind:"group",sender:"同事",text:"收到",title:"群",isGroup:true,visible:["收到"]))
    assert(reminderMessageVisible(kind:"group",sender:"同事",text:"这是需要关注的完整群消息内容 @所有人",title:"群",isGroup:true,visible:["这是需要关注的完整群消息内容 [未知]"]))
    let screen=CGRect(x:-1500,y:-300,width:1500,height:1000)
    let editor=CGRect(x:-1000,y:-200,width:550,height:150)
    let layout=inlineSuggestionLayout(editor:editor,screen:screen)!
    assert(editor.contains(layout.text) && editor.contains(layout.action))
    assert(!layout.text.intersects(layout.action))
    assert(layout.text.maxY <= editor.maxY-24)
    assert(layout.text.height == editor.height-32)
    assert(inlineSuggestionLayout(editor:CGRect(x:0,y:0,width:100,height:90),screen:screen) == nil)
    assert(inlineSuggestionLayout(editor:CGRect(x:-1000,y:0,width:550,height:30),screen:screen) == nil)
    assert(inlineSuggestionLayout(editor:CGRect(x:-1600,y:0,width:550,height:100),screen:screen) == nil)
    let small=inlineSuggestionLayout(editor:CGRect(x:-900,y:0,width:320,height:60),screen:screen)!
    assert(small.text.height >= 18 && small.action.height == 22)
    print("PASS: conversation/message matching, ambiguity, samples, groups, adoption gates")
 }
}
