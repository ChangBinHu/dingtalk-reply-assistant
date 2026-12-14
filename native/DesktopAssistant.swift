import AppKit

private struct ActivityFeed: Decodable {
    let enabled: Bool
    let show_avatar: Bool
    let animate_avatar: Bool?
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
    let text: String
    let target: String
    let profile: String
}

// Bundled pixel mascot. The vector drawing remains available without the atlas.
private class AssistantAvatar: NSView {
    private let atlas=Bundle.main.url(forResource:"DingOrbit",withExtension:"png").flatMap(PetAtlas.init)
    private var motion:PetMotion = .idle
    private var motionStart:TimeInterval=0
    private var displayed:PetFrame?
    private var direction:PetMotion = .run
    private var lastCursor:NSPoint?

    var hitRegions:AssistantMouseRegions {
        AssistantMouseRegions(avatar:bounds,card:nil,pet:displayed)
    }

    var working = false
    var attention = false
    var failed = false
    private var animationEnabled = true
    private var clock: Timer?
    private var readyKeys: Set<String>?
    private var greetingStart: TimeInterval?
    private var bounceUntil: TimeInterval = 0
    private var moving: Bool { animationEnabled && !NSWorkspace.shared.accessibilityDisplayShouldReduceMotion }
    func configure(animations: Bool, working: Bool, attention: Bool, ready: Set<String>) {
        self.animationEnabled=animations;self.working=working;self.attention=attention
        if let previous=readyKeys, !ready.subtracting(previous).isEmpty {
            bounceUntil=ProcessInfo.processInfo.systemUptime+(atlas == nil ? 1.2 : 0.84)
        }
        readyKeys=ready
        syncTimer();needsDisplay=true
    }
    func suspendAnimation() {clock?.invalidate();clock=nil;greetingStart=nil}
    private func syncTimer() {
        let enabled=moving && window != nil && !isHidden
        if enabled && clock == nil {
            clock=Timer.scheduledTimer(withTimeInterval:atlas != nil ? 1.0/20 : (greetingStart == nil ? 1.0/12 : 1.0/30),repeats:true) { [weak self] _ in
                guard let self=self else {return}
                if !self.moving || self.window == nil {self.syncTimer();return}
                if self.window?.isVisible == true {self.needsDisplay=true}
            }
        } else if !enabled {clock?.invalidate();clock=nil}
    }
    override func viewDidMoveToWindow() {super.viewDidMoveToWindow();syncTimer()}
    deinit {clock?.invalidate()}

    var onDoubleClick: (() -> Void)? = {
        NSWorkspace.shared.open(URL(string:"http://127.0.0.1:8765")!)
    }
    var onDrag: ((NSPoint, Bool) -> Void)?
    private var grabPoint:NSPoint?
    private var dragging=false
    override func acceptsFirstMouse(for event:NSEvent?) -> Bool {true}
    override func mouseDown(with event:NSEvent) {
        grabPoint=nil;dragging=false
        if event.clickCount==2 {onDoubleClick?();return}
        lastCursor=window?.convertPoint(toScreen:event.locationInWindow)
        direction = .run
        grabPoint=event.locationInWindow
    }
    override func mouseDragged(with event:NSEvent) {
        guard let grab=grabPoint,let window=window else {return}
        let cursor=window.convertPoint(toScreen:event.locationInWindow)
        let delta=NSPoint(x:event.locationInWindow.x-grab.x,y:event.locationInWindow.y-grab.y)
        guard dragging || hypot(delta.x,delta.y)>=3 else {return}
        if let last=lastCursor, abs(cursor.x-last.x)>1 {
            direction=cursor.x>last.x ? .right : .left
        }
        lastCursor=cursor
        dragging=true
        needsDisplay=true
        onDrag?(NSPoint(x:cursor.x-grab.x,y:cursor.y-grab.y),false)
    }
    override func mouseUp(with event:NSEvent) {
        if dragging,let window=window {onDrag?(window.frame.origin,true);needsDisplay=true}
        grabPoint=nil;dragging=false
    }
    private func drawPet(_ atlas:PetAtlas, time:TimeInterval, pointer:NSPoint) {
        // The neutral silhouette stabilizes hover while the waving hand moves.
        // Only the actual displayed frame captures clicks.
        let hover=atlas.frame(.idle,0).contains(pointer,in:bounds)
        var next=PetMotion.choose(moving:moving,drag:dragging,hover:hover,working:working,
                                  attention:attention || failed,ready:bounceUntil>time)
        if next == .run {next=direction}
        if next == .wait && failed {next = .failed}
        if next != motion {motion=next;motionStart=time}
        let column=moving ? motion.column(at:time-motionStart) : 0
        let frame=atlas.frame(motion,column)
        guard let context=NSGraphicsContext.current?.cgContext else {return}
        context.saveGState()
        context.clear(bounds)
        context.interpolationQuality = .high
        context.draw(frame.image,in:frame.destination(bounds))
        context.restoreGState()
        displayed=frame
    }

