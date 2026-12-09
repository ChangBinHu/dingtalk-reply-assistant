# 内置 DWS 与登录 Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** 安装包包含 DWS，用户从页面登录授权、失败后重试，无需单独安装 DWS。

**Architecture:** 使用官方 v1.0.71 macOS arm64 归档，固定 SHA256 并保留许可。冻结后台将 Resources/tools/dws 校验后复制到用户数据目录的版本化 runtime/dws 目录再运行，避免 DWS 自解压破坏 App 签名；源码模式保留 PATH 查找。登录请求经本地认证 POST 触发，独立线程执行官方浏览器 OAuth；状态只返回安全的类别和文案，不返回命令输出或凭据。

**Tech Stack:** Python subprocess/threading、现有 HTTP 服务和原生 Swift App、PyInstaller。

## 已确认设计

用户批准内置 DWS、软件内登录、失败重试，并要求验证后更新发布。凭据由 DWS 管理，配置保留；Codex/Git 仍需自行安装。登录不自动开启监听、修改监听范围或发送消息。企业权限不足明确显示，无法由安装包绕过。

## 执行步骤

1. `tests/test_auth.py` 先覆盖内置路径优先、缺失不回退、超时/权限/取消错误分类、重试与重复登录；先运行得到失败。
2. 新增 `assistant_app/runtime.py`、`assistant_app/auth.py`；修改 dingtalk/setup/service/server，POST 登录/检查接口沿用 token/origin 防护。
3. 修改 web/index.html 与 app.js，显示内置状态、登录进度、重试、账号核验与监听独立状态。只轮询本地登录状态，不轮询钉钉历史。
4. 新增固定版本下载构建脚本/manifest/第三方许可，package.py 拷贝 DWS 后统一签名；干净 HOME/PATH 验证内置命令存在、配置为空、无登录请求。
5. 全量 unittest、Swift 策略及 JS 检查；打包 v0.3.0-preview.7、挂载校验与无系统 DWS 冒烟测试；提交推送并发布预览版，核验远端摘要。实际用户授权需本人交互，测试不声称完成另一台 Mac 实际登录。
