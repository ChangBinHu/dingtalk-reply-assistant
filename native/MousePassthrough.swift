import AppKit

// Row frames use the flipped reminder document coordinate system.
func reminderCloseFrame(row:NSRect) -> NSRect {
    // The painted capsule is inset by 1pt with a 42pt corner radius.
    // Put the close circle center on its 45-degree arc, not the bounding corner.
    let offset:CGFloat=1+42-42/sqrt(2.0)
    return NSRect(x:row.minX+offset-10,y:row.minY+offset-10,width:20,height:20)
}

struct AssistantHitShape {
    let rect:NSRect
    let radius:CGFloat
    var clip:NSRect? = nil
    func contains(_ point:NSPoint) -> Bool {
        if let clip=clip,!clip.contains(point) {return false}
        return NSBezierPath(roundedRect:rect,xRadius:radius,yRadius:radius).contains(point)
    }
}

struct AssistantMouseRegions {
    let avatar: NSRect?
    let card: NSRect?
    var shapes:[AssistantHitShape] = []
    var pet:PetFrame?

    // These are also used to paint the mascot, keeping the hit region identical
    // to its visible silhouette (including the gaps between arms and feet).
    static let avatarShapes: [(NSRect, CGFloat)] = [
        (NSRect(x:18,y:3,width:13,height:12),4),
        (NSRect(x:39,y:3,width:13,height:12),4),
        (NSRect(x:13,y:12,width:44,height:28),10),
        (NSRect(x:5,y:18,width:10,height:20),5),
        (NSRect(x:55,y:18,width:10,height:20),5),
        (NSRect(x:6,y:34,width:58,height:39),14),
        (NSRect(x:32,y:73,width:5,height:6),2),
        (NSRect(x:30,y:78,width:9,height:6),4)
    ]

    func contains(_ point: NSPoint) -> Bool {
        if shapes.contains(where:{$0.contains(point)}) {return true}
        if let card=card, NSBezierPath(roundedRect:card,xRadius:20,yRadius:20).contains(point) {return true}
        guard let avatar=avatar, avatar.contains(point) else {return false}
        if let pet=pet {return pet.contains(point,in:avatar)}
        let local=NSPoint(x:point.x-avatar.minX,y:point.y-avatar.minY)
        return Self.avatarShapes.contains {rect,radius in
            NSBezierPath(roundedRect:rect,xRadius:radius,yRadius:radius).contains(local)
        }
    }
}

// NSView.hitTest(nil) does not forward clicks to another application's window.
// Toggle at the window level before dispatch; monitors only observe movement.
final class AssistantMousePassthrough {
    private weak var window: NSWindow?
    var regions=AssistantMouseRegions(avatar:nil,card:nil) {didSet {update()}}
    var regionProvider:(()->AssistantMouseRegions)?
    private var globalMonitor: Any?
    private var localMonitor: Any?
    private var timer: Timer?

    init(window: NSWindow) {
        self.window=window
        window.acceptsMouseMovedEvents=true
        globalMonitor=NSEvent.addGlobalMonitorForEvents(matching:.mouseMoved) { [weak self] _ in self?.update() }
        localMonitor=NSEvent.addLocalMonitorForEvents(matching:.mouseMoved) { [weak self] event in
            self?.update();return event
        }
        // Covers windows moving under a stationary pointer and missing move events.
        timer=Timer(timeInterval:1.0/30,repeats:true) { [weak self] _ in self?.update() }
        RunLoop.main.add(timer!,forMode:.common)
        update()
    }

    func update() {
        guard let window=window else {return}
        // Never change ownership during a drag or between mouse-down and mouse-up.
        guard NSEvent.pressedMouseButtons == 0 else {return}
        let point=window.convertPoint(fromScreen:NSEvent.mouseLocation)
        let ignore = !(regionProvider?() ?? regions).contains(point)
        if window.ignoresMouseEvents != ignore {window.ignoresMouseEvents=ignore}
    }

    deinit {
        timer?.invalidate()
        if let monitor=globalMonitor {NSEvent.removeMonitor(monitor)}
        if let monitor=localMonitor {NSEvent.removeMonitor(monitor)}
    }
}

// Expression only: never translates/resizes the window or changes its hit region.
struct AvatarHoverPose {
    let active: Bool
    let eyeOffset: NSPoint
    init(point: NSPoint, enabled: Bool) {
        active=enabled && AssistantMouseRegions(avatar:NSRect(x:0,y:0,width:70,height:88),card:nil).contains(point)
        eyeOffset=active ? NSPoint(x:max(-2.5,min(2.5,(point.x-35)/7)),
                                  y:max(-1.5,min(1.5,(point.y-55)/12))) : .zero
    }
}

// Animate the face and arms inside the original fixed hit mask.
struct AvatarGreeting {
    let tilt, lift, wave: CGFloat
    init(elapsed: TimeInterval) {
        let beat=elapsed * .pi / 0.65
        wave=sin(beat)
        tilt=wave * 7
        lift=wave * wave * 3.5
    }

