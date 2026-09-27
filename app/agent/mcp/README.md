# 外部 MCP Server 接入

这个包是 MCP 客户端，负责连接外部 Server，并将远端工具接入 TrainPilot 的
`ToolRegistry`。支持 `stdio` 和 `streamable_http`，适配 `mcp>=2.3.0,<2.4`。
不提供 MCP Server、Web 管理页面、OAuth 登录交互或旧版 HTTP+SSE 传输。

## 配置

复制同目录 `servers.example.json` 到自己的配置文件，修改地址或启动参数，
然后在应用 `.env` 中设置绝对路径：

```dotenv
MCP_CONFIG_FILE=D:/Pycharm/TrainPilot/mcp.servers.json
```

示例中所有 Server 默认 `enabled=false`，需要明确启用。未配置 `MCP_CONFIG_FILE`
时 MCP 不会连接任何服务，也不影响原来的内置工具。
显式配置但文件不存在、格式错误、Server id 重复会使启动失败。

`stdio` 的 `command` 是可执行文件，`args` 是独立参数，不经过 Shell。
Python Server 推荐填写解释器绝对路径。`cwd` 如填写必须为绝对路径。
`env` 设置子进程环境变量，`env_from` 则将宿主环境变量映射到子进程：

```json
{"env_from": {"API_KEY": "MY_SERVICE_API_KEY"}}
```

子进程使用 SDK 默认的最小继承环境加上述配置，不自动继承全部凭据。
Server 的 stdout 用于 MCP 协议，日志应写入 stderr。
stdio 子进程以当前用户权限运行；连接 MCP 本身不提供文件或命令隔离。

`streamable_http` 使用完整 MCP 地址，支持 `headers` 和 `headers_from_env`。
后者映射的是完整请求头值。例如示例的 `REMOTE_MCP_AUTHORIZATION` 应在
**启动后端的进程环境**中设置为 `Bearer ...`；该映射不自动读取 `.env` 中的任意键。
缺少引用的环境变量会连接失败。不要将真实凭据提交进配置示例或版本库。
不自动跟随 HTTP 重定向；如地址迁移，更新 `url`。

## 权限与工具选择

- `allowed_tools` 使用远端原始工具名；省略或 `null` 表示全部，`[]` 表示不公开任何工具。
- 所有远端工具默认 `control`，经原有审批服务批准后才执行。
- 只有管理员在 `tool_permissions` 中明确设置为 `read_only` 的工具才免审批。
  不根据远端 `readOnlyHint` 自动授权。
- `roles` 默认只有 `main_task_tools_names`。如确实需要让修复 Agent 使用，
  显式加入 `repair_task_tools_names`。
- 暴露给模型的名字为 `mcp_<server及工具名>_<摘要>`，最多 64 字符；
  不同 Server 的同名工具不冲突，不能覆盖内置工具。
- Schema 支持本地 `$ref`，不获取网络 Schema。参数经过校验后原样转发，
  不自动添加或覆盖 `conversation_id`。

## 生命周期与管理接口

`DomainRuntime.mcp_manager` 由组装层创建，启动时建立连接并发现工具。
先停止 Agent，再关闭 MCP 会话和子进程。单个 `required=false` Server
失败只记录警告并保持不可用；`required=true` 失败会清理连接并中止启动。

管理器提供异步 `start()`、`stop()`、`connect(server_id)`、
`disconnect(server_id)`、`reconnect(server_id)`、`refresh_tools(server_id)`、`aclose()`；
同步 `add_server(config)`、`list_servers()`、`tool_names(role)`。
`stop()` 后可重新 `start()`；`aclose()` 是最终关闭，不可重新启动。
动态添加的配置只存在于当前进程；持久配置仍由 JSON 文件维护。
这些是后端管理接口，不作为工具暴露给模型。

调用链：

```text
ToolSection → ToolRegistry 参数校验 → 原有审批（control）
            → MCPToolAdapter → 对应连接的 tools/call
            → ToolResult → 原有执行记录及状态推送
```

工具刷新、断开、重连会废弃旧工具快照。等待审批的旧调用即使获批，也不会
执行刷新后的工具，需要重新选择并审批。默认不自动刷新或重连；管理员显式调用
管理接口或重启应用。连接状态表示本地会话状态，不等于持续心跳健康检查。

## 返回值与异常

保留 MCP `content`、`structuredContent`、`isError` 等 JSON 字段。
`isError=true` 会标记工具调用失败；图片、资源等内容保留其类型及数据，
不会自动下载资源或额外执行操作。前端仍使用现有工具状态条。

初始化、请求及关闭分别受 `connect_timeout`、`request_timeout`、`close_timeout`
限制。分页发现还有总请求时限及 100 页上限。取消继续传播，不包装成成功。
请求超时不说明远端操作已回滚，不自动重放工具调用。使用 SDK 底层 session
避免高层客户端自动更新工具定义并重发；需要额外输入或授权的协议结果作为失败返回。

## 验证

```powershell
python -B -m pytest tests/test_mcp.py tests/test_control_approval.py tests/test_tool_activity.py -q
```

测试使用模拟连接以及本地 SDK Server，覆盖 stdio 子进程、临时端口 HTTP、
参数传递、分页、审批拒绝、过期工具快照、超时取消、错误结果和资源关闭。
不调用模型、不连接真实第三方 Server。
