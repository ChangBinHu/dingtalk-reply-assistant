# 回车采纳实施方案

用户指定交互：灰字建议显示时，第一次回车采纳，随后独立的一次回车由钉钉正常处理发送。助手不模拟按键或发送。

使用 session event tap 拦截普通 Return/小键盘 Enter；仅钉钉前台、当前编辑框聚焦且为空、真实草稿显示时触发。同步吞掉第一次按键，复用异步校验和 AX 填入。采纳进行中以及同一次长按的重复键与抬键均吞掉；填入后新按键原样交给钉钉。其他字符让建议隐藏，修饰键组合原样保留。事件过滤不可用则按钮仍可用，不声称支持快捷采纳。

1. PolicyTests.swift 添加按下/抬起/重复/异步处理中/修饰键状态测试，先运行失败。
2. Policy.swift 实现纯回车状态；FloatingAssistant.swift 接入事件 tap 和焦点校验，保留所有采纳校验。
3. 运行原生测试、Swift 类型检查、Python 测试，独立复查；固定签名构建安装，检查运行时快捷键可用状态。
4. 实机只验证第一次回车填入；第二次发送路径用状态测试验证，不对真实联系人发送测试消息。

验证：新增状态测试先失败后通过，Swift 类型检查、45 项 Python 测试通过；独立复查未发现严重问题。固定签名安装后运行状态 enterAdoptionAvailable=true、trusted=true，真实草稿面板已显示。真实首次回车 UI 验证工具调用被中止，尚未完成实际按键验收；未测试第二次发送。实现采用 Apple CGEvent tapCreate 的 active filter（https://developer.apple.com/documentation/coregraphics/cgevent/tapcreate(tap:place:options:eventsofinterest:callback:userinfo:)），不模拟按键。
