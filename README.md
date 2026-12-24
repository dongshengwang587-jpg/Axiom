# Axiom Web

一个轻量的聊天前端，界面参考 ChatGPT 的侧栏和对话布局，使用原生 JavaScript 与 Vite。

## 启动

需要 Node.js 20.19+ 和已配置的 TrainPilot 后端。在项目根目录打开两个终端。

在第一个终端进入后端目录，激活项目的 Python 环境并启动服务。

~~~powershell
cd backend
python -m app.main web
~~~

在第二个终端启动前端。

~~~powershell
cd frontend
npm install
npm run dev
~~~

打开 http://127.0.0.1:5173/ 。首次使用时点击「立即注册」，填写用户名（可用邮箱）和两次相同的密码（12 至 256 个字符）。注册成功后，登录表单会保留用户名，重新输入密码即可登录。

刷新页面时，前端通过 `GET /auth/v1/me` 验证后端登录 Cookie。点击侧栏底部的「退出登录」会注销当前登录会话。

开发服务器和本地预览将 `/auth` 和 `/conversations` 转发到 http://127.0.0.1:8000 。部署静态构建时也要为这两个路径配置同源反向代理。现有聊天、附件和审批接口尚未按账号隔离，项目分组与定时任务仍由浏览器本地保存。请仅在本机使用。

## 当前页面功能

- 创建新会话、列出现有会话、读取会话历史。
- 发送消息并通过 SSE 等待 Agent 最终回复。
- 搜索会话、切换会话、移动端侧栏。
- 支持 Enter 发送、Shift+Enter 换行。

后端目前推送最终回复事件，不推送逐 token 内容。



# Axiom

Axiom 是一个面向本地科研与开发任务的 Agent 系统，提供 **FastAPI Web 后端（SSE 实时流）** 与 **Textual 终端界面（TUI）** 双入口。系统围绕 **本地混合长期记忆、Docker 沙箱隔离、Human-in-the-loop 人工审批流与外部 MCP 工具扩展** 构建，所有核心数据均基于 SQLite 本地持久化，无需额外部署外部数据库或向量库服务。

---

## 核心能力

| 模块 | 当前实现 |
|---|---|
| **三层架构与生命周期** | `infra` → `domain` → `app` 依赖注入装配，使用 `AsyncExitStack` 统一管理连接、沙箱、MCP 与后台任务优雅关闭 |
| **双端交互入口** | 统一 CLI 入口 `python -m app.main web`（FastAPI + SSE，支持 `Last-Event-ID` 续传与附件上传）和 `python -m app.main tui`（Textual 终端界面） |
| **混合长期记忆（本地化）** | 6 类科研记忆（`research_profile`、`research_idea`、`plan_constraint`、`experiment_fact`、`problem_resolution`、`research_progress`）；本地 SQLite 向量存储 + `jieba`/BM25 关键词检索 + RRF 融合 + 相关性底线过滤 + 类别均衡截断 + 必载约束自动注入；持久化 `CacheBus` 与 `MemorySyncWorker` 异步补偿同步 |
| **安全执行与 Docker 沙箱** | 按会话串行隔离管理 Docker 容器（无宿主机网络、只读根文件系统、CPU/内存限额、取消自动清理）；工作区文件读写统一做路径穿越校验 |
| **Human-in-the-loop 审批** | 工具按 `read_only` / `control` 分级，`control` 类写操作与沙箱命令自动挂起等待 Web/TUI 用户批准，实时推送工具状态事件 |
| **会话工作区自动管理** | 创建会话时自动创建专属工作区目录及 `log/` 子目录；切换或新建会话时，若原空会话无消息且无附件则自动回收工作区 |
| **外部 MCP 客户端接入** | 支持通过管理员 JSON 配置文件接入外部 `stdio` 与 `streamable_http` MCP Server，动态注册工具并复用审批与活动追踪链路 |

---

## 系统架构

```mermaid
flowchart TD
    Client["Web (FastAPI + SSE) / TUI (Textual)"] --> Bus["MessageBus (Inbound / Outbound)"]
    Bus --> Loop["AgentConsumeLoop (有限并发 / 同会话串行)"]
    Loop --> Ctx["MainTaskContextBuilder (指代扩写 / 类别分组 / 必载约束)"]
    Ctx --> Mem["MemoryService (SQLite Vector + BM25 + RRF)"]
    Loop --> Exec["AgentExecutor (Reasoner + Action)"]
    Exec --> Reg["ToolRegistry (参数校验 / 审批挂起 / 活动记录)"]
    Reg --> Builtin["内置工具 (文件 / 沙箱 / 网页搜索)"]
    Reg --> MCP["MCPClientManager (stdio / streamable_http)"]
    Reg --> Approval["ApprovalService & ToolActivityService"]
    Approval --> Bus
    Loop --> Decision["MemoryDecisionHandler"]
    Decision --> CacheBus["持久化 CacheBus"]
    CacheBus --> Mem
    SyncWorker["MemorySyncWorker (周期补偿索引)"] --> Mem
```

