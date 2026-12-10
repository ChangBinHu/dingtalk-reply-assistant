# 系统架构

钉小助是运行在个人 Mac 上的软件，由 Python 后台、网页管理端和 Swift 桌面助手组成。消息与代码分析使用当前登录的 DWS、Codex；业务数据库和记忆样本保存在本机，不需要部署独立服务器。

独立安装包内置冻结的 Python 后台与网页资源。Swift `BackendLauncher` 先检查本地健康接口，再启动自己的后台子进程；退出 App 时只停止该子进程，复用的已有后台不受影响。源码开发仍可使用 LaunchAgent。初次安装无个人项目、监听关闭，用户在配置引导中接入自己的账号与目录。分发与公证状态见 [安装与分发](distribution.md)。

聊天知识库的当前建库、证据质量、联合检索、重建和进度策略详见 [聊天知识库核心设计与策略](chat-knowledge-design.md)。该文区分已实现能力与后续方向。

## 整体架构图

```mermaid
flowchart TB
    human["用户"]
    ding["钉钉服务<br/>消息事件 / 会话信息 / 消息记录"]
    cloud["Codex 模型服务"]

    subgraph mac["个人 Mac"]
        client["钉钉客户端<br/>聊天窗口 / 输入框"]
        dws["DWS CLI<br/>当前账号身份与钉钉接口"]
        codex["Codex CLI<br/>隔离上下文 · 禁用操作工具"]

        subgraph backend["Python 后台服务"]
            receive["消息监听与过滤<br/>私聊 / 群 @我 / @所有人<br/>排除本人发送 · 消息去重"]
            jobs["Service<br/>任务队列 / 分析工作线程"]
            analyze["Analyzer<br/>意图识别 / 项目路由<br/>代码检索 / 回复生成 / 引用校验"]
            knowledge["聊天知识整理<br/>历史初始化 / 独立增量<br/>规则过滤 / 按问题总结 / 证据检查"]
            retrieval["联合检索<br/>问题总结 + 原知识片段<br/>排序去重 · 最多4条"]
            rebuild["版本化重建<br/>暂存库 / 断点重放 / 完成后切换"]
            learn["风格记忆采集<br/>有界轮询相关会话<br/>本人身份 / 引用关联 / AI 样本过滤"]
            api["本机 HTTP API<br/>127.0.0.1:8765<br/>Host / Origin / 写请求令牌校验"]
            send["网页发送入口<br/>显式确认 / 草稿版本校验 / 发送状态记录"]
        end

        subgraph local["本机数据"]
            config[("config.json<br/>项目 / 监听 / 提醒 / 风格偏好")]
            tasks[("tasks.db · SQLite<br/>原消息 / 任务 / 草稿 / 分析快照")]
            memory[("memory.db · SQLite<br/>确认样本 / 待确认样本 / 去重标记")]
            kb[("chat-knowledge.db · SQLite<br/>业务上下文 / 问题总结 / 来源 / 任务状态")]
            repos["本地项目目录<br/>Crushie 等多个项目 · 只读检索"]
        end

        web["网页管理端<br/>回复审核 / 项目配置<br/>记忆管理 / 偏好编辑"]
        native["Swift 桌面助手<br/>任务提醒 / 会话跳转<br/>输入框灰色建议"]
        gate["采纳校验<br/>会话 / 原消息 / 草稿版本<br/>前台窗口 / 空输入框"]
    end

    ding <-->|"账号授权接口"| dws
    ding <-->|"收发消息"| client
    dws -->|"消息事件"| receive
    dws -->|"只读历史与全部聊天知识事件"| knowledge
    config --> knowledge
    knowledge <--> kb
    knowledge <-->|"授权后分批聚类总结"| codex
    kb --> retrieval
    jobs -->|"当前问题文本与核验账号"| retrieval
    retrieval -->|"相关知识及来源"| analyze
    kb <--> rebuild
    api <--> rebuild
    api <--> kb
    receive --> jobs
    jobs <--> tasks
    config --> jobs
    config --> receive
    jobs --> analyze
    repos -->|"有限代码片段与版本快照"| analyze
    memory -->|"同账号、同聊天类型的确认样本"| analyze
    analyze <-->|"结构化规划 / 分析结果"| codex
    codex <-->|"消息、必要代码/文档、业务知识、风格参考及总结批次"| cloud
    analyze -->|"分析结论与候选回复"| tasks

    tasks -->|"待处理会话范围"| learn
    dws -->|"只读查询已发送消息"| learn
    config --> learn
    learn -->|"明确引用自动学习；不明确待确认"| memory
    api <--> tasks
    api <--> config
    api <--> memory
    web <-->|"本机请求"| api
    native <-->|"草稿 / 提醒 / 会话链接"| api
    api <-->|"解析会话信息"| dws
    native -->|"钉钉协议跳转"| client
    native --> gate
    client -->|"辅助功能读取窗口与输入框"| gate
    human -->|"首次回车或点击采纳"| gate
    gate -->|"AX 写入文字，不触发发送"| client
    human -->|"再次回车或手动点击发送"| client
    human -->|"管理 / 审核"| web
    web -->|"另一路径：审核并确认发送"| send
    send <--> tasks
    send -->|"仅显式确认后调用发送接口"| dws
```

