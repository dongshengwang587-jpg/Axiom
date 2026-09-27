from __future__ import annotations

import logging
import subprocess
import asyncio
import json
import sys
from typing import Any

from app.agent.context import RunContext
from app.agent.tools.base import Tool
from app.agent.tools.context import ToolContext

logger = logging.getLogger(__name__)

class List_Gpus_With_Sufficient_Memory(Tool):

    name = "list_gpus_with_sufficient_memory"

    description = "查询当前机器上剩余显存不少于指定显存的NVIDIA GPU，返回符合条件的 NVML 设备索引列表。适用于训练前筛选显存资源；筛选仅依据剩余显存，不检查计算利用率，也不预留 GPU"

    metadata = {
        "name": "list_gpus_with_sufficient_memory",
        "summary": "获取当前服务器上剩余显存大于指定阈值的空闲GPU物理编号",
        "keywords":["获取","显存","GPU","显卡","服务器","空闲"],
        "examples":[
            "获取服务器的空闲显卡物理编号",
            "获取可用的显卡编号",
            "寻找可用显卡，给出显卡编号"
        ],
        "requires":{},
        "provides":{
            "free_gpus":{
                "type": "array",
                "description":"可用的显卡编号"
            }
        },
    }

    parameters = {
        "type": "object",
        "properties": {},
    }

    async def execute(
        self,
        ctx: ToolContext,
        run_context: RunContext,
        **kwargs: Any
    ) -> dict[str, Any]:
        import pynvml

        min_free_memory_mb = 16000

        pynvml.nvmlInit()

        try:
            gpu_count = pynvml.nvmlDeviceGetCount()

            free_gpus: list[int] = []

            for i in range(gpu_count):
                handle = pynvml.nvmlDeviceGetHandleByIndex(i)
                memory = pynvml.nvmlDeviceGetMemoryInfo(handle)

                free_memory_mb = memory.free / 1024 ** 2

                if free_memory_mb >= min_free_memory_mb:
                    free_gpus.append(i)

            return {
                "空闲的gpu为：":free_gpus
            }

        finally:
            pynvml.nvmlShutdown()


class List_Conda_Environments(Tool):
   name = "list_conda_environments"

   description = "列出当前机器上当前 Conda 安装所识别的环境名称。适用于查找训练可选环境；需要检查某个环境的依赖时，使用 list_conda_packages。"

   metadata = {
       "name": "list_conda_environments",
       "summary": "查询服务器上可用的conda环境",
       "keywords":["查询","可用","conda","环境","运行","环境"],
       "examples":[
           "查询服务器上可用的conda环境","给出服务器上有的conda环境的名字","查询服务器上可用的运行环境"
       ],
       "requires":{},
       "provides":{
           "env_names":{
               "type": "array",
               "description":"可用的conda环境的名字"
           }
       }
   }

   parameters = {
       "type": "object",
       "properties": {},
   }

   async def execute(self, ctx: ToolContext, run_context:RunContext, **kwargs: Any) -> dict[str, Any]:
       env_names = await get_conda_env_names()
       return {
           f"{item}":item for item in env_names
       }



class List_Conda_Packages(Tool):

    name = "list_conda_packages"

    description = "查询指定 Conda 环境中已安装的软件包及其版本信息，用于检查训练依赖。必须提供环境名称；名称未知时，可先使用 list_conda_environments 查询。"

    metadata = {
        "name": "list_conda_packages",
        "summary":"获取conda环境的库函数列表",
        "keywords":["获取","conda","环境","库函数","列表","运行","配置","资源"],
        "examples":[
            "获取conda环境的库函数列表","查询conda环境的资源配置"
        ],
        "requires":{
            "env_names":{
                "type": "string",
                "description":"conda环境的名字"
            },
        },
        "provides":{
            "env_config":{
                "description":"被查询的conda环境的库函数列表"
            }
        },
        "dependencies":{
            "list_conda_environments":"list_conda_environments"
        }
    }

    parameters = {
        "type": "object",
        "properties": {
            "conda_env_name": {
                "type": "string",
                "description": "被查询配置的conda环境的名字",
            },
        },
        "required": ["conda_env_name"],
        "additionalProperties": False,
    }

    async def execute(self, ctx: ToolContext, run_context:RunContext, **kwargs: Any) -> dict[str, Any]:
        env_names = kwargs["conda_env_name"]
        env_config = await get_conda_packages(env_names)

        return {
            "环境配置":env_config
        }

