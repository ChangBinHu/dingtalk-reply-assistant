import AppKit

@main struct MousePassthroughTests {
    static func main() {
        precondition(legacyAvatarOrigin("1340 541 70 88 0 0 1512 949 ")==NSPoint(x:1340,y:541))
        precondition(legacyAvatarOrigin("-1600 200 350 462 -2560 0 2560 1440")==NSPoint(x:-1335,y:574))
        precondition(legacyAvatarOrigin("invalid")==nil)
        let screen=NSRect(x:-1280,y:25,width:1280,height:670)
        for x:CGFloat in [-1280,-525,-70] {
            for y:CGFloat in [25,320,607] {
                let fixed=NSRect(x:x,y:y,width:70,height:88)
                for count in [1,2,3,5,0,1] {
                    let rect=reminderFrame(avatar:fixed,screen:screen,rows:count)
                    precondition(screen.contains(rect) && !rect.intersects(fixed))
                    precondition(rect.height<=44+CGFloat(min(3,count))*110)
                    precondition(rect.height>=44+(count==0 ? 0 : 110))
                    precondition(y==25 ? rect.minY==fixed.maxY : rect.maxY==fixed.minY)
                }
            }
        }
        precondition(avatarOrigin(fromLegacy:NSRect(x:1340,y:541,width:70,height:88))==NSPoint(x:1340,y:541))
        precondition(avatarOrigin(fromLegacy:NSRect(x:1075,y:167,width:350,height:462))==NSPoint(x:1340,y:541))
        let avatar=NSRect(x:265,y:394,width:70,height:86)
        let card=NSRect(x:0,y:0,width:350,height:394)
        let regions=AssistantMouseRegions(avatar:avatar,card:card)
        precondition(!regions.contains(NSPoint(x:100,y:430)), "transparent space beside avatar must pass through")
        precondition(!regions.contains(NSPoint(x:266,y:395)), "transparent avatar corner must pass through")
        precondition(!regions.contains(NSPoint(x:1,y:1)), "rounded card corner must pass through")
        precondition(regions.contains(NSPoint(x:300,y:450)), "avatar head must remain clickable")
        precondition(regions.contains(NSPoint(x:100,y:200)), "card must remain clickable")
        let capsule=AssistantHitShape(rect:NSRect(x:10,y:10,width:320,height:90),radius:42,clip:NSRect(x:0,y:0,width:350,height:200))
        let next=AssistantHitShape(rect:NSRect(x:10,y:120,width:320,height:90),radius:42,clip:NSRect(x:0,y:0,width:350,height:200))
        let pills=AssistantMouseRegions(avatar:avatar,card:nil,shapes:[capsule,next])
        precondition(pills.contains(NSPoint(x:150,y:50)))
        precondition(!pills.contains(NSPoint(x:150,y:110)),"gap must pass through")
        precondition(!pills.contains(NSPoint(x:11,y:11)),"capsule corner must pass through")
        precondition(!pills.contains(NSPoint(x:150,y:205)),"scrolled content outside viewport must pass through")
        precondition(pills.contains(NSPoint(x:150,y:195)),"visible clipped row must remain clickable")
        precondition(!AssistantHitShape(rect:NSRect(x:10,y:-70,width:320,height:90),radius:42,clip:NSRect(x:0,y:0,width:350,height:200)).contains(NSPoint(x:150,y:-5)))
        let closeFrame=reminderCloseFrame(row:NSRect(x:6,y:10,width:326,height:92))
        let corner=43-42/sqrt(2.0)
        precondition(abs(closeFrame.midX-(6+corner))<0.001 && abs(closeFrame.midY-(10+corner))<0.001,
            "close center must sit on the painted upper-left arc")
        let capsulePath=NSBezierPath(roundedRect:NSRect(x:7,y:11,width:324,height:90),xRadius:42,yRadius:42)
        precondition(capsulePath.contains(NSPoint(x:closeFrame.midX+7,y:closeFrame.midY+7)))
        precondition(!capsulePath.contains(NSPoint(x:closeFrame.midX-7,y:closeFrame.midY-7)))
        let closeShape=AssistantHitShape(rect:closeFrame,radius:10)
        precondition(closeShape.contains(NSPoint(x:closeFrame.midX,y:closeFrame.midY)))
        precondition(!closeShape.contains(closeFrame.origin),"outside the close circle must pass through")
        let compact=AssistantMouseRegions(avatar:NSRect(x:0,y:0,width:70,height:88),card:nil)
        precondition(!compact.contains(NSPoint(x:1,y:87)))
        precondition(!compact.contains(NSPoint(x:35,y:5)), "space between feet must pass through")
        precondition(compact.contains(NSPoint(x:20,y:8)))
        precondition(compact.contains(NSPoint(x:35,y:81)))
        precondition(!AssistantMouseRegions(avatar:nil,card:nil).contains(.zero))
        let left=AvatarHoverPose(point:NSPoint(x:17,y:55),enabled:true)
        let right=AvatarHoverPose(point:NSPoint(x:53,y:55),enabled:true)
        precondition(left.active && right.active)
        precondition(left.eyeOffset.x<0 && right.eyeOffset.x>0)
        precondition(abs(left.eyeOffset.x)<=2.5 && abs(right.eyeOffset.y)<=1.5)
        precondition(!AvatarHoverPose(point:NSPoint(x:1,y:87),enabled:true).active)
        let disabled=AvatarHoverPose(point:NSPoint(x:35,y:55),enabled:false)
        precondition(!disabled.active && disabled.eyeOffset == .zero)
        let arm=NSRect(x:5,y:18,width:10,height:20)
        precondition(avatarArmFrame(arm,time:0,active:false,right:false)==arm)
        precondition(avatarArmFrame(arm,time:0,active:true,right:false) != avatarArmFrame(arm,time:0.3,active:true,right:false))
        for tick in 0...60 {
            let frame=avatarArmFrame(arm,time:Double(tick)/12,active:true,right:false)
            precondition(arm.contains(frame),"arm movement must stay within original bounds")
        }
        let slow=AvatarThinkingPulse(time:0,reducedMotion:false)
        let bright=AvatarThinkingPulse(time:Double.pi/12,reducedMotion:false)
        precondition(slow.halo != bright.halo && slow.alpha != bright.alpha)
        for tick in 0...120 {
            let pulse=AvatarThinkingPulse(time:Double(tick)/12,reducedMotion:false)
            precondition(NSRect(x:0,y:0,width:70,height:86).contains(pulse.halo))
            precondition(pulse.alpha>=0.25 && pulse.alpha<=0.8)
        }
        precondition(AvatarThinkingPulse(time:0,reducedMotion:true).halo == AvatarThinkingPulse(time:9,reducedMotion:true).halo)
        print("Mouse passthrough and hover geometry tests passed")
    }
}
