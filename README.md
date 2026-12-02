# TrainPilot

TrainPilot 是面向模型训练实验的 Python Agent 原型。它通过终端界面或 Web API 接收问题，结合会话记录、长期记忆与工具调用处理工作区、文件、实验记录和执行故障。

当前发行包名为 `training-agent`，版本为 `0.1.0`，Python 导入包为 `app`。统一入口是 [app/main.py](app/main.py)，支持 `tui` 和 `web` 两个子命令。

## 当前功能与范围

| 模块 | 当前实现 |
|---|---|
| 交互入口 | Textual TUI；FastAPI Web API；Web 以 POST 提交任务，以 SSE 接收工具、审批及最终结果事件 |
| Agent | 上下文构建、工具选择、Reasoner / Action 循环、最终 JSON 校验与独立格式修复 |
| 工具 | 工作区、文件、实验记录、Conda / GPU 查询、训练命令、网页搜索、修复管理和沙箱工具 |
| 人工审批 | `control` 工具执行前请求批准；审批参数快照、执行认领与状态持久化；TUI / Web 接入 |
| 执行记录 | 工具调用状态写入 SQLite，并发布 `tool_call_updated` 事件 |
| 修复任务 | 每次调用建立独立修复树，组织生成、执行、重试、替换与目标判断 |
| 记忆 | SQLite、Embedding、Pinecone 向量检索、BM25、RRF 融合与后台同步重试 |
| MCP | 作为客户端连接外部 `stdio` / `streamable_http` Server，发现并注册远程工具 |
| 沙箱 | 按会话管理沙箱，支持 Docker / Linux bubblewrap 后端；具体平台限制见下文 |

当前仍是开发原型。工具已注册不代表相关外部环境已准备好，也不代表训练监控、停止恢复和修复效果已经形成完整闭环。

## 架构

![TrainPilot 系统架构：交互入口、Agent 主流程、工具审批、执行后端与持久化](docs/images/architecture.png)

[查看高清 PNG](docs/images/architecture.png) · [查看可缩放 SVG](docs/images/architecture.svg)

<details>
<summary>查看架构关系源码（Mermaid）</summary>

```mermaid
flowchart TB
    subgraph Entry[交互层]
        TUI[Textual TUI]
        Browser[独立 Web 前端]
        API[FastAPI 路由]
        Web[WebChatService]
        Browser -->|HTTP POST / SSE GET| API
        API --> Web
    end

    subgraph Runtime[Agent 运行时]
        Bus[MessageBus：inbound / outbound]
        Loop[AgentConsumeLoop]
        Context[MainTaskContextBuilder]
        Select[ToolSection]
        Executor[AgentExecutor]
        Reasoner[Reasoner]
        Action[Action]
        Format[ResponseFormatRepairer]
        Provider[OpenAIProvider]
        Bus -->|消费请求| Loop
        Loop --> Context
        Loop --> Select
        Loop --> Executor
        Executor --> Reasoner --> Provider
        Executor --> Action
        Loop -->|校验最终回复| Format --> Provider
        Loop -->|发布最终结果| Bus
    end

    subgraph Tools[工具与扩展]
        Registry[ToolRegistry]
        Approval[ApprovalService]
        Activity[ToolActivityService]
        Builtin[内置工具]
        Repair[RepairOrchestrator / 修复树]
        Sandbox[SandboxToolManager]
        MCP[MCPClientManager / 远程工具]
        Action --> Registry
        Registry -->|control 调用先审批| Approval
        Registry --> Activity
        Registry --> Builtin
        Registry --> MCP
        Builtin --> Repair
        Repair -->|复用执行器| Executor
        Builtin --> Sandbox
    end

    subgraph Storage[记忆与持久化]
        Memory[MemoryService：BM25 + 向量检索 + RRF]
        SQLite[(SQLite / StoreRuntime)]
        Embedding[Embedding 服务]
        Pinecone[(Pinecone)]
        Context --> Memory
        Memory --> SQLite
        Memory --> Embedding
        Memory --> Pinecone
    end

    TUI <-->|channel=tui| Bus
    Web <-->|channel=web / run_id| Bus
    Web -->|会话和消息| SQLite
    Approval --> SQLite
    Activity --> SQLite
    Approval -->|审批事件| Bus
    Activity -->|调用状态事件| Bus
```

</details>

