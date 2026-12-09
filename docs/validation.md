# 2026-12-09 验证记录

## 已验证

- 33 项 unittest 通过：事件解析和目标、事件流进程、持久化、去重、并发确认、旧草稿拒绝、测试消息不可发送、发送不明状态恢复、配置校验、代码范围和检索排序、模型引用校验、HTTP 同源/令牌/Host、防止模型自动发送、关闭时取消分析；独立审查后补充旧待办可达性、启动断网重试、Go 敏感字面量遮蔽回归，并验证 launchd 重启时序重试。
- Python compileall、JavaScript `node --check` 通过。
- Playwright + 本机 Chrome：项目/联系人表单、任务选择、390px 移动布局无横向溢出、无 JavaScript 异常。
- 独立模拟服务的浏览器验收：编辑、保存、重新分析、最终预览、取消不发送、确认仅调用一次假发送器、原接收目标和最终草稿匹配、消息中的 HTML 作为文字显示。脚本：`scripts/check_review_ui.py`。
- 真实 Codex 模型调用成功；使用真实 Crushie 本地代码生成分析和草稿，定位 `ChatListWithVCSource` 中 V230 以下过滤故事会话的逻辑，输出代码路径与行号。模型没有发送工具。
- LaunchAgent 已安装，后台服务已加载；钉钉身份读取成功；全部群 @我 订阅已收到 ready 状态，页面显示监听中。
- Crushie 仓库工作区仍干净，没有修改业务代码。

## 尚未验证或未支持

- 验收时群 @我 监听器收到 0 条真实消息；真实消息投递格式仍需实际来信验证。
- 未发送任何真实钉钉消息；真实发送只在用户审核具体任务后进行。
- 当前配置未提供私聊联系人，因此私聊没有启用。连接器的单聊事件要求 userId，不能覆盖任何人的私聊；公开文档搜索没有找到可用的全量订阅入口。
- 断网/休眠期间的消息补投不作保证；不轮询历史消息。
- 未连接生产日志或线上部署信息，分析仅代表本地代码证据。

## 浏览器验收复跑

可选开发依赖为 Playwright（运行服务本身不依赖它），脚本使用 macOS 已安装的 Google Chrome：

```bash
python3 -m venv /tmp/dingcode-ui-test-venv
/tmp/dingcode-ui-test-venv/bin/pip install playwright
/tmp/dingcode-ui-test-venv/bin/python scripts/check_review_ui.py
```

该脚本使用临时数据库、独立随机本地端口和假发送器，不连接钉钉。
