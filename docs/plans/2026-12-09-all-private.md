# 全量私聊接入

用户要求任何人私聊均能触发，不逐个维护联系人。旧 dws v1.0.52 的目录仅暴露指定单聊；官方 v1.0.71 文档已提供 `user_im_message_receive_o2o_all`，无目标参数。此前“平台不支持”的判断仅基于旧客户端，应修正。

实施范围：升级可回滚的官方稳定 CLI（保留技能文件）；核验本机 schema/help/订阅 ready；配置增加 all/contacts/off 三种模式；all 只建一个全量私聊订阅，不枚举通讯录、不并行创建联系人订阅。保留群 @我订阅。

新版消费使用 `--flatten`，解析器兼容原始信封与扁平字段，保持真实发送人 ID 和消息 ID，未知事件不生成任务。配置切换为用户要求的 all，UI 直接显示范围及连接状态。原有人工审核门禁保持不变。

验证：模式配置、订阅数量与参数、全量事件目标、raw/flatten 去重一致性、旧事件兼容、未授权事件过滤、原有审核发送测试，以及官方真实订阅 ready。实际来信投递与真实发送分别报告，不以 ready 代替端到端验证。

来源：https://github.com/DingTalk-Real-AI/dingtalk-workspace-cli/blob/v1.0.71/skills/multi/dingtalk-event/references/event-im-keys.md

## 实施与验证结果

已升级本机 dws 至 v1.0.71，保留原登录。旧版本常驻总线占锁且 socket 路径与新版不一致；停止助手并让旧总线 SIGTERM 优雅退出后，新订阅成功 ready、transport connected。

已实现 all/contacts/off 配置、flatten/raw 事件兼容及相同消息去重、UI 范围切换。新版发送使用 +messages-send 和 wait-delivery，用户确认后才调用；回执须明确 delivered、有消息 ID、幂等键匹配，未知不重发。未 ready 的失败停止自动重试，支持排查后手动重连。

本机配置已启用 all，常驻服务已重启，两个监听均为 listening，无错误。此时 received 均为 0，真实新消息到达与真实发送仍未验证，没有发送测试消息。

41 项 unittest 通过。Playwright 使用假发送器验证编辑、预览、取消、确认、准确目标、XSS 文本处理及私聊范围切换，无 JS 错误。审查发现启动失败阻断手动重连的问题，已按实际进程/线程存活判断修复并增加回归测试。
