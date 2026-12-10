# 安装钉小助

钉小助是个人开发的本机助手，不隶属于任何公司，也不是钉钉官方插件。

## 当前安装包

首次提供 Apple Silicon（M 系列）测试包。系统最低版本见同目录 build.json；当前使用 macOS 26 构建，仅完成本机隔离环境验证，不宣称支持更早系统或 Intel。

名称含 preview 的包尚未通过 Apple Developer ID 签名及公证，不能当作正式发布版本。macOS 可能阻止打开；仅在确认来源与 SHA256 后，按系统“隐私与安全性”的提示决定是否允许，不要关闭 Gatekeeper 或批量移除安全属性。测试 App 使用独立标识；不要与原有钉小助同时运行。

1. 打开 DMG，将 App 拖到 Applications，再从 Applications 启动。不要直接在只读磁盘映像中长期运行。
2. 菜单栏出现“钉小助”，后台自动启动，首次打开配置页面；不需要 Python、源码或编译工具。
3. 安装包已内置 DWS 和 Codex CLI，无需额外安装 Homebrew、Node.js 或命令行工具。Git 是可选依赖，仅用于读取本地代码的分支、提交和修改状态；缺少 Git 不影响文件分析。
4. 在配置页点击“登录钉钉”，完成官方授权。Codex 启动时自动检查并复用已有登录；没有可用登录时才提示“登录 / 重试”，不会自动弹出授权页。需要切换账号时再手动点击“切换账号”；失败、超时或取消后可重试，不用重装。钉钉企业权限不足仍需管理员处理。Codex 使用自己的账号及额度，软件内登录使用独立本机凭据目录，成功后才切换账号；失败和取消保留旧凭据，不随安装包分发。未在软件内登录时可检查并复用已有 CLI 登录。登录不会自动开启消息监听。
5. 添加自己的本地代码目录，设置监听范围并保存。初始不带任何项目，不监听消息，不学习记忆。
6. 从“钉小助 → 授权辅助功能”完成 macOS 授权。灰色建议只在匹配且空的输入框展示；第一次回车采纳填入，之后发送由你手动操作。

DWS 使用固定版本官方归档与 SHA256 校验，Apache-2.0 许可及 NOTICE 随包附带；不会复制开发者的 DWS 账号或配置。首次启动将校验后的内置程序复制到用户数据目录 runtime/dws，供 DWS 释放运行文件，不改写 App 签名封装。DWS 登录状态由官方 CLI 保存在使用者目录中。安装包内 DWS 随钉小助升级，不调用全局 DWS 自动更新。

## 悬浮小人与提醒

小人及动画共用“显示悬浮小人及动画”开关，默认开启，可一起关闭。桌面消息提醒独立控制，可只显示列表或只保留小人。双击小人打开本机管理后台，拖动可调整位置。悬停时微笑、眼睛跟随鼠标、胳膊摆动；分析时显示橙色天线呼吸光晕。遵循 macOS“减少动态效果”设置。透明空白区域不拦截下层点击，动画不扩大点击范围。

提醒采用独立半透明胶囊，无外层大框；顶部紧凑工具条支持清空和收起，多条可滚动。关闭按钮位于胶囊左上角外侧，悬停显示。胶囊间隙和圆角透明区域可点击到下层窗口。

## 聊天知识库

后台「聊天知识库」支持初始化当前账号可读取的历史私聊与群聊，显示进度，并可暂停、继续和失败重试。临时网络、超时、限流与服务端错误会自动重试当前页最多 5 次，后台显示次数和等待时间；明确授权或参数问题会停止并提示。重试耗尽仍保留断点。历史覆盖受钉钉授权、搜索权益及数据保留范围限制，不代表能读取所有已删除或不可访问的消息。

「持续接收」开启后，通过独立订阅增量整理所有收到的私聊和群聊，不会因此增加回复提醒。筛选、去重和存储在本机完成，排除规则识别出的日程、闲聊、通话摘要及敏感凭据；开启 Codex 授权后按同一问题关联上下文、分批总结；区分有依据的结论、未确认讨论和未解决问题，仍可能遗漏或误判，可查看来源、搜索、删除并导出。

知识保存在用户数据目录的 `chat-knowledge.db`，按账号隔离。新安装默认关闭收集和引用。开启「允许 Codex 引用」后，筛选后的聊天上下文会分批交给当前 Codex 模型聚类总结；回复生成时联合检索问题总结与原知识片段，最多选取 4 条相关结果，审核详情显示引用来源。旧总结会重新检查证据，未确认内容不作为回答事实。数据保存在本机，但这些授权内容会传给模型服务。此授权与回复风格记忆独立，仍需用户确认后发送。

## 隐私与退出

问题和检索到的代码片段交给使用者自己的 Codex 模型服务；启用记忆后，生成回复也可能使用少量本地回复样本。安装包不含开发者聊天、账号、密钥、项目配置或记忆库。

本机数据保存在 `~/Library/Application Support/DingCodeAssistant`，退出 App 保留。App 只终止自己启动的后台；检测到已有兼容后台时复用且不负责停止它。老源码版 LaunchAgent 需先通过原项目 `python3 scripts/manage.py uninstall` 停止，保留配置和记录后再迁移，不要两个版本同时运行。

遇到启动失败可从菜单打开后台日志。卸载：先退出钉小助，再删除 Applications 中的 App；若不再需要历史，可自行备份后删除上述数据目录。辅助功能权限可在系统设置中移除。

## 开发者构建与正式发布

```sh
uv python install cpython-3.13.12-macos-aarch64-none --install-dir .build/python --no-bin
.build/python/cpython-3.13.12-macos-aarch64-none/bin/python3 -m venv .build/package-arm64
.build/package-arm64/bin/python -m pip install -r packaging/requirements.txt
.build/package-arm64/bin/python scripts/package.py --version 0.3.0-preview.7
```

构建将冻结 Python 后台、收集 Web 资源和第三方许可、编译 Swift、签名测试包，执行全新状态目录的 HTTP/退出测试与原生后台生命周期测试，再创建 DMG 和 SHA256SUMS。输出 dist，不覆盖开发者正在使用的本机签名版本。

正式发布需要 Apple Developer Program 提供的 **Developer ID Application** 证书与私钥，以及已保存的 notarytool 钥匙串凭据 profile。不要把证书密码、Apple ID 密码或 API 私钥写到项目中。

```sh
.build/package-arm64/bin/python scripts/package.py --version 0.3.0 \
  --release --identity 'Developer ID Application: YOUR NAME (TEAMID)' \
  --notary-profile dingcode-notary
```

正式流程失败即停止，不回退到自签名；成功前不得发布为稳定版本。发布前还应在另一台干净 Mac 完成安装、账号授权、目录选择、灰字滚动、普通输入、首次回车只填入、退出重启和升级权限保留测试。正式证书变更可能需要一次辅助功能重新授权。

参考：[Apple 分发与公证](https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution)、[PyInstaller 许可证例外](https://www.pyinstaller.org/en/stable/license.html)。