[create_app()](app/agent/bootstrap/__init__.py) 按顺序完成三层装配，启动后运行 4 个后台协程：
- `agent-worker`：消费入站请求，驱动 ReAct 执行、格式校验修复与记忆决策；
- `message-bus-dispatch`：将回复、审批请求、工具调用进度分发到 Web SSE 或 TUI；
- `cache-bus`：消费持久化记忆决策事件并落库；
- `memory-sync-worker`：周期扫描并补偿待同步或失败的向量与关键词索引任务。

---

## 快速开始

### 1. 运行环境
- Python **3.11+**
- 可用的 OpenAI 兼容对话模型 API（支持 Tool Calling 与 JSON 输出）
- 可用的 Embedding API（当前内置 `zhipu` 适配器）
- 使用沙箱工具需要本机安装并启动 **Docker**（Linux 环境也可配置 `bwrap`）

### 2. 安装依赖
在项目根目录创建并激活虚拟环境后，以可编辑模式安装项目（会注册内置插件 entry point）：

```bash
python -m pip install -e ".[dev]"
```

### 3. 配置环境变量
复制配置模板并填写实际凭据：

```bash
cp .env.example .env
```

核心必填项说明（完整配置项见 [.env.example](.env.example) 与 [app/agent/config.py](app/agent/config.py)）：
- 对话模型：`OPENAI_API_KEY`、`BASE_URL`、`MODEL`
- Embedding：`EMBEDDING_MODEL_CHOICE=zhipu`、`ZHIPUAI_API_KEY`、`ZHIPU_EMBEDDING_URL`、`ZHIPU_EMBEDDING_MODEL`、`DIMENSION`
- 本地路径：`SQL_DIR`（目录前缀，须以 `/` 结尾，如 `./.arain_pilot/sql/`）、`WORKSPACE_DIR`、`LOG_DIR`
- 沙箱配置：`BACKEND`、`IMAGE`、`CPU_LIMIT`、`MEMORY_LIMIT`、`NETWORK_ENABLED`、`WRITABLE_CACHE_MOUNTS`
- 外部 MCP（可选）：`MCP_CONFIG_FILE`（详见 [app/agent/mcp/README.md](app/agent/mcp/README.md)）

> 配置优先级：显式初始化参数 > `.env` > 系统环境变量 > 默认值。

### 4. 启动应用

**启动 Web 后端（FastAPI + Uvicorn）：**

```bash
python -m app.main web --host 127.0.0.1 --port 8000
```

启动后可访问 `http://127.0.0.1:8000/docs` 查看交互式 OpenAPI 文档。

### Web 注册与登录

在登录页点击「立即注册」，或在后端项目根目录运行 `python -m app.entrance.web.create_user alice`。用户名可以是邮箱，密码须为 12 至 256 个字符，不能全为空格。系统不预置账号，重复创建不会覆盖原密码。

| 请求 | 功能 |
|---|---|
| `POST /auth/v1/register` | 提交 JSON `{"username":"alice","password":"<新密码>"}`，成功返回 201 和用户 ID、用户名。重复用户名返回 409，格式错误返回 422。注册后需登录 |
| `POST /auth/v1/login` | 提交 JSON `{"username":"alice","password":"<创建时设置的密码>"}`，成功后返回用户 ID 和用户名，并设置有效期 12 小时的 HttpOnly Cookie |
| `GET /auth/v1/me` | 携带登录 Cookie 查看当前账号，未登录或过期时返回 401 |
| `POST /auth/v1/logout` | 注销当前 Cookie 对应的登录会话，返回 204 |

可在同一浏览器的 `/docs` 中依次测试这四个接口。账号和登录会话存放在 `training_agent.db` 的 `users` 和 `auth_sessions` 表中。注册接口允许自行创建账号，聊天、文件和审批接口尚未按账号限制访问。服务请仅在本机使用。

**启动终端界面（Textual TUI）：**

```bash
python -m app.main tui
```

---

## 内置工具清单

内置插件通过 [pyproject.toml](pyproject.toml) 的 `training_agent.plugins` entry point 注册，聚合于 [app/agent/plugin/builtin.py](app/agent/plugin/builtin.py)，共 9 个核心工具：