两种入口都通过 [create_app()](app/agent/bootstrap/__init__.py) 组装对象：

1. `build_infra()`：加载配置，创建本地目录，初始化 SQLite、对话模型、Embedding 和 Pinecone 客户端。
2. `build_domain()`：创建业务服务、记忆与上下文、工具注册表、格式修复器、沙箱管理器和 MCP 客户端；构建 BM25 索引并尝试初始化 Pinecone Index；加载插件、连接配置的 MCP Server。
3. `build_app()`：组装 AgentExecutor、修复管理器工厂、审批和工具记录服务、消息总线及记忆同步 Worker。
4. `AppRuntime.start()`：启动 `agent-worker`、`message-bus-dispatch`、`cache-bus`、`memory-sync-worker` 四个后台任务。退出时通过异步上下文依次关闭运行时、领域资源和基础设施连接。

Web 在 FastAPI lifespan 中启动运行时；TUI 在界面挂载时启动。分别运行两个入口会建立两个独立运行时，内存总线和进行中的任务不会跨进程共享。

## 安装

### 环境要求

- Python **3.11+**；当前验证环境为 Python **3.11.15**。后续 Python 版本未逐一验证。
- 对话模型服务：支持 OpenAI Chat Completions 兼容接口、工具调用以及项目使用的 JSON 输出参数。
- Embedding 服务和 Pinecone 凭据。当前启动链会初始化这些客户端，没有完整的无凭据离线模式。
- 使用 Conda 工具时，`conda` 必须在 `PATH` 中；查询 GPU 需要 NVIDIA 驱动 / NVML。没有 GPU 不影响仅导入工具，但 GPU 查询本身可能失败。
- TUI 会导入 `tkinter`；Linux 环境可能需要额外安装发行版的 Tk 包，打开文件选择器还需要图形环境。
- 当前持久化使用 SQLite，**无需 PostgreSQL**。仓库的 `docker-compose.yml` 仅定义 PostgreSQL 容器，不是本应用的一键部署文件。

以下后端命令均在 **TrainPilot 项目根目录** 执行，并使用同一个 Python 环境。

### 创建环境并安装

Windows PowerShell：

```powershell
cd D:\Pycharm\TrainPilot
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m pip check
```

Linux / macOS：

```bash
cd /path/to/TrainPilot
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
python -m pip check
```

也可直接使用已有的 Python 3.11+ Conda 环境，例如先执行 `conda activate exp_monitor_agent`，再安装项目。仅运行应用时可以用 `python -m pip install -e .`，不安装 `dev` 工具。

安装会注册 `trainpilot` 命令和 `training_agent.plugins` 插件入口；仅把源码加入 `PYTHONPATH` 不能代替安装。依赖以 [pyproject.toml](pyproject.toml) 为准，现有 `requirements.txt` 是尚未同步的旧清单，不作为当前安装入口。版本范围不是锁文件；PyTorch 等实验依赖应安装在实际执行训练脚本的环境中。

### 配置 `.env`

