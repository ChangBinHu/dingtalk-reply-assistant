import AppKit
import ApplicationServices

let dingBundle = "com.alibaba.DingTalkMac"
func attribute(_ element: AXUIElement, _ name: String) -> CFTypeRef? {
    var value: CFTypeRef?
    guard AXUIElementCopyAttributeValue(element, name as CFString, &value) == .success else { return nil }
    return value
}
func string(_ element: AXUIElement, _ name: String) -> String {
    attribute(element, name) as? String ?? ""
}
func children(_ element: AXUIElement) -> [AXUIElement] {
    attribute(element, kAXChildrenAttribute) as? [AXUIElement] ?? []
}
func elementAttribute(_ element: AXUIElement, _ name: String) -> AXUIElement? {
    guard let value = attribute(element, name), CFGetTypeID(value) == AXUIElementGetTypeID() else { return nil }
    return (value as! AXUIElement)
}
func frame(_ element: AXUIElement) -> CGRect? {
    guard let p = attribute(element, kAXPositionAttribute), CFGetTypeID(p) == AXValueGetTypeID(),
          let s = attribute(element, kAXSizeAttribute), CFGetTypeID(s) == AXValueGetTypeID() else { return nil }
    var point = CGPoint.zero, size = CGSize.zero
    guard AXValueGetValue(p as! AXValue, .cgPoint, &point), AXValueGetValue(s as! AXValue, .cgSize, &size),
          size.width > 30, size.height > 10 else { return nil }
    return CGRect(origin:point,size:size)
}
func walk(_ element: AXUIElement, depth: Int = 0, budget: inout Int, visit: (AXUIElement) -> Void) {
    guard depth < 18, budget > 0 else { return }; budget -= 1
    let role = string(element,kAXRoleAttribute)
    if ["AXRow", "AXMenuBar", "AXMenu"].contains(role) { return }
    visit(element)
    for child in children(element) { walk(child, depth:depth+1, budget:&budget, visit:visit) }
}
struct ChatSnapshot {
    let title: String
    let fingerprint: String
    let editor: AXUIElement
    let window: AXUIElement
    let rect: CGRect
    let input: String
    let messages: [String]
    let viewedMessages: [String]
    func same(as other: ChatSnapshot) -> Bool {
        fingerprint == other.fingerprint && CFEqual(window, other.window) && CFEqual(editor, other.editor)
    }
}
func currentChat() -> ChatSnapshot? {
    guard AXIsProcessTrusted(), let app = NSRunningApplication.runningApplications(withBundleIdentifier:dingBundle).first else { return nil }
    let root = AXUIElementCreateApplication(app.processIdentifier)
    AXUIElementSetMessagingTimeout(root, 0.3)
    guard let window = elementAttribute(root,kAXFocusedWindowAttribute),
          (attribute(window,kAXMinimizedAttribute) as? Bool) != true else { return nil }
    var splits: [AXUIElement] = [], budget = 2500
    walk(window,budget:&budget) { node in
        if string(node,kAXIdentifierAttribute) == "ChatSplitView" { splits.append(node) }
    }
    guard splits.count == 1 else { return nil }
    // These identifiers were verified on this Mac's DingTalk; unknown layouts fail closed.
    let headers = children(splits[0]).filter { string($0,kAXRoleAttribute) == "AXStaticText" }
    let titles = headers.filter { string($0,kAXIdentifierAttribute) == "_NS:142" }
    let identities = headers.filter { string($0,kAXIdentifierAttribute) == "_NS:191" }
    guard titles.count == 1, identities.count == 1 else { return nil }
    let title = string(titles[0],kAXValueAttribute), identity = string(identities[0],kAXValueAttribute)
    guard !title.isEmpty, !identity.isEmpty else { return nil }
    var editors: [AXUIElement] = [], messages: [String] = [], viewedMessages: [String] = []; budget = 1800
    walk(splits[0],budget:&budget) { node in
        guard string(node,kAXRoleAttribute) == "AXTextArea" else { return }
        var writable: DarwinBoolean = false
        guard AXUIElementIsAttributeSettable(node,kAXValueAttribute as CFString,&writable) == .success else { return }
        if writable.boolValue { editors.append(node) }
        else if let value = attribute(node,kAXValueAttribute) as? String {
            messages.append(value)
            if let messageRect=frame(node) {
                var parent=elementAttribute(node,kAXParentAttribute)
                for _ in 0..<12 {
                    guard let p=parent else {break}
                    if string(p,kAXRoleAttribute) == "AXScrollArea" {
                        if let viewport=frame(p),viewport.contains(messageRect),messageRect.height>0 {viewedMessages.append(value)}
                        break
                    }
                    parent=elementAttribute(p,kAXParentAttribute)
                }
            }
        }
    }
    guard editors.count == 1, let rect = frame(editors[0]),
          let input = attribute(editors[0],kAXValueAttribute) as? String else { return nil }
    return ChatSnapshot(title:title,fingerprint:title+"\n"+identity,editor:editors[0],window:window,rect:rect,input:input,messages:messages,viewedMessages:viewedMessages)
}

