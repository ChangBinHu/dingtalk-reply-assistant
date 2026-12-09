# Local Knowledge Sources Implementation Plan

> **For Claude:** Use executing-plans to implement this plan task-by-task.

**Goal:** 配置本地知识文件夹，依据 Markdown/TXT 生成有文档引用的回复。

**Architecture:** 保留 projects 配置和主资料来源 ID，新增 kind=code/knowledge（旧配置默认 code）。复用有上限的本地检索；知识库无需 Git。路由可以选择最多两个辅助来源，所有来源使用带 ID 的引用路径避免重名冲突，最终引用仍逐条验证。

**Tech Stack:** Python standard library, existing Codex JSON schemas, vanilla JavaScript.

### 1. Configuration and retrieval
- Modify assistant_app/config.py and assistant_app/analysis.py; create tests/test_knowledge.py.
- First test old configuration migration, invalid kind, nested Markdown/TXT retrieval, no Git invocation, and excluded symlinks/binary files.
- Run `python3 -m unittest discover -s tests -p test_knowledge.py`; expect failures before implementing kind-aware retrieval and snapshots.
- Preserve code retrieval defaults. Knowledge snapshots hash bounded supported files to detect edits without Git.

### 2. Grounded multi-source analysis
- Extend routing with related_source_ids and kind catalog metadata; retain primary ID for existing task storage.
- Bound sources to three configured IDs, namespace paths when multiple sources, validate citations as before.
- Test combined sources, unknown IDs, same-name files, document changes and hallucinated references.
- Prompts distinguish documentation statements from deployed/verified behavior and treat excerpts as untrusted.

### 3. Settings and evidence UI
- Modify web/app.js and web/index.html: 资料来源, source kind selector, generic local folder picker, document format hint, source-aware evidence metadata.
- Update README.md with supported formats and limits.
- Run full unittest discovery, node syntax check, diff check, restart local backend and verify safe configuration metadata. No DingTalk sends or release implied.