Windows PowerShell：

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
# 编辑 .env，替换所有 replace-with-* 和 .example 占位值。
$env:AGENT_ENV_FILE = (Resolve-Path .env).Path
```

Linux / macOS：

```bash
test -f .env || cp .env.example .env
# 编辑 .env，替换所有 replace-with-* 和 .example 占位值。
export AGENT_ENV_FILE="$PWD/.env"
```

配置来源见 [app/agent/config.py](app/agent/config.py) 和 [.env.example](.env.example)：

| 配置组 | 字段与当前行为 |
|---|---|
| 对话模型 | `OPENAI_API_KEY`、`BASE_URL`、`MODEL`；模型名称和 Key 必须属于对应服务 |
| 主任务 | `MAX_ITERATIONS` 限制 Agent 推理轮数；`AGENT_MAX_CONCURRENT_RUNS` 默认 8，同会话串行、不同会话有限并发 |
| 重试与审批 | `LLM_MAX_RETRIES`、`LLM_RETRY_BASE_DELAY_SECONDS`、`LLM_RETRY_MAX_DELAY_SECONDS`；`APPROVAL_TIMEOUT_SECONDS` 默认 300 秒。重试总次数限制存在的问题见“当前限制” |
| Embedding | 必须设置 `EMBEDDING_MODEL_CHOICE=zhipu`；配置 `ZHIPUAI_API_KEY`、`ZHIPU_EMBEDDING_URL`、`ZHIPU_EMBEDDING_MODEL`。该客户端底层仍使用 OpenAI SDK，服务必须支持传入 `dimensions` |
| 向量库 | `PINECONE_API_KEY`、`INDEX_NAME`、`NAMESPACE`、`DIMENSION`、`CLOUD`、`REGION`；示例使用 `memo` / `memory` / 1024 |
| SQLite | `SQL_DIR=./data/` 对应 `./data/training_agent.db`。当前是字符串拼接，**目录末尾必须保留 `/`**，不要填写数据库 URL 或完整文件名 |
| 文件与日志 | `WORKSPACE_DIR=./workspace`、`LOG_DIR=./logs`；会话工作区位于 `<WORKSPACE_DIR>/<conversation_id>/<workspace_name>/` |
| 沙箱 | `BACKEND`、`IMAGE`、`CPU_LIMIT`、`MEMORY_LIMIT`、`NETWORK_ENABLED`、`WRITABLE_CACHE_MOUNTS` 已传入沙箱配置；平台要求见下文 |
| 可选 MCP | 设置 `MCP_CONFIG_FILE` 指向已有 JSON 文件；不使用时省略此字段，不要填空字符串 |

启动时 `MemoryService.init_service()` 会检查 Pinecone Index，不存在时尝试创建；不会自动迁移已有索引维度。`DIMENSION`、实际 Embedding 输出、已有索引维度必须一致。创建失败时当前实现可能只返回失败字符串，因此“服务启动成功”不等于向量检索已可用，需结合日志检查。

配置优先级为：**Settings 显式参数 > `.env` > 系统环境变量 > 默认值**。查找顺序为 `AGENT_ENV_FILE` 指定的已有文件、`app/.env`、当前工作目录的 `.env`；当前代码的路径推导实际指向 `app/`，因此建议显式设置 `AGENT_ENV_FILE`。`get_settings()` 有缓存，修改配置后重启进程。

模板末尾列出了预留字段。`API_PREFIX`、`MAX_TOKENS`、`LLM_TIMEOUT_SECONDS`、`MAX_RECENT_MESSAGES`、`ENABLE_WEB_SEARCH`、`TOTAL_WORKSPACE` 等目前未控制对应主链路行为，不能仅靠修改它们切换接口前缀、请求超时或关闭搜索。

## 启动

### Web 后端

```powershell
python -m app.main web --host 127.0.0.1 --port 8000
```

开发时自动重载：

```powershell
python -m app.main web --host 127.0.0.1 --port 8000 --reload
```

也可直接使用实际 ASGI 导入路径：

```powershell
python -m uvicorn app.backend.web.main:app --host 127.0.0.1 --port 8000 --reload
```

启动后访问 [Swagger UI](http://127.0.0.1:8000/docs) 或 [OpenAPI JSON](http://127.0.0.1:8000/openapi.json)。后端未提供 `/` 首页或 `/health` 路由，根路径返回 404 不代表启动失败。终端显示 `Application startup complete` 才表示 lifespan 已执行完毕。

当前使用单进程内存消息总线、审批等待器和 SSE 缓冲区，先按**单 worker**运行；不要直接增加 `--workers`。`--reload` 重启会丢失内存中的在途任务和事件缓冲。运行中的服务用 `Ctrl+C` 退出。

### TUI

```powershell
python -m app.main tui
```

安装后也可使用等价命令：

```powershell
trainpilot --help
trainpilot tui
trainpilot web --host 127.0.0.1 --port 8000
```

这些命令是启动方式的选项，不需要依次执行。旧命令 `python scripts/run_tui.py` 已不适用；当前 TUI 启动协程位于 `app/backend/tui/scripts/run_tui.py`，由统一入口调用。

### 独立 Web 前端

此仓库**不包含前端源码，也不会由 FastAPI 自动托管前端页面**。当前本地配套前端位于 `D:\Pycharm\Web`，使用 Vite、Marked、DOMPurify。只有已取得该独立目录时，才在另一个终端运行：

```powershell
cd D:\Pycharm\Web
npm ci
npm run dev
```

其 `package.json` 要求 Node.js `>=20.19.0`。当前开发地址为 [http://127.0.0.1:5173](http://127.0.0.1:5173)，Vite 将 `/conversations` 代理到 `http://127.0.0.1:8000`；后端端口变化时同步修改该前端的 `vite.config.js`。