    func hand(right: Bool) -> NSRect {
        let rise=max(0,right ? wave : -wave)
        let x=10+rise*2
        return NSRect(x:(right ? 70-x : x)-5,y:17+rise*22,width:10,height:12)
    }
}

struct AvatarThinkingPulse {
    let halo: NSRect
    let alpha: CGFloat
    init(time: TimeInterval, reducedMotion: Bool) {
        let breath=reducedMotion ? 0.5 : (sin(time*6)+1)/2
        let width=14+8*breath
        halo=NSRect(x:34.5-width/2,y:75,width:width,height:10)
        alpha=0.25+0.55*breath
    }
}

// Restore the mascot itself, including for users upgrading with an expanded list.
func legacyAvatarOrigin(_ saved:String) -> NSPoint? {
    // AppKit's setFrameUsingName may translate the frame to the active monitor.
    let parts=saved.split(whereSeparator:{$0.isWhitespace}).prefix(4).compactMap {Double($0)}
    guard parts.count==4,parts.allSatisfy({$0.isFinite}),parts[2]>0,parts[3]>0 else {return nil}
    return avatarOrigin(fromLegacy:NSRect(x:parts[0],y:parts[1],width:parts[2],height:parts[3]))
}

func avatarOrigin(fromLegacy frame:NSRect) -> NSPoint {
    frame.width <= 70 ? frame.origin : NSPoint(x:frame.minX+265,y:frame.maxY-88)
}

// Only the reminders adapt to space. Keep the direction stable as rows change.
func reminderFrame(avatar:NSRect,screen:NSRect,rows:Int) -> NSRect {
    let above=screen.maxY-avatar.maxY
    let below=avatar.minY-screen.minY
    let available=max(above,below)
    let visible=min(min(rows,3),max(1,Int((available-44)/110)))
    let height=min(available,44+CGFloat(visible)*110)
    let x=max(screen.minX,min(avatar.minX-265,screen.maxX-350))
    return NSRect(x:x,y:above>below ? avatar.maxY : avatar.minY-height,width:350,height:height)
}

// The atlas is top-down. AppKit uses bottom-left coordinates for mouse events.
enum PetMotion: Int, CaseIterable {
    case idle, right, left, wave, jump, failed, wait, run, review

    var durations: [Int] {
        switch self {
        case .idle: return [280,110,110,140,140,320]
        case .right,.left: return [120,120,120,120,120,120,120,220]
        case .wave: return [140,140,140,280]
        case .jump: return [140,140,140,140,280]
        case .failed: return [140,140,140,140,140,140,140,240]
        case .wait: return [150,150,150,150,150,260]
        case .run: return [120,120,120,120,120,220]
        case .review: return [150,150,150,150,150,280]
        }
    }

    func column(at elapsed:TimeInterval) -> Int {
        let frames=durations
        var position=Int(max(0,elapsed)*1000) % frames.reduce(0,+)
        for (i,duration) in frames.enumerated() {
            if position<duration {return i}
            position-=duration
        }
        return 0
    }

    static func choose(moving:Bool,drag:Bool,hover:Bool,working:Bool,attention:Bool,ready:Bool) -> Self {
        guard moving else {return .idle}
        if drag {return .run}
        if hover {return .wave}
        if ready {return .jump}
        if working {return .review}
        if attention {return .wait}
        return .idle
    }
}

struct PetFrame {
    let image:CGImage
    let pixels:NSBitmapImageRep

    func destination(_ bounds:NSRect) -> NSRect {
        let height=bounds.width*208/192
        return NSRect(x:bounds.minX,y:bounds.midY-height/2,width:bounds.width,height:height)
    }

    func contains(_ point:NSPoint,in bounds:NSRect) -> Bool {
        let rect=destination(bounds)
        guard rect.contains(point) else {return false}
        let x=Int((point.x-rect.minX)*192/rect.width)
        let y=207-Int((point.y-rect.minY)*208/rect.height)
        return (pixels.colorAt(x:x,y:y)?.alphaComponent ?? 0)>0.15
    }
}

final class PetAtlas {
    private let sheet:CGImage
    private var frames:[Int:PetFrame]=[:]

    init?(url:URL) {
        guard let data=try? Data(contentsOf:url),let image=NSBitmapImageRep(data:data)?.cgImage,
              image.width==1536,image.height==1872 else {return nil}
        sheet=image
    }

    func frame(_ motion:PetMotion,_ column:Int) -> PetFrame {
        let index=motion.rawValue*8+column
        if let cached=frames[index] {return cached}
        let crop=CGRect(x:column*192,y:motion.rawValue*208,width:192,height:208)
        let image=sheet.cropping(to:crop)!
        let result=PetFrame(image:image,pixels:NSBitmapImageRep(cgImage:image))
        frames[index]=result
        return result
    }
}
