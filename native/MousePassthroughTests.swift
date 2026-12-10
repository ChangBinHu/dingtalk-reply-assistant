import AppKit

@main struct MousePassthroughTests {
    static func main() {
        let avatar=NSRect(x:265,y:394,width:70,height:86)
        let card=NSRect(x:0,y:0,width:350,height:394)
        let regions=AssistantMouseRegions(avatar:avatar,card:card)
        precondition(!regions.contains(NSPoint(x:100,y:430)), "transparent space beside avatar must pass through")
        precondition(!regions.contains(NSPoint(x:266,y:395)), "transparent avatar corner must pass through")
        precondition(!regions.contains(NSPoint(x:1,y:1)), "rounded card corner must pass through")
        precondition(regions.contains(NSPoint(x:300,y:450)), "avatar head must remain clickable")
        precondition(regions.contains(NSPoint(x:100,y:200)), "card must remain clickable")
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
