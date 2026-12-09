# 0.3.0-preview.7 安装包验收记录（2026-12-09）

Apple Silicon / arm64，最低系统声明 macOS 26.0。内置 CPython 3.13.12、PyInstaller 6.22.0、官方 DWS 1.0.71。DMG 33,160,564 字节。

## 已验证

- 98 项 Python 单元及 HTTP 测试、Swift 策略测试、JavaScript 语法及 whitespace 检查通过。
- 登录取消、超时、网络/权限错误分类、重复登录阻止、失败重试和身份核验测试通过；页面不返回 CLI 输出或凭据。
- 真实子进程模拟网络失败后重试成功，核验测试账号；未启动真实浏览器授权或发送消息。
- 登录 POST 接口要求本机 Host/Origin 及页面 token，未授权请求不会启动登录。
- DWS 官方归档 SHA256 固定校验，Apache-2.0 LICENSE 和 NOTICE 随包附带；损坏归档停止构建。
- DWS 首次运行会释放运行文件：已改为复制到用户数据目录 runtime/dws 的版本化目录后运行，不修改已签名 App；缓存改写会在后台启动时校验恢复。
- 清空 HOME、仅系统 PATH、全新 state、关闭监听：冻结后台可找到并运行内置 DWS，无任务、无预设项目或开发者账号。
- 后台生命周期、复用、退出与端口冲突检查通过。
- DMG 校验、只读挂载、内置后台独立启动、连续两次未登录账号检查（重试）通过；运行 DWS 前后 App 深层签名结构验证通过，正常卸载。
- 包内未发现 config.json、auth.json、signing.json、tasks.db、memory.db、auth-token.enc、dek、日志或私钥文件。

## 尚未完成

- 当前浏览器自动化不可用，未完成实际扫码/浏览器 OAuth 授权端到端验收；真实使用者必须自己在官方页面授权。
- Developer ID 签名与 Apple 公证，当前为 ad-hoc 预览签名。
- 另一台干净 Mac 的完整安装、账号授权和钉钉实际交互。
- Intel、低于 macOS 26 的兼容性与自动更新。Codex CLI 和 Git 仍需使用者自行安装。
