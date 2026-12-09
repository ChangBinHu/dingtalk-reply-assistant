import AppKit

private struct ActivityFeed: Decodable {
    let enabled: Bool
    let show_avatar: Bool
    let total: Int
    let items: [ActivityItem]
}
private struct ActivityItem: Decodable {
    let id: String
    let version: Int
    let sender: String
    let kind: String
    let phase: String
    let status: String
    let detail: String
}

// Original vector mascot: no remote assets or additional permissions.
private class AssistantAvatar: NSView {
    var working = false
    override func draw(_ dirtyRect: NSRect) {
        func shape(_ rect: NSRect, _ radius: CGFloat, _ color: NSColor) {
            color.setFill();NSBezierPath(roundedRect:rect,xRadius:radius,yRadius:radius).fill()
        }
        shape(NSRect(x:18,y:3,width:13,height:12),4,.systemBlue)
        shape(NSRect(x:39,y:3,width:13,height:12),4,.systemBlue)
        shape(NSRect(x:13,y:12,width:44,height:28),10,.systemBlue)
        shape(NSRect(x:5,y:18,width:10,height:20),5,.systemTeal)
        shape(NSRect(x:55,y:18,width:10,height:20),5,.systemTeal)
        shape(NSRect(x:6,y:34,width:58,height:39),14,.systemBlue)
        shape(NSRect(x:14,y:42,width:42,height:24),8,NSColor(calibratedRed:0.07,green:0.16,blue:0.31,alpha:1))
        shape(NSRect(x:22,y:53,width:7,height:5),2,.cyan)
        shape(NSRect(x:41,y:53,width:7,height:5),2,.cyan)
        shape(NSRect(x:30,y:46,width:10,height:2),1,.systemTeal)
        shape(NSRect(x:32,y:73,width:5,height:6),2,.systemTeal)
        shape(NSRect(x:30,y:78,width:9,height:6),4,working ? .systemOrange : .systemMint)
        let mark=NSAttributedString(string:"›_",attributes:[.font:NSFont.monospacedSystemFont(ofSize:15,weight:.bold),.foregroundColor:NSColor.white])
        mark.draw(at:NSPoint(x:25,y:17))
    }
}

final class DesktopAssistant: NSObject {
    private let panel=SuggestionPanel(contentRect:NSRect(x:0,y:0,width:350,height:300),
        styleMask:[.borderless,.nonactivatingPanel],backing:.buffered,defer:false)
    private var timer: Timer?
    private var busy=false
    private var signature=Data()
    private var feed: ActivityFeed?
    private var collapsed=UserDefaults.standard.bool(forKey:"activityCollapsed")
    private let session=URLSession(configuration:.ephemeral)
    var visible: Bool {panel.isVisible}

