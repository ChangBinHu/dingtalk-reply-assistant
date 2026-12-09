# 钉钉代码助手

运行在个人电脑上的技术回复助手：接收钉钉消息 → 自动匹配本地项目 → 检索代码并分析 → 生成可编辑草稿 → **你确认后发送**。

## 启动

需要 Python 3.10+、`dws`、`codex` 和 Git。已在 macOS / Python 3.14 环境验证。无需安装 Python 依赖或数据库。

```bash
cd /Users/zyb/projects/dingtalk-code-assistant
dws auth status --format json
codex login status
python3 -m assistant_app
```

打开 http://127.0.0.1:8765 。首次创建配置并预置 Crushie 本地目录；其他电脑请修改配置中的目录。

常驻后台并在登录电脑时启动：

```bash
python3 scripts/manage.py install
python3 scripts/manage.py status
python3 scripts/manage.py stop
python3 scripts/manage.py start
python3 scripts/manage.py restart
python3 scripts/manage.py uninstall
```

安装前先退出手动运行实例。`uninstall` 保留配置与任务。电脑休眠、关机或断网时无法实时监听；目前不承诺离线期间消息补投。

## 使用

1. 在「项目与监听」配置项目名称、目录、业务说明、关键词。项目不明确时，任务进入「待选项目」。
2. 群 @我监听无需逐群配置；私聊选择“任何人”即可，无需填写联系人；也可切换为指定联系人或关闭。
3. 收到消息后，后台创建任务、检索本地代码并调用 Codex。通常 1～3 分钟；草稿生成后尝试显示 macOS 通知。
4. 在审核页查看原问题、分析结论、源码位置、本地分支和提交、仍需核实的信息。
5. 编辑草稿，点击「审核并发送」，核对目标及最终文字，再点击「确认并发送」。发送使用个人身份，保留 dws 默认 AI 角标。
6. 「试运行一个问题」使用真实代码分析，但该类型任务永远不能发到钉钉。

**全量私聊需要 dws v1.0.71 或更新版本。** 使用官方 `user_im_message_receive_o2o_all` 事件，无需逐个配置联系人。仅监听群 @我，不订阅所有群消息。以页面“监听中”状态确认订阅就绪；未就绪失败会停止，排查后点击重新连接。升级 dws 后如旧消息总线不兼容，先停止本助手，再让旧总线优雅退出并重新启动。

## 分析边界

- 支持多项目，根据明确项目名、关键词和模型语义选择；不确定时交给人工。
- 本地检索选择最多 12 个代码片段，附真实相对路径和行号。不是完整代码审计，也没有连接生产日志、数据库或线上部署信息。
- 当前代码检索先由模型生成关键词，再扫描源文件并提取相关片段；单文件上限 256 KB、总读取上限 50 MB、最多扫描 12000 个文件。
- 跳过 `.git`、`conf`、`config`、环境文件、依赖目录、符号链接和技能/代理指令文件；对常见敏感赋值做遮蔽。这不是完整的秘密检测器。
- 模型收到问题、最近已接收的同会话消息、项目描述和相关代码片段；**不是离线推理**。仅使用 Codex 登录凭证，隔离用户配置、插件、MCP、浏览器和 shell 工具。没有发送消息的模型工具。
- 第一版优先处理文本。图片、语音或无法解析的消息提示人工查看。不会自动读取完整聊天历史。
- 原消息、草稿与证据保存在本机 SQLite。每条任务绑定原会话、组织、草稿版本；发送超时或服务中断会进入「待核实发送」，不会自动重试。请直接到钉钉确认结果。

## 数据与排查

默认数据目录：`~/Library/Application Support/DingCodeAssistant/`

| 文件 | 用途 |
|---|---|
| `config.json` | 项目、联系人和监听配置 |
| `tasks.db` | 消息、分析、草稿和发送状态 |
| `service.log` / `service-error.log` | 后台启动和错误日志，不主动记录消息正文 |

配置更改可通过网页保存；手动修改配置后需重启。macOS 通知由系统的「脚本编辑器/osascript」通知权限控制；通知未显示不影响网页审核。

- 没收到消息：检查页面监听状态、`dws auth status --format json`、`dws event status --event user_im_message_receive_at --format json`。
- 自己发的消息不会作为接收事件回来，联调需其他人发送或 @你。
- 分析失败：检查 `codex login status`、网络及模型名称；可以在任务页重新分析。
- 停止服务使用管理脚本或 Ctrl-C；不要对 dws consume 使用 `kill -9`，以免遗漏订阅清理。
- 页面只监听 `127.0.0.1`，请勿反向代理到外网。每次进程重启会刷新页面会话令牌。

## 验证

```bash
python3 -m unittest discover -s tests -v
python3 -m compileall -q assistant_app scripts
node --check web/app.js
```

单元测试使用假发送函数，绝不发真实钉钉消息。可以用 `python3 -m assistant_app --no-listen --state-dir /tmp/dingcode-demo --port 8766` 进行独立的本地试运行。

### 本机悬浮助手（macOS 验证版）

```sh
python3 scripts/floating.py build
python3 scripts/floating.py start
python3 scripts/floating.py probe
python3 scripts/floating.py test
```

安装位置：`~/Applications/DingCodeFloating.app`。在系统设置 → 隐私与安全性 → 辅助功能中添加并开启该应用。菜单栏「钉答」可查看状态、打开审核网页或退出。独立应用的权限与终端诊断权限分开，`probe` 成功不代表独立应用已经授权。

切回钉钉后，待审核的真实私聊草稿需要同时匹配聊天标题与屏幕上可见的完整原消息，才会在输入框上方显示灰色建议。原消息不在可见区域、草稿已忽略、输入框非空或布局无法识别时不显示。菜单可打开“预览灰色建议（不填入）”检查样式，再次点击关闭预览；预览没有采纳功能。

核对当前确实是与该人的**私聊而非群聊**后勾选确认，再点“采纳到输入框”。采纳仅通过 AXValue 写入，绝不调用发送接口、使用剪贴板、模拟回车，也不把任务标为已发送。你在钉钉手动发送；网页里仍是待审核状态，避免再次发送，可手动忽略该任务。同一应用运行期间已采纳的同版本草稿不再显示。

限制：这是基于当前 Mac 版界面结构的原型，尚无与消息接口一致的稳定会话 ID，不能仅凭姓名保证收件人身份，也未独立验证当前窗口的群/私聊类型；因此必须人工核对会话，群消息草稿暂不支持。布局变化时停止匹配。采纳前重读窗口、输入框和草稿版本，但跨进程的检查与写入不具备原子性，采纳时请勿同时切换聊天。实际写入效果需用户点击采纳验证，首次诊断只验证了可写属性，未修改真实输入框。原网页管理与审核仍可使用。