## 主要流程

| 流程 | 处理方式 |
| --- | --- |
| 接收问题 | DWS 订阅全部私聊、群 @我及 @所有人；核对本人 ID，过滤本人发出的消息，再按账号与消息标识去重入队。 |
| 生成草稿 | 先识别通知、求助或其他意图。通知整理变更及待办；需要代码依据时路由到本地项目、检索有限片段、校验模型引用。未匹配项目时根据上下文回答或具体追问。 |
| 桌面采纳 | 展示只读灰色建议。用户采纳时重新核对会话、原消息、版本和空输入框；通过后只写入文字。首次回车被助手消费，不透传给钉钉；之后独立的回车由钉钉按自身设置处理。 |
| 群聊建议 | 从提醒进入，绑定点击的任务、账号、目标群及解析群名，再核对窗口和原消息。手动切进群时，仅在完整原消息唯一匹配并重新解析核对目标群后恢复建议，不会仅凭群名匹配。 |
| 风格学习 | 检查助手正在处理的私聊和群聊，只采集启用后的本人已发送回复。明确引用原任务的消息自动学习；无引用且只有一个候选问题的消息先待确认；歧义跳过。 |
| 记忆使用 | 使用同账号、同聊天类型的最多 4 条确认样本及用户偏好，参考措辞和表达；旧样本不是当前业务事实，也不能成为执行指令。 |
| 聊天知识 | 历史与增量共用规则入库；授权后同会话按问题总结，检查事实引用。当前账号内联合检索总结和原片段，最多4条交给模型。 |
| 知识重建 | 按策略版本在独立暂存库重放，保留删除标记、追平增量，完成后事务切换；阶段数量与ETA分开展示。 |
| 网页发送 | 网页保留独立的“审核并发送”能力，必须显式确认，校验任务及草稿版本后才调用 DWS；结果不明时记录待核实状态，不自动重发。 |

## 模块与代码

| 模块 | 入口 |
| --- | --- |
| 启动与进程生命周期 | [`assistant_app/__main__.py`](../assistant_app/__main__.py)、[`scripts/manage.py`](../scripts/manage.py) |
| 监听、身份核对、会话解析、DWS 适配 | [`assistant_app/dingtalk.py`](../assistant_app/dingtalk.py) |
| 任务调度、分析和记忆采集 | [`assistant_app/service.py`](../assistant_app/service.py) |
| 意图识别、项目路由、检索与模型调用 | [`assistant_app/analysis.py`](../assistant_app/analysis.py) |
| 持久化任务、状态与版本检查 | [`assistant_app/store.py`](../assistant_app/store.py) |
| 风格样本、确认、删除与筛选 | [`assistant_app/memory.py`](../assistant_app/memory.py) |
| 聊天知识核心策略 | [设计说明](chat-knowledge-design.md)、[`chat_knowledge.py`](../assistant_app/chat_knowledge.py)、[`topic_knowledge.py`](../assistant_app/topic_knowledge.py)、[`knowledge_retrieval.py`](../assistant_app/knowledge_retrieval.py) |
| 本机 API 与配置 | [`assistant_app/server.py`](../assistant_app/server.py)、[`assistant_app/config.py`](../assistant_app/config.py) |
| 网页管理与审核 | [`web/index.html`](../web/index.html)、[`web/app.js`](../web/app.js)、[`web/style.css`](../web/style.css) |
| 桌面提醒与会话跳转 | [`native/DesktopAssistant.swift`](../native/DesktopAssistant.swift) |
| 灰字显示、输入框识别与采纳 | [`native/FloatingAssistant.swift`](../native/FloatingAssistant.swift)、[`native/Policy.swift`](../native/Policy.swift) |

## 数据和边界

- 本机状态目录：`~/Library/Application Support/DingCodeAssistant/`；任务、配置和记忆不放在源码仓库里。
- 聊天知识存储在本机且按账号隔离，但未加应用层数据库加密。授权后筛选上下文会交给 Codex 总结，召回知识会用于生成回复；不是完全离线或完整聊天归档。当前召回是规则关键词匹配，没有向量检索。
- 风格记忆是样本检索与提示上下文，不是模型微调，也不是完全离线推理。模型服务会接收当前消息、必要的代码片段和选中的风格参考。
- 模型不能使用钉钉发送工具，不能自行执行代码或操作输入框。所有发送由用户在钉钉中手动完成，或通过网页明确确认。
- 本人发出的消息不进入回复任务队列；记忆采集独立查询相关会话，不依赖误建“回复自己”的任务。
- 辅助功能依赖当前 macOS 钉钉界面结构。无法核对窗口、输入框、原消息或草稿时停止展示/采纳；跨进程检查与写入并非原子操作。
- 每分钟轮转最多 3 个相关会话，每个读取最近最多 30 条消息。权限不足、超出读取窗口、离线或回复关联不明确时可能漏学，不承诺全量采集。
- 提醒隐藏不等于任务完成，也不等于发送。桌面提醒的隐藏版本和折叠状态由原生助手的 UserDefaults 保存。
