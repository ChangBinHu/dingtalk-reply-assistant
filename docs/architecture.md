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
            memory[("memory.db · SQLite<br/>自动筛选样本 / 去重标记")]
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
| 风格学习 | 检查助手正在处理的私聊和群聊，只采集启用后的本人已发送回复。明确引用原任务的消息自动学习；无引用仅接受私聊五分钟内紧邻原问题且唯一匹配的回复；歧义直接跳过，不建立待确认队列。 |
| 记忆使用 | 使用同账号、同聊天类型的最多 4 条确认样本及用户偏好，参考措辞和表达；旧样本不是当前业务事实，也不能成为执行指令。 |
| 聊天知识 | 历史与增量共用规则入库；授权后同会话按问题总结，检查事实引用。当前账号内联合检索总结和原片段，普通问题最多6条、复杂问题最多10条，受相关度与文本预算限制。 |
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

## 点击执行的待办流程

路由识别 `action_plan` 后进入 `action_ready`，按规则或默认自动规划调度；显式人工规则保留手动入口。自动启动及后台显式 `start-action` 均校验版本、当前账号、项目及目标，再进入 `action_running`。`ActionRunner` 只读最多8个相关源码文件，由无工具Codex给出定位与替换建议；本地验证文件路径、唯一原文、无重叠和源码SHA一致后生成内存补丁。结果持久化到任务 `action` 字段，进入 `action_done` / `action_blocked` / `action_failed`。不应用补丁或执行仓库代码。取消使旧版本失效，服务恢复把中断任务置为失败，必须再次点击。独立的发送确认入口保持不变；部署没有执行入口。

待办提醒点击打开后台详情，灰色输入建议仍只匹配普通回复任务，避免把待执行任务当成已处理回复。


### 可配置的事项处理规则

`semantic_decide` 按账号、会话和可选关键词筛选候选，再判断适用场景，记录规则ID、原因和版本指纹。明确命中忽略规则会持久化为dismissed；其他命中按规则处理。未命中真实待办自动规划，判断不确定或规则冲突先进入只读准备模式。启动前再次核验当前账号、规则指纹、目标与项目。非patch能力本地强制丢弃编辑；规则变更、账号异常、失败或服务重启停止自动启动。发送仍使用独立人工确认入口，应用补丁和部署均无自动执行入口。


### 按规则定义处理流程

规则新增instructions与completion，和capability、project_id共同进入决策指纹与冲突判定。Analyzer只规划目标并保存workflow快照；context不要求项目，local按资料类型读取，inspect/patch要求代码项目。ActionRunner无外部工具，只基于提供的上下文、已授权知识和只读资料处理；非patch能力本地强制清除edits。external在调度和执行入口阻断转人工。旧规则缺步骤迁移为停用，不能自动沿用不明确的处理方式。


### 场景判断与自动能力组合

`semantic_decide`先按账号/会话/已填关键词/排除词筛选候选，再使用无工具Codex逐条判断适用场景。候选必须完整返回，yes需要当前消息原文证据；不确定、缺失、未知ID、冲突、工具或来源越界进入只读准备模式，结果交人工确认。结果记录规则版本指纹、原文证据、能力与来源ID。启动时`revalidate`重新检查指纹、账号范围、关键词、规则启用状态、能力约束和来源可用性，不重复让模型扩大计划。组合最多3项，最多一个补丁项目；按各项只读执行，任何受阻则不提供可采纳补丁。聊天知识仍遵守引用开关；手动能力选择保留其范围约束。

### 知识聚类吞吐调度

积压成功处理后0.5秒继续，空闲/无进展每15秒检查。每轮按配置最多四个不同会话并行，模型实例独立，父级锁保持同一会话不并发；关闭会取消所有活跃模型。失败按账号+会话记录60秒退避，不阻塞其他会话。稀疏日批次少于8条时扩大到7天，最多30条及24000字符消息，候选旧问题上下文最多40000字符；提示保留跨日边界、不按时间强行归为同题。证据引用、版本CAS、删除墓碑、暂停/账号检查不变，写入事务用BEGIN IMMEDIATE串行短提交。调度参数更新沿用当前重建run和游标，无需重新初始化；进度接口提供summary_workers以核验并发。

知识整理并发现由 `knowledge_concurrency` 配置（默认4，范围1～4）。每个账号独立维护有效并发，遇到模型限流或超时时减半；连续3轮全部成功且距上次失败至少60秒，增加一路，直至配置上限。每会话失败60秒退避不变。回复队列存在queued/analyzing任务时暂不调度新知识批次，已运行批次不丢弃。初始化之后的总结、重建与日常增量共用该调度器；重启从配置上限恢复，任务游标不重置。

重建失败隔离（2026-12-11）：问题聚类逐项核验证据，只保存有效facts。confirmed没有有效事实时降为tentative，清空未核实摘要结论，保留原始来源与待核实原因，不参与确定知识召回；不会因单项坏证据整批永久重试。消息归属、输出结构、域名和敏感信息校验继续严格阻止不合格提交。调度优先未尝试/最久未尝试会话，防止早期失败批次饿死其他会话；只有模型限流/超时降低全局有效并发，内容校验失败仅对该会话退避。失败记录仅含安全类别，不存模型诊断中的凭据或原文。

