import Foundation

// Only manages the child it started. A compatible existing service is never stopped.
final class BackendLauncher {
    let executable:URL
    let stateDirectory:URL
    let baseURL:URL
    let extraArguments:[String]
    private var process:Process?
    private var log:FileHandle?
    private let session=URLSession(configuration:.ephemeral)
    var isRunning:Bool {process?.isRunning ?? false}

    init(executable:URL, stateDirectory:URL, baseURL:URL=URL(string:"http://127.0.0.1:8765")!,extraArguments:[String]=[]) {
        self.executable=executable;self.stateDirectory=stateDirectory
        self.baseURL=baseURL;self.extraArguments=extraArguments
    }
    private func failure(_ message:String)->Error {
        NSError(domain:"DingCodeStartup",code:1,userInfo:[NSLocalizedDescriptionKey:message])
    }
    private func probe(_ completion:@escaping (Bool,Bool)->Void) {
        var request=URLRequest(url:baseURL.appendingPathComponent("api/health"))
        request.timeoutInterval=2
        session.dataTask(with:request) {data,response,error in
            let value=data.flatMap {try? JSONSerialization.jsonObject(with:$0) as? [String:Any]}
            let compatible=(response as? HTTPURLResponse)?.statusCode==200 &&
                value?["product"] as? String=="DingCodeAssistant" && value?["protocol"] as? Int==1
            let refused=(error as NSError?)?.code==NSURLErrorCannotConnectToHost
            DispatchQueue.main.async {completion(compatible,refused)}
        }.resume()
    }
    func start(_ completion:@escaping (Result<Bool,Error>)->Void) {
        probe { compatible,refused in
            if compatible {completion(.success(false));return}
            guard refused else {
                completion(.failure(self.failure("本地端口已被占用或旧版后台不兼容。请先停止旧后台，再打开钉小助；不会终止其他程序。")));return
            }
            do {
                try FileManager.default.createDirectory(at:self.stateDirectory,withIntermediateDirectories:true,attributes:[.posixPermissions:0o700])
                let logURL=self.stateDirectory.appendingPathComponent("app-backend.log")
                if !FileManager.default.fileExists(atPath:logURL.path) {
                    FileManager.default.createFile(atPath:logURL.path,contents:nil,attributes:[.posixPermissions:0o600])
                }
                self.log=try FileHandle(forWritingTo:logURL);self.log?.seekToEndOfFile()
                let child=Process();child.executableURL=self.executable
                child.arguments=["--port",String(self.baseURL.port ?? 8765),"--state-dir",self.stateDirectory.path]+self.extraArguments
                var env=ProcessInfo.processInfo.environment
                let home=FileManager.default.homeDirectoryForCurrentUser.path
                // Finder launches don't inherit interactive shell PATH.
                env["PATH"]=[home+"/.local/bin","/opt/homebrew/bin","/usr/local/bin",env["PATH"] ?? "","/usr/bin","/bin","/usr/sbin","/sbin"].joined(separator:":")
                env["PYTHONUNBUFFERED"]="1"
                env["DINGCODE_APP_BINARY"]=Bundle.main.executableURL?.path
                child.environment=env;child.standardOutput=self.log;child.standardError=self.log
                try child.run();self.process=child
                self.waitUntilReady(deadline:Date().addingTimeInterval(20),completion:completion)
            } catch {completion(.failure(error))}
        }
    }
    private func waitUntilReady(deadline:Date,completion:@escaping (Result<Bool,Error>)->Void) {
        guard isRunning else {completion(.failure(failure("后台启动失败，请从菜单打开后台日志查看原因。")));return}
        probe { compatible,_ in
            if compatible && self.isRunning {completion(.success(true));return}
            if Date()>deadline {
                self.stop {completion(.failure(self.failure("后台启动超时，请查看后台日志。")))};return
            }
            DispatchQueue.main.asyncAfter(deadline:.now()+0.25) {self.waitUntilReady(deadline:deadline,completion:completion)}
        }
    }
    func stop(_ completion:@escaping ()->Void) {
        guard let child=process,child.isRunning else {completion();return}
        child.terminate()
        DispatchQueue.global().async {
            let deadline=Date().addingTimeInterval(10)
            while child.isRunning && Date()<deadline {Thread.sleep(forTimeInterval:0.05)}
            if child.isRunning {kill(child.processIdentifier,SIGKILL)}
            child.waitUntilExit()
            DispatchQueue.main.async {try? self.log?.close();self.log=nil;completion()}
        }
    }
}