class SuggestionPanel: NSPanel {
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
}

class SuggestionDocument: NSView {
    override var isFlipped: Bool {true}
    override var acceptsFirstResponder: Bool {false}
}

class FloatingAssistant: NSObject, NSApplicationDelegate {
    let panel = SuggestionPanel(contentRect:NSRect(x:0,y:0,width:490,height:116),
                                styleMask:[.borderless,.nonactivatingPanel],backing:.buffered,defer:false)
    let actionPanel = SuggestionPanel(contentRect:NSRect(x:0,y:0,width:230,height:22),
                                      styleMask:[.borderless,.nonactivatingPanel],backing:.buffered,defer:false)
    let suggestion = NSTextField(wrappingLabelWithString:"")
    let suggestionScroll = NSScrollView()
    let suggestionDocument = SuggestionDocument()
    let expand = NSButton(title:"查看完整建议",target:nil,action:nil)
    var expanded = false
    var expansionPreference: Bool?
    var validation: [String:Any] = [:]
    let adopt = NSButton(title:"采纳到输入框",target:nil,action:nil)
    var statusItem: NSStatusItem!
    var timer: Timer?
    var keyTap: CFMachPort?
    var keySource: CFRunLoopSource?
    var enterGestures: [Int64:EnterAdoptionGesture] = [:]
    var eventMonitor: Any?
    var localEventMonitor: Any?
    var activationObserver: NSObjectProtocol?
    var suppressedChat: String?
    var lastChat: String?
    var lastFetch = Date.distantPast
    var snapshot: ChatSnapshot?
    var task: ReplyTask?
    var preview = false
    var epoch = 0
    var busy = false
    var adoptionPending = false
    var adopted = Set<String>()
    var status = "等待钉钉聊天窗口"
    var displayPrefetch:DisplayPrefetch?
    var prefetchGeneration=0
    var pendingPrefetch:String?
    var navigationStarted:Double?
    var navigationLatency:Double?
    var navigation: ReplyNavigation?
    var navigationFingerprint: String?
    var checkedReplyContext:ReplyCheckContext?
    var verifiedReplyContext:ReplyCheckContext?
    let desktopAssistant = DesktopAssistant()
    let session = URLSession(configuration:.ephemeral)
    var backend:BackendLauncher?
    var backendReady=true
    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.accessory)
        if let resources=Bundle.main.resourceURL {
            let executable=resources.appendingPathComponent("backend/DingCodeBackend")
            if FileManager.default.isExecutableFile(atPath:executable.path) {
                backendReady=false
                let state=FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/DingCodeAssistant")
                let firstRun = !FileManager.default.fileExists(atPath:state.appendingPathComponent("config.json").path)
                backend=BackendLauncher(executable:executable,stateDirectory:state)
                backend?.start {[weak self] result in
                    guard let self=self else {return}
                    switch result {
                    case .success:
                        self.backendReady=true
                        self.desktopAssistant.start()
                        if firstRun {NSWorkspace.shared.open(URL(string:"http://127.0.0.1:8765/#setup")!)}
                    case .failure(let error):
                        let alert=NSAlert();alert.messageText="钉小助后台未启动"
                        alert.informativeText=error.localizedDescription;alert.runModal()
                    }
                }
            }
        }
        desktopAssistant.onPrepareNavigate = {[weak self] id,version in
            self?.prepareDisplay(id:id,version:version)
        }
        desktopAssistant.onNavigate = {[weak self] link in
            guard let self=self else {return}
            self.clear("正在定位对应会话草稿")
            self.navigation=link;self.navigationFingerprint=nil
            self.checkedReplyContext=nil;self.verifiedReplyContext=nil
            self.suppressedChat=nil;self.lastFetch=Date.distantPast
            self.tick()
        }
        if backend == nil {desktopAssistant.start()}
        statusItem = NSStatusBar.system.statusItem(withLength:NSStatusItem.variableLength)
        statusItem.button?.title = "钉小助"
        let menu = NSMenu()
        for (title, action) in [("查看状态",#selector(showStatus)),("收起当前建议",#selector(hideSuggestion)),("预览灰色建议（不填入）",#selector(togglePreview)),("授权辅助功能",#selector(permission)),("打开审核页面",#selector(openReview)),("安装与配置指南",#selector(openSetup)),("打开后台日志",#selector(openBackendLog)),("退出钉小助",#selector(quit))] {
            let item = NSMenuItem(title:title,action:action,keyEquivalent:"");item.target=self;menu.addItem(item)
        }
        statusItem.menu = menu
        panel.title = "DingCode inline suggestion"
        actionPanel.title = "DingCode inline adoption"
        for layer in [panel,actionPanel] {
            layer.level = .floating;layer.hasShadow=false;layer.isOpaque=false
            layer.backgroundColor = .clear;layer.hidesOnDeactivate=false
            layer.collectionBehavior = [.canJoinAllSpaces,.fullScreenAuxiliary]
        }
        panel.ignoresMouseEvents=true
        suggestion.isEditable=false;suggestion.isSelectable=false
        suggestion.isBordered=false;suggestion.drawsBackground=false
        suggestion.textColor = .placeholderTextColor;suggestion.font = .systemFont(ofSize:14)
        suggestion.maximumNumberOfLines=0;suggestion.lineBreakMode = .byWordWrapping
        suggestionScroll.drawsBackground=false;suggestionScroll.borderType = .noBorder
        suggestionScroll.hasHorizontalScroller=false;suggestionScroll.autohidesScrollers=false
        suggestionScroll.scrollerStyle = .legacy
        suggestionScroll.documentView=suggestionDocument
        suggestionDocument.addSubview(suggestion)
        panel.contentView?.addSubview(suggestionScroll)
        expand.bezelStyle = .inline;expand.font = .systemFont(ofSize:11)
        expand.target=self;expand.action=#selector(toggleExpanded)
        expand.toolTip="在输入框内滚动查看全文；继续打字会自动退出"
        actionPanel.contentView?.addSubview(expand)
        adopt.frame=NSRect(x:0,y:0,width:230,height:22)
        adopt.bezelStyle = .inline;adopt.font = .systemFont(ofSize:11)
        adopt.contentTintColor = .secondaryLabelColor
        adopt.target=self;adopt.action=#selector(accept)
        actionPanel.contentView?.addSubview(adopt)
        installEnterTap()
        // Only typing is observed. Mouse movement, clicks and scrolling never clear suggestions.
        eventMonitor=NSEvent.addGlobalMonitorForEvents(matching:.keyDown) { [weak self] event in
            self?.observeInteraction(event)
        }
        localEventMonitor=NSEvent.addLocalMonitorForEvents(matching:.keyDown) { [weak self] event in
            self?.observeInteraction(event);return event
        }
        activationObserver=NSWorkspace.shared.notificationCenter.addObserver(forName:NSWorkspace.didActivateApplicationNotification,object:nil,queue:.main) { [weak self] _ in
            guard let self=self else {return}
            if !self.foregroundAllowed() {self.clear("切到钉钉聊天窗口后显示建议")}
        }
        timer=Timer.scheduledTimer(withTimeInterval:0.3,repeats:true) { [weak self] _ in self?.tick() }
        tick()
    }
    func installEnterTap() {
        let mask=(CGEventMask(1) << CGEventType.keyDown.rawValue) | (CGEventMask(1) << CGEventType.keyUp.rawValue)
        keyTap=CGEvent.tapCreate(tap:.cgSessionEventTap,place:.headInsertEventTap,options:.defaultTap,
            eventsOfInterest:mask,callback:{ _, type, event, context in
                guard let context=context else {return Unmanaged.passUnretained(event)}
                let owner=Unmanaged<FloatingAssistant>.fromOpaque(context).takeUnretainedValue()
                return owner.handleKey(type,event) ? nil : Unmanaged.passUnretained(event)
            },userInfo:Unmanaged.passUnretained(self).toOpaque())
        if let tap=keyTap {
            keySource=CFMachPortCreateRunLoopSource(kCFAllocatorDefault,tap,0)
            CFRunLoopAddSource(CFRunLoopGetMain(),keySource,.commonModes)
            CGEvent.tapEnable(tap:tap,enable:true)
        }
    }
    var enterAvailable: Bool {
        guard let tap=keyTap else {return false}
        return CGEvent.tapIsEnabled(tap:tap)
    }
    func focusedEmptyEditor() -> Bool {
        guard let chat=snapshot,
              let app=NSRunningApplication.runningApplications(withBundleIdentifier:dingBundle).first else {return false}
        let root=AXUIElementCreateApplication(app.processIdentifier)
        AXUIElementSetMessagingTimeout(root,0.05)
        guard let focused=elementAttribute(root,kAXFocusedUIElementAttribute),CFEqual(focused,chat.editor),
              let value=attribute(focused,kAXValueAttribute) as? String else {return false}
        return value.isEmpty
    }
    // Runs on the main run loop. Only the first eligible Enter is consumed;
    // a later independent Enter after filling is handled by DingTalk itself.
    func handleKey(_ type: CGEventType, _ event: CGEvent) -> Bool {
        if type == .tapDisabledByTimeout || type == .tapDisabledByUserInput {
            clear("回车采纳已暂停，请使用采纳按钮")
            if let tap=keyTap {CGEvent.tapEnable(tap:tap,enable:true)}
            return false
        }
        let key=event.getIntegerValueField(.keyboardEventKeycode)
        let isReturn=key == 36 || key == 76
        guard NSWorkspace.shared.frontmostApplication?.bundleIdentifier == dingBundle else {
            if type == .keyUp {enterGestures[key]=nil}
            return false
        }
        guard isReturn else {
            if type == .keyDown, let observed=NSEvent(cgEvent:event) {observeInteraction(observed)}
            return false
        }
        let plain=event.flags.intersection([.maskCommand,.maskControl,.maskAlternate,.maskShift]).isEmpty
        let eligible=type == .keyDown && plain && panel.isVisible && !preview && adopt.isEnabled && task != nil && focusedEmptyEditor()
        var gesture=enterGestures[key] ?? EnterAdoptionGesture()
        let decision=gesture.handle(down:type == .keyDown,
            repeatKey:event.getIntegerValueField(.keyboardEventAutorepeat) != 0,
            eligible:eligible,pending:adoptionPending,plain:plain)
        enterGestures[key]=gesture
        if decision == .adopt {validation["enterConsumed"]=true;adoptDraft(source:"enter")}
        if decision == .pass, type == .keyDown, let observed=NSEvent(cgEvent:event) {observeInteraction(observed)}
        return decision != .pass
    }
    @objc func toggleExpanded() {
        guard !adoptionPending, let before=snapshot,let now=currentChat(),
              now.same(as:before),now.input.isEmpty else {clear("会话或输入内容已变化");return}
        expansionPreference = !expanded
        expanded.toggle()
        suggestionScroll.contentView.scroll(to:.zero)
        guard position(now) else {clear("输入框可见空间不足");return}
        report()
    }
    func observeInteraction(_ event: NSEvent) {
        guard event.type == .keyDown, panel.isVisible, let chat=snapshot, foregroundAllowed(),
              shouldHideForTyping(focusedEditor:focusedEmptyEditor(),characters:event.characters,
                                  commandOrControl:!event.modifierFlags.intersection([.command,.control]).isEmpty) else {return}
        if expanded {validation["typingClosedExpanded"]=true}
        suppressedChat=chat.fingerprint
        clear("开始输入，已隐藏灰色建议；不会接管键盘")
    }
    func applicationWillTerminate(_ notification: Notification) {
        if let tap=keyTap {CGEvent.tapEnable(tap:tap,enable:false);CFMachPortInvalidate(tap)}
        if let source=keySource {CFRunLoopRemoveSource(CFRunLoopGetMain(),source,.commonModes)}
        if let eventMonitor=eventMonitor {NSEvent.removeMonitor(eventMonitor)}
        if let localEventMonitor=localEventMonitor {NSEvent.removeMonitor(localEventMonitor)}
        if let activationObserver=activationObserver {NSWorkspace.shared.notificationCenter.removeObserver(activationObserver)}
    }
    @objc func permission() {
        let options=[kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String:true] as CFDictionary
        _ = AXIsProcessTrustedWithOptions(options)
        NSWorkspace.shared.open(URL(string:"x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility")!)
    }
    @objc func hideSuggestion() {
        if let task=task {adopted.insert(task.id+":"+String(task.version))}
        suppressedChat=snapshot?.fingerprint;preview=false;clear("建议已收起")
    }
    @objc func togglePreview() {preview.toggle();suppressedChat=nil;clear("预览模式已切换");tick()}
    func report() {
        let directory=FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/DingCodeAssistant")
        let scrollOffset=suggestionScroll.contentView.bounds.origin.y
        let documentHeight=suggestionDocument.frame.height
        let viewportHeight=suggestionScroll.contentView.bounds.height
        if expanded && documentHeight > viewportHeight+1 && scrollOffset+viewportHeight >= documentHeight-2 {
            validation["scrolledToBottom"]=true
        }
        let value:[String:Any] = ["navigationDisplaySeconds":navigationLatency ?? -1,"scrollOffset":scrollOffset,"documentHeight":documentHeight,"viewportHeight":viewportHeight,"validation":validation,"desktopAssistantVisible":desktopAssistant.visible,"status":status,"trusted":AXIsProcessTrusted(),"panelVisible":panel.isVisible,"actionVisible":actionPanel.isVisible,"textClickThrough":panel.ignoresMouseEvents,"layout":"inline","enterAdoptionAvailable":enterAvailable,"expanded":expanded,"preview":preview]
        if let data=try? JSONSerialization.data(withJSONObject:value,options:[.sortedKeys]) {
            let path=directory.appendingPathComponent("floating-status.json")
            try? data.write(to:path,options:.atomic)
            try? FileManager.default.setAttributes([.posixPermissions:0o600],ofItemAtPath:path.path)
        }
    }
    @objc func openReview() {if backendReady {NSWorkspace.shared.open(URL(string:"http://127.0.0.1:8765")!)}}
    @objc func openSetup() {if backendReady {NSWorkspace.shared.open(URL(string:"http://127.0.0.1:8765/#setup")!)}}
    @objc func openBackendLog() {
        NSWorkspace.shared.open(FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/DingCodeAssistant/app-backend.log"))
    }
    func applicationShouldTerminate(_ sender:NSApplication)->NSApplication.TerminateReply {
        guard let backend=backend,backend.isRunning else {return .terminateNow}
        backend.stop {sender.reply(toApplicationShouldTerminate:true)}
        return .terminateLater
    }
    @objc func quit() {NSApp.terminate(nil)}
    @objc func showStatus() {
        let alert=NSAlert();alert.messageText="钉小助";alert.informativeText=status+"\n灰色建议在匹配的私聊或从提醒进入的群聊显示。采纳只填字，不发送。";alert.runModal()
    }
    func clear(_ reason: String) {
        epoch += 1
        expanded=false;expansionPreference=nil;panel.ignoresMouseEvents=true
        suggestionScroll.contentView.scroll(to:.zero)
        status=reason;statusItem.button?.toolTip=reason;panel.orderOut(nil);actionPanel.orderOut(nil)
        snapshot=nil;task=nil;adopt.isEnabled=false;report()
    }
    func foregroundAllowed() -> Bool {
        allowedForeground(NSWorkspace.shared.frontmostApplication?.bundleIdentifier,
                          ownBundle:Bundle.main.bundleIdentifier, hasPanel:panel.isVisible && snapshot != nil)
    }
    func prepareDisplay(id:String,version:Int) {
        prefetchGeneration+=1
        let generation=prefetchGeneration
        displayPrefetch=nil;pendingPrefetch=id+":"+String(version)
        navigationStarted=ProcessInfo.processInfo.systemUptime;navigationLatency=nil
        request("/api/tasks/"+id) {[weak self] data in
            guard let self=self,self.prefetchGeneration == generation else {return}
            guard let data=data,let full=try? JSONDecoder().decode(ReplyTask.self,from:data),
                  full.version == version,full.status == "review" else {self.pendingPrefetch=nil;return}
            self.reconcileReply(full,display:true) {result in
                guard self.prefetchGeneration == generation else {return}
                self.pendingPrefetch=nil
                if let result=result {self.displayPrefetch=DisplayPrefetch(reply:result,completedAt:ProcessInfo.processInfo.systemUptime)}
                self.lastFetch=Date.distantPast;self.tick()
            }
        }
    }
    func tick() {
        guard backendReady else {clear("等待本机后台启动");return}
        guard AXIsProcessTrusted() else {clear("需要辅助功能权限：点击菜单中的授权辅助功能");return}
        guard foregroundAllowed() else {clear("切到钉钉聊天窗口后显示建议");return}
        guard let chat=currentChat() else {clear("未识别到支持的聊天标题和输入框");return}
        if let fingerprint=navigationFingerprint,fingerprint != chat.fingerprint {
            navigation=nil;navigationFingerprint=nil
        }
        if navigation?.title == chat.title {navigationFingerprint=chat.fingerprint}
        if lastChat != chat.fingerprint {
            suppressedChat=nil;lastChat=chat.fingerprint
            checkedReplyContext=nil;verifiedReplyContext=nil
        }
        guard suppressedChat != chat.fingerprint else {clear("当前会话已开始编辑或收起建议，切换会话后恢复");return}
        guard chat.input.isEmpty else {clear("输入框已有文字，保留原内容，不覆盖");return}
        if preview {
            task=nil;snapshot=chat;adopt.isEnabled=false
            suggestion.stringValue="这里会灰色展示整理好的回复建议。正式建议生成后，核对当前会话与原消息，再点击采纳；最后由你在钉钉手动发送。"
            adopt.title="预览模式不能采纳"
            guard position(chat) else {clear("输入框可见空间不足，灰色建议已隐藏");return};panel.orderFrontRegardless();actionPanel.orderFrontRegardless();status="样式预览，不读取或填入草稿";report();return
        }
        if let previous=snapshot, !chat.same(as:previous) || chat.messages != previous.messages {
            clear("聊天内容已变化，正在重新核对回复状态")
        }
        if panel.isVisible && !position(chat) {clear("输入框可见空间不足，灰色建议已隐藏");return}
        guard !busy && !adoptionPending && Date().timeIntervalSince(lastFetch)>=1 else {return}
        busy=true;lastFetch=Date()
        let requestedEpoch=epoch
        request("/api/tasks") { [weak self] data in
            guard let self=self else{return}
            guard self.epoch == requestedEpoch else {self.busy=false;return}
            guard let data=data, let tasks=try? JSONDecoder().decode([ReplyTask].self,from:data),
                  let latest=currentChat(),latest.same(as:chat),latest.input.isEmpty,
                  self.foregroundAllowed() else {
                self.busy=false;self.clear("无法获取草稿或当前会话已变化");return
            }
            let matches=self.matchingTasks(tasks,chat:chat).filter { !self.adopted.contains($0.id+":"+String($0.version)) }
            if matches.isEmpty,chat.fingerprint.contains("归属于"),
               let candidate=groupRecoveryCandidates(tasks.filter { !self.adopted.contains($0.id+":"+String($0.version)) },visible:chat.messages).first {
                self.status="正在核对当前群对应的回复草稿";self.report()
                self.request("/api/tasks/"+candidate.id+"/conversation") { data in
                    self.busy=false
                    guard self.epoch == requestedEpoch else {return}
                    guard let data=data,
                          let value=(try? JSONSerialization.jsonObject(with:data)) as? [String:Any],
                          value["title"] as? String == chat.title,
                          let raw=value["url"] as? String,let parts=URLComponents(string:raw),
                          parts.scheme == "dingtalk",parts.host == "dingtalkclient",parts.path == "/page/conversation",
                          parts.queryItems?.count == 1,parts.queryItems?.first?.name == "openConversationId",
                          parts.queryItems?.first?.value == candidate.target,
                          let now=currentChat(),now.same(as:chat),now.input.isEmpty,self.foregroundAllowed() else {
                        self.clear("当前群与草稿目标未通过核对，未显示建议");return
                    }
                    self.navigation=ReplyNavigation(id:candidate.id,version:candidate.version,kind:candidate.kind,
                        target:candidate.target,profile:candidate.profile,title:now.title)
                    self.navigationFingerprint=now.fingerprint
                    self.lastFetch=Date.distantPast
                }
                return
            }
            guard let selected=matches.first else {self.busy=false;self.clear("当前会话没有唯一且可核对的草稿（需完整原消息匹配）");return}
            let context=ReplyCheckContext(task:selected,chat:chat.fingerprint,messages:chat.messages)
            if self.pendingPrefetch == selected.id+":"+String(selected.version) {
                self.busy=false;self.status="正在预取并核对对应草稿";self.report();return
            }
            if let prefetched=self.displayPrefetch,
               prefetched.matches(selected,now:ProcessInfo.processInfo.systemUptime) {
                self.checkedReplyContext=context;self.verifiedReplyContext=context
                self.displayPrefetch=nil
            }
            if self.checkedReplyContext != context {
                self.checkedReplyContext=context;self.verifiedReplyContext=nil
                self.task=nil;self.snapshot=chat;self.adopt.isEnabled=false
                self.panel.orderOut(nil);self.actionPanel.orderOut(nil)
                self.status="正在核对消息是否已经回复";self.report()
                self.reconcileReply(selected,display:true) { result in
                    self.busy=false
                    guard self.epoch == requestedEpoch,let now=currentChat(),now.same(as:chat),
                          now.messages == chat.messages,self.foregroundAllowed() else {
                        if self.checkedReplyContext == context {self.checkedReplyContext=nil}
                        return
                    }
                    guard let result=result,result.verified,result.task.status == "review",
                          result.task.version == selected.version else {
                        self.clear(result?.task.status == "resolved" ? "该消息已处理，旧建议已收起" : "暂时无法核对回复状态；切换会话后重试")
                        return
                    }
                    self.verifiedReplyContext=context;self.lastFetch=Date.distantPast;self.tick()
                }
                return
            }
            guard self.verifiedReplyContext == context else {
                self.busy=false;self.clear("回复状态尚未通过核对；切换会话后重试");return
            }
            self.request("/api/tasks/"+selected.id) { data in
                self.busy=false
                guard self.epoch == requestedEpoch else {return}
                guard let data=data,let full=try? JSONDecoder().decode(ReplyTask.self,from:data),
                      full.status == "review",full.version == selected.version,
                      let draft=full.draft,!draft.isEmpty,
                      let now=currentChat(),now.same(as:chat),now.input.isEmpty,now.messages == chat.messages,
                      self.foregroundAllowed(), self.matchingTasks([full],chat:now).count == 1 else {self.clear("草稿或当前会话已变化，重新匹配中");return}
                if self.task?.id != full.id || self.task?.version != full.version || self.task?.draft != full.draft {
                    self.expanded=false;self.expansionPreference=nil;self.suggestionScroll.contentView.scroll(to:.zero)
                }
                self.task=full;self.snapshot=now
                self.suggestion.stringValue=draft;self.adopt.title=(self.enterAvailable ? "↵ " : "")+"采纳到\(now.title)的输入框"
                self.adopt.toolTip="完整建议（采纳仅填入，不发送）：\n"+draft
                self.adopt.isEnabled = !self.adoptionPending;guard self.position(now) else {self.clear("输入框可见空间不足，灰色建议已隐藏");return};self.panel.orderFrontRegardless();self.actionPanel.orderFrontRegardless()
                if self.navigationLatency == nil,let started=self.navigationStarted,
                   self.navigation?.id == full.id {
                    self.navigationLatency=ProcessInfo.processInfo.systemUptime-started
                }
                self.status="已匹配会话草稿与空输入框；采纳仅填入文字";self.report()
            }
        }
    }
    func matchingTasks(_ tasks: [ReplyTask], chat: ChatSnapshot) -> [ReplyTask] {
        let images=imageNavigationCandidates(tasks,navigation:navigation,title:chat.title,
            isGroup:chat.fingerprint.contains("归属于"),visible:chat.messages)
        if !images.isEmpty {return images}
        if chat.fingerprint.contains("归属于") {
            if let link=navigation {
                let bound=tasks.first {$0.id == link.id}
                let original=normalizedGroupMessage(bound?.text ?? "")
                validation["groupMatch"]=["navigation":true,"title":link.title == chat.title,
                    "task":bound != nil,"version":bound?.version == link.version,
                    "profile":bound?.profile == link.profile,"target":bound?.target == link.target,
                    "originalLength":original.count,
                    "messageLengths":chat.messages.map {normalizedGroupMessage($0).count},
                    "originalMatch":chat.messages.contains {groupMessageMatches(bound?.text ?? "",$0)}]
            } else {validation["groupMatch"]=["navigation":false]}
            return groupCandidates(tasks,navigation:navigation,title:chat.title,isGroup:true,visible:chat.messages)
        }
        return candidates(tasks,title:chat.title,visible:chat.messages)
    }
    @discardableResult func position(_ chat: ChatSnapshot) -> Bool {
        let primaryHeight=NSScreen.screens.first?.frame.height ?? 0
        let editor=NSRect(x:chat.rect.minX,y:primaryHeight-chat.rect.maxY,width:chat.rect.width,height:chat.rect.height)
        guard let screen=NSScreen.screens.first(where: { $0.frame.intersects(editor) })?.visibleFrame,
              let layout=inlineSuggestionLayout(editor:editor,screen:screen) else {return false}
        panel.setFrame(layout.text,display:true)
        suggestionScroll.frame=NSRect(origin:.zero,size:layout.text.size)
        // Measure all text, reserving the scrollbar width even before expansion.
        let textWidth=max(1,layout.text.width-18)
        let textHeight=ceil(suggestion.cell?.cellSize(forBounds:NSRect(x:0,y:0,width:textWidth,height:1000000)).height ?? 0)+4
        let overflow=suggestionOverflows(contentHeight:textHeight,viewportHeight:layout.text.height)
        expanded=shouldExpandSuggestion(overflow:overflow,preference:expansionPreference)
        suggestionScroll.hasVerticalScroller=expanded
        suggestionScroll.tile()
        let oldOffset=suggestionScroll.contentView.bounds.origin.y
        suggestionDocument.frame=NSRect(x:0,y:0,width:suggestionScroll.contentSize.width,height:max(textHeight,layout.text.height))
        suggestion.frame=NSRect(x:0,y:0,width:textWidth,height:textHeight)
        suggestionScroll.contentView.scroll(to:NSPoint(x:0,y:expanded ? min(oldOffset,max(0,textHeight-layout.text.height)) : 0))
        suggestionScroll.reflectScrolledClipView(suggestionScroll.contentView)
        panel.ignoresMouseEvents = !expanded
        expand.isHidden = !overflow
        expand.title=expanded ? "收起完整建议" : "查看完整建议"
        expand.isEnabled = !adoptionPending
        actionPanel.setFrame(layout.action,display:true)
        let expandWidth: CGFloat=overflow ? 108 : 0
        expand.frame=NSRect(x:0,y:0,width:expandWidth,height:layout.action.height)
        adopt.frame=NSRect(x:expandWidth,y:0,width:layout.action.width-expandWidth,height:layout.action.height)
        if !preview {
            adopt.title=(enterAvailable ? "↵ " : "")+(adopt.frame.width < 170 ? "采纳" : "采纳到\(chat.title)的输入框")
        }
        return true
    }
    func request(_ path: String, completion:@escaping(Data?)->Void) {
        var request=URLRequest(url:URL(string:"http://127.0.0.1:8765"+path)!);request.timeoutInterval=4
        session.dataTask(with:request) { data,response,_ in
            let valid=(response as? HTTPURLResponse)?.statusCode == 200 && (data?.count ?? 0)<4_000_000
            DispatchQueue.main.async {completion(valid ? data:nil)}
        }.resume()
    }
    func reconcileReply(_ task:ReplyTask,display:Bool=false,completion:@escaping(CheckedReply?)->Void) {
        request("/api/state") { [weak self] data in
            guard let self=self,let data=data,
                  let state=(try? JSONSerialization.jsonObject(with:data)) as? [String:Any],
                  let token=state["token"] as? String else {completion(nil);return}
            var request=URLRequest(url:URL(string:"http://127.0.0.1:8765/api/tasks/"+task.id+"/reconcile")!)
            request.httpMethod="POST";request.timeoutInterval=90
            request.setValue("application/json",forHTTPHeaderField:"Content-Type")
            request.setValue(token,forHTTPHeaderField:"X-Assistant-Token")
            request.httpBody=try? JSONSerialization.data(withJSONObject:["version":task.version,"purpose":display ? "display" : "adopt"])
            self.session.dataTask(with:request) {data,response,_ in
                let valid=(response as? HTTPURLResponse)?.statusCode == 200 && (data?.count ?? 0)<4_000_000
                let checked=valid ? data.flatMap {try? JSONDecoder().decode(CheckedReply.self,from:$0)} : nil
                DispatchQueue.main.async {completion(checked)}
            }.resume()
        }
    }
    @objc func accept() {adoptDraft(source:"button")}
    func adoptDraft(source: String) {
        guard !adoptionPending, !preview, adopt.isEnabled, let before=snapshot,let expected=task else {return}
        let approvedEpoch = epoch
        // The named button or consumed Enter confirms this draft and destination.
        adoptionPending=true;adopt.isEnabled=false
        reconcileReply(expected) { [weak self] result in
            guard let self=self else {return}
            defer {self.adoptionPending=false}
            guard self.epoch == approvedEpoch,let result=result,result.verified else {
                self.clear("采纳已取消：无法核对最新回复状态");return
            }
            let fresh=result.task
            guard
                  let now=currentChat(),let draft=fresh.draft,!draft.isEmpty,
                  now.messages == before.messages,
                  mayAdopt(sameConversation:now.same(as:before),sameEditor:CFEqual(now.editor,before.editor),
                           empty:now.input.isEmpty,confirmed:true,
                           frontmost:self.foregroundAllowed(),
                           versionMatches:fresh.id == expected.id && fresh.target == expected.target && fresh.profile == expected.profile && fresh.version == expected.version && fresh.status == "review" && fresh.draft == expected.draft),
                  self.matchingTasks([fresh],chat:now).count == 1 else {
                self.clear("采纳已取消：会话、输入内容或草稿发生变化");return
            }
            // Direct AX assignment only. No clipboard, keystrokes, Enter, or send endpoint.
            let writeResult=AXUIElementSetAttributeValue(now.editor,kAXValueAttribute as CFString,draft as CFString)
            if writeResult == .success && string(now.editor,kAXValueAttribute) == draft {
                self.validation["adoptionSource"]=source
                self.validation["filledTextVerified"]=true
                self.validation["filledCharacterCount"]=draft.count
                self.adopted.insert(fresh.id+":"+String(fresh.version))
                self.clear("已填入输入框，请在钉钉手动发送；本助手不会判定为已发送")
            } else {self.clear("填入未得到确认，请查看输入框；不会自动重试")}
        }
    }
}