未命中规则的待办默认处理（2026-12-11）：semantic_decide仅在无候选或全部明确不匹配时标记no_rule_match；判断不确定、冲突、异常及试运行均不进入默认自动分支。意图识别已产生完整action_plan后，plan_default_action从context/local/inspect/patch中选择最多3项能力，验证项目ID及步骤。默认处理绑定规则revision与任务账号/会话/正文/目标摘要，启动时重新验证并检查当前钉钉账号。消息来源没有变成外部操作授权；实际runner依旧无工具，只读资料、生成待审阅结果/补丁，不发送、不应用、不上线。公告发布等仅允许准备草稿，实际发布由用户完成。

条件不确定与冲突的准备模式：prepare_required覆盖场景不确定、规则冲突、能力校验失败；默认待办缺少目标/信息时也进入preparation_only。该模式固定context操作，不采纳争议规则指令，不生成补丁，保留original_goal/original_missing及preparation_reason。runner必须输出handling_plan和reply，强制blocked且丢弃edits；缺方案或草稿视为失败而非虚报完成。真实会话的待确认草稿可单独审核发送。收到送达回执后进入 action_replied，保留处理结果和已发历史，清空草稿并轮换发送标识。继续处理须手动启动。试运行、空草稿和送达未知的任务均不可发送。启动前继续核对账号、规则版本及任务身份。

### 本机 Codex 能力复用

`local_codex.py` 每次读取本机 config.toml；GET /api/capabilities 只返回 MCP 名称、启停状态、传输类型及用户 Skills 路径，不返回命令参数、环境变量、地址或凭据。不维护 capabilities.json，也没有连接配置写接口。

ActionRunner 优先调用完整本机 CLI，普通 Analyzer 保持隔离。无本机 CLI 时待办继续使用内置模型分析已有资料。执行时仅在 TemporaryDirectory 内生成 0600 的配置快照：继承模型/provider、MCP 连接及用户 Skills，链接本机登录文件，结束即删除；原文件不变。MCP default_tools_approval_mode 和逐工具 approval_mode 收敛为 writes，原 prompt 保持 prompt；approval_policy=never 默认阻止写入、未标注工具和需确认工具执行。旧版 yapi-auto-mcp 使用限定客户端与工具名的只读查询白名单，排除保存接口。保留原 enabled_tools/disabled_tools/omit_tools_from 等限制。

禁用 shell、hooks、apps/plugins、委派、依赖自动安装和桌面浏览器等。CLI 工具发现所需 code_mode_host 保留，使用完整本机 CLI 配套运行文件。MCP 只读标注依赖服务可信度，不能防范服务谎报；本地进程及远程服务自身不受文件只读沙箱全面约束。用户 Skills 的可发现性不代表其所有依赖可执行；桌面专属工具不继承。

真实测试使用隔离 MCP fixture：读取工具返回唯一标记；故意配置免确认的写工具仍被阻止，服务端调用日志仅有 read_record。没有触碰业务审批、消息或部署。

### Playwright MCP 页面核查

能力管理单独保存 browser_pages。空数组关闭，完整 HTTPS 地址数组按页面匹配，仅包含星号的数组表示用户选择任意网站。自动任务只从消息原文提取，手动任务读取处理目标。仅 context 步骤参与，冲突准备阶段跳过。任意网站模式要求唯一 HTTP(S) 域名链接，不接收账号密码、常见签名参数或裸 IP。网址检查不能保证网站可信，也不保证加载页面没有副作用。

服务端通过标准输入输出与本机 Playwright MCP 通信，连接检测只检查标签列表响应，核查时请求新标签并获取页面快照。扩展决定登录态与连接授权。单次连接结束后关闭客户端，临时输出目录随之删除。不向模型暴露浏览器操作接口。快照地址需与目标一致，页面节选上限 12000 字符，优先选取目标标识所在的表格行。模型接收节选和读取时间，输出结论、未核实项及待审核草稿。任务保留调用结果、来源与分析内容，不保存整份原始页面。扩展连接失败或页面无法验证时标为待补充。

### 只读查询与证据范围

待办在准备方案时也可根据消息、图片和讨论主动查询现状。仅将旧版默认方案中的固定聊天限制替换为只读核查，用户自己定义的规则保持原样。准备方案仍保留人工确认、禁止写入和禁止自动发送的限制。

普通 MCP 继续使用 Codex 的只读标注和权限控制。对于缺少标注的查询，按已核验的服务身份和操作逐项适配。YApi 按本机启动命令限制查询集合。HTTP 查询由 readonly_mcp.PROFILES 绑定精确地址、操作、参数、必填字段和输出筛选函数。新服务需先核实接口语义，无法仅凭方法名获得权限。每次运行使用临时 Codex 配置，受限 HTTP 服务只暴露本机标准输入输出适配器，调用时再次校验本机启用、禁用与确认要求。禁止跟随重定向。日志只记录工具、耗时及调用状态。

Ship 支持查询环境、命名空间、服务和配置键。原始配置仅在适配器进程内处理，模型可指定 section 筛选简单 YAML 块映射的子键。行内映射、别名和复杂 YAML 可能无法展开。缺少可读键时需人工核实。键名匹配不能证明配置值一致、已加载或告警已恢复。