下载本后端仓库不会获得 `D:\Pycharm\Web`。未安装前端时可以先使用 `/docs` 检查 API。生产静态托管、反向代理和跨域配置尚未包含在本仓库中。

## Web API 与 SSE

当前真实会话前缀为 **`/conversations/v1/conversations`**，来源是路由模块的前缀与路径拼接，不是 `Settings.api_prefix`。

| 方法 | 路径（相对于上述前缀） | 用途 |
|---|---|---|
| POST | 空路径 | 创建会话，JSON `{"title":"新对话"}`，返回 201 |
| GET | 空路径 | 查询最近会话，过滤无消息记录的会话 |
| GET | `/{conversation_id}/messages` | 查询历史消息 |
| POST | `/{conversation_id}/messages` | JSON `{"question":"你的问题"}`，入队后返回 202、`run_id`、`status` 和 `events_url` |
| GET | `/{conversation_id}/runs/{run_id}/events` | SSE 接收该次运行的事件 |
| GET | `/{conversation_id}/tool-calls` | 查询工具执行记录及仍活跃的运行 |
| GET | `/{conversation_id}/approvals` | 查询待审批操作 |
| POST | `/{conversation_id}/runs/{run_id}/approvals/{approval_id}/decision` | JSON `{"decision":"approved"}` 或 `{"decision":"rejected"}` |

```mermaid
sequenceDiagram
    participant UI as Web 前端
    participant API as FastAPI / WebChatService
    participant DB as SQLite
    participant Agent as MessageBus / Agent
    UI->>API: POST 会话 messages（question）
    API->>DB: 保存用户消息
    API->>Agent: 发布 InboundMessage（channel、conversation_id、run_id）
    API-->>UI: 202（run_id、events_url）
    UI->>API: GET events_url，建立 SSE
    Agent-->>API: 工具调用 / 审批事件
    API-->>UI: tool_call_updated / approval_requested
    opt 工具需要人工批准
        UI->>API: POST decision
        API->>DB: 更新审批状态
        API-->>Agent: 唤醒对应审批等待器
        API-->>UI: approval_resolved
    end
    Agent-->>API: 最终 OutboundMessage
    API->>DB: 保存 assistant 消息
    API-->>UI: run_completed / run_failed / run_cancelled
    Note over UI,API: 终态事件后结束该次 SSE 响应
```

SSE 每 15 秒等待超时发送一次注释心跳，支持 `Last-Event-ID` 在当前内存缓冲中重放。终态缓冲保留约 10 分钟，历史聊天记录保存在 SQLite；进程重启后不会从数据库恢复同一个 SSE 流。SSE 断开连接本身不会取消 Agent 任务。

当前推送的是**事件和最终回复**，不是逐 token 输出；`OpenAIProvider.chat_stream()` 尚未实现。总线先按 `channel` 分发，Web 再按 `run_id` 与 `conversation_id` 匹配，TUI 消息不会自动广播给 Web。

## 工具、审批与扩展

插件通过安装元数据加载，内置入口为：

```toml
[project.entry-points."training_agent.plugins"]
builtin_tools = "app.agent.plugin.builtin:create_builtin_plugin"
```

[builtin.py](app/agent/plugin/builtin.py) 当前注册 24 个工具；[ToolSection](app/agent/tools/tool_section.py) 决定每种任务能看到哪些工具，名称区分大小写：

| 类别 | 工具名称 |
|---|---|
| 实验 | `create_experiment`、`list_experiments`、`get_training_status` |
| 文件 | `Read_file`、`write_file`、`Upload_file`、`Upload_status_query_tool`、`Upload_path_query`、`get_directory_tree` |
| 工作区 | `create_workspace`、`list_workspaces`、`get_current_workspace`、`delete_current_workspace` |
| 环境与训练 | `list_gpus_with_sufficient_memory`、`list_conda_environments`、`list_conda_packages`、`start_training_in_conda`、`begin_verification` |
| 修复 | `repair_manager_tool` |
| 搜索 | `web_search`（请求代码中配置的 Exa MCP 地址） |
| 沙箱 | `CreateSandbox`、`DeleteSandbox`、`SandboxStatus`、`run_sandbox_command` |