class Start_Training_In_Conda(Tool):
    permission = "control"

    name = "start_training_in_conda"

    description = "在指定 Conda 环境中异步启动已有实验的训练命令。需提供环境名称、命令参数列表、实验 ID、通知通道和训练输出目录。调用会创建子进程并立即返回，不等待训练完成；返回启动结果不代表训练已正常运行或完成。"

    metadata = {
        "name": "start_training_in_conda",
        "summary":"激活指定的conda环境",
        "keywords":["激活","conda","运行","环境"],
        "examples":[
            "把agent-env环境激活","激活叫agent-env的运行环境"
        ],
        "requires":{
            "env_names":{
                "type": "string",
                "description":"conda运行环境的名字"
            },
        },
        "provides":{},
        "dependencies":{}
    }

    parameters = {
        "type": "object",
        "properties": {
            "conda_env_name": {
                "type": "string",
                "description": "执行训练命令所使用的 Conda 环境名称。",
            },
            "command": {
                "type": "array",
                "items": {"type": "string"},
                "description": "训练启动命令的参数数组，每个元素对应一个命令参数，例如 ['python', 'D:/workspace/train.py', '--epochs', '10']，训练脚本使用绝对路径。",
            },
            "experiment_id": {
                "type": "string",
                "description":"本次训练关联的已有实验 ID。"
            },
            "channel": {
                "type": "string",
                "description":"发送训练事件通知的通道标识，例如 tui。"
            },
            "log_dir": {
                "type": "string",
                "description":" 供训练监控与结果分析使用的输出目录，应与训练脚本实际写入的目录一致；此参数不会自动设置脚本的输出位置。"
            },
        },
        "required": ["conda_env_name","command","experiment_id","channel","log_dir"],
        "additionalProperties": False,
    }

    async def execute(
            self,
            ctx: ToolContext,
            run_context: RunContext,
            **kwargs: Any,
    ) -> dict[str, Any]:
        env_name = kwargs["conda_env_name"]
        command = kwargs["command"]

        # 创建失败时，原始异常直接向上传播。
        process = await run_in_conda_env(env_name, command)

        # 当前 stdout 为 DEVNULL，因此只使用 stderr。
        _, stderr_data = await process.communicate()

        # 此处假设子进程输出为 UTF-8；实际应与输出编码一致。
        stderr_text = (stderr_data or b"").decode(
            "utf-8", errors="replace"
        ).strip()

        if process.returncode != 0:
            raise RuntimeError(
                f"训练命令执行失败，退出码：{process.returncode}；"
                f"错误输出：{stderr_text or '未提供错误输出'}"
            )

        return {
            "训练脚本执行情况": "训练命令已正常退出",
            "returncode": process.returncode,
            "stderr": stderr_text,
        }


class Begin_Verification(Tool):

    name = "begin_verification"

    description = """
    标记当前修复尝试开始进入目标验证阶段，将阶段从 repair 切换为 verification。

    调用条件：
    - 当前修复操作已成功完成。
    - 已启动的相关操作均已获得明确的最终结果，不存在仍在运行或等待审批的修复操作。
    - 即将通过工具实际验证修复目标是否实现。

    调用要求：
    - 单独调用本工具，不与修复或验证操作放在同一批工具调用中。
    - 收到阶段切换成功的结果后，再发起验证工具调用。
    - 修复操作失败、被阻塞或执行结果尚不明确时，不得调用本工具。
    - 本工具仅适用于当前修复尝试，不用于主任务或修复方案分析阶段。
    - 无需传入参数。

    本工具只切换阶段，不执行修复或验证操作。
    切换成功不代表修复目标已实现；目标是否实现必须依据后续实际验证结果判断。
    """

    parameters = {
        "type": "object",
        "properties": {},
        "required": [],
        "additionalProperties": False,
    }

    async def execute(self, ctx: ToolContext, run_context:RunContext, **kwargs):

        if run_context is None or run_context.repair is None:
            raise ValueError("当前运行不支持切换修复阶段")

        run_context.repair.phase = "verification"

        return {
            "phase": "verification",
            "message": "已进入目标验证阶段",
        }


async def get_conda_env_names() -> list[str]:
    process = await asyncio.create_subprocess_exec(
        "conda",
        "env",
        "list",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )

    stdout, stderr = await process.communicate()

    if process.returncode != 0:
        raise RuntimeError(
            f"执行 conda env list 失败：{stderr.decode().strip()}"
        )

    output = stdout.decode()

    env_names = []

    for line in output.splitlines():
        line = line.strip()

        if not line or line.startswith("#"):
            continue

        env_name = line.split()[0]
        env_names.append(env_name)

    return env_names


async def get_conda_packages(env_name: str) -> list[dict]:
    process = await asyncio.create_subprocess_exec(
        "conda",
        "list",
        "-n",
        env_name,
        "--json",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )

    stdout, stderr = await process.communicate()

    if process.returncode != 0:
        raise RuntimeError(
            f"获取 Conda 环境依赖失败：{stderr.decode().strip()}"
        )

    return json.loads(stdout.decode())


async def run_in_conda_env(
    env_name: str,
    command: list[str],
):
    # stdin=asyncio.subprocess.DEVNULL表示略过控制台输入
    # creationflags=(
    #             subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    #         )表示运行在后台执行，不与tui界面抢控制台
    process = await asyncio.create_subprocess_exec(
        "conda",
        "run",
        "-n",
        env_name,
        *command,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
        creationflags=(
            subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        ),
    )
    return process
    # stdout, stderr = await process.communicate()
    #
    # stdout_text = stdout.decode("utf-8", errors="replace")
    # stderr_text = stderr.decode("utf-8", errors="replace")
    #
    # if process.returncode != 0:
    #     raise RuntimeError(
    #         f"命令执行失败，returncode={process.returncode}\n"
    #         f"{stderr_text}"
    #     )
    #
    # return stdout_text, stderr_text
def get_gpu_use() -> list[Tool]:
    return [List_Gpus_With_Sufficient_Memory(),List_Conda_Environments(),List_Conda_Packages(),Start_Training_In_Conda(),Begin_Verification()]