    func start() {
        panel.title="钉答 · 任务提醒"
        panel.level = .floating;panel.isOpaque=false;panel.backgroundColor = .clear
        panel.hasShadow=true;panel.hidesOnDeactivate=false;panel.isMovableByWindowBackground=true
        panel.collectionBehavior=[.canJoinAllSpaces,.fullScreenAuxiliary]
        if !panel.setFrameUsingName("DingCodeActivity") {
            if let frame=NSScreen.main?.visibleFrame {panel.setFrameOrigin(NSPoint(x:frame.maxX-370,y:frame.minY+30))}
        }
        panel.setFrameAutosaveName("DingCodeActivity")
        timer=Timer.scheduledTimer(withTimeInterval:1,repeats:true) {[weak self] _ in self?.refresh()}
        refresh()
    }
    private func refresh() {
        guard !busy else {return};busy=true
        var request=URLRequest(url:URL(string:"http://127.0.0.1:8765/api/activity")!)
        request.timeoutInterval=3
        session.dataTask(with:request) { [weak self] data,response,_ in
            DispatchQueue.main.async {
                guard let self=self else {return};self.busy=false
                guard (response as? HTTPURLResponse)?.statusCode == 200,
                      let data=data,data.count<100_000,let next=try? JSONDecoder().decode(ActivityFeed.self,from:data) else {
                    self.panel.orderOut(nil);self.signature=Data();return
                }
                self.feed=next
                guard next.enabled else {self.panel.orderOut(nil);self.signature=Data();return}
                if data != self.signature || !self.panel.isVisible {
                    self.signature=data;self.render(next)
                }
            }
        }.resume()
    }
    private func label(_ text: String, size: CGFloat, color: NSColor, frame: NSRect) -> NSView {
        let label=NSTextField(wrappingLabelWithString:text)
        label.font = .systemFont(ofSize:size);label.textColor=color
        label.maximumNumberOfLines=2;label.lineBreakMode = .byWordWrapping
        let clip=NSView(frame:frame)
        clip.wantsLayer=true;clip.layer?.masksToBounds=true
        label.frame=NSRect(origin:.zero,size:frame.size)
        clip.addSubview(label)
        clip.toolTip=text
        return clip
    }
    private func render(_ next: ActivityFeed) {
        let rows=collapsed ? 0 : next.items.count
        let avatarHeight: CGFloat=next.show_avatar ? 88 : 0
        let height=CGFloat(rows)*92+64+avatarHeight
        var origin=panel.frame.origin
        let screen=NSScreen.screens.first(where:{$0.visibleFrame.intersects(panel.frame)}) ?? NSScreen.main
        if let frame=screen?.visibleFrame {
            origin.x=max(frame.minX,min(origin.x,frame.maxX-350))
            origin.y=max(frame.minY,min(origin.y,frame.maxY-height))
        }
        panel.setFrame(NSRect(origin:origin,size:NSSize(width:350,height:height)),display:true)
        let root=NSView(frame:NSRect(x:0,y:0,width:350,height:height))
        let card=NSVisualEffectView(frame:NSRect(x:0,y:0,width:350,height:height-avatarHeight))
        card.material = .hudWindow;card.blendingMode = .behindWindow;card.state = .active
        card.wantsLayer=true;card.layer?.cornerRadius=20;card.layer?.masksToBounds=true
        root.addSubview(card)
        if next.show_avatar {
            let avatar=AssistantAvatar(frame:NSRect(x:265,y:height-88,width:70,height:86))
            avatar.working=next.items.contains{$0.status == "analyzing"};root.addSubview(avatar)
        }
        let top=card.bounds.height
        card.addSubview(label("钉答 · \(next.total) 条待处理",size:14,color:.labelColor,frame:NSRect(x:16,y:top-38,width:235,height:24)))
        let toggle=NSButton(title:collapsed ? "展开" : "收起",target:self,action:#selector(toggle))
        toggle.bezelStyle = .inline;toggle.frame=NSRect(x:278,y:top-36,width:56,height:22)
        card.addSubview(toggle)
        if !collapsed && next.items.isEmpty {
            card.addSubview(label("正在关注新消息",size:11,color:.secondaryLabelColor,frame:NSRect(x:16,y:8,width:250,height:18)))
        }
        if !collapsed {
            for (index,item) in next.items.enumerated() {
                let y=top-52-CGFloat(index+1)*92
                let name=(item.kind == "group" ? "群提醒 · " : "私聊 · ")+item.sender
                card.addSubview(label(name,size:13,color:.labelColor,frame:NSRect(x:16,y:y+66,width:235,height:20)))
                let color: NSColor=item.status == "review" ? .systemGreen : item.phase == "需要介入" ? .systemOrange : .systemBlue
                card.addSubview(label(item.phase,size:11,color:color,frame:NSRect(x:16,y:y+47,width:235,height:18)))
                card.addSubview(label(item.detail,size:12,color:.secondaryLabelColor,frame:NSRect(x:16,y:y+8,width:260,height:36)))
                let open=NSButton(title:"查看",target:self,action:#selector(openTask(_:)))
                open.identifier=NSUserInterfaceItemIdentifier(item.id)
                open.bezelStyle = .inline;open.frame=NSRect(x:282,y:y+46,width:52,height:24)
                open.toolTip="打开审核任务；不会采纳或发送"
                card.addSubview(open)
            }
        }
        panel.contentView=root
        panel.orderFrontRegardless()
    }
    @objc private func toggle() {
        collapsed.toggle();UserDefaults.standard.set(collapsed,forKey:"activityCollapsed")
        if let feed=feed {render(feed)}
    }
    @objc private func openTask(_ sender: NSButton) {
        guard let id=sender.identifier?.rawValue,UUID(uuidString:id) != nil else {return}
        NSWorkspace.shared.open(URL(string:"http://127.0.0.1:8765/#"+id)!)
    }
}