工具经 `Action → ToolRegistry` 执行。注册表检查工具可用范围与参数，通过 `ToolActivityService` 记录状态；`permission="control"` 的调用进入 `ApprovalService`，批准并认领后才执行批准的参数。审批拒绝、过期或取消通过 `ApprovalStopped` 结束对应任务处理。

最终回复的格式不合规时，由 [ResponseFormatRepairer](app/agent/llm/reponse_format_repair.py) 单独发起 `tools=[]` 的格式修复请求，不重跑已完成的工具。当前组装配置最多进行两次格式修复。

修复管理器每次调用创建独立 `TaskFixTree`：最大深度 3，节点重试、替换、子任务生成额度分别为 2；修复生成和执行使用的 Agent 最大轮数均为 5。最终是否恢复原任务仍需原任务执行器验证。主任务和修复任务的工具集合不同，应以 `ToolSection` 为准。

### 可选 MCP

默认不设置 `MCP_CONFIG_FILE`，不连接外部 Server。启用前先创建 JSON 文件，顶层结构为：

```json
{
  "servers": []
}
```

`servers` 中的每项按 [MCPServerConfig](app/agent/mcp/model.py) 定义填写：

- `id`、`transport` 必填；`stdio` 需要 `command` / 可选 `args`，`streamable_http` 需要 `url`。
- `allowed_tools` 限制可发现工具，`roles` 默认仅 `main_task_tools_names`。
- 远程工具默认按 `control` 处理，可通过 `tool_permissions` 明确设置。
- `required=true` 的 Server 连接失败会阻止启动；可选 Server 失败记录状态后继续。
- `env_from` / `headers_from_env` 引用**进程环境变量**。仅写在应用 `.env` 中不等于已导出到 `os.environ`。

然后在 `.env` 中增加 `MCP_CONFIG_FILE=./mcp.json`。当前项目是 MCP **客户端**，没有对外提供 MCP Server 的启动命令。

### 沙箱与宿主机边界

`SandboxToolManager` 仅在执行 `CreateSandbox` 时创建后端实例，退出时关闭已有沙箱。先创建会话工作区，再创建沙箱；容器内挂载路径默认为 `/workspace`，命令使用容器内路径。

Docker 基础镜像的构建命令（项目根目录，Docker daemon 已可用）：

```bash
docker build -t agent-forge-sandbox:latest -f app/agent/sandbox/Dockerfile .
```

该 Dockerfile 是**工具执行镜像**，不是 Web 后端部署镜像，也不包含 PyTorch。默认关闭网络、限制 CPU / 内存并挂载当前会话工作区。`bwrap` 后端需要 Linux 和 `bwrap` 可执行程序；`auto` 优先探测 Docker，否则尝试 Linux bubblewrap。

**当前 Docker 实现仍有已知问题**：使用 `os.getuid()` / `os.getgid()`，原生 Windows 无法直接创建；部分日志调用把结构化字段直接作为标准 `logging` 的关键字参数，启用对应日志时可能异常。因此以上是镜像准备方式，不表示沙箱端到端已验证可用。

文件工具和 `start_training_in_conda` 仍在宿主机执行，后者使用 `conda run`。沙箱工具的存在不会自动隔离所有宿主机工具，也不会让宿主机 Conda 环境出现在容器中。

## 目录结构

```text
app/
├── main.py                     # tui / web 命令入口
├── agent/
│   ├── bootstrap/              # infra → domain → app 组装与关闭
│   ├── bus/                    # 消息、审批、工具状态与记忆事件
│   ├── config.py               # Settings 与 .env 加载
│   ├── context/                # 上下文、RunContext、提示词和 Schema
│   ├── llm/                    # Provider、AgentExecutor、校验与格式修复
│   ├── react/                  # Reasoner / Action
│   ├── looping/                # 主循环与记忆决策
│   ├── tools/                  # 工具、注册表、工具选择
│   ├── plugin/                 # 插件模板与 entry point 加载
│   ├── mcp/                    # MCP 配置、连接、发现、适配和分发
│   ├── sandbox/                # Docker / bubblewrap 后端及镜像文件
│   ├── orchestration/          # 修复协调；TaskRouter 尚未接入主链路
│   ├── task/                   # 修复树、修复生成器和执行器
│   ├── memory/                 # BM25 / RRF、记忆同步重试
│   ├── embedding/              # Embedding 工厂与客户端
│   ├── store/                  # StoreRuntime、sqlstore、vectorstore
│   ├── services/               # 会话、工作区、上传、审批、工具记录
│   ├── repositories/           # 持久化接口
│   ├── domain/                 # DTO、执行来源与审批类型
│   ├── workers/                # MemorySyncWorker
│   └── utils/                  # 目录创建、日志文件读写
├── backend/
│   ├── tui/                    # Textual 页面与启动协程
│   └── web/                    # FastAPI lifespan、路由和 WebChatService
└── log/                        # 日志配置
tests/                          # 测试与评估样例，部分仍使用旧导入路径
.env.example                    # 当前配置模板
pyproject.toml                  # 安装依赖、CLI 和插件入口
```

