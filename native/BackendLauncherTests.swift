import Foundation

@main struct BackendLauncherTests {
    static func main() {
        let args=CommandLine.arguments
        let root=URL(fileURLWithPath:args[2])
        let url=URL(string:"http://127.0.0.1:"+args[3])!
        let launcher=BackendLauncher(executable:URL(fileURLWithPath:args[1]), stateDirectory:root,
                                     baseURL:url, extraArguments:["--no-listen"])
        var done=false
        var failed=false
        launcher.start { result in
            if args.count>4 && args[4]=="reject" {
                if case .success = result {failed=true}
                done=true;return
            }
            guard case .success(true)=result else {failed=true;done=true;return}
            let second=BackendLauncher(executable:URL(fileURLWithPath:args[1]),stateDirectory:root,baseURL:url)
            second.start { reused in
                guard case .success(false)=reused else {failed=true;done=true;return}
                second.stop {
                    // A reused backend belongs to the first launcher and must stay alive.
                    guard launcher.isRunning else {failed=true;done=true;return}
                    launcher.stop {if launcher.isRunning {failed=true};done=true}
                }
            }
        }
        let deadline=Date().addingTimeInterval(25)
        while !done && Date()<deadline {RunLoop.current.run(until:Date().addingTimeInterval(0.05))}
        if !done || failed {fputs("Backend lifecycle test failed\n",stderr);exit(1)}
        print("Backend lifecycle test passed")
    }
}
