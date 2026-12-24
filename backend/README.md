# Axiom

Axiom 是一个面向本地科研与开发任务的 Agent 系统，提供 **FastAPI Web 后端（SSE 实时流）** 与 **Textual 终端界面（TUI）** 双入口。系统围绕 **本地混合长期记忆、Docker 沙箱隔离、Human-in-the-loop 人工审批流与外部 MCP 工具扩展** 构建，所有核心数据均基于 SQLite 本地持久化，无需额外部署外部数据库或向量库服务。