    override func draw(_ dirtyRect: NSRect) {
        func shape(_ rect: NSRect, _ radius: CGFloat, _ color: NSColor) {
            color.setFill();NSBezierPath(roundedRect:rect,xRadius:radius,yRadius:radius).fill()
        }
        let time=ProcessInfo.processInfo.systemUptime
        let phase=moving ? time : 0
        let pointer=window.map {convert($0.convertPoint(fromScreen:NSEvent.mouseLocation),from:nil)} ?? NSPoint(x:-1,y:-1)
        if let atlas=atlas {drawPet(atlas,time:time,pointer:pointer);return}
        let hover=AvatarHoverPose(point:pointer,enabled:moving && !dragging)
        if hover.active != (greetingStart != nil) {
            greetingStart=hover.active ? time : nil
            clock?.invalidate();clock=nil;syncTimer()
        }
        let pose=AvatarGreeting(elapsed:time-(greetingStart ?? time))
        let pulse=moving ? 0.7+0.3*sin(phase*(hover.active ? 6 : working ? 5 : 2)) : 1
        let bounce=moving && bounceUntil>time ? abs(sin((bounceUntil-time)*9))*2 : 0
        if working && moving {
            let thinking=AvatarThinkingPulse(time:phase,reducedMotion:false)
            NSColor.systemOrange.withAlphaComponent(thinking.alpha*0.45).setFill()
            NSBezierPath(ovalIn:thinking.halo).fill()
            NSColor.systemOrange.withAlphaComponent(thinking.alpha).setStroke()
            let ring=NSBezierPath(ovalIn:thinking.halo.insetBy(dx:1,dy:1))
            ring.lineWidth=1.5;ring.stroke()
        }
        for (index,part) in AssistantMouseRegions.avatarShapes.enumerated() {
            let color: NSColor = index == 3 || index == 4 || index == 6 ? .systemTeal :
                index == 7 ? (working ? NSColor.systemOrange : attention ? NSColor.systemOrange : NSColor.systemMint).withAlphaComponent(working ? 1 : pulse) : .systemBlue
            // Keep the fixed hit area painted as the shoulder when the hand rises.
            let shoulder=hover.active && (index == 3 || index == 4)
            shape(part.0,part.1,shoulder ? .systemBlue : color)
        }
        if working {
            shape(NSRect(x:33,y:79,width:3,height:3),1.5,.yellow)
        }
        NSGraphicsContext.saveGraphicsState()
        if hover.active {
            let tilt=NSAffineTransform()
            tilt.translateX(by:35+pose.wave*2, yBy:54+pose.lift)
            tilt.rotate(byDegrees:pose.tilt)
            tilt.translateX(by:-35,yBy:-54)
            tilt.concat()
        }
        shape(NSRect(x:14,y:42,width:42,height:24),8,NSColor(calibratedRed:0.07,green:0.16,blue:0.31,alpha:1))
        let blink=moving && phase.truncatingRemainder(dividingBy:5)<0.18
        let eyeHeight: CGFloat=blink ? 1 : 5
        let glance: CGFloat=hover.active ? hover.eyeOffset.x : moving && working ? sin(phase*2)*2 : 0
        let lift: CGFloat=hover.active ? hover.eyeOffset.y+1 : 0
        shape(NSRect(x:22+glance,y:53+lift+bounce,width:7,height:eyeHeight),2,.cyan)
        shape(NSRect(x:41+glance,y:53+lift+bounce,width:7,height:eyeHeight),2,.cyan)
        if hover.active {
            NSColor.systemTeal.setStroke()
            let smile=NSBezierPath();smile.lineWidth=2;smile.lineCapStyle = .round
            smile.move(to:NSPoint(x:29,y:48+bounce))
            smile.curve(to:NSPoint(x:41,y:48+bounce),controlPoint1:NSPoint(x:32,y:43+bounce),controlPoint2:NSPoint(x:38,y:43+bounce))
            smile.stroke()
        } else {
            shape(NSRect(x:30,y:46+bounce,width:10,height:2),1,.systemTeal)
        }
        NSGraphicsContext.restoreGraphicsState()
        if hover.active {
            NSGraphicsContext.saveGraphicsState()
            let mask=NSBezierPath()
            for (rect,radius) in AssistantMouseRegions.avatarShapes {
                mask.append(NSBezierPath(roundedRect:rect,xRadius:radius,yRadius:radius))
            }
            mask.addClip()
            for right in [false,true] {
                let hand=pose.hand(right:right)
                let arm=NSBezierPath()
                arm.move(to:NSPoint(x:right ? 58 : 12,y:31))
                arm.line(to:NSPoint(x:hand.midX,y:hand.midY))
                arm.lineWidth=10;arm.lineCapStyle = .round
                NSColor.systemTeal.setStroke();arm.stroke()
                shape(hand,5,.cyan)
            }
            NSGraphicsContext.restoreGraphicsState()
        }
        if moving {
            shape(NSRect(x:22,y:13,width:26,height:2),1,NSColor.cyan.withAlphaComponent(0.25+0.2*sin(phase*2)))
        }
        let mark=NSAttributedString(string:"›_",attributes:[.font:NSFont.monospacedSystemFont(ofSize:15,weight:.bold),.foregroundColor:NSColor.white])
        mark.draw(at:NSPoint(x:25-pose.wave*3,y:17+bounce+pose.lift))
    }
}