@main struct Main {
    static func main() {
        if let index=CommandLine.arguments.firstIndex(of:"--choose-directory") {
            let app=NSApplication.shared
            app.setActivationPolicy(.accessory)
            let panel=NSOpenPanel()
            panel.title="选择本地代码目录";panel.prompt="选择目录"
            panel.canChooseDirectories=true;panel.canChooseFiles=false
            panel.allowsMultipleSelection=false;panel.canCreateDirectories=false
            if CommandLine.arguments.count>index+1 {
                let path=CommandLine.arguments[index+1]
                var directory:ObjCBool=false
                if FileManager.default.fileExists(atPath:path,isDirectory:&directory),directory.boolValue {
                    panel.directoryURL=URL(fileURLWithPath:path)
                }
            }
            app.activate(ignoringOtherApps:true)
            let path:Any = panel.runModal() == .OK ? (panel.url?.path as Any? ?? NSNull()) : NSNull()
            if let data=try? JSONSerialization.data(withJSONObject:["path":path]),let text=String(data:data,encoding:.utf8){print(text)}
            return
        }
        if CommandLine.arguments.contains("--probe") {
            let chat=currentChat()
            let result:[String:Any] = ["trusted":AXIsProcessTrusted(),"chatRecognized":chat != nil,
                "title":chat?.title ?? "","editorEmpty":chat?.input.isEmpty ?? false,
                "editorWritable":chat != nil,"visibleMessageCount":chat?.messages.count ?? 0,"fullyVisibleMessageCount":chat?.viewedMessages.count ?? 0,"groupChat":chat?.fingerprint.contains("归属于") ?? false,
                "stablePublicConversationID":false]
            if let data=try? JSONSerialization.data(withJSONObject:result,options:[.sortedKeys]),let text=String(data:data,encoding:.utf8){print(text)}
            return
        }
        let app=NSApplication.shared;let delegate=FloatingAssistant();app.delegate=delegate;app.run()
    }
}
