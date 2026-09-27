# TrainPilot

TrainPilot 是一个面向本地模型训练任务的 Agent 开发原型。它通过 Textual 终端界面接收自然语言请求，结合会话上下文、长期记忆和工具调用，管理工作区、文件与实验记录，并尝试修复执行失败的任务。

项目的 Python 发行包名为 `training-agent`，当前版本为 `0.1.0`。主要入口是 [scripts/run_tui.py](scripts/run_tui.py)，目前没有 FastAPI HTTP 服务或 MCP 服务入口。

## 当前能力

| 方向 | 当前实现 |
|---|---|
| 会话交互 | 新建、切换与恢复历史会话；保存会话草稿；显示请求处理状态 |
| 工作区 | 为会话创建工作目录，查询工作区，提供删除工作区工具 |
| 文件操作 | 读取文本、追加写入、复制文件、解压 ZIP、查询上传记录和目录结构 |
| 实验记录 | 创建实验，按状态列出实验，查询实验状态 |
| 环境检查 | 查询 Conda 环境及已安装依赖，筛选满足显存条件的 NVIDIA GPU |
| 命令执行 | 在会话工作区内指定工作目录运行命令，返回退出码、输出和超时状态 |
| 任务修复 | 基于执行记录生成修复任务，通过修复树组织执行、重试、替换和目标验证 |
| 长期记忆 | SQLite 持久化、BM25 与向量检索的 RRF 融合、记忆决策和后台向量同步 |
| 人工审批 | 已有审批服务与 TUI 审批页面；训练控制工具的接入仍需补齐 |