// One accessible button per task; text and whitespace share the same hit target.
private final class ActivityRow: NSButton {
    private var hovered=false
    weak var closeButton:NSButton?
    override var mouseDownCanMoveWindow: Bool {false}
    override func hitTest(_ point: NSPoint) -> NSView? {
        guard let hit=super.hitTest(point) else {return nil}
        if let button=hit as? NSButton,button !== self {return button}
        return self
    }
    override func updateTrackingAreas() {
        super.updateTrackingAreas()
        for area in trackingAreas {removeTrackingArea(area)}
        addTrackingArea(NSTrackingArea(rect:bounds,options:[.mouseEnteredAndExited,.activeAlways,.inVisibleRect],owner:self))
    }
    func updateHoverState() {
        guard let window=window else {return}
        let point=window.convertPoint(fromScreen:NSEvent.mouseLocation)
        let local=convert(point,from:nil)
        let onRow=NSBezierPath(roundedRect:bounds.insetBy(dx:1,dy:1),xRadius:42,yRadius:42).contains(local)
        let onClose=closeButton.map {button in
            NSBezierPath(ovalIn:button.bounds).contains(button.convert(point,from:nil))
        } ?? false
        let active=onRow || onClose
        if hovered != active {hovered=active;needsDisplay=true}
        closeButton?.isHidden = !active
    }
    override func mouseEntered(with event: NSEvent) {updateHoverState()}
    override func mouseExited(with event: NSEvent) {updateHoverState()}
    override func resetCursorRects() {addCursorRect(bounds,cursor:.pointingHand)}
    override func draw(_ dirtyRect: NSRect) {
        let path=NSBezierPath(roundedRect:bounds.insetBy(dx:1,dy:1),xRadius:42,yRadius:42)
        NSColor.controlBackgroundColor.withAlphaComponent(isHighlighted ? 0.85 : hovered ? 0.9 : 0.8).setFill()
        path.fill()
        if hovered {
            NSColor.controlAccentColor.withAlphaComponent(0.35).setStroke();path.lineWidth=1;path.stroke()
        }
    }
}
private final class ActivityDocument: NSView {
    override var isFlipped: Bool {true}
}