## 检查与测试

先验证入口及安装环境：

```bash
python -m app.main --help
python -m app.main web --help
python -m pip check
```

局部离线测试（模拟 MCP 连接、工具执行及事件持久化，不调用实际模型或 Pinecone）：

```bash
python -m pytest tests/test_mcp.py tests/test_tool_activity.py -k "not real_stdio and not real_streamable" -q
```

2026-12-02 在 Python 3.11.15 下的本次对齐验证：

- 上述局部测试为 **23 passed、1 failed、2 deselected**。失败用例是 `ToolActivityTests.test_unknown_tool_and_invalid_arguments`：当前 `Tool.validate_params()` 没有落实 `additionalProperties: false`，额外字段未被拒绝。
- `.env.example` 的 28 个生效字段均可由 `Settings` 解析；源码直接导入的第三方运行依赖均已声明，本机版本满足声明范围，`pip check` 通过。
- 临时目录中的离线 wheel 构建、安装、`trainpilot --help` 和内置插件加载通过。
- 使用临时 SQLite、模拟模型 / Embedding / Pinecone 的 Web lifespan 验证通过：启动四个后台任务，创建会话、POST 返回 202、SSE 返回最终事件、聊天记录持久化及关闭资源；TUI 入口可导入。这不代表真实外部服务或 Docker 已完成端到端验证。

完整测试与静态检查命令：

```bash
python -m pytest -q
python -m ruff check app tests
```

`pytest.ini` 默认排除标记为 `integration` 的用例，但并非所有旧测试都已经正确迁移或标记。部分测试仍导入 `app.config`、`app.bootstrap` 等旧路径，完整测试目前可能在收集阶段失败；不要把上述命令理解为“全量测试已经通过”。涉及外部服务的评估用例可能调用付费 API 或写入数据，应先检查对应测试。

## 当前限制与排查

- **启动等待**：Pinecone 索引检查/创建及配置为 required 的 MCP Server 连接发生在启动阶段；检查日志、凭据和网络，不能只凭 Uvicorn 输出监听地址判断启动完成。
- **配置未生效**：确认 `AGENT_ENV_FILE` 指向正确文件、字段名与模板一致，并重启；`OPENAI_MODEL`、`DATABASE_URL`、`SQL_ROOT`、`MAX_AGENT_ITERATIONS` 是旧名称。
- **没有工具**：检查项目是否通过 `pip install -e .` 安装，以及插件加载日志；工具来自 entry points，不只是源码文件是否存在。
- **请求一直重试**：当前 `Reasoner.run()` 的外层 `while True` 会在一组重试用尽后重新循环，`LLM_MAX_RETRIES` 不能限制总尝试次数；`LLM_TIMEOUT_SECONDS` 也未接入 Provider。本文不宣称已有完整的总耗时上限。
- **训练监控未闭环**：`start_training_in_conda` 实际等待 `process.communicate()` 完成，不是描述中的立即返回；尚未将实验 ID、通知通道、日志目录接入完整训练状态与监控链路。没有会话停止 / 恢复 HTTP 接口。
- **部署边界**：内存消息总线、审批等待器与 SSE 运行缓冲目前要求单进程；API 尚无用户认证层，不能把 `conversation_id` / `run_id` 当作身份认证。当前启动命令使用本机监听地址。
- **工具边界仍需完善**：审批表示同意某次操作，不代替路径归属校验或操作系统隔离；当前宿主机文件和目录操作不能视为完整安全边界。
- **测试和旧辅助文件**：`requirements.txt`、部分测试及辅助脚本仍需后续迁移；当前 README、`.env.example` 与 `pyproject.toml` 以 `app/` 中实际启动链为依据。
