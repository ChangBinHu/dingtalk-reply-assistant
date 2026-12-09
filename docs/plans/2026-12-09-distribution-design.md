# 钉答独立安装包设计

用户已要求继续制作供别人安装的软件，沿用先前确定的 App + 内置后台 + DMG 方案。

## 范围与取舍

- 采用 Swift AppKit 外壳、PyInstaller onedir 内置 Python 后台。用户不需要源码、Python 或编译工具。
- 暂不采用依赖系统 Python 的薄安装包，也不重写现有后台为 Swift。
- DWS、Codex 和 Git 使用用户自己的安装及账号；首启页面提供检查和官方安装/登录说明，不复制开发者的 CLI、配置或凭据。
- 首次配置为空项目，监听关闭。用户配置项目并主动开启监听后接入消息；原有配置完整保留。
- App 负责启动和退出它自己的后台，已有兼容实例只连接、不终止。端口被其他程序占用时明确报错。
- 测试包独立生成在 dist，不覆盖当前 ~/Applications 中的应用与固定签名授权。

## 分发与身份

生成 Apple Silicon DMG（包含 App、Applications 链接、安装说明及第三方许可）。正式模式必须指定 Developer ID Application 身份和钥匙串公证 profile，完成签名、公证、staple、Gatekeeper 验证后才产出正式标记。开发模式明确标为未公证测试包。

本机 security find-identity -v -p codesigning 当前返回 0 valid identities，无法完成正式公证；既有本机自签名不等于 Developer ID。不得因此更换已安装应用身份或清除辅助功能权限。

## 验收

全新临时状态目录、无开发环境 PATH 的内置后台启动；页面资源、健康接口、默认配置、SQLite、停止清理可用。原生编译和策略测试通过。包内容不含个人状态、源码仓库、日志或凭据。实际干净 Mac 安装、第三方账号授权、Apple 公证分别记录状态，不混称完成。