“工具已注册”表示 Agent 能获取其 schema，不代表相关外部服务已配置或整条业务流程已经验证完成。训练控制、自动监控等接入状态见[当前限制](#当前限制)。

## 运行环境

- Python 3.11 或更高版本。
- 支持交互式终端的运行环境。TUI 模块还会导入 `tkinter`；文件选择窗口需要桌面环境。
- 可用的对话模型服务，需支持当前 Provider 使用的工具调用和 JSON 结构化输出。
- 可用的 Embedding 服务及 Pinecone 凭据。当前启动过程会直接初始化这两个客户端，尚未提供完整的无凭据离线启动模式。
- Conda 工具需要 `conda` 命令可用；GPU 查询需要 NVIDIA 驱动和 NVML Python 绑定。
- 数据存储使用 SQLite，无需启动额外数据库服务。

## 开发环境配置

以下命令均在项目根目录执行。

### 1. 创建并激活环境

```bash
python -m venv .venv
```

Windows PowerShell：

```powershell
.venv\Scripts\Activate.ps1
```

macOS / Linux：

```bash
source .venv/bin/activate
```

也可以使用已有的 Python 3.11+ Conda 环境。安装依赖与启动应用时，应使用同一个解释器。

### 2. 安装项目和依赖

```bash
python -m pip install -e ".[dev]"
```

Editable 安装会注册 `training_agent.plugins` entry point。仅安装 `requirements.txt` 不会注册项目插件。

当前 [pyproject.toml](pyproject.toml) 和 [requirements.txt](requirements.txt) 尚未声明全部运行依赖，需要额外安装源码直接使用的 `aiosqlite`、`aiofiles` 和 `pinecone`。下列版本取自当前开发环境：

```bash
python -m pip install aiosqlite==0.22.1 aiofiles==25.1.0 pinecone==9.1.0
```

使用 GPU 查询工具时，额外安装 NVML Python 绑定，其导入名为 `pynvml`：

```bash
python -m pip install nvidia-ml-py==13.610.43
```

训练脚本需要的 PyTorch、数据处理库等依赖，应安装在实际执行该脚本的环境中。

### 3. 配置环境变量

在项目根目录创建或更新 `.env`，将占位值替换为实际服务配置：

```env
# 对话模型
OPENAI_API_KEY=your-chat-api-key
BASE_URL=https://your-chat-provider.example/v1
MODEL=your-tool-calling-model
MAX_ITERATIONS=8

# Reasoner 的应用层重试配置
LLM_MAX_RETRIES=2
LLM_RETRY_BASE_DELAY_SECONDS=1
LLM_RETRY_MAX_DELAY_SECONDS=8

# Embedding
ZHIPUAI_API_KEY=your-embedding-api-key
EMBEDDING_URL=https://your-embedding-provider.example/v1
EMBEDDING_MODEL=your-embedding-model
DIMENSION=1024

# Pinecone
PINECONE_API_KEY=your-pinecone-api-key

# 本地存储
SQL_ROOT=./training_agent.db
LOG_DIR=./logs
```

配置定义见 [app/config.py](app/config.py)：

- `BASE_URL` 留空或省略时使用 SDK 默认地址；使用其他兼容服务时填写其地址。
- `ZHIPUAI_API_KEY` 是当前 Embedding 配置字段的名称，实际客户端使用 `EMBEDDING_URL` 对应的兼容接口。
- `SQL_ROOT` 是 SQLite 文件路径，不是 `sqlite:///` 或 PostgreSQL 连接 URL。未指定时使用当前工作目录下的 `training_agent.db`；自定义路径的父目录需要预先存在。
- 配置值优先级为：显式初始化参数 > `.env` > 系统环境变量 > 默认值。配置由 `get_settings()` 缓存，修改文件后需重启应用或调用 `clear_settings_cache()`。
- `AGENT_ENV_FILE` 可指定其他配置文件；指定文件不存在时，会继续查找项目根目录和当前工作目录的 `.env`。

仓库中的 [.env.example](.env.example) 仍有旧配置，请按以下对应关系更新：

| 旧字段 | 当前字段 |
|---|---|
| `OPENAI_MODEL` | `MODEL` |
| `MAX_AGENT_ITERATIONS` | `MAX_ITERATIONS` |
| `DATABASE_URL` | `SQL_ROOT`，值改为数据库文件路径 |

旧模板中“未配置 API Key 也可完整演示”的说明不适用于当前启动流程。

### 4. 准备向量索引

当前记忆链路使用 Pinecone Index `memo` 和 namespace `memory`。正常使用前，需要准备好可访问的索引；应用启动时不会自动调用创建索引的方法。

当前 `MainTaskContextBuilder` 的检索维度默认是 `1024`，组装时尚未从 `Settings.dimension` 注入。因此，上述示例使用 `DIMENSION=1024`，Embedding 输出与 Pinecone Index 维度也需一致。切换到其他维度时，需要同步调整主上下文构建器的配置接入。

检索阶段已实现向量检索与 BM25 各自的异常处理，但这不代表缺少客户端凭据时仍能完成应用初始化。

### 5. 启动 TUI

```bash
python scripts/run_tui.py
```

进入界面后，点击“新建对话”，输入请求并按 `Enter` 或点击“发送”。左侧列表可切换会话，页面选择器提供“对话”“审批”和“异常”三个视图。

可从以下请求开始：

```text
为当前会话创建名为 experiment_001 的工作区。
查询当前会话的工作区路径。
列出当前机器上的 Conda 环境。
查询 exp_monitor_agent 环境中已安装的软件包。
列出当前保存的实验记录。
```

文件操作应先创建工作区，再提供实际存在的文件路径。例如，请 Agent 使用 `Upload_file` 将本地脚本或 ZIP 复制到工作区，再读取其中的代码。

当前 TUI 的“上传”按钮只打开文件选择窗口并显示所选路径，尚未调用文件上传服务；实际复制与解压由 Agent 工具完成。

## 运行流程

```mermaid
flowchart TD
    TUI[TrainingAgentTUI] --> Inbound[MessageBus inbound]
    Inbound --> Loop[AgentConsumeLoop]
    Loop --> Context[MainTaskContextBuilder]
    Context --> Memory[MemoryService]
    Loop --> Executor[AgentExecutor]
    Executor --> Reasoner[Reasoner / LLM Provider]
    Executor --> Action[Action / ToolRegistry]
    Action --> Tools[工作区、文件、实验和环境工具]
    Action --> Repair[RepairOrchestrator]
    Loop --> Outbound[MessageBus outbound]
    Outbound --> TUI
    Loop --> Decision[MemoryDecisionHandler]
    Decision --> Cache[CacheBus]
    Cache --> Memory
```

[create_app()](app/bootstrap/__init__.py) 按顺序组装三层对象：

1. `build_infra()`：读取配置、初始化 SQLite Store、创建消息总线和 LLM Provider。
2. `build_domain()`：构建业务服务、记忆与上下文服务，通过 entry points 加载工具插件。
3. `build_app()`：组装 `Reasoner`、`Action`、`AgentExecutor`、修复管理器工厂和 `AgentConsumeLoop`。

TUI 挂载时调用 `AppRuntime.start()`，当前启动四个后台任务：

| 任务 | 职责 |
|---|---|
| `agent-worker` | 消费用户请求，执行 Agent 循环并进行记忆决策 |
| `message-bus-dispatch` | 将出站消息分发到 TUI 等订阅者 |
| `cache-bus` | 处理记忆新增与删除事件 |
| `memory-sync-worker` | 重试待同步或同步失败的向量记录，轮询间隔为 60 秒 |

TUI 卸载时调用 `AppRuntime.close()`，停止上述任务并关闭 Provider 和 Store。当前启动流程没有组装训练监控与训练结果分析 Worker，也未将 `TaskRouter` 接入主请求链路。

## 工具与插件

内置插件在 [pyproject.toml](pyproject.toml) 中注册：

```toml
[project.entry-points."training_agent.plugins"]
builtin_tools = "app.plugin.builtin:create_builtin_plugin"
```

[app/plugin/builtin.py](app/plugin/builtin.py) 聚合以下 20 个工具。工具名称区分大小写：

| 类别 | Tool | 当前行为 |
|---|---|---|
| 实验 | `create_experiment` | 保存实验名称和配置 |
| 实验 | `list_experiments` | 按状态和数量限制查询实验 |
| 实验 | `get_training_status` | 查询实验状态 |
| 工作区 | `create_workspace` | 为当前会话创建工作目录及 `log` 子目录 |
| 工作区 | `list_workspaces` | 查询工作区记录 |
| 工作区 | `get_current_workspace` | 查询当前会话工作区的绝对路径 |
| 工作区 | `delete_current_workspace` | 删除工作区目录及关联记录 |
| 文件 | `Read_file` | 读取工作区内的文本文件；目录会递归读取 |
| 文件 | `Write_file` | 追加写入 UTF-8 文本，必要时创建文件和父目录 |
| 文件 | `Upload_file` | 复制文件到工作区，ZIP 会解压并记录上传状态 |
| 文件 | `Upload_status_query_tool` | 查询上传记录状态 |
| 文件 | `Upload_path_query` | 查询上传记录的存储路径 |
| 文件 | `get_directory_tree` | 查询传入目录的结构 |
| 环境 | `list_gpus_with_sufficient_memory` | 返回剩余显存至少 16000 MiB 的 NVML 设备索引；当前阈值写在代码中 |
| 环境 | `list_conda_environments` | 查询当前 Conda 安装识别的环境 |
| 环境 | `list_conda_packages` | 查询指定 Conda 环境的软件包 |
| 训练 | `start_training_in_conda` | 已注册为 `control`；审批接入未完成，当前无法经主工具链执行 |
| 命令 | `run_command` | 在指定工作目录与可选 Conda 环境中执行参数数组形式的命令 |
| 修复 | `repair_manager_tool` | 根据失败任务、目标、环境和运行记录启动修复流程 |
| 修复 | `begin_verification` | 将当前修复上下文切换到目标验证阶段，本身不执行验证 |

新增工具需实现 `Tool` 的名称、描述、参数 schema 和 `execute()`，并通过工具工厂加入内置插件或单独的 `Plugin`。插件加载或注册失败会记录日志，因此排查工具缺失时应先检查启动日志与安装后的 entry points。

### 命令执行约定

`run_command` 接收以下参数：

| 参数 | 说明 |
|---|---|
| `command` | 非空参数数组，第一项为程序名或解释器绝对路径 |
| `cwd` | 当前会话工作区内已存在目录的绝对路径 |
| `conda_env_name` | 可选，使用已存在的 Conda 环境 |
| `timeout_seconds` | 默认 120 秒，范围 1–600 秒 |

工具直接创建子进程，不自动解析管道、重定向或 `&&`。指定 Conda 环境时使用 `conda run`；此工具优先读取 `CONDA_EXE`，再从 `PATH` 查找 Conda。环境查询工具直接调用 `conda`，仍需它在 `PATH` 中可用。

返回结果包含 `status`、`returncode`、`stdout`、`stderr`、`timed_out` 等字段，每个输出流最多返回前 1 MiB。命令正常退出和任务目标实现需要分别判断；该工具不自动创建实验、更新实验状态或提供长期训练监控。

## 修复流程与长期记忆

### 修复流程

[RepairOrchestrator](app/orchestration/fix_orchestrator.py) 为每次修复请求创建独立的 `TaskFixTree`：

1. 读取原任务、验收目标、执行环境以及 `RunContext` 中记录的工具调用结果。
2. 由 `FixGenerator` 生成修复任务，返回 `ready`、`retry` 或 `blocked`。
3. 由 `FixTaskExecutor` 执行修复任务，并区分操作是否执行成功、目标是否实现。
4. 根据结果重试、替换任务或继续生成子任务，受修复树配置约束。

当前工厂将最大树深度设为 `3`，重试、替换和子任务生成额度分别设为 `2`。修复任务内部的 Agent 最大迭代轮数为 `5`，独立于主任务的 `MAX_ITERATIONS`。

修复返回 `ready` 后，原任务仍需恢复执行并验证目标；`begin_verification` 只是阶段标记。

### 长期记忆

[MemoryService](app/memory/memory.py) 组合 SQLite 记忆记录、BM25 索引、Embedding 和 Pinecone：

- 主上下文结合最近会话内容与检索到的长期记忆。
- 检索用 RRF 融合向量和 BM25 排名，并保留来源与排名信息。
- `MemoryDecisionHandler` 在回复后判断是否新增或删除记忆，将事件发送给 `CacheBus`。
- `MemorySyncWorker` 通过 `MemoryRetryService` 重试待同步或失败的向量记录。

当前主上下文默认读取最近 12 条记录、召回 4 条记忆；记忆决策另行检索最多 20 条候选记忆。

## 数据与执行边界

- SQLite 通过 `aiosqlite` 访问，`StoreAdapter` 聚合会话、实验、任务、审批、记忆、工作区和附件 Store。
- 工作区由 `create_workspace` 创建在 `app/sandbox/<conversation_id>/<workspace_name>/`，并在数据库中保存会话关联。当前该路径由工具计算，未使用 `TOTAL_WORKSPACE`。
- 文件上传服务接受 `.py`、`.txt`、`.json`、`.yaml`、`.yml`、`.csv` 和 `.zip`；ZIP 解压前检查成员路径是否越界。
- `Read_file`、`Write_file` 和 `run_command` 对目标路径或工作目录做工作区检查，但整个工具集尚未形成完整的文件系统隔离。
- 当前命令在宿主机执行。`app/sandbox/` 中的 Docker 实现尚未接入主工具链，工作区目录名中的 `sandbox` 不代表容器隔离。
- `run_command`、写文件及删除工作区等工具仍使用 `read_only` 权限标签，会进入直接执行分支。现有审批页面不覆盖所有有副作用的操作；应在受控的本地开发环境中使用。
- 凭据通过环境配置提供。对话、工具结果和记忆内容可能写入本地日志，分享仓库或日志前应检查其中的敏感信息。

[docker-compose.yml](docker-compose.yml) 只保留了 PostgreSQL 容器配置，当前 Store 使用 SQLite；启动该容器或填写 `DATABASE_URL` 不会切换应用数据库。

## 项目结构

```text
app/
├── agent/                     # 上下文构建、RunContext 和执行记录
├── bootstrap/                 # infra、domain、app 三层组装
├── bus/                       # 会话、记忆、实验和异常事件
├── domain/                    # 领域 DTO
├── embedding/                 # Embedding 客户端
├── llm/                       # Provider、AgentExecutor、响应校验
├── looping/                   # AgentConsumeLoop 与记忆决策
├── memory/                    # 混合检索、同步重试与 SQLite Store
├── orchestration/             # 修复协调及尚未接入主链路的任务路由
├── plugin/                    # 插件接口、加载器和内置工具注册
├── react/                     # Reasoner 与 Action
├── repositories/              # 持久化访问接口
├── sandbox/                   # 会话工作区及实验性 Docker 实现
├── services/                  # 会话、工作区、实验、上传与审批服务
├── subagent/                  # 子 Agent 开发骨架
├── task/                      # 修复任务树、生成器与执行器
├── tools/                     # 向模型暴露的工具
├── tui/                       # Textual 界面及审批页
├── utils/                     # 日志文件读写
├── workers/                   # 记忆同步及待接入的训练监控、分析 Worker
├── config.py                  # 配置加载
├── prompts.py                 # 主任务、修复与记忆提示词和响应 schema
└── training_process_manager.py # 待接入的训练进程管理器
scripts/
└── run_tui.py                 # 应用启动入口
tests/                        # 单元测试、集成测试与评估样例
```

## 测试与检查

默认排除标记为 `integration` 的测试：

```bash
python -m pytest -q
```

检查配置与 Provider 的局部测试：

```bash
python -m pytest tests/test_config.py tests/test_llm_provider.py -q
```

静态检查：

```bash
ruff check app tests scripts
```

单独运行外部服务集成测试：

```bash
python -m pytest -o addopts= -m integration -q
```

集成测试依赖真实服务和凭据，其中记忆召回测试会写入测试数据并调用外部 API。

当前测试仍在适配重构后的接口，部分用例使用旧模块名或同步调用方式，会在收集阶段报错或执行失败。局部测试通过不代表完整训练、修复和监控流程已经验证通过。

## 当前限制

1. **训练控制尚未闭环。** `start_training_in_conda` 已标记为 `control`，但 `ControlService` 当前只接受 `stop_training`、`resume_training` 和 `update_learning_rate`，因此会拒绝该启动工具。上述三个控制操作又没有注册进当前内置工具集；现有停止、恢复和学习率处理器只修改本地记录。
2. **训练启动实现与描述仍需统一。** `Start_Training_In_Conda.execute()` 实际会等待 `process.communicate()` 完成，不能按工具描述中的“立即返回”理解；该实现也未接入实验状态更新、后台进程管理和监控链路。
3. **自动监控与分析尚未接入。** `Monitor_Worker`、`Analysis_Worker`、`TrainingProcessManager` 及相关事件总线已有代码，但默认启动流程没有组装它们，TUI 异常消费逻辑也未启用。当前不能据此宣称训练异常自动检测与修复已经形成完整流程。
4. **部分配置尚未接入执行链路。** `LIGHT_MODEL`、`MAX_TOKENS`、`LLM_TIMEOUT_SECONDS`、`MAX_RECENT_MESSAGES`、`MONITOR_*`、`ENABLE_WEB_SEARCH`、`PINECONE_HOST`、`CLOUD`、`REGION` 和 `TOTAL_WORKSPACE` 等字段虽然存在，但不能假定修改后会改变当前主链路对应行为。
5. **扩展功能仍在开发。** 子 Agent 模块是开发骨架，未注册可用的委派流程；结构化指标导入、实验对比、HTTP API、MCP、数据库迁移和分布式任务执行均未形成当前可用入口。
6. **依赖、测试与评估尚待完善。** 依赖清单与配置模板需要同步，旧测试需要迁移；仓库尚未提供完整、可复现的训练任务与自动修复效果报告。