| 类别 | 工具名 | 权限 | 说明 |
|---|---|---|---|
| 文件与工作区 | `Read_file` | `read_only` | 读取当前会话工作区内的文本文件或递归读取目录（带路径穿越校验） |
| 文件与工作区 | `write_file` | `control` | 向工作区内的 UTF-8 文件追加写入内容 |
| 文件与工作区 | `get_directory_tree` | `read_only` | 查询目录结构（不展开符号链接） |
| 文件与工作区 | `get_current_workspace` | `read_only` | 查询当前会话工作区的绝对路径 |
| 信息检索 | `web_search` | `read_only` | 通过 Exa MCP 端点检索网页信息与来源链接 |
| 沙箱执行 | `CreateSandbox` | `control` | 为当前会话启动隔离沙箱容器并挂载工作区 |
| 沙箱执行 | `run_sandbox_command` | `control` | 在当前会话沙箱内执行命令并返回退出码与输出 |
| 沙箱执行 | `SandboxStatus` | `read_only` | 查询当前会话沙箱状态 |
| 沙箱执行 | `DeleteSandbox` | `control` | 停止并销毁当前会话沙箱容器 |

外部 MCP 工具由管理员配置文件动态加载，默认全部为 `control` 权限，详细接入方式见 [app/agent/mcp/README.md](app/agent/mcp/README.md)。

---

## Web API 概览

- `POST /conversations/v1/conversations`：创建新会话（自动创建会话工作区并回收其他空会话工作区）
- `GET /conversations/v1/conversations`：列出非空历史会话
- `GET /conversations/v1/conversations/{conversation_id}/messages`：获取会话历史消息
- `POST /conversations/v1/conversations/{conversation_id}/messages`：提交消息（支持携带已上传的 `attachment_ids`），返回 `run_id` 与 SSE 地址
- `GET /conversations/v1/conversations/{conversation_id}/runs/{run_id}/events`：SSE 实时流（推送 `tool_call_updated`、审批事件与最终结果，支持 `Last-Event-ID` 断点续传）
- `GET /conversations/v1/conversations/{conversation_id}/tool-calls`：查询工具调用记录与活跃运行
- `GET /conversations/v1/conversations/{conversation_id}/approvals`：查询待审批列表
- `POST /conversations/v1/conversations/{conversation_id}/runs/{run_id}/approvals/{approval_id}/decision`：提交审批决定（`approved` / `rejected`）

---

## 项目结构

```text
app/
├── main.py                    # CLI 统一入口（web / tui）
├── agent/
│   ├── bootstrap/             # infra / domain / app 三层组装与运行时生命周期
│   ├── bus/                   # MessageBus、持久化 CacheBus 及事件定义
│   ├── context/               # MainTaskContextBuilder、RunContext 与主提示词
│   ├── domain/                # 领域 DTO、审批与记忆决策契约
│   ├── embedding/             # Embedding 客户端抽象与实现
│   ├── llm/                   # Provider、AgentExecutor、响应校验与格式修复
│   ├── looping/               # AgentConsumeLoop 与 MemoryDecisionHandler
│   ├── mcp/                   # 外部 MCP 客户端、连接管理与工具适配
│   ├── memory/                # 混合检索（SQLite Vector + BM25 + RRF）与索引补偿
│   ├── plugin/                # 插件接口、entry point 加载器与内置插件注册
│   ├── react/                 # Reasoner 与 Action
│   ├── repositories/          # 领域仓储 Protocol 接口
│   ├── sandbox/               # Docker / bwrap 沙箱抽象、实现与镜像 Dockerfile
│   ├── services/              # 会话、工作区、附件、审批与工具活动服务
│   ├── store/                 # SQLite 持久化 Store 与本地 SQLite 向量存储
│   ├── tools/                 # Tool 基类、ToolRegistry、ToolSection 及内置工具
│   ├── utils/                 # 基础工具函数
│   └── workers/               # MemorySyncWorker 后台补偿任务
├── backend/
│   ├── tui/                   # Textual 终端应用与审批页面
│   └── web/                   # FastAPI 路由、SSE 推送与服务容器
└── log/                       # 日志配置
tests/                         # 单元测试与评测样例
```

---

## 测试与检查

运行核心单元测试：

```bash
python -m pytest tests/test_memory_retrieve.py tests/test_workspace_lifecycle.py tests/test_web_attachments.py -q
```

静态代码检查：

```bash
ruff check app tests
```

---

## 当前限制

- **无桌面环境下的 TUI**：`app/backend/tui/app.py` 导入了 `tkinter`，在无图形界面的服务器环境下建议使用 Web 模式。
- **Windows 下的 Docker 沙箱**：`DockerSandbox` 使用了 POSIX 下的 `os.getuid()` / `os.getgid()`，建议在 Linux 或 WSL2 环境中运行 Docker 沙箱。
- **前端界面**：Web 端当前提供完整的 REST + SSE API，尚未内置独立前端 SPA 页面。
