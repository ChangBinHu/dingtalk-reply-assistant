# 安装包验收记录（2026-12-09）

产物：`0.3.0-preview.3`，Apple Silicon / arm64，最低系统声明 macOS 26.0，当前验证系统 macOS 26.7.3。内置 CPython 3.13.12（python-build-standalone 20260211）、PyInstaller 6.22.0。DMG 大小 10,727,130 字节。

## 已验证

- 81 项 Python 单元/HTTP 测试通过；Swift 原生策略测试通过；JS 语法、git diff whitespace 检查通过。
- Swift App 与冻结后台均为 arm64；App 及嵌套代码的签名结构校验通过（测试用 ad-hoc 签名，并非 Apple 分发证书）。
- 清空 HOME、PATH 仅系统目录、全新 state、`--no-listen`：冻结后台独立启动，健康接口、配置接口、网页资源加载成功，无任务记录，正常退出。
- 原生生命周期实际启动冻结后台，第二个启动器复用，不会误停第一份后台；拥有后台的启动器退出会停止后台。
- 其他 HTTP 服务占用目标端口时拒绝启动，不创建数据、不终止对方进程。
- 实际浏览器打开隔离实例首启页面，显示个人空间、空项目、群/私聊监听关闭，空配置可保存。
- `hdiutil verify` 检查通过；只读挂载 DMG 后再次运行其中的后台，上述独立启动测试通过并正常卸载。
- 包内扫描未发现 config.json、auth.json、signing.json、tasks.db、memory.db、日志、私钥或证书文件。仅白名单网页、冻结后台、原生程序及第三方许可入包。
- 未覆盖 ~/Applications 中当前使用的固定签名版本，未操作钉钉发送。

## 尚未完成

- Developer ID Application 签名与 Apple 公证：本机 `security find-identity -v -p codesigning` 返回 0 valid identities；现有本机自签名不适用于正式公证。
- 另一台干净 Mac 的完整拖拽安装、Gatekeeper、使用者账号登录/授权、辅助功能、实际钉钉灰字/滚动/首次回车采纳测试。
- Intel、低于 macOS 26 的系统兼容性及自动更新；本次仅交付 arm64 预览包。
- DWS / Codex 仍需使用者安装并登录自己的账号，安装包只内置 Python 后台。

因此这是可验收的预览安装包，不能称为正式分发完成。