final class DesktopAssistant: NSObject {
    private let panel=SuggestionPanel(contentRect:NSRect(x:0,y:0,width:350,height:300),
        styleMask:[.borderless,.nonactivatingPanel],backing:.buffered,defer:false)
    private let avatarView=AssistantAvatar(frame:NSRect(x:0,y:0,width:70,height:88))
    private var mousePassthrough: AssistantMousePassthrough?
    private var timer: Timer?
    private var busy=false
    private var navigating=false
    private var viewedTracker=ViewedReminderTracker()
    private var restorePauseUntil: Double=0
    private var signature=Data()
    private var feed: ActivityFeed?
    private var listScroll: NSScrollView?
    private var savedScroll: CGFloat=0
    private var activityRows:[ActivityRow]=[]
    private var toolbarFrame:NSRect?
    private let avatarPanel=SuggestionPanel(contentRect:NSRect(x:0,y:0,width:70,height:88),
        styleMask:[.borderless,.nonactivatingPanel],backing:.buffered,defer:false)
    private var avatarPass:AssistantMousePassthrough?
    private var anchor=NSPoint.zero
    private let positionKey="DingCodeAvatarOrigin"
    private let interactionPreview=CommandLine.arguments.contains("--preview-reminders")
    private var previewDoubleClicks=0
    private var previewRowClicks=0
    private var visibility:ReminderVisibility = {
        let defaults=UserDefaults.standard
        let legacy=defaults.dictionary(forKey:"hiddenActivityVersions") ?? [:]
        return ReminderVisibility(viewed:Set(defaults.stringArray(forKey:"viewedActivityIDs") ?? []),
            hidden:Set(defaults.stringArray(forKey:"hiddenActivityIDs") ?? []).union(legacy.keys))
    }()
    private func saveVisibility() {
        guard !interactionPreview else {return}
        UserDefaults.standard.set(Array(visibility.viewed),forKey:"viewedActivityIDs")
        UserDefaults.standard.set(Array(visibility.hidden),forKey:"hiddenActivityIDs")
        UserDefaults.standard.removeObject(forKey:"hiddenActivityVersions")
    }
    private var collapsed=UserDefaults.standard.bool(forKey:"activityCollapsed")
    private let session=URLSession(configuration:.ephemeral)
    var visible: Bool {avatarPanel.isVisible || panel.isVisible}
    var onPrepareNavigate: ((String,Int)->Void)?
    var onNavigate: ((ReplyNavigation)->Void)?

