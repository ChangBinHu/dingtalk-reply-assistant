# macOS Distribution Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** 构建可供其他用户安装的独立 macOS App 和可复现 DMG 分发流程。

**Architecture:** App 内置冻结的 Python 后台与 Web 资源，由原生启动管理器管理进程。首次启动以空配置进入引导，CLI 与账号属于安装者本人；正式分发要求 Developer ID 与公证。

**Tech Stack:** Swift/AppKit、Python stdlib、PyInstaller、codesign、notarytool、hdiutil。

---

### Task 1: 干净配置与初始化检查

Files: assistant_app/config.py, assistant_app/setup.py, assistant_app/server.py, tests/test_setup.py, web/index.html, web/app.js。

1. 新增测试：空项目默认可启动、不含个人目录、保留已有配置、缺失 CLI 有可读状态。
2. 运行 `python3 -m unittest tests.test_setup -v` 验证失败。
3. 默认 projects=[]、private_mode=off、listen_at=false；新增只读 health/setup 接口与首启引导。
4. 运行上述测试及全部 unittest，修复回归；保存修改。

### Task 2: 原生后台生命周期

Files: native/BackendLauncher.swift, native/FloatingAssistant.swift, scripts/floating.py, assistant_app/directories.py, tests/test_directories.py。

1. 内置后台存在时探测兼容健康接口，空闲端口启动子进程，冲突明确提示；首启打开设置。
2. 退出只停止自己的进程；目录选择使用运行 App 的绝对路径，保留源码版路径兼容。
3. 编译原生程序并执行 `python3 scripts/floating.py test`，不覆盖当前安装。

### Task 3: 可复现打包与发布门槛

Files: scripts/package.py, scripts/backend_entry.py, packaging/requirements.txt, docs/distribution.md, tests/test_packaging.py, .gitignore。

1. 测试构建参数校验、文件白名单和正式发布前置条件。
2. 固定 PyInstaller 版本、冻结后台及 Web，收集第三方许可；编译 Swift，签名，生成 DMG 与 SHA256。
3. 正式模式必须 Developer ID + notarization profile，公证失败不标正式；测试模式显式命名 preview。
4. 在临时 HOME/state 下运行冻结后台（--no-listen），验证 HTTP 页面、健康和默认状态，终止后确认退出。
5. 完成全部 Python/Swift/JS 检查，审计分发文件；记录架构、系统兼容性和未验收项。
6. 提交并推送代码。证书不足时只提供测试包/草稿发布，说明正式发布阻塞。
