# DingTalk Code Assistant Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Build a local multi-project code-aware DingTalk assistant with mandatory human approval.

**Architecture:** Python owns event subscriptions, bounded code retrieval, durable tasks and sending. Codex receives text evidence without shell/MCP tools. A loopback web UI configures projects/contacts and approves immutable draft versions.

**Tech Stack:** Python 3 standard library, SQLite, HTML/CSS/JavaScript, dws CLI, Codex CLI.

---

## Task 1: Durable workflow
- Files: assistant_app/store.py, config.py, tests/test_core.py.
- Write failing unittest coverage for duplicate delivery, missing confirmation, stale version, concurrent send claims and recovery.
- Implement SQLite transactions and validated project/contact configuration.
- Run `python3 -m unittest discover -s tests -v`; expected workflow cases pass.

## Task 2: Event adapter and analysis
- Files: assistant_app/dingtalk.py, analysis.py, service.py; tests/test_adapters.py.
- Test nested event parsing, self-event rejection, unsupported formats, exact targets, routing ambiguity and code traversal exclusions.
- Implement managed dws consume processes, retry/status, code evidence collection and schema-constrained Codex subprocess.
- Test fake executables; run one real Crushie analysis without sending messages.

## Task 3: Review UI and HTTP API
- Files: assistant_app/server.py, __main__.py; web/index.html, app.js, style.css; tests/test_http.py.
- Test host/origin/token validation and review/send transitions before implementing APIs.
- Build task list, analysis evidence, editable draft, review confirmation, configuration and listener status.
- Verify no message content becomes HTML and no arbitrary recipient is accepted from browser approval requests.

## Task 4: Local installation and acceptance
- Files: scripts/manage.py, README.md, config.example.json.
- Add macOS LaunchAgent install/start/stop, diagnostic command and manual sample ingestion.
- Test local service through HTTP, inspect UI, execute full unittest suite and Python compilation.
- Record verified vs unverified external behavior and private-message capability limitation.

## Progress
- [x] Design approved; local CLI contracts inspected.
- [x] Durable workflow.
- [x] Event adapter and analysis.
- [x] Review UI and HTTP API.
- [x] Local installation and automated/browser acceptance.
- [ ] Real incoming-message-to-confirmed-send acceptance (requires an actual incoming message and user review).
- [ ] Any-person private messages (no supported full-coverage endpoint found in installed dws).