    func start() {
        mousePassthrough=AssistantMousePassthrough(window:panel)
        mousePassthrough?.regionProvider = {[weak self] in self?.interactiveRegions() ?? AssistantMouseRegions(avatar:nil,card:nil)}
        panel.title="钉小助 · 任务提醒"
        for window in [panel,avatarPanel] {
            window.level = .floating;window.isOpaque=false;window.backgroundColor = .clear
            window.hasShadow=false;window.hidesOnDeactivate=false;window.isMovableByWindowBackground=false
            window.collectionBehavior=[.canJoinAllSpaces,.fullScreenAuxiliary]
        }
        avatarPanel.title="钉小助 · 悬浮助手"
        avatarPanel.contentView=avatarView
        avatarView.toolTip="双击打开管理后台；拖动可移动"
        avatarPass=AssistantMousePassthrough(window:avatarPanel)
        avatarPass?.regionProvider = { [weak self] in
            self?.avatarView.hitRegions ?? AssistantMouseRegions(avatar:nil,card:nil)
        }
        if let saved=UserDefaults.standard.string(forKey:positionKey) {
            anchor=NSPointFromString(saved)
        } else if let legacy=UserDefaults.standard.string(forKey:"NSWindow Frame DingCodeActivity"),
                  let previous=legacyAvatarOrigin(legacy) {
            anchor=previous
        } else if let frame=NSScreen.main?.visibleFrame {
            anchor=NSPoint(x:frame.maxX-105,y:frame.minY+242)
        }
        placeAvatar()
        if !interactionPreview && UserDefaults.standard.object(forKey:positionKey)==nil {
            UserDefaults.standard.set(NSStringFromPoint(anchor),forKey:positionKey)
        }
        avatarView.onDrag = {[weak self] point,finished in
            guard let self=self else {return}
            self.anchor=point
            self.placeAvatar()
            self.layoutReminders()
            if finished && !self.interactionPreview {
                self.anchor=self.avatarPanel.frame.origin
                UserDefaults.standard.set(NSStringFromPoint(self.anchor),forKey:self.positionKey)
            }
        }
        NotificationCenter.default.addObserver(self,selector:#selector(screensChanged),
            name:NSApplication.didChangeScreenParametersNotification,object:nil)
        if interactionPreview {
            collapsed=false;visibility=ReminderVisibility()
            avatarView.onDoubleClick = {[weak self] in
                self?.previewDoubleClicks += 1
                NSWorkspace.shared.open(URL(string:"http://127.0.0.1:8765")!)
            }
        }
        timer=Timer.scheduledTimer(withTimeInterval:1,repeats:true) {[weak self] _ in self?.refresh()}
        refresh()
    }
    private func placeAvatar() {
        let center=NSPoint(x:anchor.x+35,y:anchor.y+44)
        guard let frame=(NSScreen.screens.first {$0.frame.contains(center)} ?? NSScreen.main)?.visibleFrame else {return}
        avatarPanel.setFrameOrigin(NSPoint(x:max(frame.minX,min(anchor.x,frame.maxX-70)),
                                          y:max(frame.minY,min(anchor.y,frame.maxY-88))))
    }
    @objc private func screensChanged() {
        placeAvatar()
        layoutReminders()
    }
    private func layoutReminders() {
        guard let toolbar=toolbarView,let root=panel.contentView,
              let screen=(avatarPanel.screen ?? NSScreen.main)?.visibleFrame else {return}
        let frame=reminderFrame(avatar:avatarPanel.frame,screen:screen,rows:activityRows.count)
        panel.setFrame(frame,display:true)
        root.frame=NSRect(origin:.zero,size:frame.size)
        let above=frame.minY>=avatarPanel.frame.maxY
        toolbar.frame.origin.y=above ? 4 : frame.height-36
        toolbarFrame=toolbar.frame
        listScroll?.frame=NSRect(x:4,y:above ? 44 : 8,width:342,height:max(0,frame.height-44))
        mousePassthrough?.update()
    }
    private weak var toolbarView:NSVisualEffectView?
    private func refresh() {
        if interactionPreview {
            if feed == nil {
                let items=(1...5).map {i in ActivityItem(id:"preview-\(i)",version:1,sender:"演示提醒 \(i)",kind:i%2 == 0 ? "group":"private",phase:"仅供交互验证",status:"review",detail:"这是一条临时演示提醒。滚动可查看第4、5条；点击不会打开钉钉或发送消息。",text:"",target:"",profile:"")}
                let next=ActivityFeed(enabled:true,show_avatar:true,animate_avatar:true,total:5,items:items)
                feed=next;render(next)
            }
            reportReminderState("preview",visibleCount:feed?.items.filter {!visibility.isHidden($0.id)}.count ?? 0)
            return
        }
        guard !busy else {return};busy=true
        var request=URLRequest(url:URL(string:"http://127.0.0.1:8765/api/activity")!)
        request.timeoutInterval=3
        session.dataTask(with:request) { [weak self] data,response,_ in
            DispatchQueue.main.async {
                guard let self=self else {return};self.busy=false
                guard (response as? HTTPURLResponse)?.statusCode == 200,
                      let data=data,data.count<10_000_000,let next=try? JSONDecoder().decode(ActivityFeed.self,from:data) else {
                    self.avatarView.suspendAnimation();self.avatarPanel.orderOut(nil);self.panel.orderOut(nil);self.signature=Data();self.viewedTracker=ViewedReminderTracker();return
                }
                self.feed=next
                guard next.enabled else {self.avatarView.suspendAnimation();self.avatarPanel.orderOut(nil);self.panel.orderOut(nil);self.signature=Data();self.viewedTracker=ViewedReminderTracker();return}
                let readChanged=self.observeViewed(next)
                if data != self.signature || !self.visible || readChanged {
                    self.signature=data;self.render(next)
                }
            }
        }.resume()
    }
    private func observeViewed(_ next: ActivityFeed) -> Bool {
        let now=ProcessInfo.processInfo.systemUptime
        guard now>=restorePauseUntil,NSWorkspace.shared.frontmostApplication?.bundleIdentifier == "com.alibaba.DingTalkMac",
              let chat=currentChat() else {
            _=viewedTracker.observe(keys:[],context:"",now:now);return false
        }
        let matching=next.items.filter {item in
            !visibility.isHidden(item.id) &&
            reminderMessageVisible(kind:item.kind,sender:item.sender,text:item.text,title:chat.title,
                isGroup:chat.fingerprint.contains("归属于"),visible:chat.viewedMessages)
        }
        // Identical text across different accounts/conversations is ambiguous.
        guard Set(matching.map {$0.profile+":"+$0.target}).count == 1 else {
            _=viewedTracker.observe(keys:[],context:chat.fingerprint,now:now);return false
        }
        let ready=viewedTracker.observe(keys:Set(matching.map {$0.id}),context:chat.fingerprint,now:now)
        guard !ready.isEmpty else {return false}
        for item in matching where ready.contains(item.id) {visibility.markViewed(item.id)}
        saveVisibility()
        return true
    }
    // Diagnostic state contains only counts, never conversation content.
    private var lastReminderAction="none"
    private var reminderActionCount=0
    private func reportReminderState(_ event: String, visibleCount: Int) {
        var value: [String:Any] = ["event":event,"lastAction":lastReminderAction,
            "actionCount":reminderActionCount,"visibleCount":visibleCount,
            "hiddenCount":visibility.hidden.count,"viewedCount":visibility.viewed.count,"time":Date().timeIntervalSince1970]
        if interactionPreview {
            value["preview"]=true;value["doubleClicks"]=previewDoubleClicks;value["rowClicks"]=previewRowClicks
            value["avatarX"]=avatarPanel.frame.minX;value["avatarY"]=avatarPanel.frame.minY
            value["windowX"]=panel.frame.minX;value["windowY"]=panel.frame.minY
            value["scrollOffset"]=listScroll?.contentView.bounds.origin.y ?? 0
            value["ignoresMouseEvents"]=panel.ignoresMouseEvents
            let point=panel.convertPoint(fromScreen:NSEvent.mouseLocation)
            value["pointerInsideWindow"]=NSRect(origin:.zero,size:panel.frame.size).contains(point)
            value["pointerHitsVisibleShape"]=interactiveRegions().contains(point)
        }
        let directory=FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Application Support/DingCodeAssistant")
        guard let data=try? JSONSerialization.data(withJSONObject:value) else {return}
        try? data.write(to:directory.appendingPathComponent(interactionPreview ? "reminder-preview-diagnostics.json" : "reminder-diagnostics.json"),options:.atomic)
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
    private func interactiveRegions() -> AssistantMouseRegions {
        var shapes:[AssistantHitShape]=[]
        if let toolbar=toolbarFrame {shapes.append(AssistantHitShape(rect:toolbar,radius:16))}
        if let scroll=listScroll {
            let viewport=scroll.contentView.convert(scroll.contentView.bounds,to:nil)
            for row in activityRows {
                row.updateHoverState()
                if let close=row.closeButton,!close.isHidden {
                    shapes.append(AssistantHitShape(rect:close.convert(close.bounds,to:nil),radius:10,clip:viewport))
                }
                shapes.append(AssistantHitShape(rect:row.convert(row.bounds.insetBy(dx:1,dy:1),to:nil),radius:42,clip:viewport))
            }
            if let scroller=scroll.verticalScroller,!scroller.isHidden,scroller.alphaValue>0 {
                shapes.append(AssistantHitShape(rect:scroller.convert(scroller.bounds,to:nil),radius:4,clip:viewport))
            }
        }
        return AssistantMouseRegions(avatar:nil,card:nil,shapes:shapes)
    }
    private func render(_ next: ActivityFeed) {
        let items=next.items.filter {!visibility.isHidden($0.id)}
        avatarView.failed=items.contains {["failed","action_failed"].contains($0.status)}
        avatarView.configure(animations:next.animate_avatar ?? true,
            working:items.contains {$0.status == "analyzing" || $0.status == "action_running"},
            attention:items.contains {$0.phase == "需要介入"},
            ready:Set(items.filter {$0.status == "review"}.map {$0.id+":"+String($0.version)}))
        reportReminderState("render",visibleCount:items.count)
        let hiddenCount=next.items.filter {visibility.hidden.contains($0.id) && !visibility.viewed.contains($0.id)}.count
        let rows=collapsed ? 0 : min(3,items.count)
        if let scroll=listScroll {savedScroll=scroll.contentView.bounds.origin.y}
        listScroll=nil;activityRows=[];toolbarFrame=nil;toolbarView=nil
        if next.show_avatar {
            if !avatarPanel.isVisible {avatarPanel.orderFrontRegardless()}
        } else {
            avatarView.suspendAnimation();avatarPanel.orderOut(nil)
        }
        avatarView.menu=nil
        if items.isEmpty {
            panel.orderOut(nil);panel.contentView=nil
            let menu=NSMenu()
            if hiddenCount>0 {
                let restore=NSMenuItem(title:"恢复已隐藏的提醒",action:#selector(restoreReminders),keyEquivalent:"")
                restore.target=self;menu.addItem(restore)
            }
            avatarView.menu=menu
            return
        }
        let top=CGFloat(rows)*110+44
        let root=NSView(frame:NSRect(x:0,y:0,width:350,height:top))
        let toolbar=NSVisualEffectView(frame:NSRect(x:92,y:top-36,width:250,height:32))
        toolbar.material = .hudWindow;toolbar.blendingMode = .behindWindow;toolbar.state = .active
        toolbar.wantsLayer=true;toolbar.layer?.cornerRadius=16;toolbar.layer?.masksToBounds=true
        root.addSubview(toolbar);toolbarView=toolbar
        toolbar.addSubview(label("\(items.count) 条提醒",size:12,color:.secondaryLabelColor,frame:NSRect(x:12,y:6,width:72,height:20)))
        let toggle=NSButton(title:collapsed ? "展开" : "收起",target:self,action:#selector(toggle))
        toggle.bezelStyle = .inline;toggle.frame=NSRect(x:190,y:5,width:52,height:22)
        toolbar.addSubview(toggle)
        if !items.isEmpty {
            let clear=NSButton(title:"清空",target:self,action:#selector(clearReminders))
            clear.bezelStyle = .inline;clear.frame=NSRect(x:88,y:5,width:48,height:22)
            clear.toolTip="将当前全部提醒标记为已查看，恢复不会重新显示；保留后台任务和草稿";toolbar.addSubview(clear)
        }
        if hiddenCount>0 {
            let restore=NSButton(title:"恢复",target:self,action:#selector(restoreReminders))
            restore.bezelStyle = .inline;restore.frame=NSRect(x:138,y:5,width:48,height:22)
            restore.toolTip="恢复隐藏的 \(hiddenCount) 条提醒";toolbar.addSubview(restore)
        }
        if !collapsed && !items.isEmpty {
            let scroll=NSScrollView(frame:NSRect(x:4,y:8,width:342,height:CGFloat(rows)*110))
            scroll.drawsBackground=false;scroll.hasVerticalScroller=true;scroll.autohidesScrollers=true
            scroll.scrollerStyle = .overlay;scroll.borderType = .noBorder
            let document=ActivityDocument(frame:NSRect(x:0,y:0,width:342,height:CGFloat(items.count)*110))
            for (index,item) in items.enumerated() {
                let name=(item.kind == "group" ? "群提醒 · " : "私聊 · ")+item.sender
                let row=ActivityRow(frame:NSRect(x:6,y:CGFloat(index)*110+10,width:326,height:92))
                row.title="";row.isBordered=false;row.setButtonType(.momentaryChange)
                row.identifier=NSUserInterfaceItemIdentifier(item.id)
                row.target=self;row.action=#selector(openTask(_:))
                row.setAccessibilityLabel(name+"，"+item.phase+"，"+item.detail)
                row.toolTip="点击打开对应钉钉对话；不会采纳或发送\n"+item.detail
                row.addSubview(label(name,size:13,color:.labelColor,frame:NSRect(x:32,y:9,width:238,height:20)))
                let color: NSColor=item.status == "review" ? .systemGreen : item.phase == "需要介入" ? .systemOrange : .systemBlue
                row.addSubview(label(item.phase,size:11,color:color,frame:NSRect(x:32,y:30,width:238,height:18)))
                row.addSubview(label(item.detail,size:12,color:.secondaryLabelColor,frame:NSRect(x:32,y:49,width:238,height:36)))
                document.addSubview(row);activityRows.append(row)
                // Open stays inside; close overlaps the upper-left edge as an independent circle.
                let open=roundButton(symbol:"arrow.turn.down.left",label:"打开钉钉对话："+item.sender,
                    frame:NSRect(x:278,y:28,width:36,height:36),action:#selector(openTask(_:)))
                open.identifier=NSUserInterfaceItemIdentifier(item.id)
                open.toolTip="打开钉钉对话，不采纳、不发送";row.addSubview(open)
                let close=roundButton(symbol:"xmark",label:"隐藏提醒："+item.sender,
                    frame:reminderCloseFrame(row:row.frame),action:#selector(hideReminder(_:)))
                close.identifier=NSUserInterfaceItemIdentifier(item.id)
                close.contentTintColor=NSColor(calibratedWhite:0.12,alpha:1)
                close.image=NSImage(systemSymbolName:"xmark",accessibilityDescription:"隐藏提醒")?.withSymbolConfiguration(NSImage.SymbolConfiguration(pointSize:11,weight:.bold))
                close.layer?.backgroundColor=NSColor.white.withAlphaComponent(0.96).cgColor
                close.toolTip="隐藏这条消息的提醒，任务仍保留；新消息会正常提醒";document.addSubview(close);row.closeButton=close;close.isHidden=true
            }
            scroll.documentView=document;root.addSubview(scroll);listScroll=scroll
            scroll.contentView.scroll(to:NSPoint(x:0,y:min(savedScroll,max(0,document.frame.height-scroll.contentView.bounds.height))))
            scroll.reflectScrolledClipView(scroll.contentView)
        }
        panel.contentView=root
        layoutReminders()
        mousePassthrough?.regions=interactiveRegions()
        panel.orderFrontRegardless()
    }
    private func roundButton(symbol: String, label: String, frame: NSRect, action: Selector) -> NSButton {
        let button=NSButton(frame:frame)
        button.title="";button.isBordered=false;button.setButtonType(.momentaryChange)
        button.image=NSImage(systemSymbolName:symbol,accessibilityDescription:label)
        button.imagePosition = .imageOnly;button.contentTintColor = .secondaryLabelColor
        button.wantsLayer=true;button.layer?.cornerRadius=frame.width/2
        button.layer?.backgroundColor=NSColor.controlBackgroundColor.withAlphaComponent(0.85).cgColor
        button.target=self;button.action=action;button.setAccessibilityLabel(label)
        return button
    }
    @objc private func hideReminder(_ sender: NSButton) {
        guard let id=sender.identifier?.rawValue,let feed=feed,
              let item=feed.items.first(where:{$0.id == id}) else {return}
        lastReminderAction="hide";reminderActionCount+=1
        visibility.hide(item.id)
        saveVisibility()
        render(feed)
    }
    @objc private func clearReminders() {
        guard let feed=feed else {return}
        lastReminderAction="clear";reminderActionCount+=1
        visibility.markAllViewed(feed.items.map { $0.id })
        saveVisibility()
        render(feed)
    }
    @objc private func restoreReminders() {
        lastReminderAction="restore";reminderActionCount+=1
        collapsed=false;if !interactionPreview {UserDefaults.standard.set(false,forKey:"activityCollapsed")}
        restorePauseUntil=ProcessInfo.processInfo.systemUptime+30
        viewedTracker=ViewedReminderTracker()
        visibility.restoreHidden();saveVisibility()
        if let feed=feed {render(feed)}
    }
    @objc private func toggle() {
        collapsed.toggle();if !interactionPreview {UserDefaults.standard.set(collapsed,forKey:"activityCollapsed")}
        if let feed=feed {render(feed)}
    }
    @objc private func openTask(_ sender: NSButton) {
        if interactionPreview {previewRowClicks += 1;return}
        guard let id=sender.identifier?.rawValue,UUID(uuidString:id) != nil else {return}
        guard !navigating,let opened=feed?.items.first(where:{$0.id == id}) else {return};navigating=true
        if opened.status.hasPrefix("action_") {
            navigating=false
            NSWorkspace.shared.open(URL(string:"http://127.0.0.1:8765/#"+id)!)
            collapsed=true
            if let feed=feed {render(feed)}
            return
        }
        onPrepareNavigate?(id,opened.version)
        var request=URLRequest(url:URL(string:"http://127.0.0.1:8765/api/tasks/"+id+"/conversation")!)
        request.timeoutInterval=20
        session.dataTask(with:request) {[weak self] data,response,_ in
            let value=data.flatMap {try? JSONSerialization.jsonObject(with:$0) as? [String:Any]}
            DispatchQueue.main.async {
                guard let self=self else {return};self.navigating=false
                if (response as? HTTPURLResponse)?.statusCode == 200,
                   let raw=value?["url"] as? String,let url=URL(string:raw),
                   let parts=URLComponents(url:url,resolvingAgainstBaseURL:false),
                   parts.scheme == "dingtalk",parts.host == "dingtalkclient",parts.path == "/page/conversation",
                   parts.queryItems?.count == 1,parts.queryItems?.first?.name == "openConversationId",
                   NSWorkspace.shared.open(url) {
                    // Keep this message viewed across draft revisions; new messages have new IDs.
                    self.visibility.markViewed(id)
                    self.saveVisibility()
                    self.onNavigate?(ReplyNavigation(id:id,version:opened.version,kind:opened.kind,
                        target:opened.target,profile:opened.profile,title:value?["title"] as? String ?? ""))
                    self.collapsed=true
                    UserDefaults.standard.set(true,forKey:"activityCollapsed")
                    if let feed=self.feed {self.render(feed)}
                    return
                }
                let alert=NSAlert();alert.messageText="暂时无法打开钉钉对话"
                alert.informativeText=value?["error"] as? String ?? "请确认钉钉已登录后重试，也可以查看审核详情。"
                alert.addButton(withTitle:"知道了");alert.addButton(withTitle:"审核详情")
                if alert.runModal() == .alertSecondButtonReturn {
                    NSWorkspace.shared.open(URL(string:"http://127.0.0.1:8765/#"+id)!)
                }
            }
        }.resume()
    }
}
